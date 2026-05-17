"""
Code Club lesson editor — FastAPI web app.

Wraps the existing CLI build pipeline (../build.py) behind a small HTTP API
plus a single-page frontend that lets you author lesson markdown with live
preview and trigger a full HTML+PDF build on demand.

Lessons live in a directory pointed to by LESSONS_DIR (default `/data/lessons`
inside the container, `../../lessons` for local dev). Each lesson is a folder
containing at least `lesson.md` and optionally an `images/` subfolder.

Auth: optional HTTP Basic. Set AUTH_USER and AUTH_PASSWORD env vars to enable.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import frontmatter
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# Make the sibling build.py importable.
WEBAPP_DIR = Path(__file__).resolve().parent
TOOLS_DIR = WEBAPP_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))

from build import (  # noqa: E402
    extract_scratchblocks,
    post_process_alerts,
    replace_blocks_in_body,
    setup_markdown,
    strip_leader_only,
    strip_timings,
    transform_alerts,
    wrap_html,
)

LESSONS_DIR = Path(os.environ.get("LESSONS_DIR", str(TOOLS_DIR.parent / "lessons"))).resolve()
LESSONS_DIR.mkdir(parents=True, exist_ok=True)

STYLE_CSS = (TOOLS_DIR / "style.css").read_text(encoding="utf-8")

AUTH_USER = os.environ.get("AUTH_USER", "")
AUTH_PASSWORD = os.environ.get("AUTH_PASSWORD", "")

app = FastAPI(title="Code Club lesson editor")
security = HTTPBasic(auto_error=False)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

def require_auth(creds: HTTPBasicCredentials | None = Depends(security)) -> None:
    if not (AUTH_USER and AUTH_PASSWORD):
        # No auth configured — wide open. Fine for local dev.
        return
    if creds is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Basic"},
        )
    user_ok = secrets.compare_digest(creds.username, AUTH_USER)
    pass_ok = secrets.compare_digest(creds.password, AUTH_PASSWORD)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Basic"},
        )


# ---------------------------------------------------------------------------
# Path safety
# ---------------------------------------------------------------------------

SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9\-_]*$")
FILENAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9\-_.]*$")


def lesson_dir(slug: str) -> Path:
    if not SLUG_RE.match(slug):
        raise HTTPException(400, detail=f"invalid slug: {slug!r}")
    d = (LESSONS_DIR / slug).resolve()
    if not str(d).startswith(str(LESSONS_DIR) + os.sep) and d != LESSONS_DIR:
        raise HTTPException(400, detail="path traversal")
    return d


def safe_file(d: Path, filename: str) -> Path:
    if not FILENAME_RE.match(filename):
        raise HTTPException(400, detail=f"invalid filename: {filename!r}")
    f = (d / filename).resolve()
    if not str(f).startswith(str(d.resolve()) + os.sep):
        raise HTTPException(400, detail="path traversal")
    return f


# ---------------------------------------------------------------------------
# API: lessons
# ---------------------------------------------------------------------------

@app.get("/api/lessons", dependencies=[Depends(require_auth)])
def list_lessons() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not LESSONS_DIR.exists():
        return out
    for d in sorted(LESSONS_DIR.iterdir()):
        if not d.is_dir():
            continue
        if not SLUG_RE.match(d.name):
            continue
        md = d / "lesson.md"
        if not md.exists():
            continue
        try:
            post = frontmatter.load(md)
            out.append({
                "slug": d.name,
                "title": post.metadata.get("title", d.name),
                "audience": post.metadata.get("audience"),
                "length": post.metadata.get("length"),
            })
        except Exception as e:
            out.append({"slug": d.name, "title": d.name, "error": str(e)})
    return out


@app.get("/api/lessons/{slug}/markdown", dependencies=[Depends(require_auth)])
def get_markdown(slug: str) -> Response:
    d = lesson_dir(slug)
    md = d / "lesson.md"
    if not md.exists():
        raise HTTPException(404)
    return Response(md.read_text(encoding="utf-8"), media_type="text/markdown")


class SaveBody(BaseModel):
    markdown: str


@app.put("/api/lessons/{slug}/markdown", dependencies=[Depends(require_auth)])
def save_markdown(slug: str, body: SaveBody) -> dict[str, Any]:
    d = lesson_dir(slug)
    d.mkdir(parents=True, exist_ok=True)
    (d / "lesson.md").write_text(body.markdown, encoding="utf-8")
    return {"ok": True}


class CreateBody(BaseModel):
    slug: str
    title: str


@app.post("/api/lessons", dependencies=[Depends(require_auth)])
def create_lesson(body: CreateBody) -> dict[str, Any]:
    if not SLUG_RE.match(body.slug):
        raise HTTPException(400, detail=f"invalid slug: {body.slug!r}")
    d = LESSONS_DIR / body.slug
    if d.exists():
        raise HTTPException(409, detail="lesson already exists")
    d.mkdir(parents=True)
    starter = (
        f"---\n"
        f"title: {body.title}\n"
        f"slug: {body.slug}\n"
        f"audience: ages 9–11\n"
        f"length: 45 minutes\n"
        f"tool: Scratch (scratch.mit.edu)\n"
        f"---\n\n"
        f"<!-- @leader-only -->\n"
        f"## Leader notes\n\n"
        f"- Open Scratch in advance\n"
        f"<!-- @/leader-only -->\n\n"
        f"## 1. First section  *(5 min)*\n\n"
        f"Start writing here.\n"
    )
    (d / "lesson.md").write_text(starter, encoding="utf-8")
    return {"ok": True, "slug": body.slug}


@app.delete("/api/lessons/{slug}", dependencies=[Depends(require_auth)])
def delete_lesson(slug: str) -> dict[str, Any]:
    d = lesson_dir(slug)
    if not d.exists():
        raise HTTPException(404)
    shutil.rmtree(d)
    return {"ok": True}


# ---------------------------------------------------------------------------
# API: preview (live, fast — scratchblocks rendered client-side)
# ---------------------------------------------------------------------------

class PreviewBody(BaseModel):
    markdown: str
    variant: str  # "leader" | "handout"
    slug: str | None = None  # used to resolve image paths


def render_preview_html(markdown_text: str, variant: str, slug: str | None) -> str:
    """Render markdown to HTML for live preview.

    Scratchblocks fences become `<pre class="blocks">` so the browser can render
    them on the fly via scratchblocks.min.js (loaded by the preview iframe).
    No headless Chrome is involved — preview is fast and stateless.
    """
    post = frontmatter.loads(markdown_text)
    meta = post.metadata
    body = post.content

    if variant == "handout":
        body = strip_leader_only(strip_timings(body))

    body = transform_alerts(body)

    # Replace scratchblocks fences with `<pre class="blocks">` that the
    # browser-side scratchblocks lib will render. Wrap each in a div for sizing
    # parity with the build pipeline's `<img class="script ...">`.
    fence = re.compile(
        r"^```scratchblocks(?:[ \t]+([^\n]*))?\r?\n(.*?)^```$",
        re.MULTILINE | re.DOTALL,
    )

    def fence_repl(m: re.Match[str]) -> str:
        info = (m.group(1) or "").strip()
        size_match = re.search(r"(?:^|\s)size=(small|single|hero)", info)
        cls = f"script script-{size_match.group(1)}" if size_match else "script"
        code = m.group(2).rstrip()
        # Escape for HTML — but we *want* < and > preserved as text inside <pre>.
        # The browser's HTML parser would interpret them as tags, so encode them.
        escaped = (code.replace("&", "&amp;")
                       .replace("<", "&lt;")
                       .replace(">", "&gt;"))
        return f'<div class="{cls}"><pre class="blocks">{escaped}</pre></div>'

    body = fence.sub(fence_repl, body)

    md = setup_markdown()
    html = post_process_alerts(md.render(body))

    # Rewrite relative image paths so the iframe can fetch them.
    if slug:
        prefix = f"/api/lessons/{slug}/files/"
        # `<img ... src="images/foo.png">`  →  prefixed
        html = re.sub(r'(<img[^>]+src=")(images/)', rf'\1{prefix}images/', html)

    full = wrap_html(meta, html, STYLE_CSS, variant)
    # Inject the scratchblocks library + autorender so previews are live.
    scratchblocks_script = """
<script src="https://unpkg.com/scratchblocks@3.6.4/build/scratchblocks.min.js"></script>
<script>
  if (window.scratchblocks) {
    window.scratchblocks.renderMatching('pre.blocks', { style: 'scratch3', scale: 0.9 });
  }
</script>
"""
    full = full.replace("</body>", scratchblocks_script + "</body>")
    return full


@app.post("/api/preview", dependencies=[Depends(require_auth)])
def preview(body: PreviewBody) -> Response:
    try:
        html = render_preview_html(body.markdown, body.variant, body.slug)
    except Exception as e:
        # Render errors as HTML so the iframe can show them rather than crashing.
        msg = str(e).replace("<", "&lt;").replace(">", "&gt;")
        return Response(
            f'<!DOCTYPE html><html><body style="font-family:monospace;color:#c62828;padding:1em">'
            f"<h3>Preview error</h3><pre>{msg}</pre></body></html>",
            media_type="text/html",
        )
    return Response(html, media_type="text/html")


# ---------------------------------------------------------------------------
# API: build (full pipeline, returns paths to generated PDFs)
# ---------------------------------------------------------------------------

@app.post("/api/lessons/{slug}/build", dependencies=[Depends(require_auth)])
def build_lesson(slug: str) -> dict[str, Any]:
    d = lesson_dir(slug)
    md = d / "lesson.md"
    if not md.exists():
        raise HTTPException(404)
    result = subprocess.run(
        [sys.executable, str(TOOLS_DIR / "build.py"), str(md)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise HTTPException(500, detail={
            "stdout": result.stdout,
            "stderr": result.stderr,
        })
    # Discover generated files.
    outputs = sorted(
        f.name for f in d.iterdir()
        if f.is_file() and f.suffix in (".pdf", ".html") and f.name != "lesson.md"
    )
    return {
        "ok": True,
        "stdout": result.stdout,
        "outputs": outputs,
    }


# ---------------------------------------------------------------------------
# API: serve lesson files (PDFs, HTML, images)
# ---------------------------------------------------------------------------

@app.get("/api/lessons/{slug}/files/{filename:path}", dependencies=[Depends(require_auth)])
def get_lesson_file(slug: str, filename: str) -> FileResponse:
    d = lesson_dir(slug)
    # Allow `images/foo.png` style paths.
    parts = filename.split("/")
    if any(not FILENAME_RE.match(p) for p in parts):
        raise HTTPException(400, detail="invalid path")
    f = d.joinpath(*parts).resolve()
    if not str(f).startswith(str(d.resolve()) + os.sep):
        raise HTTPException(400, detail="path traversal")
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


# ---------------------------------------------------------------------------
# Static frontend (single editor.html)
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
def index() -> HTMLResponse:
    return HTMLResponse((WEBAPP_DIR / "editor.html").read_text(encoding="utf-8"))


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}

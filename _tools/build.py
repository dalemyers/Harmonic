#!/usr/bin/env python3
"""
Build a Code Club lesson from a single markdown source.

Usage:
    python _tools/build.py <path/to/lesson.md>

Produces, in the same directory as the input:
    <slug>-leader.html  / <slug>-leader.pdf   (everything)
    <slug>-handout.html / <slug>-handout.pdf  (@leader-only stripped, timings stripped)
    images/<id>.png                           (rendered Scratch block snippets)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.request import urlretrieve

import frontmatter
from markdown_it import MarkdownIt
from playwright.sync_api import sync_playwright

CHROME_BY_PLATFORM = {
    "darwin": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "linux": "/usr/bin/google-chrome",
    "win32": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
}

SCRATCHBLOCKS_URL = "https://unpkg.com/scratchblocks@3.6.4/build/scratchblocks.min.js"

TOOLS_DIR = Path(__file__).resolve().parent
VENDOR_DIR = TOOLS_DIR / "vendor"

ALERT_TYPES = {"tip", "important", "warning", "note", "caution"}


# --------------------------------------------------------------------------
# Setup helpers
# --------------------------------------------------------------------------

def ensure_scratchblocks() -> Path:
    """Download scratchblocks.min.js on first run and cache it in _tools/vendor/."""
    sb = VENDOR_DIR / "scratchblocks.min.js"
    if not sb.exists():
        VENDOR_DIR.mkdir(parents=True, exist_ok=True)
        print(f"Downloading scratchblocks library to {sb.relative_to(TOOLS_DIR.parent)}...")
        urlretrieve(SCRATCHBLOCKS_URL, sb)
    return sb


def chrome_path() -> str | None:
    """Return the path to system Chrome, or None to use Playwright's bundled Chromium.

    In Docker we have Playwright's own Chromium installed and no system Chrome;
    locally on macOS we have Chrome but no `playwright install` step. Either works.
    """
    p = CHROME_BY_PLATFORM.get(sys.platform)
    if p and Path(p).exists():
        return p
    return None


# --------------------------------------------------------------------------
# Scratchblocks extraction + rendering
# --------------------------------------------------------------------------

FENCE_RE = re.compile(
    r"^```scratchblocks(?:[ \t]+([^\n]*))?\r?\n(.*?)^```$",
    re.MULTILINE | re.DOTALL,
)


def extract_scratchblocks(body: str) -> list[dict]:
    blocks: list[dict] = []
    auto = 0
    for m in FENCE_RE.finditer(body):
        info = (m.group(1) or "").strip()
        id_match = re.search(r"(?:^|\s)id=(\S+)", info)
        size_match = re.search(r"(?:^|\s)size=(small|single|hero)", info)
        alt_match = re.search(r'(?:^|\s)alt="([^"]+)"', info)
        if id_match:
            block_id = id_match.group(1)
        else:
            auto += 1
            block_id = f"block-{auto:02d}"
        blocks.append({
            "id": block_id,
            "code": m.group(2).rstrip(),
            "raw": m.group(0),
            "size": size_match.group(1) if size_match else None,
            "alt": alt_match.group(1) if alt_match else block_id,
        })
    seen: set[str] = set()
    for b in blocks:
        if b["id"] in seen:
            raise SystemExit(f"duplicate scratchblocks id: {b['id']}")
        seen.add(b["id"])
    return blocks


def render_blocks(browser, blocks: list[dict], out_dir: Path) -> None:
    """Open a one-off page in `browser`, render every block via scratchblocks, screenshot each."""
    sb_content = ensure_scratchblocks().read_text(encoding="utf-8")
    scripts = {b["id"]: b["code"] for b in blocks}

    html = (
        "<!DOCTYPE html><html><head><style>"
        "body { font-family: -apple-system, sans-serif; padding: 24px; background: #fff; margin: 0; }"
        ".block { display: inline-block; padding: 12px; background: #fff; }"
        "</style></head><body>"
        "<div id='root'></div>"
        f"<script>{sb_content}</script>"
        "<script>"
        f"const scripts = {json.dumps(scripts)};"
        "const root = document.getElementById('root');"
        "for (const [id, code] of Object.entries(scripts)) {"
        "  const wrap = document.createElement('div');"
        "  wrap.className = 'block';"
        "  wrap.id = 'b-' + id;"
        "  const pre = document.createElement('pre');"
        "  pre.className = 'blocks';"
        "  pre.textContent = code;"
        "  wrap.appendChild(pre);"
        "  root.appendChild(wrap);"
        "}"
        "scratchblocks.renderMatching('pre.blocks', { style: 'scratch3', scale: 0.9 });"
        "document.body.setAttribute('data-rendered', '1');"
        "</script></body></html>"
    )

    page = browser.new_page()
    page.set_content(html, wait_until="load")
    page.wait_for_selector('body[data-rendered="1"]')

    for block in blocks:
        selector = f"#b-{css_escape(block['id'])}"
        page.locator(selector).screenshot(path=str(out_dir / f"{block['id']}.png"), type="png")

    page.close()


def css_escape(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9\-_]", lambda m: "\\" + m.group(0), s)


# --------------------------------------------------------------------------
# Markdown source transforms
# --------------------------------------------------------------------------

def replace_blocks_in_body(body: str, blocks: list[dict]) -> str:
    """Replace each ```scratchblocks fence with an <img> referencing the rendered PNG."""
    for block in blocks:
        cls = f"script script-{block['size']}" if block["size"] else "script"
        alt = escape_html(block["alt"])
        replacement = f'<img class="{cls}" src="images/{block["id"]}.png" alt="{alt}">'
        body = body.replace(block["raw"], replacement)
    return body


def strip_leader_only(body: str) -> str:
    return re.sub(
        r"[ \t]*<!--\s*@leader-only\s*-->.*?<!--\s*@/leader-only\s*-->\n?",
        "",
        body,
        flags=re.DOTALL,
    )


def strip_timings(body: str) -> str:
    return re.sub(
        r"^(#{1,6}[^\n]*?)\s*\*\(\s*\d+(?:\s*[-–—]\s*\d+)?\s*min\s*\)\*\s*$",
        r"\1",
        body,
        flags=re.MULTILINE,
    )


def transform_alerts(body: str) -> str:
    """Convert top-level `> [!type] ...` blockquotes into alert HTML before markdown rendering.

    Output classes match the JS plugin (markdown-it-github-alerts) so the same
    style.css works for both pipelines. Indented blockquotes (inside lists) are
    handled later by `post_process_alerts` since markdown-it parses the
    surrounding list context before our HTML can intervene.
    """
    lines = body.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = re.match(r"^>\s*\[!(\w+)\]\s*(.*)$", lines[i])
        if m and m.group(1).lower() in ALERT_TYPES:
            alert_type = m.group(1).lower()
            content_lines: list[str] = []
            first = m.group(2).strip()
            if first:
                content_lines.append(first)
            i += 1
            while i < len(lines) and lines[i].startswith(">"):
                content_lines.append(re.sub(r"^>\s?", "", lines[i]))
                i += 1
            title = alert_type.capitalize()
            content = "\n".join(content_lines)
            out.extend([
                f'<div class="markdown-alert markdown-alert-{alert_type}">',
                f'<p class="markdown-alert-title">{title}</p>',
                "",
                content,
                "",
                "</div>",
                "",
            ])
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)


def post_process_alerts(html: str) -> str:
    """Catch any `<blockquote>` blocks that still contain a literal `[!type]` marker.

    These come from indented blockquotes inside list items, which the source-level
    `transform_alerts` regex deliberately doesn't match (its `>` must be at column 0).
    Markdown-it renders them as ordinary blockquotes; here we upgrade them to
    properly-classed alert divs after the fact.
    """
    types_re = "|".join(ALERT_TYPES)

    # Single-paragraph case:
    #   <blockquote>\n<p>[!type] content</p>\n</blockquote>
    # or with the marker on its own line (joined into one <p> by markdown-it):
    #   <blockquote>\n<p>[!type]\ncontent</p>\n</blockquote>
    simple_re = re.compile(
        r"<blockquote>\s*<p>\[!(" + types_re + r")\]\s*(.*?)</p>\s*</blockquote>",
        re.DOTALL | re.IGNORECASE,
    )

    def repl_simple(m: re.Match) -> str:
        alert_type = m.group(1).lower()
        title = alert_type.capitalize()
        content = m.group(2).strip()
        body = f"<p>{content}</p>" if content else ""
        return (
            f'<div class="markdown-alert markdown-alert-{alert_type}">'
            f'<p class="markdown-alert-title">{title}</p>'
            f"{body}</div>"
        )

    html = simple_re.sub(repl_simple, html)

    # Multi-paragraph case:
    #   <blockquote>\n<p>[!type]</p>\n<p>...</p>\n<p>...</p>\n</blockquote>
    multi_re = re.compile(
        r"<blockquote>\s*<p>\[!(" + types_re + r")\]\s*</p>\s*(.*?)</blockquote>",
        re.DOTALL | re.IGNORECASE,
    )

    def repl_multi(m: re.Match) -> str:
        alert_type = m.group(1).lower()
        title = alert_type.capitalize()
        rest = m.group(2).strip()
        return (
            f'<div class="markdown-alert markdown-alert-{alert_type}">'
            f'<p class="markdown-alert-title">{title}</p>'
            f"{rest}</div>"
        )

    html = multi_re.sub(repl_multi, html)
    return html


# --------------------------------------------------------------------------
# Markdown → HTML
# --------------------------------------------------------------------------

def setup_markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "typographer": True, "breaks": False})
    md.enable(["table", "strikethrough"])
    return md


def wrap_html(meta: dict, content_html: str, css: str, variant: str) -> str:
    meta_blocks: list[str] = []
    if variant == "leader":
        if meta.get("audience"):
            meta_blocks.append(f"<p><strong>Audience:</strong> {escape_html(str(meta['audience']))}</p>")
        if meta.get("length"):
            meta_blocks.append(f"<p><strong>Length:</strong> {escape_html(str(meta['length']))}</p>")
        if meta.get("tool"):
            meta_blocks.append(f"<p><strong>Tool:</strong> {escape_html(str(meta['tool']))}</p>")
    meta_section = (
        f'<div class="metadata">{chr(10).join(meta_blocks)}</div>' if meta_blocks else ""
    )
    footer = (
        f'<p class="footer">{escape_html(str(meta["attribution"]))}</p>'
        if meta.get("attribution") else ""
    )
    title = escape_html(str(meta["title"]))
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{title}</title>\n"
        f"<style>{css}</style>\n</head>\n<body>\n"
        f"<h1>{title}</h1>\n"
        f"{meta_section}\n"
        f"{content_html}\n"
        f"{footer}\n"
        "</body>\n</html>\n"
    )


def escape_html(s: str) -> str:
    return (s.replace("&", "&amp;")
             .replace("<", "&lt;")
             .replace(">", "&gt;")
             .replace('"', "&quot;")
             .replace("'", "&#39;"))


# --------------------------------------------------------------------------
# HTML → PDF
# --------------------------------------------------------------------------

def html_to_pdf(browser, html_path: Path, pdf_path: Path) -> None:
    page = browser.new_page()
    page.goto("file://" + str(html_path.resolve()), wait_until="load")
    page.pdf(
        path=str(pdf_path),
        format="A4",
        print_background=True,
        margin={"top": "1.6cm", "right": "1.6cm", "bottom": "1.6cm", "left": "1.6cm"},
    )
    page.close()


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Build a Code Club lesson from markdown.")
    parser.add_argument("input", help="Path to lesson.md")
    args = parser.parse_args()

    src = Path(args.input).resolve()
    if not src.exists():
        raise SystemExit(f"not found: {src}")
    lesson_dir = src.parent

    post = frontmatter.load(src)
    meta = post.metadata
    body = post.content

    for required in ("title", "slug"):
        if not meta.get(required):
            raise SystemExit(f"frontmatter missing required field: {required}")

    blocks = extract_scratchblocks(body)
    plural = "s" if len(blocks) != 1 else ""
    print(f"[{meta['slug']}] {len(blocks)} scratchblocks fence{plural}")

    css = (TOOLS_DIR / "style.css").read_text(encoding="utf-8")

    with sync_playwright() as p:
        launch_kwargs = {"headless": True}
        if path := chrome_path():
            launch_kwargs["executable_path"] = path
        browser = p.chromium.launch(**launch_kwargs)
        try:
            # 1. Render block images
            if blocks:
                images_dir = lesson_dir / "images"
                images_dir.mkdir(exist_ok=True)
                render_blocks(browser, blocks, images_dir)
                rel = images_dir.relative_to(Path.cwd()) if images_dir.is_relative_to(Path.cwd()) else images_dir
                print(f"[{meta['slug']}] images written to {rel}")

            # 2. Substitute fences with image references
            with_images = replace_blocks_in_body(body, blocks)

            # 3. Build leader and handout markdown variants
            leader_md = transform_alerts(with_images)
            handout_md = transform_alerts(
                strip_leader_only(strip_timings(with_images))
            )

            # 4. Markdown → HTML, then upgrade any leftover [!type] blockquotes
            md = setup_markdown()
            leader_html = wrap_html(meta, post_process_alerts(md.render(leader_md)), css, "leader")
            handout_html = wrap_html(meta, post_process_alerts(md.render(handout_md)), css, "handout")

            leader_html_path = lesson_dir / f"{meta['slug']}-leader.html"
            handout_html_path = lesson_dir / f"{meta['slug']}-handout.html"
            leader_html_path.write_text(leader_html, encoding="utf-8")
            handout_html_path.write_text(handout_html, encoding="utf-8")

            # 5. HTML → PDF
            html_to_pdf(browser, leader_html_path, lesson_dir / f"{meta['slug']}-leader.pdf")
            html_to_pdf(browser, handout_html_path, lesson_dir / f"{meta['slug']}-handout.pdf")

            print(f"[{meta['slug']}] done")
            print(f"  {meta['slug']}-leader.pdf")
            print(f"  {meta['slug']}-handout.pdf")
        finally:
            browser.close()


if __name__ == "__main__":
    main()

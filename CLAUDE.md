# Code Club

Lesson plans for a weekly 45-minute Scratch coding club, ages 9–11. Each lesson lives in its own folder. There are two ways to author lessons:

1. **CLI** — run `python _tools/build.py <lesson>/lesson.md` to produce printable PDFs.
2. **Web editor** — run the FastAPI app in `_tools/webapp/` (or deploy it to Railway via the root `Dockerfile`) for a browser-based markdown editor with live preview and one-click PDF builds.

Both wrap the same build pipeline; pick whichever's more convenient.

## Folder layout

```
Code Club/
├── Dockerfile          ← image for the web editor (deploys to Railway)
├── .dockerignore
├── _tools/             ← build pipeline (Python)
│   ├── build.py
│   ├── requirements.txt
│   ├── style.css
│   ├── SCHEMA.md       ← full markdown schema reference
│   ├── .venv/          ← Python virtualenv (local dev)
│   ├── vendor/         ← cached scratchblocks.min.js (auto)
│   └── webapp/         ← FastAPI editor
│       ├── app.py
│       ├── editor.html
│       └── DEPLOY.md   ← Railway deployment notes
├── dragonfly/          ← week 1 — LEGACY format (two files: *-club-plan.md + *-handout.html)
└── <future-week>/      ← new schema: single lesson.md + generated outputs
```

**Legacy lessons (`dragonfly/`) — do not modify without asking.** They were authored by hand before the build pipeline existed and have already been delivered. The leader plan and kid handout are separate hand-edited files.

**New schema lessons** are the standard going forward: one `lesson.md` per folder, everything else generated.

## Build pipeline

One source (`<lesson>/lesson.md`) → four outputs (HTML + PDF, leader + handout) + an `images/` folder of rendered scratchblocks.

```bash
source _tools/.venv/bin/activate
python _tools/build.py <lesson>/lesson.md
```

The script:
1. Parses YAML frontmatter + body.
2. Extracts ```` ```scratchblocks ```` fenced code blocks, renders each as a PNG by loading the scratchblocks JS library in headless Chrome.
3. Writes `<slug>-leader.html` + `.pdf` (full content) and `<slug>-handout.html` + `.pdf` (with `<!-- @leader-only -->` blocks and `*(N min)*` time annotations stripped).

Outputs land in the same directory as the source markdown.

## Markdown schema (essentials)

Full reference: `_tools/SCHEMA.md`. The shape is:

```markdown
---
title: My Lesson         # required
slug: my-lesson          # required — drives output filenames
audience: ages 9–11      # leader only
length: 45 minutes       # leader only
tool: Scratch            # leader only
attribution: ...         # footer line, both versions
---

![Hero](images/hero.png)  ← non-scratchblocks images: drop PNG into images/ manually

<!-- @leader-only -->
## Leader notes
...
<!-- @/leader-only -->

## 1. Section  *(5 min)*       ← *(N min)* preserved in leader, stripped in handout

​```scratchblocks id=draw-line size=single
when flag clicked
move (100) steps
​```

> [!tip] **Tip:** find the block in the Motion category.

> [!important] **Important:** create the broadcast message first.

> [!warning] **Troubleshooting:** if nothing draws...

> [!note] **Save your project!**

**Test:** click the green flag.
```

Key things:

- **Scratchblocks fences**: optional info-string attrs `id=<slug>` (image filename, must be unique), `size=small | single | hero`, `alt="..."`.
- **Callouts**: GitHub-style `> [!type]` blockquotes. Types: `tip` (yellow), `important` (red), `warning` (red), `note` (green), `caution` (orange).
- **Leader-only content**: wrap in `<!-- @leader-only -->` ... `<!-- @/leader-only -->`. Each marker on its own line.
- **Non-scratchblocks images** (hero photos, Scratch UI screenshots): drop the PNG into the lesson's `images/` folder manually and reference with regular `![alt](images/foo.png)`. The build leaves them alone.

## Common tasks

### Create a new lesson

```bash
mkdir week2-topic
# edit week2-topic/lesson.md (frontmatter + content)
source _tools/.venv/bin/activate
python _tools/build.py week2-topic/lesson.md
```

### Rebuild after editing

Same command as above. Idempotent — overwrites all outputs.

### Add a non-scratchblocks image

Drop the PNG into `<lesson>/images/foo.png`, reference in markdown as `![alt](images/foo.png)`. The build won't overwrite manually-placed files (it only writes images named after scratchblocks `id=` values).

## Web editor

To run the editor locally for live-preview authoring:

```bash
source _tools/.venv/bin/activate
LESSONS_DIR="$(pwd)" uvicorn webapp.app:app --app-dir _tools --port 8000
```

Then open <http://localhost:8000>. Set `AUTH_USER` and `AUTH_PASSWORD` env vars to enable HTTP Basic auth (otherwise it's wide open — fine for `localhost`).

For Railway deployment, see `_tools/webapp/DEPLOY.md`. The root `Dockerfile` builds a self-contained image with Playwright's bundled Chromium; Railway auto-detects it and deploys on `git push`.

## Setup (first time on a new machine)

```bash
cd _tools
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

System Chrome is used for both block rendering and PDF generation when running the CLI locally; in Docker, Playwright's bundled Chromium is used instead (`chrome_path()` in `build.py` returns `None` when system Chrome isn't found, which makes Playwright fall back to its own).

On first run, `_tools/vendor/scratchblocks.min.js` is downloaded from unpkg.com and cached. Subsequent runs are offline.

## Gotchas

- **Scratchblocks syntax** is fiddly. The library renders Scratch block code from a text DSL — see `https://scratchblocks.github.io/` for the full spec. Common things:
  - Use `(mouse-pointer v)` with lowercase `v` for dropdowns
  - Booleans use `<...>` brackets: `<mouse down?>`, `<not <touching (X v)?>>`, `<<a> and <b>>`
  - The HTML parser will eat literal `<` and `>` if they appear in markdown outside a code block — but inside ```` ```scratchblocks ```` fences (which markdown-it treats as code), they're safe.

- **Editing legacy lessons** (`dragonfly/`): the workflow is different. They have separate `*-club-plan.md` and `*-handout.html` files. Edits to either need to be made in both. The leader plan markdown is the source for the leader PDF; the HTML file is for the kid handout PDF (generated via Chrome `--print-to-pdf`). Don't touch these unless asked.

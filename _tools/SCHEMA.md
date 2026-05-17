# Code Club lesson schema

A single markdown file is the source of truth for each lesson. Running the
build script produces both the **leader plan** (full notes, timings, talking
points) and the **kid handout** (leader-only sections stripped, timings
stripped), plus all Scratch block screenshots, as HTML and PDF.

```
python _tools/build.py paint/lesson.md
```

## File layout

```
Code Club/
├── _tools/
│   ├── build.py
│   ├── requirements.txt
│   ├── style.css
│   ├── SCHEMA.md            (this file)
│   └── vendor/              (auto: cached scratchblocks.min.js)
└── paint/
    ├── lesson.md            (you write this)
    ├── paint-leader.pdf     (generated)
    ├── paint-leader.html    (generated)
    ├── paint-handout.pdf    (generated)
    ├── paint-handout.html   (generated)
    └── images/              (generated; one PNG per scratchblocks fence)
```

## First time setup

```
cd _tools
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install-deps chromium   # only needed on Linux
```

That installs `markdown-it-py`, `python-frontmatter`, and `playwright`. The
script uses your system Chrome (`/Applications/Google Chrome.app` on macOS) so
you don't need playwright's bundled Chromium.

The `scratchblocks` JS library is downloaded on first run into
`_tools/vendor/scratchblocks.min.js` and cached.

## Markdown schema

### 1. Frontmatter

YAML at the top of the file. Required keys are **bold**.

```yaml
---
title: Paint in Scratch        # required
slug: paint                    # required — used for output filenames
audience: ages 9–11            # optional — shown on leader version
length: 45 minutes             # optional — shown on leader version
tool: Scratch (scratch.mit.edu)# optional — shown on leader version
attribution: ...               # optional — footer line on both versions
---
```

### 2. Leader-only sections

Anything inside these comment markers is **stripped from the kid handout**:

```html
<!-- @leader-only -->
## Leader notes

Read this before the session.

- Setup tips
- Timing
- Talking points
<!-- @/leader-only -->
```

Both opening and closing markers must be on their own lines. You can wrap any
amount of content — a paragraph, a section, even multiple sections.

### 3. Time annotations

Section headings can carry a time hint:

```markdown
## 3. Add the insect  *(10 min)*
```

The `*(N min)*` (or `*(5-10 min)*`) suffix is preserved in the leader version
and **stripped from the kid handout**. Anywhere else in the document, `*...*`
is left alone — only the heading-line pattern is matched.

### 4. Scratch block snippets

Use a fenced code block with the `scratchblocks` language tag. Each block is
rendered to a PNG by the build, and the fence is replaced with an `<img>` in
the output.

````markdown
```scratchblocks id=pen-follow
when flag clicked
forever
  if <mouse down?> then
    pen down
  else
    pen up
  end
  go to (mouse-pointer v)
end
```
````

**Fence info-string attributes** (all optional, space-separated):

- `id=<slug>` — image filename without extension. Defaults to `block-01`,
  `block-02`, … Must be unique within a lesson.
- `size=small | single | hero` — sizes the rendered image. Defaults to medium
  (75% width). `small` ≈ 55%, `single` ≈ 45% (good for one- or two-block
  snippets), `hero` ≈ 70% with a drop shadow.
- `alt="Some text"` — `alt` attribute on the `<img>`. Defaults to the `id`.

Scratchblocks syntax is the standard one from
[scratchblocks.github.io](https://scratchblocks.github.io). Notes:

- Use `(mouse-pointer v)` (lowercase `v` is the dropdown marker).
- Booleans use `<...>` brackets: `<mouse down?>`, `<touching (Dragonfly v)?>`,
  `<not <...>>`, `<<a> and <b>>`.
- Pen, music, etc. extension blocks render with the extension icon
  automatically.

### 5. Callouts (GitHub-style alerts)

Use blockquotes with a `[!type]` prefix on the first line. Five types, styled
to match the colours used in the dragonfly handouts:

```markdown
> [!tip]
> The `not` block lives in the Operators category.

> [!important]
> **Create the `eaten` broadcast message** before adding this script.

> [!warning]
> If the dragonfly moves sideways, you skipped the costume rotation step.

> [!note]
> Save your project!

> [!caution]
> Don't move this script until the next step.
```

| Type | Colour | When to use |
|------|--------|-------------|
| `tip` | yellow | side notes, finding-the-block hints |
| `important` | red | required actions before code will work (e.g. create broadcast message) |
| `warning` | red | troubleshooting, "if X happens" |
| `note` | green | save reminders, soft side-notes |
| `caution` | orange | stronger warnings |

Markdown inside callouts works (bold, code spans, lists) as long as the
content is indented under the `>` prefix.

### 6. Test lines

Convention: lines starting with `**Test:**` are how-to-check-it-worked steps.
They render bold blue, no special syntax needed.

```markdown
**Test:** click the green flag — the dragonfly should chase the mouse.
```

## Build output

```
node _tools/build.js paint/lesson.md
```

Writes into `paint/`:

- `paint-leader.html` / `paint-leader.pdf` — everything
- `paint-handout.html` / `paint-handout.pdf` — `@leader-only` blocks removed, headings' `*(N min)*` removed
- `images/<id>.png` — one image per scratchblocks fence

Re-running the script overwrites all outputs. Block images are regenerated
every run.

## A minimal example

```markdown
---
title: Hello Paint
slug: hello-paint
---

<!-- @leader-only -->
## Leader notes

5 minutes warm-up. The Pen extension is in the bottom-left.
<!-- @/leader-only -->

## 1. Draw a line  *(5 min)*

> [!tip]
> Add the **Pen** extension first.

```scratchblocks id=draw-line
when flag clicked
erase all
pen down
move (100) steps
```

**Test:** click the green flag, a line appears.
```

## Migration from the older format

The existing dragonfly and paint markdown files use a different layout
(separate `*-club-plan.md` and `*-handout.html` files, image references inline,
no frontmatter, no `[!type]` callouts). To migrate:

1. Add frontmatter at the top.
2. Wrap "Leader notes" sections in `<!-- @leader-only --> ... <!-- @/leader-only -->`.
3. Replace `![alt](path/to/image.png)` references with `\`\`\`scratchblocks id=…\`\`\`` fences.
4. Convert `> **Tip:**` / `> **Important:**` patterns to `> [!tip]` / `> [!important]`.
5. Delete the old `*-handout.html` (the build regenerates it).

Or, easier, keep the old files for the existing dragonfly/paint lessons and
use the new schema for week 3 onward.

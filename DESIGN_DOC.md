# Code Club Lesson Builder — Plan

## Context

Today's workflow for authoring code club lesson plans was: hand-write a markdown leader plan, hand-maintain a parallel HTML student handout, render block diagrams in an ad-hoc scratchblocks HTML page screenshotted via Playwright, and generate the student PDF via headless Chrome. Every change had to be applied twice (markdown + HTML) and the image pipeline was sequential and manual. Iterating on a single lesson burned hours.

The user wants this turned into a containerized Python web app, deployable to Azure later, where any code club leader can sign up, author a lesson plan once in markdown, and download teacher + student versions in HTML or PDF. Each user gets a saved library ("recorded lessons") of past plans they can reopen and re-export.

The existing artifacts at `/Users/dalemyers/Library/CloudStorage/OneDrive-Personal/Code Club/` (`dragonfly-club-plan.md`, `dragonfly-handout.html`, `dragonfly-handout.pdf`, `dragonfly-images/`) are the canonical input/output format and the visual regression target — the new tool must round-trip them without quality loss.

## Input format & design decisions

The canonical fixture (`dragonfly-club-plan.md`) doesn't have the syntax earlier drafts of this plan assumed. Decisions below are deliberate framework choices; the dragonfly fixture is migrated to fit them via a one-time `import_lesson` command, not the other way around.

### Leader/student split

**Mechanism:** `:::leader … :::` containers (the `container_plugin` from `mdit-py-plugins`). No HTML comments, no heuristics over blockquote prefixes — pure syntax. After authoring, the markdown is self-describing.

- **Student render:** strip every `:::leader` container.
- **Teacher render:** render with a `.leader-note` class.

**Importer caveat (load-bearing — verified empirically against the fixture).** The dragonfly source's leader/student split is *not* derivable from blockquote prefixes. The same `> **Why ...?**` form appears in both audiences in the canonical fixture (line 64 in the source is leader-only, line 125 is in the student handout). There is no syntactic rule. The `import_lesson` command therefore does the only reliable thing automatically:

- Wrap the `## Leader notes (read before the session)` section (and any sub-headings under it) in `:::leader`.
- Leave every blockquote alone. The renderer's callout plugin treats them all as student-visible by default.

For the **dragonfly migration specifically** the command takes an optional `--reference-html /path/to/dragonfly-handout.html` flag: the importer parses the rendered handout, computes the set of blockquotes present in the *source* but not in the *handout*, and wraps those in `:::leader`. This recovers the canonical split for the fixture exactly. The flag is fixture-specific tooling, not a general feature — for new lessons authored from scratch, users write `:::leader` containers directly. Authors can also embed raw HTML in lesson bodies (`<details>`/`<summary>` for collapsible hints, `<kbd>` for keyboard combos, `<mark>`, etc. — see the markdown stack-table row); nh3 sanitises at render time.

A separate `callout` plugin recognises `> **Tip:** …` / `> **Note:** …` / `> **Warning:** …` / `> **Troubleshooting:** …` / `> **Important — …**` for student-visible callouts (the dragonfly handout has all of these — `class="tip"` / `class="warn"` in its CSS).

### Block diagrams: PNG uploads first, scratchblocks fences as an additive authoring mode

Both are first-class:

1. **Uploaded images** — the primary path. Round-trip target. The dragonfly fixture's diagrams are PNGs (`![alt](dragonfly-images/01-dragonfly-follow.png)`) produced by today's hand-screenshotted scratchblocks workflow. New lessons can also upload PNGs.
2. **Scratchblocks fences** — ` ```scratchblocks … ``` ` rendered client-side to SVG, hash-cached server-side. *Replaces* the screenshot workflow for new lessons. Optional — has no canonical fixture and is not part of the dragonfly round-trip.

"Round-trip without quality loss" applies to PNG handling, leader containers, callouts, image references, and PDF visual fidelity — **not** to scratchblocks rendering, which has nothing to round-trip in the dragonfly source.

### Image references

Source format: whatever the user typed (`![alt](dragonfly-images/X.png)`, `![alt](images/X.png)`, `![alt](X.png)` are all valid). The renderer takes `basename(path)` and looks it up against `LessonImage.display_name` for that lesson. Directory parts are ignored.

This is deliberately lossy on the directory (acceptable — directories don't carry meaning here) and avoids the destructive import-time rewrite earlier drafts proposed. `LessonImage.display_name` is unique per lesson; collisions on upload get a numeric suffix (`diagram.png` → `diagram-2.png`) and the suffixed name is what gets inserted into the markdown.

### Front-matter

YAML front-matter at the top of the source:

```yaml
---
title: Grow a dragonfly
audience: ages 9–11
length: 45 minutes
tool: Scratch (scratch.mit.edu)
adapted_from: Raspberry Pi Foundation "Grow a dragonfly" (CC BY-NC-SA 4.0)
---
```

`import_lesson` rewrites the dragonfly source's bold-prefixed metadata (`**Audience:** ages 9–11`, `**Length:** 45 minutes`, …) into YAML during the migration. The `---` lines currently in the source are markdown thematic breaks between sections and stay as-is.

### Authorisation model

Authentication ≠ authorisation. fastapi-users gives us the former; the latter is our problem. Every route loading by `lesson_id` (CRUD, preview, export, image upload, export-status, signed-URL) goes through a single `Depends(get_owned_lesson)` that 404s on `lesson.owner_id != current_user.id`. No per-route discipline — the helper is the contract.

`Depends(get_owned_export)` on the polling/download endpoints joins to `Lesson` (since `Export` carries only `lesson_id`, not a denormalised owner). Concretely: `SELECT export.* FROM export JOIN lesson ON lesson.id = export.lesson_id WHERE export.id = :export_id AND lesson.owner_id = :current_user_id` — a single query, 404 on miss. Spelled out so the IDOR test sweep covers both `/lessons/{id}/...` and `/exports/{id}/...` route shapes.

### Auth wiring (HTML-first, not the SPA path fastapi-users assumes)

fastapi-users' bundled routers (`get_register_router`, `get_auth_router`, `get_verify_router`, `get_reset_password_router`) return JSON and assume an SPA client. We need Jinja2-rendered HTML responses with embedded CSRF tokens.

**Approach:** use fastapi-users only for its **`UserManager`** (password hashing, verification token generation, reset token generation, `on_after_register` / `on_after_forgot_password` hooks) and **user model base**. The `/auth/*` HTML routes are hand-rolled: GET renders a Jinja2 form with a CSRF token from the anonymous session; POST validates CSRF, calls `UserManager.create()` / `authenticate()` / `forgot_password()` / `reset_password()`, and returns a redirect or re-renders the form with errors.

**Cookie flags (auth + CSRF + session — pinned, not defaults):** `httponly=True`, `secure=True` in prod (`False` in dev over HTTP), `samesite="lax"`, `max_age` 14 days for the auth cookie, session cookie. CSRF cookie has `httponly=False` (the JS layer needs to read it for `hx-headers`) but is constrained by `samesite="strict"`. *Footgun for v2:* `samesite="strict"` on the CSRF cookie blocks any "click this email link to confirm something" pattern that lands on a state-changing form — the cookie won't be sent on the first request after the cross-site redirect. No such flow exists in v1; if v2 adds one, switch the CSRF cookie to `samesite="lax"` and accept the trade-off.

**Verification gating.** State-changing routes (lesson create/edit/delete, image upload, export) require `current_user.is_verified == True`. Read-only routes (lesson list, library) and the auth flows themselves do not. Unverified users see a banner with a "resend verification email" button.

**Email-disabled mode.** Self-hosters without an SMTP relay can set `EMAIL_BACKEND=disabled` (see Stack table). In that mode the registration flow auto-marks new users `is_verified=True` (there is no path to verify, and gating without a verification path is a lockout). The `EmailSender` no-op logs the message body to stdout instead of sending — useful for self-host and for tests. Forgot-password is unavailable in disabled mode (the form returns "contact your operator").

Cost: ~1 day of hand-rolled wiring vs. dropping in the JSON routers. Benefit: form CSRF, server-rendered errors, no JS needed for auth flows.

### Test isolation

One pattern, picked upfront so the team doesn't end up with three: **per-test SAVEPOINT rollback against a single shared connection**. `conftest.py` exposes an async fixture that opens a connection, begins a top-level transaction, yields an `AsyncSession` bound to that connection (with `nested=True` so commits inside route handlers become SAVEPOINTs), and rolls back at teardown. `get_db` is overridden to return that session. No DB recreate per test, no tear-down races, deterministic.

**Limitation: this pattern serialises tests through one connection.** Fine for `pytest` run serially. **Breaks under `pytest-xdist -n auto`** (parallel workers each need their own connection). Parallel test runs are out of scope for v1 (the suite is small enough not to need it); when v2 wants them, switch to a connection-per-worker variant: each `xdist` worker gets its own DB created from a template (`pg_dump` + `createdb` once at session start) and its own connection — overlap is fine because workers don't share state.

## Open source, hosted version, self-host

The project is open source; the same image runs in three places (see Docker Compose section). Funding model:

- **Hosted (we run it):** ad-supported. Free for users. Ad slots in editor sidebar and library page only — never inside lesson exports (PDFs and HTML downloads are the user's content, not our surface).
- **Self-hosted (lean and full):** zero ads. Verifiable in code, not just env vars — see the gating below.

### Ads gating (must be tamper-evident, not just configurable)

Two independent gates, both must be true to render an ad:

1. **Build-time:** `ads/` directory containing the partial templates and provider scripts is only compiled into the image when `BUILD_INCLUDE_ADS=1` at `docker build` time. The published `ghcr.io/<org>/codeclub:<tag>` image *does not contain* the ad templates at all — the hosted deployment uses a separate `:hosted` tag built with the flag set. Self-hosters pulling `:latest` get an image where the ad code is physically absent, not just gated by env var. This is the trust property: a self-hoster can `docker history` the image and confirm there is no ad code.
2. **Runtime:** `ADS_ENABLED=true` + `ADS_PROVIDER` must be set. Default is `ADS_ENABLED=false`, `ADS_PROVIDER=none`. Even on the `:hosted` image, flipping `ADS_ENABLED=false` disables ad rendering — useful for incident response and for staging.

The README documents both gates explicitly. The hosted-tier Bicep parameters pin the image to `:hosted` and set `ADS_ENABLED=true`; the self-host composes pin `:latest` and don't set the variables.

### Ad provider

`ADS_PROVIDER=ethicalads` for v1 (privacy-respecting, no tracking, low-friction approval, fits an OSS / educational audience). Adapter pattern so swapping is trivial: `app/ads/providers/{ethicalads,carbon,adsense,none}.py` each render their snippet into `templates/partials/_ads.html`. If EthicalAds rejects the application or revenue is too low, flip to Carbon Ads (similar privacy profile, higher CPM, dev-focused) or AdSense (lower CPM, broader inventory) without touching anything outside `app/ads/providers/`.

### CSP and ads

When `ADS_ENABLED=true`, the CSP middleware (built at runtime from `Settings()`) appends the provider's domains to `script-src` and `img-src`. EthicalAds: `media.ethicalads.io`, `server.ethicalads.io`. Carbon: `srv.carbonads.net`, `cdn4.buysellads.net`. AdSense: `pagead2.googlesyndication.com`, `googleads.g.doubleclick.net`. With `ADS_ENABLED=false` (self-host default) the CSP stays strict — no third-party domains allowed at all.

### Documentation

`docs/` directory ships with the repo:

- `docs/README.md` — index, decision tree (which shape is right for you).
- `docs/install/lean.md` — single-VPS self-host walkthrough (5-min setup on a $5 VPS).
- `docs/install/full.md` — organisational self-host walkthrough.
- `docs/install/azure.md` — Bicep deploy walkthrough (for self-hosters who want hosted-tier infra without our brand).
- `docs/configuration.md` — full env-var reference.
- `docs/upgrade/sqlite-to-postgres.md` — `migrate_to_postgres` runbook.
- `docs/admin/backup-restore.md` — operator runbook (Litestream restore, `sqlite3 .backup`, Postgres `pg_dump`).
- `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md` (vuln reporting), `LICENSE`.

### License

**MIT** — most permissive; lets self-hosters and orgs run, modify, and redistribute without friction. The hosted instance is a separate deployment, not a separate product, and MIT allows ad-supported hosted use without complications. Alternative considered: Apache 2.0 (explicit patent grant; more verbose). MIT picked because the project's contributor base is likely volunteer code-club leaders, not enterprise contributors with patent portfolios.

## Out of scope for v1 (deferred to v2)

Items intentionally not built for the MVP. Listed so they are decisions, not omissions.

**Note on what *is* in v1:** the lean / scaled deployment seams (`TASK_QUEUE_BACKEND`, `DATABASE_URL`, `EMAIL_BACKEND`, `OBSERVABILITY_BACKEND`, the `migrate_to_postgres` command, both compose files, both Bicep parameter sets) all ship in v1. Cost optimisation must not become technical debt: writing the seams now is half a working week; retrofitting them under user-facing load is much more. The hosted product runs the lean tier; the seams exist so it can grow without a rewrite.

- **Concurrent / multi-author editing.** Two tabs editing the same lesson → last write silently wins. The `Lesson` model carries a comment marking the future hook (`etag` / `version` column + `If-Unmodified-Since` check on PUT). Acceptable for v1 because the product is single-author by design; v2 if/when sharing/co-editing is in scope.
- **Lesson sharing / multi-owner.** `owner_id` is a single FK; no collaborator/permission model.
- **Versioning / revision history.** No `LessonRevision` table — every save overwrites `markdown_source`. Authors who want history use git on exported markdown.
- **OAuth login.** Email + password only. fastapi-users supports OAuth providers but the routes/UI work isn't in scope.
- **Public lesson gallery.** All lessons are private to their owner.
- **Parallel test execution (`pytest-xdist`).** See "Test isolation" — the chosen pattern serialises through one connection. v2 switches to per-worker DBs.
- **Streaming uploads/downloads.** `Storage.open(key) -> bytes` loads whole blobs into memory. Bounded by the 5 MB image cap and PDF size in v1; if exports grow, add a streaming variant.

## Recommended approach

### Stack

| Concern | Choice | Why |
|---|---|---|
| Web framework | **FastAPI 0.115** + **uvicorn** (gunicorn-managed in prod) | Async-first, type-driven request validation; trade-off: no bundled auth/admin/ORM/forms/CSRF — each is a separate dependency below |
| Auth | **fastapi-users 13.x** (cookie transport + database strategy) | Closest single-library equivalent to allauth: signup, email verification, login, password reset, optional OAuth |
| ORM | **SQLAlchemy 2.0 async** + **Alembic** | Battle-tested; SQLModel couples ORM and serialization in ways we don't want |
| Schemas / settings | **Pydantic 2** + **pydantic-settings 2** | Request bodies, response models, typed env loading |
| Markdown | **markdown-it-py 3.x + mdit-py-plugins 0.4.x** | `mdit_py_plugins.container.container_plugin` powers `:::leader` regions (it ships inside mdit-py-plugins, not a separate package). Fence preprocessor for scratchblocks. The GFM-style table extension is enabled directly on markdown-it-py — no raw HTML needed for tables. Initialised with **`html: True`** so authors can embed `<details>`/`<summary>` (collapsible hints), `<kbd>` (keyboard combos), `<mark>` (highlights), and inline styling spans where they make sense. This makes nh3 the **primary** XSS barrier, not defence-in-depth — see the sanitisation row and risk #2 |
| Scratchblocks rendering (optional authoring mode) | **Client-side at save time, hash-cached SVG on server, sanitised before persist** | JS-only library; rendering in the browser avoids a Node sidecar. Fence body sha256 is **recomputed server-side from the markdown source** and used as the cache key — the client-supplied hash is ignored. Browser-side scanner accepts both ` ``` ` and `~~~` fence delimiters. Not part of the dragonfly round-trip |
| HTML / SVG sanitisation | **nh3 0.2.x** — **primary** XSS defence. Two policies: (a) **HTML policy** applied to the assembled rendered HTML at render time — Mozilla-style allowlist starting from nh3's defaults plus the elements lessons need (`<details>`, `<summary>`, `<table>`, `<kbd>`, `<mark>`, class attribute on block elements for callout styling); strips `<script>`, `<iframe>`, `<object>`, `<embed>`, `on*`, `javascript:` URLs, etc. (b) **SVG policy** applied to scratchblocks SVG before persist — strips `<script>`, `on*`, `<foreignObject>`, non-data `xlink:href`. The HTML policy *also* re-runs over the assembled output as a final pass, so even bypasses through the SVG layer get caught | Threat model: with `html: True` in markdown-it-py, author markdown can contain raw `<script>`, so nh3 is the only line between author input and stored XSS. Tested with an XSS-payload corpus before any release |
| Content Security Policy | Header built at runtime from `Settings()` (the storage origin is dynamic — Azure Blob endpoint in prod, same-origin `/media/` in dev) and applied via middleware on every HTML response. Base template: `default-src 'self'; script-src 'self'; img-src 'self' data: {settings.storage_csp_origin}; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'`. When `ADS_ENABLED=true`, the middleware appends the configured `ADS_PROVIDER`'s domains to `script-src` and `img-src` (see "Open source, hosted version, self-host" section) | Cheapest second line of defence after nh3 if a sanitiser-bypass is found. `'unsafe-inline'` for styles is needed because WeasyPrint and the existing print CSS use inlined style attributes — script remains strict. Static-string CSP would either over-block (missing prod blob host) or be too permissive. Self-host default keeps the policy strict (no third-party origins) |
| PDF | **WeasyPrint 63.x** | Pure Python, sub-second renders, no browser dependency, dramatically slimmer worker image. CSS-retuning cost is accepted as a one-time tuning pass against the dragonfly fixture. **Asset fetching:** WeasyPrint cannot fetch SAS-signed Azure Blob URLs unaided, so we register a custom `url_fetcher` callback (see flow step 5.6) — `<img>` srcs in PDF-bound HTML use an internal `lesson-image:<storage_key>` scheme that the fetcher resolves via `Storage.open()` |
| Frontend | **Jinja2 (`Jinja2Templates`) + HTMX 2 + Alpine.js 3** | Server-rendered partials, ~zero JS framework code, perfect for CRUD + preview |
| Frontend build | **esbuild** bundling CodeMirror 6, scratchblocks JS, HTMX, Alpine into a single `app/static/dist/editor.js` + `app/static/dist/editor.css` (CodeMirror 6 ships CSS) | CodeMirror 6 is ESM-only across ~30 npm packages — cannot be hand-dropped into static. esbuild over CDN/import-maps because dev-server reload is faster and the bundle is cache-stable |
| Image upload validation | **python-magic** (libmagic) + Pillow header-read | Reject anything not PNG/JPEG/WebP/GIF; ≤5 MB; reject SVG entirely on the upload path (separate XSS surface from the scratchblocks SVG path, which goes through nh3) |
| Rate limiting | **slowapi 0.1.x** — in-memory storage by default (single replica, fine for lean tier); `RATE_LIMIT_STORAGE_URL=redis://...` switches to Redis-backed for the scaled tier (multiple replicas need shared counters). Already a slowapi config knob | fastapi-users has none. Per-IP on auth POSTs that take credentials: `/auth/login`, `/auth/register`, `/auth/forgot-password` at 5/min/IP. **`/auth/verify` is *not* IP-limited** — it's a GET from email link clicks and a school/library NAT shares an IP across many newly-signed-up users; the signed-token's own retry semantics (one-shot, time-bounded) are the rate limit there. Per-user on logged-in expensive routes: `/lessons/{id}/export` at 10/min/user (PDF render is sync C in a thread; a logged-in attacker can spin the worker pool), `/lessons/{id}/images` at 30/min/user (libmagic + Pillow per upload) |
| Editor | **CodeMirror 6** (`markdown` language) | EasyMDE is abandoned; bare textarea is shoddy UX for markdown-heavy work |
| Live preview | **HTMX `hx-post` debounced 400 ms** to a server-render endpoint | Preview matches export by construction — same renderer |
| Sessions & CSRF | Starlette **`SessionMiddleware`** (signed cookie) + **fastapi-csrf-protect** (double-submit cookie) | Django bundled both; here they're explicit middleware that must guard every state-changing endpoint, including HTMX `hx-post` |
| File storage | Thin **`Storage` protocol** — `save(key, fileobj) -> key`, `url(key) -> str` (sync, public URL — SAS-signed for Azure, `/media/...` for FS), `open(key) -> bytes` (used by the WeasyPrint url_fetcher), `delete(key)`, `delete_prefix(prefix)`. Local FS in dev, **`azure-storage-blob` 12.x** in prod | No django-storages equivalent; ~100 lines hand-rolled, backend chosen by env var. `Storage.url(key)` is **sync** (Jinja2 templates and renderer call it directly; Azure SAS generation is sync CPU-only signing). `open()` returns `bytes` — bounded by the 5 MB upload cap and v1 PDF sizes; streaming variant deferred to v2 (see "Out of scope") |
| Logging / observability | **structlog 24.x** for structured JSON logs (always — stdout in dev and in the lean hosted tier; captured by the platform in scaled tier). Error/trace ingestion via a thin `init_observability(backend)` adapter at startup, backend selected by `OBSERVABILITY_BACKEND` env var. Three backends: **`stdout`** (default — no external sink, just structured JSON to stdout; lean hosted + self-host), **`sentry`** (`sentry-sdk[fastapi,sqlalchemy]` + an arq integration shim — scaled tier), **`app_insights`** (`azure-monitor-opentelemetry` distro — scaled tier on Azure). Request-ID middleware threads `request_id` into every log line and into arq job context | structlog is the log facade in all three cases; only the sink differs. Avoids vendor lock-in *and* avoids a paid sink in the lean tier (App Insights costs ~$5/mo even idle). Application code calls `log.info(...)` / `capture_exception(...)` against the adapter; switching is a config change |
| Database | **SQLAlchemy 2.0 async** over **SQLite** (default — `aiosqlite` driver, file at `/data/app.db`, replicated to Azure Blob via a Litestream sidecar in the hosted tier) or **Postgres** (scaled tier — `asyncpg`, B1ms or larger). Backend chosen by `DATABASE_URL`; both drivers in `pyproject.toml`. Pool config: SQLite uses a serialised single-connection queue (writers serialise; WAL mode for concurrent reads); Postgres pools `pool_size=5, max_overflow=5` per web replica, `pool_size=2, max_overflow=2` per worker replica. Models, migrations, and column types are written backend-agnostic; CI runs the migration suite against both backends on every PR | Hosted tier ships SQLite to keep monthly cost in the single digits and self-hosters off a $5 VPS to a functioning install with no ceremony; orgs with existing Postgres point `DATABASE_URL` at it. SQLite is single-writer — see "Critical risks" for the `MAX_REPLICAS=1` CI guard |
| Database migration path | **`migrate_to_postgres`** management command shipped from day 1 (`app/lessons/commands/migrate_to_postgres.py`) — walks tables in FK order via SQLAlchemy `select`/`insert`, ~80 LoC; CI tests it round-tripping a fixture SQLite DB | Writing it under load is the failure mode this avoids. Migration path: provision Postgres → fresh container with new `DATABASE_URL` → `alembic upgrade head` → run the command → bump `MAX_REPLICAS` |
| Background jobs | **Pluggable `TaskQueue` protocol** — `InlineTaskQueue` (default, runs the task synchronously in the request thread; sub-second WeasyPrint renders make this acceptable for the hosted tier) or `ArqTaskQueue` (arq + Redis, scaled tier). The `render_export` function is the same code in both paths; only the dispatch differs. Backend chosen by `TASK_QUEUE_BACKEND=inline\|arq` | Removing the worker container saves ~$5–15/mo compute + ~$16/mo Redis on the hosted tier without removing the queue's *shape*: `Export` row state machine, polling endpoint, and HTMX trigger are unchanged. In inline mode the row is `done` before POST returns; the first poll always reports done. Flipping to arq later is a config change with zero impact on routes, frontend, schema |
| Dependency management | **Poetry 1.8.x** — `pyproject.toml` + `poetry.lock` committed; Dockerfile runs `poetry install --without dev --no-root` in a builder stage and copies the resulting venv into the runtime image | Locks transitive deps; native Poetry export to `requirements.txt` is *not* used (it loses the lockfile-pinned hashes). Docker layer cache keys on `pyproject.toml` + `poetry.lock` |
| Email | **fastapi-mail** over SMTP — MailHog (dev), **Brevo SMTP relay** (hosted prod), arbitrary RFC 5321 server (org self-host). Backend selected by `EMAIL_BACKEND=smtp\|disabled`; `disabled` is a no-op `EmailSender` that logs message bodies to stdout (self-host without a relay; auto-verifies new signups since there is no verification path) | Brevo offers both SMTP and HTTP API; SMTP keeps dev and prod on a single code path (just env vars differ) and dodges a Brevo-specific SDK dependency. Free tier covers 300 emails/day. The disabled mode is what makes the lean self-host story actually work on a $5 VPS without an external SMTP account |
| Ads (hosted only) | `ADS_ENABLED` + `ADS_PROVIDER` env vars (default off / `none`). Provider adapter pattern (`app/ads/providers/{ethicalads,carbon,adsense,none}.py`) renders a snippet into `templates/partials/_ads.html`. **Build-gated**: ad templates and provider scripts only compile into images built with `BUILD_INCLUDE_ADS=1` — the public `:latest` image self-hosters pull does not contain ad code at all. Hosted deployment uses a separate `:hosted` image tag. Default provider for v1: **EthicalAds** | Tamper-evident gating: self-hosters can `docker history` the image and confirm no ad code is present, not just disabled. See "Open source, hosted version, self-host" section for the full trust property |

### Repo layout

```
codeclub/
├── README.md                      # decision-tree for which deployment shape; links to docs/
├── LICENSE                        # MIT
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
├── SECURITY.md                    # vulnerability reporting (private; not GitHub Issues)
├── docker-compose.lean.yml        # single-VPS self-host: web only, SQLite on a host volume, optional SMTP. Fits on a $5 VPS. Uses :latest (no ads compiled in)
├── docker-compose.full.yml        # organisational self-host: web + worker + postgres + redis + mailhog (dev). Uses :latest
├── docker-compose.full.prod.yml   # override removing mailhog for prod self-host
├── Dockerfile                     # single image, three deployment shapes. Multi-stage: builder runs `poetry install`; runtime is python:3.12-slim + WeasyPrint native deps (Pango, Cairo, GDK-PixBuf, ...) + both `aiosqlite` and `asyncpg` drivers + Litestream binary. `ARG BUILD_INCLUDE_ADS=0` — when 1, copies `app/ads/` and the partial templates into the image; otherwise omits them entirely (tamper-evident gating)
├── docs/
│   ├── README.md                  # docs index + decision tree
│   ├── install/
│   │   ├── lean.md                # single-VPS walkthrough
│   │   ├── full.md                # organisational self-host
│   │   └── azure.md               # Bicep deploy walkthrough (self-host on Azure)
│   ├── configuration.md           # full env-var reference
│   ├── upgrade/
│   │   └── sqlite-to-postgres.md  # migrate_to_postgres runbook
│   └── admin/
│       └── backup-restore.md      # operator runbook
├── infra/
│   └── azure/
│       ├── main.bicep             # Container App + Blob; param `scaledTier bool = false` provisions worker/Postgres/Redis when true
│       ├── parameters.lean.json   # minReplicas=0, maxReplicas=1, sqlite + Litestream
│       └── parameters.scaled.json # minReplicas=1, maxReplicas≥2, Postgres + arq + Redis
├── pyproject.toml                 # Poetry-managed deps + tool config (ruff, mypy, pytest)
├── poetry.lock                    # committed, lockfile-pinned hashes
├── .env.example
├── alembic.ini
├── alembic/
│   ├── env.py
│   └── versions/
├── app/
│   ├── __init__.py
│   ├── main.py                    # FastAPI() app, mount routers/static, install middleware
│   ├── config.py                  # pydantic-settings: env-loaded Settings()
│   ├── db.py                      # async engine, AsyncSessionLocal, declarative Base
│   ├── deps.py                    # Depends helpers: get_db, get_current_user, get_storage
│   ├── auth/
│   │   ├── models.py              # User (SQLAlchemyBaseUserTableUUID + display_name)
│   │   ├── manager.py             # fastapi-users UserManager: on_after_register, on_after_forgot_password
│   │   ├── routes.py              # router: /auth/register, /auth/verify, /auth/login, /auth/reset
│   │   └── schemas.py             # UserRead, UserCreate, UserUpdate
│   ├── tasks/
│   │   └── queue.py               # TaskQueue protocol + InlineTaskQueue (default) + ArqTaskQueue + TASK_REGISTRY
│   ├── ads/                       # __init__.py + providers/none.py always present (so the import never fails); paid providers ONLY copied when BUILD_INCLUDE_ADS=1
│   │   ├── __init__.py            # ad_partial(request) -> str | None; dispatches to the configured provider, returns None when ADS_ENABLED=false
│   │   └── providers/
│   │       ├── none.py            # always present; always returns None
│   │       ├── ethicalads.py      # only in :hosted
│   │       ├── carbon.py          # only in :hosted
│   │       └── adsense.py         # only in :hosted
│   ├── lessons/
│   │   ├── models.py              # Lesson, LessonImage, RenderedBlock, Export
│   │   ├── routes.py              # router: CRUD, preview, export, image upload (all behind get_owned_lesson)
│   │   ├── schemas.py             # LessonCreate, LessonUpdate, ExportRequest, BlockSavePayload
│   │   ├── deps.py                # get_owned_lesson, get_owned_export
│   │   ├── tasks.py               # render_export() — plain async function, registered in TASK_REGISTRY; arq's WorkerSettings imports it only when ArqTaskQueue is active
│   │   ├── commands/
│   │   │   ├── import_lesson.py   # CLI: migrate dragonfly-style markdown → :::leader containers + YAML front-matter
│   │   │   └── migrate_to_postgres.py  # CLI: walks tables in FK order, copies SQLite → Postgres; tested in CI
│   │   └── rendering/
│   │       ├── markdown_pipeline.py   # markdown-it-py setup, plugin registration
│   │       ├── leader_container.py    # :::leader container plugin (strip / wrap-with-class)
│   │       ├── callouts.py            # > **Tip:** / > **Note:** / > **Warning:** → class injection (student-visible)
│   │       ├── scratchblocks.py       # fence → cached SVG by hash, sanitised
│   │       ├── images.py              # basename-resolution image src rewriter
│   │       ├── sanitize.py            # nh3 wrapper with SVG allowlist (called pre-persist and pre-render)
│   │       ├── html_export.py
│   │       └── pdf_export.py          # WeasyPrint wrapper (sync C-extension, called via asyncio.to_thread)
│   ├── storage/
│   │   ├── base.py                # Storage protocol: save / url / open / delete / delete_prefix
│   │   ├── filesystem.py          # local FS impl, serves via FastAPI StaticFiles in dev
│   │   └── azure_blob.py          # azure-storage-blob impl, returns SAS-signed URLs in prod
│   ├── templates/
│   │   ├── base.html
│   │   ├── auth/                  # login.html, register.html, verify.html, reset.html
│   │   ├── lessons/
│   │   │   ├── editor.html        # CM6 + HTMX preview pane
│   │   │   ├── library.html
│   │   │   └── _preview.html      # HTMX partial
│   │   └── partials/
│   └── static/
│       ├── dist/                  # esbuild output, gitignored
│       │   ├── editor.js          # CM6 + scratchblocks + Alpine + HTMX bundle
│       │   └── editor.css
│       └── print.css              # CSS lifted from dragonfly-handout.html as starting point; tuned during WeasyPrint pass
├── frontend/                      # source for esbuild
│   ├── package.json
│   ├── esbuild.config.mjs
│   └── src/
│       └── editor.ts              # CM6 init, scratchblocks render-on-save, HTMX hooks
└── tests/
    ├── conftest.py                # async test client + per-test SAVEPOINT rollback (single shared connection); get_db override
    ├── fixtures/
    │   ├── dragonfly.md           # produced by import_lesson against the canonical OneDrive source
    │   └── images/                # copied from dragonfly-images/
    ├── test_leader_container.py
    ├── test_callouts.py
    ├── test_image_resolution.py   # basename-resolution + collision-suffix tests
    ├── test_scratchblocks.py
    ├── test_sanitize.py           # nh3 HTML policy (primary): <script> in markdown body, <iframe>, <a href="javascript:">, on* on author HTML; nh3 SVG policy: <script>, on*, foreignObject, non-data xlink:href; XSS-corpus fuzz
    ├── test_authz.py              # IDOR guard: user A cannot read/edit/export user B's lesson
    ├── test_import_lesson.py      # dragonfly source migration produces expected :::leader containers + YAML
    ├── test_task_queue.py         # both InlineTaskQueue and ArqTaskQueue against the same render_export contract; arq path uses a Redis test fixture
    ├── test_migrate_to_postgres.py  # round-trips a fixture SQLite DB through the migrator; asserts row counts and FK integrity
    └── test_pdf_export.py         # round-trip dragonfly fixture; per-page perceptual hash distance below threshold
```

### Models

SQLAlchemy 2.0 declarative + async. `User` extends fastapi-users' base; the rest are plain mapped classes. Alembic auto-generates migrations from `Base.metadata`.

```python
class User(SQLAlchemyBaseUserTableUUID, Base):
    __tablename__ = "users"   # explicit override: "user" is a Postgres reserved word and trips raw-SQL psql
    display_name: Mapped[str] = mapped_column(String(120), default="")

class Lesson(Base):
    __tablename__ = "lesson"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    owner: Mapped[User] = relationship()
    title: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(200))    # auto-slugified from title via `python-slugify` (handles unicode → ASCII transliteration, lowercase, hyphenate); on collision, increment numeric suffix until free (`grow-a-dragonfly`, `-2`, `-3`, ...); user-editable in lesson settings
    markdown_source: Mapped[str] = mapped_column(Text)
    # Denormalised front-matter, refreshed on every save by re-parsing the YAML.
    # Lets the library page show audience/length/tool without parsing markdown_source for every row.
    fm_audience: Mapped[str | None] = mapped_column(String(120), nullable=True)
    fm_length: Mapped[str | None] = mapped_column(String(60), nullable=True)
    fm_tool: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    last_exported_at: Mapped[datetime | None] = mapped_column(nullable=True)   # most recent export of any (audience, format); not per-kind
    __table_args__ = (UniqueConstraint("owner_id", "slug"),)
    # No version/etag column — see "Out of scope for v1" above. v2 hook: add `version` + `If-Unmodified-Since` PUT check.

class LessonImage(Base):
    __tablename__ = "lesson_image"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    lesson_id: Mapped[UUID] = mapped_column(ForeignKey("lesson.id", ondelete="CASCADE"), index=True)
    display_name: Mapped[str] = mapped_column(String(255))    # what appears in markdown: "diagram.png", "diagram-2.png"; on collision, increment until free (-2, -3, ...)
    storage_key: Mapped[str] = mapped_column(String(500))     # UUID-based: "lessons/<lesson_id>/<image_id>.png"
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    uploaded_at: Mapped[datetime] = mapped_column(server_default=func.now())
    __table_args__ = (UniqueConstraint("lesson_id", "display_name"),)

class RenderedBlock(Base):       # cached scratchblocks SVGs (sanitised)
    __tablename__ = "rendered_block"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    lesson_id: Mapped[UUID] = mapped_column(ForeignKey("lesson.id", ondelete="CASCADE"), index=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)   # sha256 of fence body
    svg: Mapped[str] = mapped_column(Text)                              # already nh3-sanitised at write time
    __table_args__ = (UniqueConstraint("lesson_id", "content_hash"),)
    # GC: on save, the route computes the set of fence hashes in the new markdown and deletes RenderedBlock rows
    # for this lesson whose content_hash is not in that set. No orphan accumulation.

class Export(Base):
    __tablename__ = "export"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    lesson_id: Mapped[UUID] = mapped_column(ForeignKey("lesson.id", ondelete="CASCADE"), index=True)
    audience: Mapped[str] = mapped_column(String(16))    # "teacher" | "student"
    format: Mapped[str] = mapped_column(String(8))       # "html" | "pdf"
    status: Mapped[str] = mapped_column(String(16), index=True)   # "pending" | "running" | "done" | "failed"
    storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)   # set when status == "done"
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    arq_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    completed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    __table_args__ = (
        # Postgres CHECK constraints catch typos at insert (a stringly-typed enum without DB enforcement
        # is one rebase away from someone shipping status="canceled"). Stays as TEXT not Postgres ENUM
        # because Alembic-generated migrations on ENUM types are awkward.
        CheckConstraint("audience IN ('teacher', 'student')", name="ck_export_audience"),
        CheckConstraint("format IN ('html', 'pdf')", name="ck_export_format"),
        CheckConstraint("status IN ('pending', 'running', 'done', 'failed')", name="ck_export_status"),
    )
    # Concurrent-export dedup: POST /export returns the in-flight Export id when one exists
    # with status in {pending, running}. No time bound on the lookup; a separate sweeper marks
    # rows older than 5 minutes as failed so subsequent clicks can re-enqueue (see flow step 5).
```

`Lesson.markdown_source` is the **single source of truth**. Image markdown references stay in whatever form the user typed (`dragonfly-images/X.png`, `images/X.png`, or bare `X.png`); the renderer's image-rewriter takes the basename, looks up `LessonImage.display_name`, and emits `storage.url(storage_key)`. The directory portion of the path is informational only. Source stays portable: import doesn't rewrite paths, and exports don't bake host names into markdown.

### End-to-end flow (Teacher PDF export)

All routes loading by `lesson_id` use `Depends(get_owned_lesson)`. Same for `Depends(get_owned_export)` on poll/download.

1. **New lesson** → `POST /lessons` (HTMX form, CSRF-protected), redirect to editor with starter template: YAML front-matter, a `:::leader` example block, an `## Activity` section skeleton.
2. **Edit** in CM6. Every 400 ms idle, HTMX posts buffer to `POST /lessons/{id}/preview?audience=teacher`. Server runs the markdown pipeline server-side and returns a Jinja2 partial. **Scratchblocks in the preview** are rendered client-side too — JS finds any ` ```scratchblocks ``` ` block in the editor buffer and renders it directly into the preview pane after the swap, so unsaved fences appear immediately without a server round-trip. The cached `RenderedBlock` row is consulted only at export time.
3. **Image upload** via drag-drop → multipart `POST /lessons/{id}/images`. Validation: `python-magic` MIME sniff + Pillow header read; reject anything not PNG/JPEG/WebP/GIF; reject SVG entirely; ≤5 MB per image, **≤100 MB total per lesson** (server enforces by summing existing `LessonImage.size_bytes`). On collision with an existing `display_name` for this lesson, the upload is saved with a numeric suffix (`diagram.png` → `diagram-2.png`, `-3`, etc., until free). `storage.save("lessons/<lesson_id>/<image_id>.<ext>", ...)`; insert `LessonImage(display_name=…, storage_key=…)`. Returns `{"markdown": "![](<display_name>)"}` — empty alt text deliberately, so authors fill in something descriptive rather than have a non-descriptive original filename leaked into the rendered output. The editor places the cursor inside the empty `![]()` brackets to nudge the author.
4. **Save** (Ctrl+S / 30 s autosave). Browser scans the buffer for fences delimited by ` ``` ` *or* `~~~` with the `scratchblocks` info string, runs the `scratchblocks` JS library over each, produces SVG, and POSTs `PUT /lessons/{id}` with `{markdown_source, blocks: [{fence_index, svg}]}` (Pydantic-validated). Server is authoritative: it parses the markdown source itself, locates each fence in document order, and **recomputes sha256 from each fence body**. The client-supplied `fence_index` is matched positionally against the server's parsed fence list. Mismatch handling, in one transaction:
   - For each fence the server parsed: if the client provided a block at that `fence_index`, run **nh3 SVG policy** over the `svg` (rejects/strips `<script>`, `on*`, `<foreignObject>`, non-data `xlink:href`) and upsert `RenderedBlock` for `(lesson_id, server_computed_hash)`. If the client did not provide a block at that index, leave any existing `RenderedBlock` for that hash in place — the export-time fallback will substitute a placeholder if no row exists. (This lets clients send partial saves: e.g. only the changed fence after an edit.)
   - Extra client-side blocks beyond the fence count in the parsed markdown are discarded with a structured warning log; no error to the user. (They indicate a client bug; failing the save would block legitimate authors over a non-issue.)
   - **Prune**: compute the set of fence hashes present in the new markdown; delete `RenderedBlock` rows for this lesson whose `content_hash` is not in that set.
5. **Export** → `POST /lessons/{id}/export` with `{audience, format}`. Server checks for an existing `Export(lesson_id, audience, format)` with `status in {pending, running}`; if found, return its id (concurrent-click dedup). The check has **no time bound** — PDF render of a multi-image lesson can run >30 s on B1ms and a too-tight window would let duplicates through. Stuck-job cleanup is the other side: a periodic sweeper marks any `Export` in `pending`/`running` older than 5 minutes as `failed` (with `error="timed out"`) so subsequent clicks can re-enqueue. Otherwise insert a new `Export(status="pending")`, dispatch via the configured `TaskQueue.enqueue("render_export", export_id)`, return 202 + `{export_id}`. **Inline mode (`InlineTaskQueue`, lean default):** dispatch runs the worker body inside the request handler; the row goes pending → running → done before the POST returns; the first poll always reports `done`. **Arq mode (`ArqTaskQueue`, scaled tier):** dispatch enqueues to Redis and returns immediately; polling is what eventually sees `done`. Either way, the route's response shape is identical — frontend code is mode-agnostic. The worker body:
   1. `UPDATE export SET status = 'running'` (this Export only).
   2. Run the leader-container preprocessor in **strip** (student) or **keep+wrap** (teacher) mode.
   3. markdown-it-py pipeline (`html: True`): callout plugin, scratchblocks fence plugin (substitutes cached `RenderedBlock.svg` by hash; falls back to a placeholder if no row exists — render at export time only consults the cache, doesn't render fresh), image rewriter. Image rewriter has two modes: **HTML/preview** emits `Storage.url(storage_key)` (SAS-signed for browser fetch); **PDF** emits an internal `lesson-image:<storage_key>` URL.
   4. **nh3 HTML policy** over the assembled output. This is the **primary** XSS barrier: with `html: True`, author markdown could include raw `<script>` or `<iframe>`; nh3 strips them. The previously-sanitised SVG comes through this pass too, providing a belt-and-braces stop on any SVG-policy bypass.
   5. Wrap in HTML shell with `print.css`.
   6. **PDF format:** `await asyncio.to_thread(HTML(string=html, url_fetcher=lesson_url_fetcher).write_pdf, target=buf, stylesheets=[CSS(filename=PRINT_CSS)])`. The call is offloaded to a thread because WeasyPrint is sync C-extension code that would otherwise block the arq event loop. The custom `lesson_url_fetcher(url)`: if `url.startswith("lesson-image:")`, parse out the `storage_key`, return `{"string": Storage.open(storage_key), "mime_type": <looked up from LessonImage>}`; otherwise delegate to WeasyPrint's default fetcher. This avoids the SAS-URL-fetch problem (WeasyPrint cannot pass SAS tokens unaided) and keeps the rendered HTML portable. **HTML format:** serve the rendered HTML directly with inlined CSS — image srcs are public SAS URLs the browser fetches.
   7. `storage.save("exports/<lesson_id>/<export_id>.<ext>", ...)`; `UPDATE export SET status='done', storage_key=…, completed_at=now()`; `UPDATE lesson SET last_exported_at=now()` (both formats — note this is "most recent of any export" not per-(audience, format), which is fine for a library "last exported" timestamp).
6. **Download.** Frontend polls `GET /exports/{export_id}` via HTMX (`hx-trigger="load delay:1s, every 2s"`, max 60 attempts → 2-minute hard cap, then surface error). On `status == "done"`, the polling partial swaps to a button that hits `GET /exports/{export_id}/download` and returns a signed URL (Azure Blob SAS in prod, direct `/media/...` in dev). On `failed`, the row's `error` is shown.

7. **Lesson delete** → `DELETE /lessons/{id}`. Storage cleanup must happen *first*, then DB cascade. The route calls `storage.delete_prefix("lessons/<id>/")` and `storage.delete_prefix("exports/<id>/")`, then deletes the `Lesson` row (DB cascade removes `LessonImage`, `RenderedBlock`, `Export`). If storage cleanup partially fails, the route logs and continues to DB delete — orphan blobs are picked up by a daily reaper job (lists `lessons/*/` and `exports/*/` prefixes, deletes any whose lesson_id has no matching DB row). Same reaper handles failed/superseded `Export` blobs.

### Docker Compose — three deployment shapes

Single image (`ghcr.io/<org>/codeclub:<tag>`), three orchestration files. The README documents all three.

**`docker-compose.lean.yml`** — single-VPS self-host:
- **web** only — `uvicorn app.main:app`, SQLite at `/data/app.db` on a host volume, `/data/media` for uploads.
- `TASK_QUEUE_BACKEND=inline`, `EMAIL_BACKEND=disabled` (or SMTP if the operator has a relay).
- One container, one volume. Fits on a $5 VPS. Operator-managed backups (cron + `sqlite3 .backup`, restic, etc.) — not provisioned, just documented.

**`docker-compose.full.yml`** — organisational self-host (also the dev compose):
- **web** — `uvicorn ... --reload`, source mounted.
- **worker** — same image, runs `arq app.lessons.tasks.WorkerSettings`.
- **db** — `postgres:16-alpine`, `pgdata` volume.
- **redis** — `redis:7-alpine`.
- **mailhog** — captures verification/reset emails on `:8025`. Dev-only; `docker-compose.full.prod.yml` override removes it.
- `TASK_QUEUE_BACKEND=arq`, `DATABASE_URL=postgresql+asyncpg://...`, `REDIS_URL=redis://...`.

**Dockerfile** is single-image: multi-stage builder runs `poetry install`; runtime is `python:3.12-slim` + WeasyPrint native deps (`libpango-1.0-0`, `libpangoft2-1.0-0`, `libcairo2`, `libgdk-pixbuf-2.0-0`, `libffi-dev`, `shared-mime-info`, `fonts-liberation`) + both `aiosqlite` and `asyncpg` drivers + the Litestream binary (used only when its env vars are set). Backend choices are env-driven — same image powers all three deployment shapes.

One `.env` shared per compose file (loaded via `pydantic-settings`). Migrations run via `alembic upgrade head` in the web container's entrypoint **for dev / single-VPS** (no concurrency to race). In Container Apps prod, multiple replicas may start concurrently — entrypoint migration is a race. Prod uses a one-shot Container Apps Job (`type: Job`) that runs `alembic upgrade head` once before web/worker revisions are promoted, gated by the GitHub Actions deploy workflow.

### Azure deployment sketch — lean tier (default, ~$3–6/mo)

`infra/azure/main.bicep` provisions this. `param scaledTier bool = false` flips to the scaled tier from the same template.

| Piece | Lean tier (default) | Scaled tier (`scaledTier=true`) |
|---|---|---|
| Compute | **Azure Container Apps**, single revision (web). `minReplicas=0` (scale-to-zero, ~5–10 s cold start), `maxReplicas=1` (hard constraint while DB is SQLite — see Critical risks). uvicorn with `--proxy-headers --forwarded-allow-ips='*'` | Two revisions: web (`minReplicas≥1`, `maxReplicas≥2`) + worker (`minReplicas=1`). Same image, env vars differ |
| Database | **SQLite** at `/data/app.db` on Container Apps ephemeral storage + **Litestream sidecar** replicating continuously to Azure Blob (`LITESTREAM_REPLICA_URL=abs://account/container/path`). Entrypoint: `litestream restore -if-replica-exists /data/app.db && litestream replicate & exec uvicorn ...`. RPO bounded by Litestream's replication lag (default ~10 s) — acceptable for a lesson-authoring tool with autosave | **Azure Database for Postgres Flexible Server**, Burstable B1ms or larger. `migrate_to_postgres` command moves data; flip `DATABASE_URL` and bump `MAX_REPLICAS` |
| Background jobs | None — `TASK_QUEUE_BACKEND=inline` runs WeasyPrint inside the request handler. Sub-second on the dragonfly fixture | **Azure Cache for Redis**, Basic C0 + arq worker container (`TASK_QUEUE_BACKEND=arq`) |
| Blob storage | **Azure Blob Storage** — `media`, `exports`, `litestream` containers; SAS for media/exports downloads | Same; `litestream` container is unused |
| Container registry | **GitHub Container Registry**, two tags published from the same repo: `ghcr.io/<org>/codeclub:latest` (built without `BUILD_INCLUDE_ADS` — for self-hosters) and `ghcr.io/<org>/codeclub:hosted` (built with `BUILD_INCLUDE_ADS=1` — for our hosted instance only). Container Apps pulls with a registry credential (PAT scoped `read:packages`). Saves ACR's $5/mo and keeps the open-source repo's image on the same platform as the source | Same; hosted scaled tier still pulls `:hosted` |
| Ads | `ADS_ENABLED=true`, `ADS_PROVIDER=ethicalads`. Image is `:hosted`. CSP middleware appends EthicalAds origins | Same |
| Email | **Brevo SMTP relay** with a verified sender domain (SPF + DKIM TXT records on the custom domain) | Same |
| Secrets | **Container Apps native secret store** referenced via `secretref:` in env. Key Vault references use the same `secretref:` pattern, so a future compliance bump (audit logs / rotation) is a config change, not a code change | Container Apps native or Key Vault refs |
| Observability | `OBSERVABILITY_BACKEND=stdout` — structured JSON logs to Container Apps' platform log stream. No paid sink | `OBSERVABILITY_BACKEND=sentry` or `app_insights` |
| Rate-limit storage | in-memory (single replica) | `RATE_LIMIT_STORAGE_URL=redis://...` |
| CI/CD | GitHub Actions on tag push: builds and publishes **two GHCR tags** from the same Dockerfile — `:latest` (no `BUILD_INCLUDE_ADS`) and `:hosted` (with the build arg). Pre-deploy job runs `alembic upgrade head` once. Deploy guard: fails if `MAX_REPLICAS > 1` while `DATABASE_URL` starts with `sqlite`. Second deploy guard: fails if the hosted-tier deploy targets the `:latest` tag (sanity check that ad-supported = `:hosted` only) | Same; SQLite deploy gate disabled (Postgres is multi-writer) |
| TLS/domain | Container Apps managed certs on custom domain | Same |

Reasons App Service for Containers was rejected: pays for always-on plan even though lean-tier renders are sub-second and the worker is gone; Container Apps offers scale-to-zero for free, which is the entire premise of the lean cost target.

### Critical risks — spike before committing

1. **Print CSS retune for WeasyPrint.** The existing `print.css` was authored against Chrome's print engine. WeasyPrint's CSS Paged Media support is strong but not pixel-identical: page-break behaviour, flex/grid edge cases, and font metrics will drift. Plan an upfront pass diffing WeasyPrint output against `dragonfly-handout.pdf` and tuning until visual regression passes. Verification compares per-page perceptual hashes — never byte-compare PDFs (creation date, object ID order, and font subsetting all vary between runs).
2. **Stored XSS via author-controlled HTML and SVG.** With `html: True` in markdown-it-py, author markdown can contain raw `<script>`, `<iframe>`, `on*` handlers, `javascript:` URLs — and the scratchblocks SVG path is a second author-controlled HTML surface. **nh3 is the only line of defence** between author input and stored XSS; the markdown-it escape that previous drafts relied on is no longer in play. Mitigations: nh3 SVG policy at scratchblocks write time, nh3 HTML policy over the assembled output at every render (preview, HTML export, PDF export). The CSP header (`script-src 'self'`) is the second line if a sanitiser bypass is found. Add a fuzz test running an XSS-payload corpus against both surfaces (markdown body and scratchblocks SVG) and asserting neither preview nor exported HTML produces executable script. Reaffirm on every nh3 version bump (the allowlist defaults change between releases).
3. **Client-rendered SVG fidelity through WeasyPrint.** WeasyPrint uses its own internal SVG renderer (cairosvg was dropped in v53; do not reach for cairosvg-shaped explanations). Coverage is solid for SVG 1.1 basics and improving release-on-release, but it is not Chromium and will diverge on edge cases. Spike: render a representative scratchblocks block client-side, run WeasyPrint, compare against a Chromium-rendered control. Likely failure points: scratchblocks font fallbacks (Lucida Grande / Helvetica), gradients, filter effects, and any SVG 2 / `<foreignObject>` content (which we strip anyway for XSS reasons — fidelity loss there is the *cost* of the sanitisation policy). If fidelity is unacceptable, fallback is to rasterise the SVG client-side to PNG before submit.
4. **`:::leader` container nesting semantics.** Build fixture markdown where a `:::leader` container spans a sub-list, an inline-code block, and a nested `:::tip` callout. Verify the preprocessor preserves outer list numbering after stripping (student render) and emits valid HTML for the wrap-with-class path (teacher render). markdown-it-container is well-behaved at the top level but easy to misconfigure for nesting. Most likely-to-ship-broken bug class.
5. **HTMX preview thrash under concurrent editors.** 400 ms debounce keeps single-user load fine; whole-document render time is render-time-plus-DB-lookups (LessonImage basename lookup runs once per `<img>`, RenderedBlock cache lookup runs once per fence — neither is benchmarked yet). Spike a 50-editor load test before opening to a class group; if render time is the bottleneck, cache the parsed AST per `(lesson_id, markdown_source_hash)` in Redis.
6. **CSRF on HTMX `hx-post` requests *and* on the unauthenticated login form.** Django's `{% csrf_token %}` and middleware were free; here every state-changing endpoint must require the CSRF dependency, every HTMX form must include the token, and `hx-headers` must inject it for non-form posts (preview, save). The login POST is also state-changing — the GET that renders `login.html` must already issue an anonymous-session CSRF cookie + token. fastapi-users' bundled JSON routers don't do this, which is exactly why we hand-roll the auth routes (see "Auth wiring" section above).
7. **Reverse-proxy header trust for verification email URLs.** fastapi-users signs tokens with `SECRET`, but the URL embedded in the verification email is built from `request.url_for(...)` — uvicorn behind Container Apps must run with `--proxy-headers --forwarded-allow-ips='*'` (or wrap with `uvicorn.middleware.proxy_headers.ProxyHeadersMiddleware`) so `X-Forwarded-Proto`/`X-Forwarded-Host` are honoured. Otherwise links go out as `http://` and verification breaks. Note: Starlette does not ship a `ProxyHeadersMiddleware` — it's in uvicorn.
8. **Frontend build is a real engineering chunk, not a single hand-written file.** CodeMirror 6 is ESM-only and shipped as ~30 npm packages; you cannot drop it into static. Same for the scratchblocks library. esbuild config + dependency pinning + dev-loop iteration is at least a day of work that earlier drafts hid. Plan it as a slice.
9. **Async session lifecycle across the request boundary (scaled tier only).** In inline mode (lean default) `render_export` runs in the request session — no separate boundary. In arq mode, workers use the same `AsyncSessionLocal` but outside the request scope; bugs hide in lazy-loaded relationships (no implicit IO in async) and in workers reusing a session across jobs — must scope per-job.

12. **Inline export blocks the request worker.** With `InlineTaskQueue` and `minReplicas=0/maxReplicas=1`, an in-flight export holds the *only* live request worker until WeasyPrint finishes. Verified sub-second on the dragonfly fixture; **spike a worst-case lesson** (50 images, complex layout) and confirm <3 s before committing to inline-only for the hosted tier. Budget: if any lesson exceeds 3 s, traffic during export blocks every other request on that replica. Mitigation if it regresses in production: `TASK_QUEUE_BACKEND=arq` flip + provision Redis — no code change. Worth a lightweight perf check on every PR that adds rendering complexity (extra plugins, new fence types) rather than discovering it after deploy.

13. **SQLite + Litestream is strictly single-writer.** Hosted tier ships SQLite; a second concurrent write replica would silently corrupt the DB. `maxReplicas=1` is enforced in Bicep parameters *and* by a CI guard that fails the deploy if `MAX_REPLICAS > 1` while `DATABASE_URL` starts with `sqlite`. Without the guard, a well-meaning operator scaling the app under load triggers the failure mode the constraint was meant to prevent. Litestream RPO is ~10 s replication lag — autosave makes that acceptable for a lesson editor; not acceptable for anything with a stricter durability story.
10. **Authorisation rot.** Every new route that loads `lesson_id` must go through `get_owned_lesson` — easy to bypass once and ship an IDOR. Mitigations: route-level test in `test_authz.py` that walks all `/lessons/{id}/...` routes via FastAPI's introspection and asserts a 404 with another user's lesson id; periodic adversarial review.
11. **Visual-regression test infra.** Perceptual-hash pipelines need golden update tooling (regenerate goldens, diff against staging, threshold tuning). Without it, CI either fails on every legitimate CSS tweak or rubber-stamps drift. Budget one day to set this up properly (matches the effort table).

### Effort estimate to MVP

| Slice | Days |
|---|---|
| Project skeleton + Docker Compose + Postgres + Alembic + hand-rolled Jinja2 auth routes (signup/verify/login/reset) wrapping `UserManager` + session/CSRF middleware + slowapi + fastapi-mail SMTP | 4 |
| Lesson CRUD + library + Jinja2 templates + `get_owned_lesson` dependency + IDOR test sweep | 2 |
| Frontend build skeleton (esbuild, package.json, CodeMirror 6 + scratchblocks + HTMX + Alpine bundling) | 1 |
| Markdown pipeline: `:::leader` container plugin + callouts + basename image rewriter + nh3 sanitiser + tests | 3 |
| `import_lesson` CLI: dragonfly bold-prefixed metadata → YAML, leader-section + Tip/Why/Talk-through blockquotes → `:::leader` containers | 1 |
| CodeMirror editor + HTMX preview + drag-drop image upload + python-magic validation + collision-suffix logic | 2 |
| Client-side scratchblocks render (preview + save) + sanitised `RenderedBlock` cache + GC pruning + server substitution at export | 2 |
| WeasyPrint PDF + HTML export + `Export` model + concurrent-click dedup + 4 export buttons + initial CSS retune pass against dragonfly (no worker scaffolding — that lives in the task-queue slice below) | 2 |
| Pluggable `TaskQueue` (Inline + Arq impls + tests) + `migrate_to_postgres` command + tests + Litestream sidecar wiring + dual `docker-compose.{lean,full}.yml` + Bicep parameterisation (lean / scaled) + `EMAIL_BACKEND=disabled` mode | 2 |
| CI matrix: migration suite + key tests run against both SQLite and Postgres on every PR; deploy guard rejecting `MAX_REPLICAS>1` while `DATABASE_URL` is sqlite | 0.5 |
| Visual-regression test infra: per-page perceptual hash, golden management, threshold tuning | 1 |
| Azure deploy (Container Apps lean tier, Blob, GHCR, GH Actions) + Brevo SMTP creds + sender domain SPF/DKIM + `--proxy-headers` wiring | 2 |
| OSS scaffolding: LICENSE (MIT), README with deployment decision-tree, CONTRIBUTING / CODE_OF_CONDUCT / SECURITY, `docs/` (install guides for all three shapes, env-var reference, upgrade + backup runbooks) | 1.5 |
| Ads adapter: `app/ads/` skeleton, `none` + `ethicalads` providers, build-arg gating in Dockerfile, dual-tag CI publish (`:latest` and `:hosted`), CSP append-domains middleware, sidebar/library template slots, deploy guard rejecting `:latest` for hosted | 1 |
| Polish, error pages, end-to-end smoke on dragonfly fixture | 1–2 |

**Total: ~26.5 working days = ~5.5 calendar weeks** at 5 working days/week. Recent additions: OSS scaffolding (+1.5d) and ads adapter + CI dual-tag (+1d) bring the total up from 24. Buffer (upper bound **6–6.5 weeks**) covers (a) the WeasyPrint CSS retune surfacing nasty layout issues, (b) WeasyPrint-internal-SVG fidelity loss bad enough to need the client-side PNG-rasterise fallback, (c) inline-mode hitting a worst-case render that blows the 3 s threshold and forcing an arq-mode deploy as part of v1, (d) the EthicalAds application being rejected and forcing a same-day adapter swap to Carbon Ads or AdSense.

## Critical files / fixtures (reuse, don't recreate)

- `/Users/dalemyers/Library/CloudStorage/OneDrive-Personal/Code Club/dragonfly-club-plan.md` — canonical input. Has bold-prefixed front-matter (not YAML), no `:::leader` containers, no scratchblocks fences, and `dragonfly-images/`-prefixed image refs. Run `import_lesson` over it to produce the migrated seed fixture `tests/fixtures/dragonfly.md`. The migrated file is what the parser tests against; the original is the migration test's input.
- `/Users/dalemyers/Library/CloudStorage/OneDrive-Personal/Code Club/dragonfly-handout.html` — extract the embedded `<style>` block into `app/static/print.css` as the **starting point**; expect targeted edits during the WeasyPrint retune pass (page-break rules, font metrics, possibly flex/grid fallbacks). Do not redesign — only diverge where WeasyPrint demands it.
- `/Users/dalemyers/Library/CloudStorage/OneDrive-Personal/Code Club/dragonfly-handout.pdf` — golden PDF for visual regression in `tests/test_pdf_export.py`. Compare page count + per-page perceptual hash distance against threshold; **never** byte-compare (PDF metadata, object IDs, and font subsetting all vary run-to-run even from identical input).
- `/Users/dalemyers/Library/CloudStorage/OneDrive-Personal/Code Club/dragonfly-images/` — fixture image set; copy into `tests/fixtures/images/` and use to validate upload + basename-resolution end-to-end. The migrated `dragonfly.md` keeps the `dragonfly-images/X.png` paths verbatim — the renderer resolves to basename at render time.

## Verification

Round-trip the dragonfly lesson through the deployed pipeline:

1. **`docker compose up`** — verify all five services healthy.
2. **Sign up** a test user via the public signup flow; verify email arrives in MailHog, the verification link uses HTTPS (not HTTP — proxy-headers test), and clicking it logs the user in.
3. **Import** `dragonfly-club-plan.md` via `import_lesson --reference-html /path/to/dragonfly-handout.html`. Diff the produced markdown against `tests/fixtures/dragonfly.md` (golden): bold-prefixed metadata is now YAML; the `## Leader notes` section is wrapped in `:::leader`; blockquotes that appear in the source but not in the reference handout (lines 64, 89, 93, 109, 139 of the source per the empirical check) are wrapped in `:::leader`; the rest are left in place; image paths are unchanged.
4. **Upload** all images from `dragonfly-images/` via drag-drop; confirm `display_name` collisions get suffixed and the markdown references in the editor resolve in preview.
5. **Save** the lesson — confirm Lesson row updates and (since the dragonfly source has no scratchblocks fences) zero `RenderedBlock` rows exist.
6. **Live preview** — confirm both audiences render correctly in the right pane; teacher view shows the `:::leader` blocks styled as leader notes, student view omits them entirely. Toggle visibly swaps the content.
7. **Authorisation check** — log out, sign up as user B, attempt to GET / PUT / DELETE / export user A's `lesson_id`. Each must return 404 (not 403 — same response for non-existent and non-owned).
8. **XSS check** — separately, on a scratch lesson, paste a `:::scratchblocks` fence whose body would render to SVG containing `<script>alert(1)</script>`. Save. Confirm the persisted `RenderedBlock.svg` contains no `<script>` tag and rendered preview/export executes no script (verify with browser devtools / a CSP-violation listener).
9. **Export all four** — Teacher HTML, Teacher PDF, Student HTML, Student PDF. Each downloads and opens. Two export buttons clicked in quick succession produce one job (dedup), not two.
10. **Visual regression** — diff exported Student PDF against `dragonfly-handout.pdf`. Page count must match; per-page perceptual hash distance must be below threshold.
11. **Library page** — `GET /lessons` for user A shows a card for the dragonfly lesson with title, audience ("ages 9–11"), length ("45 minutes"), tool ("Scratch (scratch.mit.edu)") read from the denormalised `fm_*` columns. Edit the title in the editor, save, return to library — card reflects the new title without re-parsing markdown.
12. **Reopen and re-export** — log back in as user A, open the saved lesson from library, edit one section, export again. PDF reflects the change; `last_exported_at` is bumped.
13. **Lesson delete cleanup** — `DELETE /lessons/{id}`; verify in Postgres that no rows remain in `lesson`/`lesson_image`/`rendered_block`/`export` for that id, *and* that `lessons/<id>/` and `exports/<id>/` prefixes return zero objects in storage.
14. **Lean-mode end-to-end** (the default hosted shape) — `docker compose -f docker-compose.lean.yml up`, repeat steps 2–10 with `TASK_QUEUE_BACKEND=inline` and `DATABASE_URL=sqlite+aiosqlite:///./data/app.db`. Confirm: no Redis or worker container exists; `Export` row goes pending → done before POST returns (first poll reports done); SQLite WAL files are present; deleting the data volume and restarting via `litestream restore` recovers the DB.
15. **Postgres migration end-to-end** — start in lean mode, create the dragonfly lesson with two exports. Stop the container; run `python -m app.lessons.commands.migrate_to_postgres --source sqlite:///./data/app.db --dest "postgresql+asyncpg://..."`. Restart with `DATABASE_URL` pointing at Postgres, `TASK_QUEUE_BACKEND=arq`, Redis up, `MAX_REPLICAS=2`. Confirm: row counts match, FK integrity preserved, lesson opens, re-exporting produces the same PDF.
16. **CI deploy guard** — push a PR that sets `MAX_REPLICAS=2` while `DATABASE_URL` is still SQLite. The deploy job must fail on the SQLite-single-writer guard before any Container Apps revision is created.
17. **Self-host has no ads, verifiable in code.** Pull `ghcr.io/<org>/codeclub:latest`, run `docker run --rm --entrypoint sh ...:latest -c "ls app/ads/providers"` — output contains only `__init__.py` and `none.py`, no ethicalads/carbon/adsense modules. Run the lean compose, open the editor in a browser with devtools network panel — confirm zero requests to ad-provider domains regardless of `ADS_ENABLED` setting (the code is physically absent). CSP header on the response does not include any third-party origins.
18. **Hosted tier renders ads.** On the `:hosted` deployment, open editor / library, confirm the ad slot renders the configured provider's snippet and the CSP allows the provider's domains. Toggle `ADS_ENABLED=false` (incident-response path), confirm slots render empty and CSP reverts to strict.
19. **Azure smoke (lean tier)** — repeat steps 2–10 against the Container Apps deployment; verify Blob URLs are SAS-signed and time-limited; verify the verification email URL uses the custom domain over HTTPS (proxy-headers wiring is correct in prod, not just dev); verify CSP header is present on every HTML response and `img-src` includes the prod blob host; verify the Litestream replica is being written to (check the configured Blob path's last-modified time advances during use).

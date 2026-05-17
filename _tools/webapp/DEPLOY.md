# Deploying to Railway

The webapp ships as a single Docker image. Railway auto-detects the `Dockerfile`
at the repo root.

## One-time setup

1. **Push the repo to GitHub** (any private repo will do).
2. In Railway, **New Project → Deploy from GitHub repo** → pick this repo.
3. Railway builds the Dockerfile automatically. First build takes ~5 minutes
   (most of it downloading Chromium + its system libs).
4. **Add a persistent volume** so lessons survive container restarts:
   - Service settings → **Volumes** → **+ New Volume**
   - Mount path: `/data`
   - Any reasonable size (1 GB is fine — lesson markdown + PDFs are small).
5. **Set environment variables** (Service settings → Variables):

   | Variable        | Value                      | Notes                                  |
   |-----------------|----------------------------|----------------------------------------|
   | `AUTH_USER`     | (a username)               | HTTP Basic Auth — required             |
   | `AUTH_PASSWORD` | (a long random password)   | HTTP Basic Auth — required             |
   | `LESSONS_DIR`   | `/data/lessons`            | Already the default; only change if you remount the volume elsewhere |

   If you skip `AUTH_USER` / `AUTH_PASSWORD` the app is wide open. Don't do that
   on a public URL.

6. Railway assigns a `*.up.railway.app` domain. You can add a custom domain
   later from the **Settings → Networking** panel.

## Local docker run (to sanity-check before pushing)

```bash
docker build -t codeclub-editor .

docker run --rm -p 8000:8000 \
  -e AUTH_USER=dale -e AUTH_PASSWORD=test \
  -v "$(pwd)/lessons:/data/lessons" \
  codeclub-editor
```

Open <http://localhost:8000>, authenticate, edit lessons under `./lessons/`.

## Bringing your existing lessons across

The webapp expects each lesson to live in `$LESSONS_DIR/<slug>/lesson.md` (plus
optionally `<slug>/images/` for hero photos or hand-placed screenshots).
Generated outputs (`*-leader.pdf` etc.) sit alongside.

Easiest: upload your repo's lesson folders into the Railway volume via a
one-off shell session (Railway → Service → **Settings → Run command** lets you
exec into the container). Or commit `paint/`, `dragonfly-python/` etc. into the
repo and let the Dockerfile `COPY` them in — but anything you change via the
web UI then needs to round-trip through git, which defeats the point of the
volume. Pick one: ship a starter set in the image OR keep everything in the
volume. The latter is cleaner.

## Updating

`git push` to the same repo — Railway rebuilds and redeploys automatically.
The volume's contents are untouched across deploys.

## Health check

`GET /healthz` returns `{"status":"ok"}` with no auth required. Useful for
Railway's automatic health-check setting.

# Code Club lesson editor — web app
# Single-stage build. Python 3.12 + Playwright + bundled Chromium.

FROM python:3.12-slim

WORKDIR /app/_tools

# Install Python deps + Playwright + Chromium (and its system libs).
COPY _tools/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt && \
    playwright install --with-deps chromium

# App code.
COPY _tools/ ./

# Pre-fetch the scratchblocks JS library so first build doesn't need network.
RUN python -c "import sys; sys.path.insert(0, '.'); from build import ensure_scratchblocks; ensure_scratchblocks()"

# Lessons live in a Railway volume mounted here.
ENV LESSONS_DIR=/data/lessons \
    PYTHONUNBUFFERED=1

EXPOSE 8000

# Railway injects $PORT; default to 8000 for local docker run.
CMD ["sh", "-c", "uvicorn webapp.app:app --host 0.0.0.0 --port ${PORT:-8000}"]

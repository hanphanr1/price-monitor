# syntax=docker/dockerfile:1
# One image for all three services (demo-shop, dashboard, scheduler).
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv

WORKDIR /app

# Dependencies first for better layer caching.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Chromium + its system libraries (needs root, done at build time only).
# libatomic1 must come first: Playwright's bundled Node driver links against it, and
# `--with-deps` only installs the browser's libraries, so the driver itself fails without it.
# `--only-shell`: every launch is headless, so the headless shell is enough (saves ~400 MB).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

COPY src ./src
COPY demo_shop ./demo_shop
COPY scripts ./scripts
RUN uv sync --frozen --no-dev

# Run as an unprivileged user.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data \
    && chown -R app:app /data /app
USER app

ENV DATABASE_PATH=/data/price_monitor.db

# Default: dashboard. `serve` binds to 127.0.0.1 unless --host is passed.
# docker-compose.yml overrides the command with --host 0.0.0.0 so the published
# port can be reached, and publishes that port on 127.0.0.1 on the host only.
CMD ["python", "-m", "price_monitor", "serve"]

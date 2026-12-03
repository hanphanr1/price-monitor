# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-03

### Added

- **Multi-source scraping pipeline** behind a shared `Scraper` base class:
  - `BooksScraper` using async `httpx` + `selectolax` for static HTML catalogue pages on `books.toscrape.com`.
  - `DemoShopScraper` using headless Playwright Chromium for JavaScript-heavy/dynamic sites with slow JSON APIs and "Load more" pagination.
  - Self-hosted FastAPI + vanilla-JS demo shop (`demo_shop/`) with deterministic time-bucketed price drift, flash sales, and `?at=` time travel.
- **Validation and reliability**:
  - Pydantic v2 `ProductSnapshot`, `PriceChange`, and `RunSummary` models with `Decimal` price parsing; invalid records are logged, counted, and skipped.
  - Start-up validation of `BOOKS_BASE_URL`, `DEMO_SHOP_URL`, and `DEMO_SHOP_PUBLIC_URL` as absolute HTTP(S) URLs; settings validation errors omit the rejected values.
  - Async `RateLimiter` (max concurrency + shared minimum delay), `robots.txt` policy, and exponential-backoff retries with jitter via `tenacity` for transient failures only.
- **Idempotent SQLite storage and change tracking**:
  - WAL-mode SQLite schema (`products`, `price_history`, `alerts`, `scrape_runs`) keyed by `(product_id, bucket_start)` so same-bucket re-runs update in place.
  - Backfill reconciliation that recalculates the successor bucket's `prev_price`, change deltas, and alerts in the same transaction.
  - Exact `Decimal` threshold checks before rounding percentages for storage and display.
- **Alerts and exports**:
  - Price-drop alert records with optional Telegram notifications (sent once per product per bucket, with token redaction in logs and error messages).
  - Atomic CSV export via CLI (`export-csv`) and `GET /export.csv` with spreadsheet formula neutralization and protection against overwriting SQLite files.
  - Optional, import-safe Google Sheets exporter (`GSHEETS_ENABLED=false` by default).
- **Dashboard, API, CLI, and scheduling**:
  - FastAPI dashboard (Jinja2, vendored HTMX and Chart.js) with overview KPIs, live product search, per-product history charts, changes, alerts, `/healthz`, and OpenAPI docs at `/api/docs`.
  - JSON API with validated query bounds returning HTTP 422 on out-of-range inputs.
  - Typer CLI (`scrape`, `serve`, `demo-shop`, `schedule`, `export-csv`, `export-sheets`, `init-db`, `stats`) and APScheduler interval runner.
- **Packaging, tooling, and tests**:
  - `pyproject.toml` + `uv.lock`, `Makefile`, multi-service `docker-compose.yml` (loopback-only port bindings, pinned `DATABASE_PATH`, `DEMO_SHOP_PUBLIC_URL`), and `Dockerfile` (with `libatomic1` and Chromium headless shell).
  - Demo history seeding (`scripts/seed_demo_history.py`) and screenshot capture (`scripts/screenshots.py`).
  - 202 offline `pytest` tests (198 unit tests with fixtures, `respx` mocks, and FastAPI `TestClient`, plus 4 local Playwright integration tests), and `ruff` and `mypy` checks.
  - GitHub Actions CI workflow (`.github/workflows/ci.yml`) for pushes and pull requests to `main`: one job runs `ruff`, `mypy`, and the unit tests; another installs Chromium and runs the Playwright integration tests.

# SPEC — Multi-source Price Monitor + Dashboard

## Purpose
An open-source showcase project for web scraping and automation work. It shows how to scrape both
static and JavaScript-rendered sites reliably, store price history idempotently, detect changes,
send alerts, export data and display it on a dashboard. Code quality, tests and docs are part of the
product.

## Scope

### Sources (only these two)
1. **books.toscrape.com**, a public scraping sandbox. Scrapes a configurable number of catalogue
   pages (`BOOKS_PAGES`, default 3, about 60 books) and collects title, price (GBP), availability,
   rating, product URL and image URL. Uses async httpx + selectolax.
2. **Self-hosted demo shop** (`demo_shop/`), a standalone FastAPI app on `127.0.0.1:8100`. Its HTML
   contains **no** product data. Products come from a deliberately slow JSON API
   (`/api/products`) and are rendered client-side, with "Load more" pagination. It has 20 products
   in 4 categories. Prices follow a deterministic rolling random walk seeded by
   `(sku, time bucket)`, plus occasional 10–30 % flash sales. Scraped with Playwright (headless
   Chromium).

### Features
- A common `Scraper` base class with one implementation per source. Each produces normalized
  Pydantic `ProductSnapshot`s (`source, external_id, title, url, price: Decimal, currency,
  in_stock, scraped_at`, plus optional `image_url, category, rating`). Invalid records are logged,
  counted and skipped, never fatal.
- Reliability: retries with exponential backoff and jitter on transient errors (transport,
  timeouts, 408/425/429/5xx), timeouts everywhere, per-source concurrency and delay limits,
  robots.txt checks, a descriptive User-Agent.
- SQLite storage with `products`, `price_history`, `alerts` and `scrape_runs` tables.
- **Idempotency rule:** at most one `price_history` row per product per epoch-aligned time bucket
  (`HISTORY_BUCKET_MINUTES`, default 5), enforced by `UNIQUE(product_id, bucket_start)` and an
  upsert where the last observation wins. Alerts use the same key.
- Change detection: absolute and % change against the latest earlier bucket, stored on each history
  row as `prev_price`, `change_abs` and `change_pct`.
- Alerts: a drop of at least `ALERT_DROP_THRESHOLD_PCT` (default 10) creates an alert record and a
  log warning, and optionally a Telegram message. Telegram is enabled only when
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are both set, and notifies once per
  `(product, bucket)`.
- Exports: CSV via the CLI and `GET /export.csv?kind=products|history`. Optional Google Sheets
  export (`GSHEETS_ENABLED=false` by default). It is import-safe and does nothing when disabled.
- Scheduler: an APScheduler interval job (`SCHEDULE_INTERVAL_MINUTES`) that never overlaps runs and
  coalesces missed ones, plus a one-shot CLI command.
- CLI (Typer): `scrape`, `serve`, `demo-shop`, `schedule`, `export-csv`, `export-sheets`,
  `init-db`, `stats`.
- Dashboard (FastAPI + Jinja + HTMX + Chart.js, assets vendored so it works offline):
  - Overview page with KPIs.
  - Product list with live search and source filter.
  - Product detail page with a price-history chart.
  - Recent price changes, alerts, and recent runs.
  - JSON API: `/api/products`, `/api/products/{id}`, `/api/products/{id}/history`, `/api/changes`,
    `/api/alerts`, `/api/runs`, `/api/stats`.
  - Health check at `/healthz` and OpenAPI docs at `/api/docs`.
- Config via pydantic-settings (env vars or an optional `.env`). `.env.example` contains only safe
  placeholders.
- Packaging: `pyproject.toml` + `uv.lock`, a Dockerfile, a docker-compose file (demo-shop,
  dashboard and scheduler sharing a SQLite volume), and a Makefile.
- Docs: README with screenshots, a mermaid architecture diagram, a config table and design
  decisions. MIT license.

## Security constraints (hard)
- Every server binds to **127.0.0.1** by default. Docker publishes ports only as
  `127.0.0.1:PORT:PORT`. Never open ports to the internet.
- Never scrape any real site other than **books.toscrape.com** and the project's own demo shop.
- No secrets in the repo. `.env` is gitignored. Tokens are `SecretStr` and never logged.
  Tests never need real credentials or network access.
- No sudo or system package installs during development. Nothing outside the repo is touched.

## Non-goals
- No scraping of real e-commerce sites, no anti-bot evasion, proxy rotation or CAPTCHA solving.
- No multi-user auth on the dashboard, because it is local-only. Put it behind an authenticated
  reverse proxy if it is ever exposed.
- No PostgreSQL or distributed queue. SQLite + WAL is enough for this scale.
- No deployment, hosting or public demo instance.

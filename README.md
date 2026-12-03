# Price Monitor — multi-source scraping, history & alerts

[![CI](https://github.com/hanphanr1/price-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/hanphanr1/price-monitor/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-D7FF64?logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/python/)

**Price Monitor** is a web-scraping pipeline that tracks product prices across static HTML pages
and JavaScript-heavy/dynamic sites. It uses **async httpx + selectolax** for static catalogues and
**Playwright (headless Chromium)** for client-rendered storefronts. Every observation is validated
with **Pydantic**, stored idempotently in **SQLite**, diffed against the previous price, and
checked for **price-drop alerts** (logged and optionally sent to Telegram). A **FastAPI**
dashboard with HTMX search, Chart.js history charts, a JSON API, CSV / Google Sheets exports, and
an **APScheduler** job runner complete the stack.

![Dashboard overview](docs/screenshots/overview.png)

## Features

- **Two scraper strategies behind one interface** — `Scraper.fetch_raw()` → validated
  `ProductSnapshot`s.
  - `books`: [books.toscrape.com](https://books.toscrape.com) (a public scraping sandbox),
    fetching a configurable number of catalogue pages concurrently with `httpx` and parsing them
    with `selectolax` (title, price, availability, rating, product URL, image URL).
  - `demo`: a **self-hosted JavaScript-heavy/dynamic demo shop** (`demo_shop/`) whose HTML
    contains *no* product data. Products arrive from a slow JSON API and render client-side with
    "Load more" pagination. Headless Chromium waits for rendering and clicks through every page.
- **Validation, not crashes** — malformed records are logged with the failing fields, counted in
  run stats, and skipped.
- **Reliability & politeness** — retries with exponential backoff and jitter (`tenacity`),
  per-source concurrency and delay limits, `robots.txt` checks, timeouts everywhere, a descriptive
  User-Agent, and image/font blocking in Chromium.
- **Idempotent storage** — `products`, `price_history`, `alerts`, and `scrape_runs` tables with
  unique constraints and `INSERT … ON CONFLICT DO UPDATE` upserts.
- **Change detection & alerts** — absolute and percentage changes against the previous bucket.
  Drops of at least `ALERT_DROP_THRESHOLD_PCT` create an alert record, a log warning, and an
  optional Telegram message — sent once per product per time bucket.
- **Exports** — CSV from the CLI or `GET /export.csv` (latest prices or full history), plus an
  optional Google Sheets export that is import-safe and inactive unless enabled.
- **Scheduler** — APScheduler interval job (no overlapping runs, missed runs coalesced) alongside
  a one-shot CLI command.
- **Dashboard + API** — KPIs, live product search, per-product price chart, recent changes
  (old → new, coloured %), alerts, run history, `/healthz`, and OpenAPI docs at `/api/docs`.
- **Local-only by default** — every server binds to `127.0.0.1`, and Docker publishes ports on
  `127.0.0.1` only. Secrets live in env vars or a gitignored `.env`.
- **Offline test suite** — 202 offline pytest tests (198 unit + 4 local Playwright integration),
  plus `ruff` and `mypy`, run by GitHub Actions on every push and pull request to `main`.

## Robustness

- **Exact-Decimal alert thresholds** — drop thresholds are evaluated against unrounded `Decimal`
  values before rounding percentages to 2 decimal places for storage and display; changes that
  round to `0.00%` display without a false up/down direction.
- **Malformed price and URL handling** — listings with unparseable prices or invalid product URLs
  are skipped and counted as invalid; listings with invalid image URLs are retained without the
  broken image.
- **Validated API inputs** — query bounds (`limit`, `offset`, `q`) and demo-shop `?at=`
  timestamps are validated and return HTTP `422` when out of range.
- **Atomic CSV export with DB protection** — file exports write to a private temporary file and
  replace atomically, reject non-regular destinations, and refuse to overwrite the SQLite database
  or its `-wal`/`-shm` sidecars.
- **CSV formula neutralization** — text cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` are
  prefixed with `'` so spreadsheets treat them as literal text.
- **Telegram token redaction** — the bot token is stored as `SecretStr`, omitted from errors and
  `__repr__`, and redacted from `httpx`/`httpcore` logs via a logging filter.
- **Backfill reconciliation** — writing an earlier time bucket recalculates the successor
  bucket's `prev_price`, change deltas, and alerts in the same transaction.
- **Transient-only retries** — scrapers retry only transient failures (transport errors, timeouts,
  HTTP 408/425/429/5xx) and fail fast on permanent 4xx errors.

## Screenshots

| Product detail with price history | Recent price changes |
| --- | --- |
| ![Product detail](docs/screenshots/product_detail.png) | ![Price changes](docs/screenshots/price_changes.png) |
| **Price-drop alerts** | **The JS-rendered demo shop (scraping target)** |
| ![Alerts](docs/screenshots/alerts.png) | ![Demo shop](docs/screenshots/demo_shop.png) |

<details>
<summary>Product list with live search</summary>

![Products](docs/screenshots/products.png)

</details>

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        B[books.toscrape.com<br/>static HTML]
        D[demo_shop<br/>JS-rendered, slow JSON API]
    end
    subgraph Scrapers
        BS[BooksScraper<br/>httpx + selectolax]
        DS[DemoShopScraper<br/>Playwright Chromium]
    end
    R[[Reliability<br/>retries · backoff+jitter<br/>rate limit · robots.txt]]
    V{Pydantic<br/>ProductSnapshot}
    DB[(SQLite<br/>products · price_history<br/>alerts · scrape_runs)]
    C[Change detection<br/>abs / %]
    A[Alerts<br/>log · DB · Telegram]
    W[FastAPI dashboard<br/>Jinja · HTMX · Chart.js]
    API[JSON API]
    X[Exports<br/>CSV · Google Sheets]
    S((APScheduler<br/>every N min))
    CLI((CLI<br/>one-shot))

    B --> BS
    D --> DS
    BS & DS -.uses.- R
    BS & DS --> V
    V -- valid --> DB
    V -- invalid --> L[logged & counted]
    DB --> C --> A
    DB --> W & API & X
    S --> BS & DS
    CLI --> BS & DS
```

## Quickstart

### Local (`uv` + `make`)

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
make install          # uv sync + playwright install chromium
make demo-shop        # terminal 1: JS demo shop on http://127.0.0.1:8100
make scrape           # terminal 2: one cycle over both sources
make serve            # dashboard on http://127.0.0.1:8000
```

To populate charts with several hours of history immediately:

```bash
make seed             # resets the DB, runs 48 time-travelled demo-shop cycles + 1 books scrape
make screenshots      # regenerates docs/screenshots/*.png
make serve            # browse the seeded dashboard on http://127.0.0.1:8000
```

`make seed` and `make screenshots` reuse a dashboard or demo shop that is already running, or start
temporary servers on `127.0.0.1` and stop them when they finish.

Without `make`, run `uv run python -m price_monitor <command>` (see [CLI](#cli)). If Chromium is
missing system libraries on Linux, see [Troubleshooting](#troubleshooting).

### Docker Compose

```bash
cp .env.example .env      # optional
make docker-up            # docker compose up -d --build
# dashboard: http://127.0.0.1:8000   demo shop: http://127.0.0.1:8100
make docker-down          # docker compose down
```

Three services share one SQLite volume: `demo-shop`, `dashboard`, and `scheduler` (runs every
`SCHEDULE_INTERVAL_MINUTES`). Ports are published on `127.0.0.1` only. The image uses
`python:3.12-slim-bookworm` with `libatomic1` and Chromium's headless shell (`~1.7 GB`), running as
an unprivileged user (`uid 10001`). Compose pins `DATABASE_PATH=/data/price_monitor.db` for all
services and sets `DEMO_SHOP_PUBLIC_URL=http://127.0.0.1:8100` so stored demo links open in a host
browser.

To trigger a manual scrape inside the running stack:

```bash
docker compose exec scheduler python -m price_monitor scrape --source demo
```

## Configuration

All settings are environment variables (or a local `.env`, see [`.env.example`](.env.example)),
loaded with `pydantic-settings` and validated at start-up. `BOOKS_BASE_URL`, `DEMO_SHOP_URL`, and
`DEMO_SHOP_PUBLIC_URL` must be absolute `http(s)://` URLs. Invalid settings stop start-up with an
error that names the field without echoing the rejected value.

| Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_PATH` | `data/price_monitor.db` | SQLite file |
| `LOG_LEVEL` | `INFO` | Logging level |
| `USER_AGENT` | `PriceMonitorBot/0.1 (…)` | Sent with every request / browser context |
| `HTTP_TIMEOUT_SECONDS` | `15` | Per-request timeout |
| `HTTP_MAX_RETRIES` | `4` | Attempts per request / page load |
| `RETRY_BACKOFF_BASE_SECONDS` / `RETRY_BACKOFF_MAX_SECONDS` | `1` / `20` | Exponential backoff base and cap (plus jitter) |
| `RESPECT_ROBOTS_TXT` | `true` | Check `robots.txt` before fetching |
| `BOOKS_BASE_URL` | `https://books.toscrape.com` | Static source |
| `BOOKS_PAGES` | `3` | Catalogue pages to scrape (20 books each) |
| `BOOKS_CONCURRENCY` / `BOOKS_DELAY_SECONDS` | `2` / `1.0` | Max parallel requests / min delay between requests |
| `DEMO_SHOP_URL` | `http://127.0.0.1:8100` | URL the scraper uses to reach the demo shop |
| `DEMO_SHOP_PUBLIC_URL` | unset (`= DEMO_SHOP_URL`) | Base for stored demo product/image links; Compose sets `http://127.0.0.1:8100` |
| `DEMO_SHOP_HOST` / `DEMO_SHOP_PORT` | `127.0.0.1` / `8100` | Bind address for `demo-shop` |
| `DEMO_SHOP_API_DELAY_MS` | `800` | Artificial API latency in the JS demo shop |
| `DEMO_SHOP_PRICE_BUCKET_SECONDS` | `180` | How often demo prices move |
| `DEMO_DELAY_SECONDS` | `0.5` | Pause before each "Load more" click |
| `BROWSER_TIMEOUT_SECONDS` | `30` | Playwright default timeout |
| `CHROMIUM_EXECUTABLE` | – | Optional path to a system Chromium binary |
| `HISTORY_BUCKET_MINUTES` | `5` | Width of the idempotency bucket (see below) |
| `ALERT_DROP_THRESHOLD_PCT` | `10` | Alert when a price falls by at least this % |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | – | Telegram is enabled only when **both** are set |
| `GSHEETS_ENABLED` | `false` | Enable Google Sheets export (install `gspread` with `uv sync --extra sheets`) |
| `GSHEETS_CREDENTIALS_FILE` / `GSHEETS_SPREADSHEET_ID` / `GSHEETS_WORKSHEET` | – / – / `prices` | Service-account JSON, target spreadsheet, worksheet |
| `SCHEDULE_INTERVAL_MINUTES` | `10` | Scheduler interval |
| `SCHEDULE_SOURCES` | `all` | `all`, `books`, or `demo` |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | `127.0.0.1` / `8000` | Dashboard bind address |

## CLI

```text
python -m price_monitor scrape [--source all|books|demo] [--pages N]   one cycle now
python -m price_monitor serve [--host 127.0.0.1] [--port 8000] [--reload]  dashboard + API
python -m price_monitor demo-shop [--host 127.0.0.1] [--port 8100]     JS demo shop
python -m price_monitor schedule [--interval N] [--source all|books|demo]  run on an interval
python -m price_monitor export-csv [-o prices.csv] [--kind products|history]   stdout if no -o
python -m price_monitor export-sheets                                  needs GSHEETS_ENABLED=true
python -m price_monitor init-db | stats
```

Without `--interval` / `--source`, `schedule` uses `SCHEDULE_INTERVAL_MINUTES` and
`SCHEDULE_SOURCES`. After `uv sync`, the same commands are also available as `uv run price-monitor
<command>`.

Example run:

```text
$ uv run python -m price_monitor scrape
books  success  scraped=60 invalid=0 new_rows=60 changes=0 alerts=0
demo   success  scraped=20 invalid=0 new_rows=20 changes=0 alerts=0
```

### HTTP endpoints

| Endpoint | Description |
| --- | --- |
| `GET /` · `/products` · `/products/{id}` · `/changes` · `/alerts` | Dashboard pages |
| `GET /api/products?q=&source=&limit=&offset=` | Products with latest price and last change |
| `GET /api/products/{id}` | Single product summary |
| `GET /api/products/{id}/history` | Full price history of one product |
| `GET /api/changes?source=&drops_only=&limit=` | Recent price changes (old → new, %) |
| `GET /api/alerts?limit=` · `GET /api/runs?limit=` · `GET /api/stats` | Alerts, scrape-run stats, KPIs |
| `GET /export.csv?kind=products\|history` | CSV download |
| `GET /healthz` | Liveness + last run time |
| `GET /api/docs` | OpenAPI / Swagger UI |

## Troubleshooting

- **Chromium binary or Linux shared libraries missing** — install Playwright's Chromium with
  `make browsers` (`uv run playwright install chromium`). On minimal Linux hosts where Chromium
  fails to launch with missing `.so` libraries, install OS dependencies with
  `uv run playwright install-deps chromium` (requires root) or set `CHROMIUM_EXECUTABLE` to a
  system Chromium binary.
- **Port already in use (`8000` or `8100`)** — override the ports via environment variables
  (`DASHBOARD_PORT`, `DEMO_SHOP_PORT`, and a matching `DEMO_SHOP_URL`) or pass `--port` to
  `serve` and `demo-shop`. Keep hosts bound to `127.0.0.1`.
- **Docker Playwright driver error (`libatomic.so.1`)** — Playwright's bundled Node driver links
  against `libatomic1`, which `playwright install --with-deps` does not install on
  `python:3.12-slim-bookworm`. The `Dockerfile` installs `libatomic1` before running
  `playwright install --with-deps --only-shell chromium`; keep that package if you customize the
  image.
- **Broken demo links when using Docker Compose (`DEMO_SHOP_PUBLIC_URL`)** — inside the Compose
  network, `scheduler` scrapes `http://demo-shop:8100`, which does not resolve from your host
  browser. `docker-compose.yml` sets `DEMO_SHOP_PUBLIC_URL=http://127.0.0.1:8100` so stored
  product and image links open on the host. If you remap the published port, update
  `DEMO_SHOP_PUBLIC_URL` to match.

## Project structure

```text
price-monitor/
├── src/price_monitor/
│   ├── config.py              # pydantic-settings (env / .env)
│   ├── models.py              # ProductSnapshot, PriceChange, RunSummary (Pydantic v2)
│   ├── reliability.py         # RateLimiter, retries w/ backoff+jitter, robots.txt policy
│   ├── scrapers/
│   │   ├── base.py            # Scraper ABC + validation/skip logic
│   │   ├── books.py           # httpx + selectolax
│   │   └── demo_shop.py       # Playwright (headless Chromium)
│   ├── storage/db.py          # SQLite schema, idempotent upserts, backfill reconciliation
│   ├── changes.py             # Decimal change detection, rounding, time buckets
│   ├── alerts.py              # threshold logic, notifier fan-out
│   ├── notifications/         # Telegram (optional, token-redacted)
│   ├── exporters/             # CSV (formula-neutralized), Google Sheets (optional)
│   ├── pipeline.py            # scrape → validate → store → detect → alert
│   ├── scheduler.py           # APScheduler job
│   ├── logging_setup.py       # shared logging configuration
│   ├── cli.py                 # Typer CLI
│   └── web/                   # FastAPI app, Jinja templates, CSS, vendored htmx/Chart.js
├── demo_shop/                 # standalone FastAPI + vanilla-JS shop (scraping target)
├── .github/workflows/ci.yml   # lint + unit tests, Playwright integration tests
├── scripts/
│   ├── _servers.py            # start temporary loopback servers for the scripts
│   ├── seed_demo_history.py   # backfill history with real time-travelled scrape cycles
│   └── screenshots.py         # README screenshots with headless Playwright
├── tests/                     # 202 offline pytest tests + saved HTML fixtures
├── docs/screenshots/
├── Dockerfile · docker-compose.yml · Makefile · pyproject.toml · uv.lock
├── CHANGELOG.md · CONTRIBUTING.md · .env.example
```

## Testing

```bash
make test        # full suite: 202 tests, ~12 s, offline
make test-fast   # 198 unit tests only (skip Playwright integration)
make lint        # ruff check + ruff format --check + mypy
```

[GitHub Actions](.github/workflows/ci.yml) runs on pushes and pull requests to `main`: lint
and unit tests on Python 3.11 and 3.12, and the Playwright integration tests (with Chromium
installed) on Python 3.12. The [CI badge](https://github.com/hanphanr1/price-monitor/actions/workflows/ci.yml)
above reflects that workflow.

The suite runs offline:

- **Parsing** — saved `books.toscrape.com` pages in `tests/fixtures/` (plus a malformed page)
  instead of live requests.
- **HTTP** — `respx` mocks for transient retries/backoff, 429/5xx handling, `robots.txt`, and
  Telegram redaction.
- **Config** — absolute HTTP(S) source URLs and settings errors that hide rejected values.
- **Demo shop** — API pagination/filtering, "no data in HTML" check, `?at=` validation,
  deterministic price drift, and sale behaviour.
- **Storage & pipeline** — same-bucket idempotency, backfill reconciliation, exact-Decimal
  thresholds, alert upsert/revert, invalid-record accounting, and per-source fault isolation.
- **Exports** — atomic CSV writes, DB-path protection, formula neutralization, Google Sheets
  disabled path (not imported), and a mocked `gspread` client.
- **Web** — every page and API route via FastAPI's `TestClient`, input-bound `422` checks, and
  HTMX partial responses.
- **Integration** (`@pytest.mark.integration`) — 4 tests running headless Chromium against the
  local demo shop on a prebound loopback port; skipped automatically if Chromium is unavailable
  locally (the CI integration job installs Chromium, so they always run there).

## Design decisions

**Idempotency rule: one history row per product per time bucket.** History timestamps are floored
to `HISTORY_BUCKET_MINUTES` (epoch-aligned, default 5 min), and `price_history` enforces
`UNIQUE(product_id, bucket_start)`. Re-running a scrape inside the same bucket updates that row
in place (last observation wins) instead of inserting a duplicate. Each row stores `prev_price`
from the latest earlier bucket, and backfilling an older bucket reconciles its successor's deltas
and alerts inside the same transaction. Alerts share the same key, so notifications fire once when
an alert is first created and alerts are removed if a re-scrape shows the drop reverted.

**Rate limiting & politeness.** `RateLimiter` combines an asyncio semaphore (max in-flight
requests) with a shared minimum interval between request starts. With `concurrency=2, delay=1s`,
the scraper never starts more than one request per second. Sources run sequentially within a cycle
so at most one browser runs at a time. `robots.txt` is checked (`401`/`403` → disallow all,
other `4xx`/`5xx` or unreachable → allow all), and Chromium blocks images, fonts, and media.

**Retries.** Only transient failures are retried: transport errors, timeouts, and HTTP
408/425/429/5xx (plus Playwright timeouts). Permanent 4xx responses fail fast. Delays grow
exponentially with random jitter. A single failing page is logged while keeping the rest of the
source; a source where every page fails is recorded as `failed` without stopping other sources.

**Why Playwright for the demo shop.** The shop's HTML is an empty shell. Products load from
`/api/products` after an artificial delay and render client-side with "Load more" pagination — a
common pattern on JavaScript-heavy/dynamic sites. Plain HTTP scraping sees no prices (verified in
tests), so `DemoShopScraper` drives headless Chromium, waits for rendering, clicks "Load more"
until all items load, and parses the rendered cards.

**Deterministic price drift.** Demo prices follow a rolling random walk seeded by
`(sku, time bucket)` plus occasional 10–30% flash sales. Prices change every few minutes yet stay
reproducible for any timestamp, keeping tests deterministic and letting `seed_demo_history.py`
time-travel via `?at=<unix ts>` through the real pipeline.

**Money is `Decimal`.** Prices are parsed into 2-dp `Decimal` values and stored as text in SQLite,
avoiding floating-point drift in comparisons, thresholds, and CSV exports.

**SQLite + WAL.** Zero-ops local storage that lets the dashboard read while the scheduler writes.
The repository layer is small enough to swap for PostgreSQL when scale requires it.

**Offline dashboard.** Styles are hand-written CSS, and HTMX and Chart.js are vendored so the
dashboard runs without external CDNs.

## Ethics & scope

This project scrapes only **[books.toscrape.com](https://books.toscrape.com)** — a public sandbox
built for scraping practice — and **its own demo shop** on localhost. It sends a descriptive
User-Agent, checks `robots.txt`, rate-limits requests, and backs off on transient errors. When
adapting it to real targets, review their terms of service and `robots.txt`, prefer official APIs,
keep request rates modest, and avoid collecting personal data.

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)

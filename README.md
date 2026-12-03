# Price Monitor — multi-source scraping, history & alerts

[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-111%20passed-brightgreen?logo=pytest&logoColor=white)](tests)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-D7FF64?logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/python/)

**Price Monitor** is a production-style web-scraping pipeline that tracks product prices across
sources with very different technology — a static HTML catalogue scraped with **async httpx +
selectolax**, and a JavaScript-rendered shop that only a real browser can read, scraped with
**Playwright**. Every observation is validated with **Pydantic**, stored idempotently in
**SQLite**, compared with the previous price, and turned into **price-drop alerts** (optionally
pushed to Telegram). A **FastAPI** dashboard with HTMX search and Chart.js history charts, a JSON
API, CSV / Google Sheets exports and an **APScheduler** job runner complete the picture.

![Dashboard overview](docs/screenshots/overview.png)

## Features

- **Two scraper strategies behind one interface** — `Scraper.fetch_raw()` → validated
  `ProductSnapshot`s.
  - `books`: [books.toscrape.com](https://books.toscrape.com) (a public scraping sandbox),
    configurable number of catalogue pages fetched concurrently with httpx and parsed with
    selectolax (title, price, availability, rating, product URL, image URL).
  - `demo`: a **self-hosted JS-heavy demo shop** (`demo_shop/`) whose HTML contains *no* product
    data; products arrive from a deliberately slow JSON API and are rendered client-side, with
    "Load more" pagination. Headless Chromium waits for rendering and clicks through all pages.
- **Validation, not crashes** — malformed records are logged with the failing fields, counted
  in run stats and skipped.
- **Reliability & politeness** — retries with exponential backoff + jitter (tenacity) on
  timeouts / 429 / 5xx, per-source concurrency and delay limits, robots.txt checks, timeouts
  everywhere, an honest User-Agent, and image/font blocking in the browser.
- **Idempotent storage** — `products`, `price_history`, `alerts` and `scrape_runs` tables with
  unique constraints and `INSERT … ON CONFLICT DO UPDATE` upserts.
- **Change detection & alerts** — absolute and % change vs. the previous observation; drops of at
  least `ALERT_DROP_THRESHOLD_PCT` create an alert record, a log warning and (optionally) a
  Telegram message — sent once per product per time bucket.
- **Exports** — CSV from the CLI or `GET /export.csv` (current prices or full history); optional
  Google Sheets export, import-safe and a no-op unless enabled.
- **Scheduler** — APScheduler interval job (no overlapping runs, missed runs coalesced) plus a
  one-shot CLI command.
- **Dashboard + API** — KPIs, live product search, per-product price chart, recent changes
  (old → new, coloured %), alerts, run history, OpenAPI docs at `/api/docs`.
- **Secure by default** — every server binds to `127.0.0.1`; Docker publishes ports on
  `127.0.0.1` only; secrets only via env / `.env` (gitignored), Telegram token stored as
  `SecretStr` and never logged.
- **Quality** — 111 offline pytest tests (fixtures, respx/mocks, FastAPI TestClient, plus
  Playwright end-to-end tests against the local shop), ruff, mypy, type hints throughout.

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

### Local (uv + make)

```bash
# Requirements: Python 3.11+, uv (https://docs.astral.sh/uv/)
make install          # uv sync + playwright install chromium
make demo-shop        # terminal 1: JS demo shop on http://127.0.0.1:8100
make scrape           # terminal 2: one cycle over both sources
make serve            # dashboard on http://127.0.0.1:8000
```

Want a dashboard full of history immediately?

```bash
make seed             # resets the DB, runs 48 real (time-travelled) demo-shop cycles + 1 books scrape
make serve
make screenshots      # regenerates docs/screenshots/*.png
```

Without `make`: `uv run python -m price_monitor <command>` (see [CLI](#cli)).

> If Chromium's system libraries are missing on Linux, install them with
> `uv run playwright install-deps chromium` (needs root), or point `CHROMIUM_EXECUTABLE` at an
> existing Chromium binary.

### Docker Compose

```bash
cp .env.example .env      # optional
make docker-up            # = docker compose up -d --build
# dashboard: http://127.0.0.1:8000   demo shop: http://127.0.0.1:8100
```

Three services share one SQLite volume: `demo-shop`, `dashboard` and `scheduler` (scrapes every
`SCHEDULE_INTERVAL_MINUTES`). Ports are published as `127.0.0.1:PORT:PORT`, so nothing is
reachable from other machines. The image is `python:3.12-slim` + `libatomic1` (needed by
Playwright's Node driver) + `playwright install --with-deps --only-shell chromium` (headless shell
only, ~1.7 GB image) and runs as an unprivileged user (uid 10001). The compose project is named
`price-monitor`, so `make docker-down` works from any checkout.
Compose pins `DATABASE_PATH=/data/price_monitor.db` for every service (it overrides `.env`), and
the scheduler stores demo links via `DEMO_SHOP_PUBLIC_URL` so they open from the host browser.

Verified on Docker 29.10 (2026-12-03): image builds, both `/healthz` endpoints return 200, and the
scheduler's first cycle writes 80 products / 80 history rows to the shared volume; an extra
`docker compose exec scheduler python -m price_monitor scrape --source demo` in the same bucket
adds 0 rows (idempotent).

## Configuration

All settings are environment variables (or a local `.env`, see [`.env.example`](.env.example)),
loaded with pydantic-settings and validated at start-up.

| Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_PATH` | `data/price_monitor.db` | SQLite file |
| `LOG_LEVEL` | `INFO` | Logging level |
| `USER_AGENT` | `PriceMonitorBot/0.1 (…)` | Sent with every request / browser context |
| `HTTP_TIMEOUT_SECONDS` | `15` | Per-request timeout |
| `HTTP_MAX_RETRIES` | `4` | Attempts per request / page load |
| `RETRY_BACKOFF_BASE_SECONDS` / `RETRY_BACKOFF_MAX_SECONDS` | `1` / `20` | Exponential backoff base and cap (plus jitter) |
| `RESPECT_ROBOTS_TXT` | `true` | Check robots.txt before fetching |
| `BOOKS_BASE_URL` | `https://books.toscrape.com` | Static source |
| `BOOKS_PAGES` | `3` | Catalogue pages to scrape (20 books each) |
| `BOOKS_CONCURRENCY` / `BOOKS_DELAY_SECONDS` | `2` / `1.0` | Max parallel requests / min delay between requests |
| `DEMO_SHOP_URL` | `http://127.0.0.1:8100` | Where the scraper finds the demo shop |
| `DEMO_SHOP_PUBLIC_URL` | unset (= `DEMO_SHOP_URL`) | Base for stored demo product/image links; compose sets `http://127.0.0.1:8100` |
| `DEMO_SHOP_HOST` / `DEMO_SHOP_PORT` | `127.0.0.1` / `8100` | Where `demo-shop` binds |
| `DEMO_SHOP_API_DELAY_MS` | `800` | Artificial API latency (keeps plain HTTP scrapers blind) |
| `DEMO_SHOP_PRICE_BUCKET_SECONDS` | `180` | How often demo prices move |
| `DEMO_DELAY_SECONDS` | `0.5` | Pause before each "Load more" click |
| `BROWSER_TIMEOUT_SECONDS` | `30` | Playwright default timeout |
| `CHROMIUM_EXECUTABLE` | – | Optional path to a system Chromium |
| `HISTORY_BUCKET_MINUTES` | `5` | Width of the idempotency bucket (see below) |
| `ALERT_DROP_THRESHOLD_PCT` | `10` | Alert when a price falls by at least this % |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | – | Telegram is enabled only if **both** are set |
| `GSHEETS_ENABLED` | `false` | Enable Google Sheets export |
| `GSHEETS_CREDENTIALS_FILE` / `GSHEETS_SPREADSHEET_ID` / `GSHEETS_WORKSHEET` | – / – / `prices` | Service-account JSON, target spreadsheet, worksheet |
| `SCHEDULE_INTERVAL_MINUTES` | `10` | Scheduler interval |
| `SCHEDULE_SOURCES` | `all` | `all`, `books` or `demo` |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | `127.0.0.1` / `8000` | Dashboard bind address |

## CLI

```text
python -m price_monitor scrape [--source all|books|demo] [--pages N]   one cycle now
python -m price_monitor serve [--host 127.0.0.1] [--port 8000]         dashboard + API
python -m price_monitor demo-shop [--host 127.0.0.1] [--port 8100]     JS demo shop
python -m price_monitor schedule [--interval 10] [--source all]        run forever
python -m price_monitor export-csv [-o prices.csv] [--kind products|history]
python -m price_monitor export-sheets                                   needs GSHEETS_ENABLED=true
python -m price_monitor init-db | stats
```

Example run:

```text
$ python -m price_monitor scrape
books  success  scraped=60 invalid=0 new_rows=60 changes=0 alerts=0
demo   success  scraped=20 invalid=0 new_rows=20 changes=0 alerts=0
```

### HTTP endpoints

| Endpoint | Description |
| --- | --- |
| `GET /` · `/products` · `/products/{id}` · `/changes` · `/alerts` | Dashboard pages |
| `GET /api/products?q=&source=` | Products with latest price and last change |
| `GET /api/products/{id}/history` | Full price history of one product |
| `GET /api/changes?source=&drops_only=` | Recent price changes (old → new, %) |
| `GET /api/alerts` · `GET /api/runs` · `GET /api/stats` | Alerts, scrape-run stats, KPIs |
| `GET /export.csv?kind=products\|history` | CSV download |
| `GET /healthz` | Liveness + last run time |
| `GET /api/docs` | OpenAPI / Swagger UI |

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
│   ├── storage/db.py          # SQLite schema, idempotent upserts, queries
│   ├── changes.py             # change detection, time buckets
│   ├── alerts.py              # threshold logic, notifier fan-out
│   ├── notifications/         # Telegram (optional)
│   ├── exporters/             # CSV, Google Sheets (optional)
│   ├── pipeline.py            # scrape → validate → store → detect → alert
│   ├── scheduler.py           # APScheduler job
│   ├── cli.py                 # Typer CLI
│   └── web/                   # FastAPI app, Jinja templates, CSS, vendored htmx/Chart.js
├── demo_shop/                 # standalone FastAPI + vanilla-JS shop (scraping target)
├── scripts/
│   ├── seed_demo_history.py   # backfill history with real time-travelled scrape cycles
│   └── screenshots.py         # README screenshots with headless Playwright
├── tests/                     # pytest suite + saved HTML fixtures
├── docs/screenshots/
├── Dockerfile · docker-compose.yml · Makefile · pyproject.toml · uv.lock
└── .env.example
```

## Testing

```bash
make test        # full suite: 111 tests, ~10 s, no internet needed
make test-fast   # skip the Playwright integration tests
make lint        # ruff check + ruff format --check + mypy
```

The suite runs fully offline:

- **Parsing** — saved books.toscrape.com pages in `tests/fixtures/` (plus a hand-made malformed
  page) instead of live requests.
- **HTTP** — `respx` mocks for retries/backoff, 429/5xx handling, robots.txt and Telegram.
- **Demo shop** — API pagination/filtering, "no data in HTML" guarantee, price-drift determinism,
  sale frequency and depth.
- **Storage & pipeline** — same-bucket idempotency, previous-price tracking, alert upsert /
  revert, invalid-record accounting, one failing source not blocking another.
- **Exports** — CSV content/quoting, Google Sheets disabled path (not even imported) and a mocked
  `gspread` client.
- **Web** — every page and API route through FastAPI's `TestClient`, HTMX partial responses.
- **Integration** (`@pytest.mark.integration`) — real headless Chromium against the demo shop
  started on a random loopback port; skipped automatically if Chromium is unavailable.

## Design decisions

**Idempotency rule: one history row per product per time bucket.** History timestamps are
floored to `HISTORY_BUCKET_MINUTES` (epoch-aligned, default 5 min) and `price_history` has
`UNIQUE(product_id, bucket_start)`. Re-running a scrape inside the same bucket (a retried job,
a manual run right after a scheduled one) **updates** that row — last observation wins — instead
of inserting a duplicate. Every row also stores `prev_price` (latest *earlier* bucket), so price
changes are computed once at write time and stay stable across re-runs. Alerts use the same key,
so a re-run refreshes an alert rather than duplicating it, notifications fire only when an alert
is first created, and if a re-scrape shows the drop was reverted, the alert is removed.
I chose "per bucket" over "only on price change" because it keeps a regular time series for
charts (flat lines are information too) while still bounding growth to
`products × runs-per-bucket`.

**Rate limiting & politeness.** A small async `RateLimiter` combines a semaphore (max in-flight
requests) with a shared minimum interval between request *starts*, so `concurrency=2, delay=1s`
never exceeds one new request per second. Sources run sequentially within a cycle — one browser
at a time keeps memory low on small VPSes. robots.txt is honoured (401/403 → disallow all, 404 →
allow all), and the browser skips images/fonts/media.

**Retries.** Only transient failures are retried: transport errors, timeouts, 408/425/429/5xx
(and Playwright timeouts). 4xx such as 404 fail fast. Waits grow exponentially
(`base, 2·base, 4·base …`, capped) plus random jitter, so many workers don't retry in lock-step.
A single failing page is logged and the rest of the source is kept; a source where every page
fails is recorded as a `failed` run without affecting other sources.

**Why Playwright for the demo shop.** The shop's HTML is an empty shell: products are fetched
from `/api/products` after an artificial delay and rendered by JavaScript, with "Load more"
pagination — the same pattern as many modern storefronts. A plain HTTP scraper sees no prices
(this is asserted in the tests), so the scraper drives headless Chromium, waits for the grid to
finish loading, clicks "Load more" until it disappears and reads the rendered cards. (In a real
engagement I'd first check whether the underlying JSON API can be called directly — it's cheaper
— and fall back to a browser when it can't; the demo makes the browser path necessary on purpose.)

**Deterministic price drift.** Demo prices follow a rolling random walk seeded by
`(sku, time bucket)` plus occasional 10–30 % flash sales. Prices change every few minutes yet are
fully reproducible for any timestamp, which makes tests deterministic and lets the seed script
"time-travel" (`?at=<unix ts>`) to build realistic history through the real pipeline.

**Money is `Decimal`.** Prices are parsed into 2-dp `Decimal`s and stored as text in SQLite, so
there is no floating-point drift in comparisons or exports.

**SQLite + WAL.** Zero-ops storage that the dashboard can read while the scheduler writes;
the repository layer is small enough to swap for PostgreSQL if needed.

**Offline dashboard.** Styles are hand-written CSS; htmx and Chart.js are vendored, so the
dashboard works without any CDN.

## Ethics & scope

This project only scrapes **[books.toscrape.com](https://books.toscrape.com)** — a public sandbox
built specifically for scraping practice — and **its own demo shop** running on localhost.
It identifies itself with a descriptive User-Agent, honours robots.txt, rate-limits itself and
retries with backoff. When adapting it to real sites, check their terms of service and robots.txt,
prefer official APIs, keep request rates low and don't collect personal data.

## License

[MIT](LICENSE)

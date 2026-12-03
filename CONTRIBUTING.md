# Contributing

Thanks for your interest in improving Price Monitor.

## Development setup

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/hanphanr1/price-monitor.git
cd price-monitor
make install          # creates .venv, installs deps, and installs Chromium for Playwright
cp .env.example .env  # optional; every setting has a safe default
```

Useful commands:

```bash
make test        # full pytest suite (offline)
make test-fast   # unit tests only (skips Playwright)
make lint        # ruff check + ruff format --check + mypy
make format      # auto-format and apply safe ruff fixes
make demo-shop   # JS demo shop on http://127.0.0.1:8100
make serve       # dashboard on http://127.0.0.1:8000
make scrape      # one scrape cycle (start the demo shop first for the JS source)
```

Docker Compose is also supported: `make docker-up` / `make docker-down`. Published ports are bound to `127.0.0.1` only.

## Pull requests

- Keep changes focused and add or update tests when behaviour changes.
- Use [conventional commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `test:`, `chore:`, …).
- Run `make lint` and `make test` locally before opening a PR. CI runs the same checks on Python 3.11 and 3.12, plus the Playwright integration tests on 3.12.
- Do not commit `.env` files, databases, credentials, or other secrets. `.env.example` is the only env template that belongs in git.

## Scope and safety

- The scrapers may only target [books.toscrape.com](https://books.toscrape.com) and the demo shop in this repository. Do not add other live sites.
- Servers must bind to `127.0.0.1` by default. In Compose, publish ports as `127.0.0.1:PORT:PORT`.

By contributing, you agree that your work is licensed under the [MIT License](LICENSE).

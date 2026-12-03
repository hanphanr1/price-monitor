# Price Monitor - developer shortcuts. Every server binds to 127.0.0.1 by default.
UV      ?= uv
RUN     := $(UV) run
SOURCE  ?= all

.DEFAULT_GOAL := help
.PHONY: help install browsers test test-fast lint format typecheck scrape serve demo-shop \
        schedule seed screenshots export-csv docker-build docker-up docker-down clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

install: ## Create .venv with all deps (incl. dev) and install Chromium for Playwright
	$(UV) sync
	$(RUN) playwright install chromium

browsers: ## (Re)install the Playwright Chromium build only
	$(RUN) playwright install chromium

test: ## Run the full test suite (Playwright integration tests skip if Chromium is missing)
	$(RUN) pytest

test-fast: ## Run unit tests only (no browser)
	$(RUN) pytest -m "not integration"

lint: ## Ruff lint + format check + mypy
	$(RUN) ruff check .
	$(RUN) ruff format --check .
	$(RUN) mypy src demo_shop

format: ## Auto-format and fix lint issues
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

scrape: ## One scrape cycle now (SOURCE=all|books|demo; demo needs `make demo-shop` running)
	$(RUN) python -m price_monitor scrape --source $(SOURCE)

serve: ## Dashboard on http://127.0.0.1:8000
	$(RUN) python -m price_monitor serve

demo-shop: ## JS demo shop on http://127.0.0.1:8100
	$(RUN) python -m price_monitor demo-shop

schedule: ## Scrape every SCHEDULE_INTERVAL_MINUTES until Ctrl+C
	$(RUN) python -m price_monitor schedule --source $(SOURCE)

seed: ## Reset the DB and backfill ~8h of demo history via real (time-travelled) scrapes
	$(RUN) python scripts/seed_demo_history.py --reset

screenshots: ## Capture docs/screenshots/*.png (run `make seed` first)
	$(RUN) python scripts/screenshots.py

export-csv: ## Write exports/prices.csv
	$(RUN) python -m price_monitor export-csv --output exports/prices.csv

docker-build: ## Build the Docker image
	docker build -t price-monitor:latest .

docker-up: ## Start demo-shop + dashboard + scheduler (ports bound to 127.0.0.1)
	docker compose up -d --build

docker-down: ## Stop the compose stack
	docker compose down

clean: ## Remove caches (keeps data/)
	rm -rf .pytest_cache .ruff_cache .mypy_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from price_monitor.config import Settings
from price_monitor.models import ProductSnapshot
from price_monitor.storage import Database

FIXTURES = Path(__file__).parent / "fixtures"

_ENV_VARS = (
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GSHEETS_ENABLED",
    "GSHEETS_CREDENTIALS_FILE",
    "GSHEETS_SPREADSHEET_ID",
    "ALERT_DROP_THRESHOLD_PCT",
    "DATABASE_PATH",
    "BOOKS_BASE_URL",
    "DEMO_SHOP_URL",
    "DEMO_SHOP_PUBLIC_URL",
)


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never let the developer's real environment leak into tests."""
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_path=tmp_path / "test.db",
        books_delay_seconds=0,
        demo_delay_seconds=0,
        retry_backoff_base_seconds=0,
        retry_backoff_max_seconds=0,
        http_max_retries=3,
        alert_drop_threshold_pct=10,
        history_bucket_minutes=5,
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.database_path)
    database.init_schema()
    return database


@pytest.fixture
def fixture_html() -> Callable[[str], str]:
    return lambda name: (FIXTURES / name).read_text(encoding="utf-8")


T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def make_snapshot() -> Callable[..., ProductSnapshot]:
    def factory(**overrides: Any) -> ProductSnapshot:
        data: dict[str, Any] = {
            "source": "demo",
            "external_id": "SKU-1",
            "title": "Test Widget",
            "url": "http://127.0.0.1:8100/product/SKU-1",
            "price": Decimal("100.00"),
            "currency": "USD",
            "in_stock": True,
            "scraped_at": T0,
        }
        data.update(overrides)
        return ProductSnapshot(**data)

    return factory

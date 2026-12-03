from __future__ import annotations

import csv
import io
import sys
import types
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from price_monitor.changes import bucket_start
from price_monitor.config import Settings
from price_monitor.exporters import (
    HISTORY_COLUMNS,
    PRODUCT_COLUMNS,
    export_history_csv,
    export_products_csv,
    export_to_google_sheets,
)
from price_monitor.models import ProductSnapshot
from price_monitor.storage import Database
from tests.conftest import T0


@pytest.fixture
def populated(db: Database, make_snapshot: Callable[..., ProductSnapshot]) -> Database:
    later = T0 + timedelta(minutes=5)
    db.record_snapshot(make_snapshot(), bucket=bucket_start(T0, 5))
    db.record_snapshot(
        make_snapshot(price="88.00", scraped_at=later), bucket=bucket_start(later, 5)
    )
    db.record_snapshot(
        make_snapshot(
            source="books",
            external_id="b_1",
            title='Book, "quoted"',
            currency="GBP",
            price="12.34",
            url="https://books.toscrape.com/catalogue/b_1/index.html",
        ),
        bucket=bucket_start(T0, 5),
    )
    return db


def test_products_csv_content(populated: Database) -> None:
    buffer = io.StringIO()
    assert export_products_csv(populated, buffer) == 2
    rows = list(csv.DictReader(io.StringIO(buffer.getvalue())))
    assert list(rows[0]) == PRODUCT_COLUMNS
    by_id = {r["external_id"]: r for r in rows}
    assert by_id["SKU-1"]["current_price"] == "88.00"
    assert by_id["SKU-1"]["previous_price"] == "100.00"
    assert by_id["SKU-1"]["change_pct"] == "-12.00"
    assert by_id["b_1"]["title"] == 'Book, "quoted"'  # proper CSV quoting round-trips
    assert by_id["b_1"]["previous_price"] == ""


def test_history_csv_has_one_row_per_observation(populated: Database) -> None:
    buffer = io.StringIO()
    assert export_history_csv(populated, buffer) == 3
    rows = list(csv.reader(io.StringIO(buffer.getvalue())))
    assert rows[0] == HISTORY_COLUMNS
    assert len(rows) == 4


def test_gsheets_disabled_is_a_noop(populated: Database, settings: Settings) -> None:
    sys.modules.pop("gspread", None)
    assert settings.gsheets_enabled is False
    assert export_to_google_sheets(populated, settings) is None
    assert "gspread" not in sys.modules  # not even imported


def test_gsheets_enabled_requires_configuration(populated: Database, settings: Settings) -> None:
    enabled = settings.model_copy(update={"gsheets_enabled": True})
    with pytest.raises(ValueError, match="GSHEETS_CREDENTIALS_FILE"):
        export_to_google_sheets(populated, enabled)


def test_gsheets_enabled_writes_rows_with_mocked_client(
    populated: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    worksheet = MagicMock(title="prices")
    spreadsheet = MagicMock()
    spreadsheet.worksheet.return_value = worksheet
    client = MagicMock()
    client.open_by_key.return_value = spreadsheet
    fake: Any = types.ModuleType("gspread")
    fake.service_account = MagicMock(return_value=client)
    fake.WorksheetNotFound = type("WorksheetNotFound", (Exception,), {})
    monkeypatch.setitem(sys.modules, "gspread", fake)

    enabled = settings.model_copy(
        update={
            "gsheets_enabled": True,
            "gsheets_credentials_file": tmp_path / "sa.json",
            "gsheets_spreadsheet_id": "sheet-123",
        }
    )
    assert export_to_google_sheets(populated, enabled) == 2
    client.open_by_key.assert_called_once_with("sheet-123")
    worksheet.clear.assert_called_once()
    values = worksheet.update.call_args.args[0]
    assert values[0] == PRODUCT_COLUMNS
    assert len(values) == 3


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r"])
def test_csv_neutralizes_text_cells_and_preserves_numeric_cells(
    populated: Database, prefix: str
) -> None:
    value = prefix + "1+1"
    # Existing databases can contain leading controls that current snapshots would strip.
    with populated.connect() as conn:
        conn.execute(
            "UPDATE products SET external_id=?, title=?, category=? WHERE external_id='SKU-1'",
            (value, value, value),
        )

    for writer in (export_products_csv, export_history_csv):
        buffer = io.StringIO(newline="")
        writer(populated, buffer)
        rows = list(csv.DictReader(io.StringIO(buffer.getvalue(), newline="")))
        row = next(r for r in rows if r["source"] == "demo" and r["change_pct"])
        assert row["title"] == row["external_id"] == "'" + value
        assert row["change_pct"] == "-12.00"
        if writer is export_products_csv:
            assert row["category"] == "'" + value
        else:
            assert row["change_abs"] == "-12.00"

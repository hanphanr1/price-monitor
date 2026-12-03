"""Optional Google Sheets export.

Disabled unless ``GSHEETS_ENABLED=true``. ``gspread`` is imported lazily, so this module is safe to
import (and the rest of the app works) without the optional dependency or any credentials.
Install with ``uv sync --extra sheets``.
"""

from __future__ import annotations

import logging

from price_monitor.config import Settings
from price_monitor.exporters.csv_export import PRODUCT_COLUMNS, product_rows
from price_monitor.storage import Database

logger = logging.getLogger(__name__)


def export_to_google_sheets(db: Database, settings: Settings) -> int | None:
    """Replace the configured worksheet with the current product table.

    Returns the number of data rows written, or ``None`` when the export is disabled.
    """
    if not settings.gsheets_enabled:
        logger.debug("Google Sheets export disabled (GSHEETS_ENABLED=false)")
        return None
    if not settings.gsheets_credentials_file or not settings.gsheets_spreadsheet_id:
        raise ValueError(
            "GSHEETS_ENABLED=true requires GSHEETS_CREDENTIALS_FILE and GSHEETS_SPREADSHEET_ID"
        )
    try:
        import gspread  # noqa: PLC0415 - optional dependency, imported only when enabled
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise RuntimeError("gspread is not installed; run `uv sync --extra sheets`") from exc

    client = gspread.service_account(filename=str(settings.gsheets_credentials_file))
    spreadsheet = client.open_by_key(settings.gsheets_spreadsheet_id)
    rows = product_rows(db)
    try:
        worksheet = spreadsheet.worksheet(settings.gsheets_worksheet)
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(
            title=settings.gsheets_worksheet, rows=len(rows) + 1, cols=len(PRODUCT_COLUMNS)
        )
    worksheet.clear()
    worksheet.update([PRODUCT_COLUMNS, *rows], "A1")
    logger.info("exported %d rows to Google Sheets worksheet %r", len(rows), worksheet.title)
    return len(rows)

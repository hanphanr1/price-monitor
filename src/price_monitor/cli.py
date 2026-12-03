"""Command-line interface: ``python -m price_monitor --help``."""

from __future__ import annotations

import asyncio
import sys
from contextlib import suppress
from enum import StrEnum
from pathlib import Path
from stat import S_IMODE, S_ISGID, S_ISREG
from tempfile import TemporaryDirectory
from typing import Annotated

import typer

from price_monitor.config import Settings, get_settings
from price_monitor.logging_setup import setup_logging

app = typer.Typer(
    help="Multi-source price monitor: scrape, store, alert, export and visualise prices.",
    no_args_is_help=True,
    add_completion=False,
)


class Source(StrEnum):
    all = "all"
    books = "books"
    demo = "demo"


class ExportKind(StrEnum):
    products = "products"
    history = "history"


def _settings() -> Settings:
    settings = get_settings()
    setup_logging(settings.log_level)
    return settings


@app.command()
def scrape(
    source: Annotated[Source, typer.Option("--source", "-s", help="Which source(s) to scrape.")] = (
        Source.all
    ),
    pages: Annotated[
        int | None, typer.Option(help="Override BOOKS_PAGES (catalogue pages to scrape).")
    ] = None,
) -> None:
    """Run one scrape cycle now and store the results."""
    from price_monitor.pipeline import run_cycle

    settings = _settings()
    if pages is not None:
        settings = settings.model_copy(update={"books_pages": pages})
    summaries = asyncio.run(run_cycle(settings, source.value))
    for s in summaries:
        colour = typer.colors.GREEN if s.status == "success" else typer.colors.RED
        typer.secho(
            f"{s.source:<6} {s.status:<8} scraped={s.items_scraped} invalid={s.items_invalid} "
            f"new_rows={s.history_rows_written} changes={s.price_changes} alerts={s.alerts}"
            + (f" error={s.error}" if s.error else ""),
            fg=colour,
        )
    if any(s.status == "failed" for s in summaries):
        raise typer.Exit(code=1)


@app.command()
def serve(
    host: Annotated[str | None, typer.Option(help="Bind address (default 127.0.0.1).")] = None,
    port: Annotated[int | None, typer.Option(help="Port (default 8000).")] = None,
    reload: Annotated[bool, typer.Option(help="Auto-reload on code changes.")] = False,
) -> None:
    """Start the dashboard + JSON API."""
    import uvicorn

    settings = _settings()
    uvicorn.run(
        "price_monitor.web.app:app_factory",
        factory=True,
        host=host or settings.dashboard_host,
        port=port or settings.dashboard_port,
        reload=reload,
        log_level=settings.log_level.lower(),
    )


@app.command("demo-shop")
def demo_shop(
    host: Annotated[str | None, typer.Option(help="Bind address (default 127.0.0.1).")] = None,
    port: Annotated[int | None, typer.Option(help="Port (default 8100).")] = None,
) -> None:
    """Start the self-hosted JavaScript demo shop (the dynamic scraping target)."""
    import uvicorn

    from demo_shop.app import create_app

    settings = _settings()
    shop = create_app(
        api_delay_ms=settings.demo_shop_api_delay_ms,
        bucket_seconds=settings.demo_shop_price_bucket_seconds,
    )
    uvicorn.run(
        shop,
        host=host or settings.demo_shop_host,
        port=port or settings.demo_shop_port,
        log_level=settings.log_level.lower(),
    )


@app.command()
def schedule(
    interval: Annotated[
        int | None, typer.Option(help="Minutes between cycles (SCHEDULE_INTERVAL_MINUTES).")
    ] = None,
    source: Annotated[Source | None, typer.Option("--source", "-s")] = None,
) -> None:
    """Run scrape cycles forever on a fixed interval (Ctrl+C to stop)."""
    from price_monitor.scheduler import build_scheduler

    settings = _settings()
    if interval is not None:
        settings = settings.model_copy(update={"schedule_interval_minutes": interval})
    scheduler = build_scheduler(settings, source.value if source else None)
    typer.echo(
        f"Scheduling '{source.value if source else settings.schedule_sources}' every "
        f"{settings.schedule_interval_minutes} min. Press Ctrl+C to stop."
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):  # pragma: no cover - interactive
        typer.echo("Scheduler stopped.")


@app.command("export-csv")
def export_csv(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="File to write; '-' or omitted = stdout.")
    ] = None,
    kind: Annotated[ExportKind, typer.Option(help="products (latest) or history (all rows).")] = (
        ExportKind.products
    ),
) -> None:
    """Export prices to CSV."""
    from price_monitor.exporters import export_history_csv, export_products_csv
    from price_monitor.storage import Database

    settings = _settings()
    db = Database(settings.database_path)
    destination = None
    existing_mode = None
    if output is not None and str(output) != "-":
        # Inspect the original path before resolve() can turn descriptor links into pipe:[N].
        with suppress(FileNotFoundError):
            existing_mode = output.stat().st_mode
        if existing_mode is not None and not S_ISREG(existing_mode):
            raise typer.BadParameter(
                "CSV output must be a regular file. Use '-' for stdout.", param_hint="--output"
            )
        destination = output.resolve()
        protected = {
            Path(f"{path}{suffix}").resolve()
            for path in (db.path, db.path.resolve())
            for suffix in ("", "-wal", "-shm")
        }
        if destination in protected:
            raise typer.BadParameter(
                "CSV output cannot overwrite the database or its sidecar files.",
                param_hint="--output",
            )

    db.init_schema()
    writer = export_history_csv if kind is ExportKind.history else export_products_csv
    if destination is None:
        writer(db, sys.stdout)
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    # Keep the staging file private until it is ready and inherit a shared directory's group.
    with TemporaryDirectory(dir=destination.parent) as directory:
        staging_dir = Path(directory)
        staging_dir.chmod(0o700 | (staging_dir.stat().st_mode & S_ISGID))
        temp_path = staging_dir / "export.csv"
        with temp_path.open("x", newline="", encoding="utf-8") as fh:
            count = writer(db, fh)
        temp_path.chmod(0o644 if existing_mode is None else S_IMODE(existing_mode))
        temp_path.replace(destination)
    typer.secho(f"Wrote {count} rows to {output}", fg=typer.colors.GREEN, err=True)


@app.command("export-sheets")
def export_sheets() -> None:
    """Push the product table to Google Sheets (requires GSHEETS_ENABLED=true)."""
    from price_monitor.exporters import export_to_google_sheets
    from price_monitor.storage import Database

    settings = _settings()
    result = export_to_google_sheets(Database(settings.database_path), settings)
    if result is None:
        typer.echo("Google Sheets export is disabled (set GSHEETS_ENABLED=true to enable).")
    else:
        typer.secho(f"Exported {result} rows to Google Sheets.", fg=typer.colors.GREEN)


@app.command("init-db")
def init_db() -> None:
    """Create the SQLite schema (idempotent)."""
    from price_monitor.storage import Database

    settings = _settings()
    Database(settings.database_path).init_schema()
    typer.echo(f"Database ready at {settings.database_path}")


@app.command()
def stats() -> None:
    """Print a short summary of what is stored."""
    from price_monitor.storage import Database

    settings = _settings()
    db = Database(settings.database_path)
    db.init_schema()
    data = db.stats()
    last = data.pop("last_run")
    for key, value in data.items():
        typer.echo(f"{key:<14} {value}")
    if last:
        typer.echo(
            f"{'last_run':<14} #{last['id']} {last['source']} {last['status']} "
            f"at {last['finished_at']}"
        )


if __name__ == "__main__":  # pragma: no cover
    app()

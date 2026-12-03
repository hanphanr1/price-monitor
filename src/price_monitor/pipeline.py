"""Orchestrates one scrape cycle: scrape -> validate -> store -> detect changes -> alert."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from price_monitor.alerts import AlertMessage, AlertService
from price_monitor.changes import bucket_start
from price_monitor.config import Settings
from price_monitor.models import RunSummary, ScrapeResult, utcnow
from price_monitor.notifications import build_notifiers
from price_monitor.scrapers import Scraper, build_scrapers
from price_monitor.storage import Database

logger = logging.getLogger(__name__)


def process_result(
    db: Database,
    result: ScrapeResult,
    *,
    run_id: int,
    settings: Settings,
    alert_service: AlertService,
) -> RunSummary:
    """Persist a scrape result and raise alerts. Safe to call repeatedly (idempotent per bucket)."""
    summary = RunSummary(
        run_id=run_id,
        source=result.source,
        status="running",
        started_at=utcnow(),
        items_scraped=len(result.snapshots),
        items_invalid=result.invalid,
    )
    for snapshot in result.snapshots:
        bucket = bucket_start(snapshot.scraped_at, settings.history_bucket_minutes)
        obs = db.record_snapshot(snapshot, bucket=bucket, run_id=run_id)
        if obs.created:
            summary.history_rows_written += 1
        change = obs.change
        if change is not None and change.change_abs != 0:
            summary.price_changes += 1
        if alert_service.should_alert(change):
            assert change is not None
            alert_id, created = db.upsert_alert(
                product_id=obs.product_id,
                bucket=bucket,
                change=change,
                threshold_pct=alert_service.threshold_pct,
                created_at=snapshot.scraped_at,
                run_id=run_id,
            )
            summary.alerts += 1
            if created:  # notify once per (product, bucket), not on every re-run
                message = AlertMessage(
                    title=snapshot.title,
                    source=snapshot.source,
                    url=snapshot.url,
                    currency=snapshot.currency,
                    change=change,
                    threshold_pct=alert_service.threshold_pct,
                )
                if alert_service.notify(message):
                    db.mark_alert_notified(alert_id)
        else:
            # A re-scrape in the same bucket may have reverted the drop - keep alerts consistent.
            db.delete_alert(obs.product_id, bucket)
    return summary


async def run_scraper(
    db: Database, scraper: Scraper, *, settings: Settings, alert_service: AlertService
) -> RunSummary:
    """Run one scraper and record its run statistics. Never raises: failures are recorded."""
    started = utcnow()
    run_id = db.start_run(scraper.source, started)
    try:
        result = await scraper.scrape()
        summary = process_result(
            db, result, run_id=run_id, settings=settings, alert_service=alert_service
        )
        summary.status = "success" if result.snapshots else "empty"
    except Exception as exc:  # noqa: BLE001 - one failing source must not stop the others
        logger.exception("[%s] scrape failed", scraper.source)
        summary = RunSummary(
            run_id=run_id,
            source=scraper.source,
            status="failed",
            started_at=started,
            error=f"{type(exc).__name__}: {exc}"[:500],
        )
    summary.started_at = started
    summary.finished_at = utcnow()
    db.finish_run(summary)
    logger.info(
        "[%s] run #%d %s: %d scraped, %d invalid, %d new history rows, %d changes, %d alerts",
        summary.source,
        run_id,
        summary.status,
        summary.items_scraped,
        summary.items_invalid,
        summary.history_rows_written,
        summary.price_changes,
        summary.alerts,
    )
    return summary


async def run_cycle(
    settings: Settings,
    source: str = "all",
    *,
    db: Database | None = None,
    scrapers: Sequence[Scraper] | None = None,
    alert_service: AlertService | None = None,
) -> list[RunSummary]:
    """Run every selected scraper sequentially (keeps memory low: one browser at a time)."""
    db = db or Database(settings.database_path)
    db.init_schema()
    alert_service = alert_service or AlertService(
        settings.alert_drop_threshold_pct, build_notifiers(settings)
    )
    selected = list(scrapers) if scrapers is not None else build_scrapers(settings, source)
    return [
        await run_scraper(db, s, settings=settings, alert_service=alert_service) for s in selected
    ]

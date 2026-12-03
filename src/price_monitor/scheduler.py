"""APScheduler wiring: run a scrape cycle every ``SCHEDULE_INTERVAL_MINUTES``."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from price_monitor.config import Settings
from price_monitor.pipeline import run_cycle

logger = logging.getLogger(__name__)

JOB_ID = "scrape-cycle"


def scrape_job(settings: Settings, source: str) -> None:
    """Synchronous job wrapper; each cycle gets a fresh event loop."""
    summaries = asyncio.run(run_cycle(settings, source))
    failed = [s.source for s in summaries if s.status == "failed"]
    if failed:
        logger.error("cycle finished with failed sources: %s", ", ".join(failed))


def build_scheduler(settings: Settings, source: str | None = None) -> BlockingScheduler:
    """Create (but do not start) a scheduler with the scrape job registered.

    ``max_instances=1`` + ``coalesce=True`` guarantee cycles never overlap and missed runs are
    collapsed into one, so a slow cycle cannot snowball into a pile of concurrent browsers.
    """
    scheduler = BlockingScheduler(timezone=UTC)
    scheduler.add_job(
        scrape_job,
        trigger=IntervalTrigger(minutes=settings.schedule_interval_minutes),
        args=[settings, source or settings.schedule_sources],
        id=JOB_ID,
        name="price scrape cycle",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
        next_run_time=datetime.now(UTC),  # run immediately on start, then every N minutes
        replace_existing=True,
    )
    return scheduler

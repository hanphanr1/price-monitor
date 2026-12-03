"""Common scraper interface."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from typing import Any, ClassVar

from pydantic import ValidationError

from price_monitor.config import Settings
from price_monitor.models import ProductSnapshot, ScrapeResult

logger = logging.getLogger(__name__)


class Scraper(ABC):
    """Base class for all sources.

    Subclasses implement :meth:`fetch_raw`, which yields *unvalidated* dicts. The base class turns
    them into :class:`ProductSnapshot` objects, logging and counting (never raising on) records
    that fail validation, so one malformed product cannot break a whole scrape.
    """

    source: ClassVar[str]

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @abstractmethod
    async def fetch_raw(self) -> list[dict[str, Any]]:
        """Download the source and return raw product records."""

    async def scrape(self) -> ScrapeResult:
        raw = await self.fetch_raw()
        result = self.validate(raw)
        logger.info(
            "[%s] scraped %d valid / %d invalid records",
            self.source,
            len(result.snapshots),
            result.invalid,
        )
        return result

    def validate(self, records: Iterable[Mapping[str, Any]]) -> ScrapeResult:
        snapshots: list[ProductSnapshot] = []
        seen: set[str] = set()
        invalid = 0
        for record in records:
            try:
                snapshot = ProductSnapshot.model_validate({"source": self.source, **record})
            except ValidationError as exc:
                invalid += 1
                fields = ", ".join(".".join(map(str, e["loc"])) for e in exc.errors())
                logger.warning(
                    "[%s] skipping invalid record %r (bad fields: %s)",
                    self.source,
                    record.get("external_id") or record.get("title") or "?",
                    fields,
                )
                continue
            if snapshot.external_id in seen:  # duplicates across pages are not errors
                logger.debug("[%s] duplicate %s ignored", self.source, snapshot.external_id)
                continue
            seen.add(snapshot.external_id)
            snapshots.append(snapshot)
        return ScrapeResult(source=self.source, snapshots=snapshots, invalid=invalid)

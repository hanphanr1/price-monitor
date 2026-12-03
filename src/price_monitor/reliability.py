"""Politeness and resilience helpers: rate limiting, retries with backoff + jitter, robots.txt."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TypeVar
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


def is_retryable_status(status: int) -> bool:
    """Return whether an HTTP status represents a transient failure."""
    return status in (408, 425, 429) or 500 <= status <= 599


class RetryableHTTPError(Exception):
    """Raised for HTTP responses that are worth retrying (429/5xx...)."""

    def __init__(self, response: httpx.Response) -> None:
        super().__init__(f"HTTP {response.status_code} for {response.request.url}")
        self.response = response


class RateLimiter:
    """Async limiter enforcing a max concurrency *and* a minimum delay between request starts.

    The delay is shared by all tasks using the limiter, so ``concurrency=2, delay=1.0`` means at
    most two requests in flight and never more than one new request per second.
    """

    def __init__(
        self,
        concurrency: int = 1,
        min_delay: float = 0.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        self._semaphore = asyncio.Semaphore(concurrency)
        self._min_delay = max(0.0, min_delay)
        self._clock = clock
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def __aenter__(self) -> RateLimiter:
        await self._semaphore.acquire()
        try:
            async with self._lock:
                now = self._clock()
                wait = self._next_allowed - now
                if wait > 0:
                    await asyncio.sleep(wait)
                    now = self._clock()
                self._next_allowed = now + self._min_delay
        except BaseException:
            self._semaphore.release()
            raise
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._semaphore.release()


DEFAULT_RETRY_ON: tuple[type[BaseException], ...] = (RetryableHTTPError, httpx.TransportError)


def _log_retry(state: RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    sleep = state.next_action.sleep if state.next_action else 0
    logger.warning("attempt %d failed (%s); retrying in %.2fs", state.attempt_number, exc, sleep)


async def with_retries(
    func: Callable[[], Awaitable[T]],
    *,
    attempts: int = 4,
    backoff_base: float = 1.0,
    backoff_max: float = 20.0,
    retry_on: tuple[type[BaseException], ...] = DEFAULT_RETRY_ON,
) -> T:
    """Run ``func`` retrying transient failures with exponential backoff plus random jitter.

    Waits roughly ``base, 2*base, 4*base ...`` (capped at ``backoff_max``) plus up to ``base``
    seconds of jitter, so many clients don't retry in lock-step.
    """
    retrying = AsyncRetrying(
        stop=stop_after_attempt(attempts),
        wait=wait_exponential_jitter(multiplier=backoff_base, max=backoff_max, jitter=backoff_base),
        retry=retry_if_exception_type(retry_on),
        before_sleep=_log_retry,
        reraise=True,
    )
    async for attempt in retrying:
        with attempt:
            return await func()
    raise AssertionError("unreachable")  # pragma: no cover


async def fetch_text(
    client: httpx.AsyncClient,
    url: str,
    *,
    limiter: RateLimiter | None = None,
    attempts: int = 4,
    backoff_base: float = 1.0,
    backoff_max: float = 20.0,
) -> str:
    """GET ``url`` politely (rate limited) with retries; raise for non-retryable 4xx."""

    async def _once() -> str:
        if limiter is None:
            response = await client.get(url)
        else:
            async with limiter:
                response = await client.get(url)
        if is_retryable_status(response.status_code):
            raise RetryableHTTPError(response)
        response.raise_for_status()
        return response.text

    return await with_retries(
        _once, attempts=attempts, backoff_base=backoff_base, backoff_max=backoff_max
    )


class RobotsPolicy:
    """Caches one robots.txt per origin. Missing robots.txt (4xx) means everything is allowed."""

    def __init__(self, client: httpx.AsyncClient, user_agent: str, *, enabled: bool = True) -> None:
        self._client = client
        self._user_agent = user_agent
        self._enabled = enabled
        self._parsers: dict[str, RobotFileParser] = {}

    async def allowed(self, url: str) -> bool:
        if not self._enabled:
            return True
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        parser = self._parsers.get(origin)
        if parser is None:
            parser = await self._load(origin)
            self._parsers[origin] = parser
        return parser.can_fetch(self._user_agent, url)

    async def _load(self, origin: str) -> RobotFileParser:
        parser = RobotFileParser()
        robots_url = urljoin(origin + "/", "robots.txt")
        try:
            response = await self._client.get(robots_url)
        except httpx.HTTPError as exc:
            logger.info("robots.txt unavailable for %s (%s); assuming allowed", origin, exc)
            parser.parse([])
            return parser
        if response.status_code in (401, 403):
            parser.disallow_all = True  # type: ignore[attr-defined]  # same convention as urllib.robotparser.read()
        elif response.status_code >= 400:
            parser.parse([])  # no robots.txt -> no restrictions
        else:
            parser.parse(response.text.splitlines())
        return parser

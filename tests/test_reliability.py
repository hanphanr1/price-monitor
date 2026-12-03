from __future__ import annotations

import asyncio
import itertools
import time

import httpx
import pytest
import respx

from price_monitor.reliability import RateLimiter, RetryableHTTPError, fetch_text, with_retries

URL = "https://books.toscrape.com/catalogue/page-1.html"


@respx.mock
async def test_fetch_text_retries_transient_errors_then_succeeds() -> None:
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectError("boom"),
            httpx.Response(200, text="ok"),
        ]
    )
    async with httpx.AsyncClient() as client:
        text = await fetch_text(client, URL, attempts=4, backoff_base=0, backoff_max=0)
    assert text == "ok"
    assert route.call_count == 3


@pytest.mark.parametrize("status", [408, 425, 429, 501, 599])
@respx.mock
async def test_fetch_text_gives_up_after_max_attempts(status: int) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(status))
    async with httpx.AsyncClient() as client:
        with pytest.raises(RetryableHTTPError):
            await fetch_text(client, URL, attempts=3, backoff_base=0, backoff_max=0)
    assert route.call_count == 3


@respx.mock
async def test_fetch_text_does_not_retry_client_errors() -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(404))
    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.HTTPStatusError):
            await fetch_text(client, URL, attempts=5, backoff_base=0, backoff_max=0)
    assert route.call_count == 1


async def test_with_retries_backs_off_exponentially(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    calls = 0

    async def flaky() -> str:
        nonlocal calls
        calls += 1
        if calls < 4:
            raise httpx.ReadTimeout("slow")
        return "done"

    assert await with_retries(flaky, attempts=5, backoff_base=1, backoff_max=100) == "done"
    assert len(sleeps) == 3
    # exponential base (1, 2, 4) plus up to 1s of jitter each
    for wait, base in zip(sleeps, (1, 2, 4), strict=True):
        assert base <= wait <= base + 1


async def test_rate_limiter_spaces_requests_and_caps_concurrency() -> None:
    limiter = RateLimiter(concurrency=2, min_delay=0.05)
    starts: list[float] = []
    active = 0
    peak = 0

    async def task() -> None:
        nonlocal active, peak
        async with limiter:
            starts.append(time.monotonic())
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1

    await asyncio.gather(*(task() for _ in range(4)))
    gaps = [b - a for a, b in itertools.pairwise(starts)]
    assert peak <= 2
    assert all(gap >= 0.045 for gap in gaps)


def test_rate_limiter_validates_concurrency() -> None:
    with pytest.raises(ValueError, match="concurrency"):
        RateLimiter(concurrency=0)

"""Helpers for scripts: start a uvicorn app in a background thread if nothing is listening."""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterator
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI


def is_up(url: str) -> bool:
    try:
        return httpx.get(url.rstrip("/") + "/healthz", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@contextlib.contextmanager
def ensure_server(url: str, app: FastAPI, *, name: str) -> Iterator[None]:
    """Reuse a server already running at ``url`` or start ``app`` there (loopback only)."""
    if is_up(url):
        print(f"[{name}] using running server at {url}")
        yield
        return
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    if host not in {"127.0.0.1", "localhost"}:
        raise SystemExit(f"[{name}] refusing to start a server on non-loopback host {host!r}")
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=parts.port or 80, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        raise SystemExit(f"[{name}] failed to start on {url}")
    print(f"[{name}] started temporary server at {url}")
    try:
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        print(f"[{name}] stopped")

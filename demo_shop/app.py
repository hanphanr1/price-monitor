"""FastAPI app for the JS-rendered demo shop.

Run it with ``python -m price_monitor demo-shop`` (binds 127.0.0.1:8100 by default).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import FiniteFloat

from demo_shop.catalog import (
    CATALOG,
    CATALOG_BY_SKU,
    CATEGORIES,
    now_bucket,
    product_payload,
)

STATIC_DIR = Path(__file__).parent / "static"
PriceTimestamp = Annotated[
    FiniteFloat | None, Query(description="Unix timestamp to price at (time travel for demos)")
]


def create_app(*, api_delay_ms: int | None = None, bucket_seconds: int | None = None) -> FastAPI:
    """Build the shop. ``api_delay_ms`` simulates a slow backend so plain HTTP sees no prices."""
    delay_ms = (
        api_delay_ms
        if api_delay_ms is not None
        else int(os.environ.get("DEMO_SHOP_API_DELAY_MS", "800"))
    )
    bucket_s = (
        bucket_seconds
        if bucket_seconds is not None
        else int(os.environ.get("DEMO_SHOP_PRICE_BUCKET_SECONDS", "180"))
    )

    app = FastAPI(title="Gadget Outlet (demo shop)", docs_url="/api/docs", redoc_url=None)
    app.state.api_delay_ms = delay_ms
    app.state.bucket_seconds = bucket_s
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    async def _slow_backend() -> None:
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000)

    # ---------------------------------------------------------------- HTML shells (no data!)
    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html")

    @app.get("/product/{sku}", include_in_schema=False)
    async def product_page(sku: str) -> FileResponse:
        if sku not in CATALOG_BY_SKU:
            raise HTTPException(404, "unknown product")
        return FileResponse(STATIC_DIR / "product.html", media_type="text/html")

    @app.get("/robots.txt", include_in_schema=False)
    async def robots() -> PlainTextResponse:
        return PlainTextResponse("User-agent: *\nAllow: /\n")

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # ---------------------------------------------------------------- JSON API
    @app.get("/api/categories")
    async def categories() -> list[str]:
        return list(CATEGORIES)

    @app.get("/api/products")
    async def list_products(
        page: Annotated[int, Query(ge=1)] = 1,
        per_page: Annotated[int, Query(ge=1, le=50)] = 8,
        category: str | None = None,
        at: PriceTimestamp = None,
    ) -> JSONResponse:
        await _slow_backend()
        bucket = now_bucket(bucket_s, at)
        items = [i for i in CATALOG if not category or i.category == category]
        start = (page - 1) * per_page
        chunk = items[start : start + per_page]
        return JSONResponse(
            {
                "items": [product_payload(i, bucket) for i in chunk],
                "page": page,
                "per_page": per_page,
                "total": len(items),
                "has_more": start + per_page < len(items),
                "price_bucket": bucket,
                "bucket_seconds": bucket_s,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/products/{sku}")
    async def get_product(sku: str, at: PriceTimestamp = None) -> JSONResponse:
        await _slow_backend()
        item = CATALOG_BY_SKU.get(sku)
        if item is None:
            raise HTTPException(404, "unknown product")
        return JSONResponse(
            product_payload(item, now_bucket(bucket_s, at)), headers={"Cache-Control": "no-store"}
        )

    @app.get("/img/{sku}.svg", include_in_schema=False)
    async def product_image(sku: str, request: Request) -> Response:
        item = CATALOG_BY_SKU.get(sku)
        if item is None:
            raise HTTPException(404, "unknown product")
        hue = int(hashlib.sha256(sku.encode()).hexdigest()[:4], 16) % 360
        initials = "".join(w[0] for w in item.title.split()[:2]).upper()
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 220">'
            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="hsl({hue},70%,62%)"/>'
            f'<stop offset="1" stop-color="hsl({(hue + 40) % 360},65%,42%)"/>'
            "</linearGradient></defs>"
            '<rect width="320" height="220" fill="url(#g)"/>'
            '<text x="160" y="132" font-family="system-ui,sans-serif" font-size="64" '
            f'font-weight="700" fill="rgba(255,255,255,.92)" text-anchor="middle">{initials}</text>'
            "</svg>"
        )
        return Response(svg, media_type="image/svg+xml")

    return app


app = create_app()

"""FastAPI dashboard: HTML pages (Jinja2 + HTMX + Chart.js) and a JSON API."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from price_monitor import __version__
from price_monitor.config import Settings, get_settings
from price_monitor.exporters import export_history_csv, export_products_csv
from price_monitor.storage import Database
from price_monitor.web import formatting
from price_monitor.web.schemas import (
    AlertOut,
    ChangeOut,
    HistoryPointOut,
    ProductHistoryOut,
    ProductOut,
    RunOut,
)

WEB_DIR = Path(__file__).parent
SOURCE_LABELS = {"books": "Books to Scrape", "demo": "Demo shop (JS)"}


def _product_out(p: dict[str, Any]) -> ProductOut:
    return ProductOut(
        id=p["id"],
        source=p["source"],
        external_id=p["external_id"],
        title=p["title"],
        url=p["url"],
        image_url=p["image_url"],
        category=p["category"],
        rating=p["rating"],
        currency=p["currency"],
        in_stock=bool(p["in_stock"]),
        price=p["last_price"],
        previous_price=p["prev_price"],
        change_pct=p["change_pct"],
        observations=p["observations"],
        first_seen_at=p["first_seen_at"],
        last_seen_at=p["last_seen_at"],
    )


def _history_stats(history: list[dict[str, Any]]) -> dict[str, Decimal | None]:
    prices = [Decimal(h["price"]) for h in history]
    if not prices:
        return {"min": None, "max": None, "avg": None}
    avg = (sum(prices, Decimal(0)) / len(prices)).quantize(Decimal("0.01"))
    return {"min": min(prices), "max": max(prices), "avg": avg}


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    settings = settings or get_settings()
    db = db or Database(settings.database_path)
    db.init_schema()

    app = FastAPI(
        title="Price Monitor",
        version=__version__,
        description="Multi-source price monitor - dashboard and JSON API.",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.db = db
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    templates = Jinja2Templates(directory=WEB_DIR / "templates")
    env = templates.env
    env.filters.update(
        money=formatting.money,
        pct=formatting.pct,
        change_class=formatting.change_class,
        datetime=formatting.datetime_fmt,
        timeago=formatting.timeago,
        short_ts=formatting.short_ts,
    )
    env.globals.update(source_labels=SOURCE_LABELS, version=__version__)

    def render(request: Request, name: str, **context: Any) -> HTMLResponse:
        context.setdefault("active", "")
        context.setdefault("threshold", settings.alert_drop_threshold_pct)
        return templates.TemplateResponse(request, name, context)

    # ================================================================== HTML pages
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def overview(request: Request) -> HTMLResponse:
        stats = db.stats()
        changes = db.recent_changes(limit=8)
        drops = sorted(
            db.recent_changes(limit=200, drops_only=True), key=lambda c: c["change_pct"]
        )[:5]
        return render(
            request,
            "overview.html",
            active="overview",
            stats=stats,
            changes=changes,
            drops=drops,
            alerts=db.list_alerts(limit=5),
            runs=db.list_runs(limit=8),
            sources=db.sources(),
        )

    @app.get("/products", response_class=HTMLResponse, include_in_schema=False)
    def products_page(
        request: Request,
        q: Annotated[str | None, Query(max_length=200)] = None,
        source: str | None = None,
    ) -> HTMLResponse:
        products = db.list_products(query=q or None, source=source or None)
        context = {"products": products, "q": q or "", "source": source or ""}
        if request.headers.get("HX-Request"):  # HTMX live search swaps only the table
            return render(request, "partials/product_table.html", **context)
        return render(
            request, "products.html", active="products", sources=db.sources(), **context
        )

    @app.get("/products/{product_id}", response_class=HTMLResponse, include_in_schema=False)
    def product_detail(request: Request, product_id: int) -> HTMLResponse:
        product = db.get_product(product_id)
        if product is None:
            raise HTTPException(404, "Product not found")
        history = db.price_history(product_id)
        chart = {
            "labels": [formatting.short_ts(h["bucket_start"]) for h in history],
            "prices": [float(h["price"]) for h in history],
            "currency": product["currency"],
        }
        return render(
            request,
            "product_detail.html",
            active="products",
            product=product,
            history=list(reversed(history))[:60],
            stats=_history_stats(history),
            chart_json=json.dumps(chart),
        )

    @app.get("/changes", response_class=HTMLResponse, include_in_schema=False)
    def changes_page(
        request: Request, source: str | None = None, drops: bool = False
    ) -> HTMLResponse:
        changes = db.recent_changes(limit=200, source=source or None, drops_only=drops)
        return render(
            request,
            "changes.html",
            active="changes",
            changes=changes,
            source=source or "",
            drops=drops,
            sources=db.sources(),
        )

    @app.get("/alerts", response_class=HTMLResponse, include_in_schema=False)
    def alerts_page(request: Request) -> HTMLResponse:
        return render(request, "alerts.html", active="alerts", alerts=db.list_alerts(limit=200))

    @app.get("/export.csv", include_in_schema=True, tags=["export"])
    def export_csv(kind: Literal["products", "history"] = "products") -> StreamingResponse:
        """Download the product list (default) or the full price history as CSV."""
        buffer = io.StringIO()
        if kind == "history":
            export_history_csv(db, buffer)
        else:
            export_products_csv(db, buffer)
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
        return StreamingResponse(
            iter([buffer.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="prices-{kind}-{stamp}.csv"'},
        )

    # ================================================================== JSON API
    @app.get("/healthz", tags=["meta"])
    def healthz() -> dict[str, Any]:
        stats = db.stats()
        last = stats["last_run"]
        return {
            "status": "ok",
            "version": __version__,
            "products": stats["products"],
            "last_run_at": last["finished_at"] if last else None,
        }

    @app.get("/api/stats", tags=["api"])
    def api_stats() -> dict[str, Any]:
        return db.stats()

    @app.get("/api/products", response_model=list[ProductOut], tags=["api"])
    def api_products(
        q: Annotated[str | None, Query(max_length=200)] = None,
        source: str | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 500,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[ProductOut]:
        rows = db.list_products(query=q, source=source, limit=limit, offset=offset)
        return [_product_out(p) for p in rows]

    @app.get("/api/products/{product_id}", response_model=ProductOut, tags=["api"])
    def api_product(product_id: int) -> ProductOut:
        product = db.get_product(product_id)
        if product is None:
            raise HTTPException(404, "Product not found")
        return _product_out(product)

    @app.get(
        "/api/products/{product_id}/history", response_model=ProductHistoryOut, tags=["api"]
    )
    def api_history(product_id: int) -> ProductHistoryOut:
        product = db.get_product(product_id)
        if product is None:
            raise HTTPException(404, "Product not found")
        history = [
            HistoryPointOut(
                bucket_start=h["bucket_start"],
                scraped_at=h["scraped_at"],
                price=h["price"],
                previous_price=h["prev_price"],
                change_abs=h["change_abs"],
                change_pct=h["change_pct"],
                in_stock=bool(h["in_stock"]),
            )
            for h in db.price_history(product_id)
        ]
        return ProductHistoryOut(product=_product_out(product), history=history)

    @app.get("/api/changes", response_model=list[ChangeOut], tags=["api"])
    def api_changes(
        source: str | None = None,
        drops_only: bool = False,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    ) -> list[ChangeOut]:
        rows = db.recent_changes(limit=limit, source=source, drops_only=drops_only)
        return [ChangeOut.model_validate(r) for r in rows]

    @app.get("/api/alerts", response_model=list[AlertOut], tags=["api"])
    def api_alerts(limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> list[AlertOut]:
        return [AlertOut.model_validate(r) for r in db.list_alerts(limit=limit)]

    @app.get("/api/runs", response_model=list[RunOut], tags=["api"])
    def api_runs(limit: Annotated[int, Query(ge=1, le=500)] = 20) -> list[RunOut]:
        return [RunOut.model_validate(r) for r in db.list_runs(limit=limit)]

    return app


def app_factory() -> FastAPI:
    """Entry point for ``uvicorn --factory price_monitor.web.app:app_factory``."""
    return create_app()

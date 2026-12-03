from __future__ import annotations

import csv
import io
from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from price_monitor.alerts import AlertService
from price_monitor.config import Settings
from price_monitor.models import ProductSnapshot, ScrapeResult
from price_monitor.pipeline import process_result
from price_monitor.storage import Database
from price_monitor.web import create_app
from tests.conftest import T0


@pytest.fixture
def client(
    settings: Settings, db: Database, make_snapshot: Callable[..., ProductSnapshot]
) -> TestClient:
    later = T0 + timedelta(minutes=5)
    service = AlertService(settings.alert_drop_threshold_pct)
    batches = [
        [
            make_snapshot(),
            make_snapshot(
                source="books",
                external_id="b_1",
                title="Light Reading",
                currency="GBP",
                price="20.00",
                url="https://books.toscrape.com/catalogue/b_1/index.html",
            ),
        ],
        [make_snapshot(price="70.00", scraped_at=later)],
    ]
    for snapshots in batches:
        for source in {s.source for s in snapshots}:
            run_id = db.start_run(source, T0)
            result = ScrapeResult(
                source=source, snapshots=[s for s in snapshots if s.source == source]
            )
            summary = process_result(
                db, result, run_id=run_id, settings=settings, alert_service=service
            )
            summary.status, summary.finished_at = "success", later
            db.finish_run(summary)
    return TestClient(create_app(settings, db))


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/products",
        "/products?q=widget&source=demo",
        "/changes",
        "/changes?drops=true",
        "/alerts",
        "/healthz",
        "/api/docs",
    ],
)
def test_pages_render(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200


def test_overview_shows_kpis_and_changes(client: TestClient) -> None:
    html = client.get("/").text
    assert "Products tracked" in html
    assert "Test Widget" in html
    assert "-30.00%" in html


def test_product_search_filters_and_htmx_partial(client: TestClient) -> None:
    full = client.get("/products", params={"q": "light"}).text
    assert "Light Reading" in full
    assert "Test Widget" not in full
    partial = client.get("/products", params={"source": "demo"}, headers={"HX-Request": "true"})
    assert "<html" not in partial.text  # only the table fragment is swapped in
    assert "Test Widget" in partial.text
    assert "Light Reading" not in partial.text


def test_product_detail_has_chart_data(client: TestClient) -> None:
    product_id = client.get("/api/products", params={"source": "demo"}).json()[0]["id"]
    html = client.get(f"/products/{product_id}").text
    assert 'id="price-chart"' in html
    assert '"prices": [100.0, 70.0]' in html
    assert client.get("/products/99999").status_code == 404


def test_api_endpoints(client: TestClient) -> None:
    products = client.get("/api/products").json()
    assert {p["source"] for p in products} == {"books", "demo"}
    demo = next(p for p in products if p["source"] == "demo")
    assert demo["price"] == "70.00"
    assert demo["previous_price"] == "100.00"

    history = client.get(f"/api/products/{demo['id']}/history").json()
    assert [h["price"] for h in history["history"]] == ["100.00", "70.00"]
    assert client.get("/api/products/99999/history").status_code == 404

    changes = client.get("/api/changes").json()
    assert changes[0]["old_price"] == "100.00"
    assert changes[0]["change_pct"] == -30.0

    alerts = client.get("/api/alerts").json()
    assert len(alerts) == 1
    assert alerts[0]["notified"] is False

    runs = client.get("/api/runs").json()
    assert runs
    assert runs[0]["status"] == "success"
    assert client.get("/healthz").json()["status"] == "ok"


def test_percentages_use_half_up_at_every_output(
    settings: Settings, db: Database, make_snapshot: Callable[..., ProductSnapshot]
) -> None:
    obs = db.record_snapshot(make_snapshot(price="800.00"), bucket=T0)
    later = T0 + timedelta(minutes=5)
    snapshot = make_snapshot(price="719.00", scraped_at=later)
    process_result(
        db,
        ScrapeResult(source="demo", snapshots=[snapshot]),
        run_id=db.start_run("demo", later),
        settings=settings,
        alert_service=AlertService(10),
    )
    client = TestClient(create_app(settings, db))
    assert db.price_history(obs.product_id)[-1]["change_pct"] == -10.13
    assert "-10.13%" in client.get("/changes").text
    for kind in ("products", "history"):
        rows = list(csv.DictReader(io.StringIO(client.get(f"/export.csv?kind={kind}").text)))
        assert rows[-1]["change_pct"] == "-10.13"
    for path in ("/api/products", "/api/changes", "/api/alerts"):
        assert client.get(path).json()[0]["change_pct"] == -10.13
    history = client.get(f"/api/products/{obs.product_id}/history").json()
    assert history["history"][-1]["change_pct"] == -10.13


def test_csv_export_endpoint(client: TestClient) -> None:
    response = client.get("/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert {r["external_id"] for r in rows} == {"SKU-1", "b_1"}
    history = client.get("/export.csv", params={"kind": "history"})
    assert len(list(csv.reader(io.StringIO(history.text)))) == 4  # header + 3 observations
    assert client.get("/export.csv", params={"kind": "nope"}).status_code == 422


def test_empty_database_renders(settings: Settings, tmp_path) -> None:
    empty = create_app(settings, Database(tmp_path / "empty.db"))
    client = TestClient(empty)
    for path in ("/", "/products", "/changes", "/alerts", "/export.csv"):
        assert client.get(path).status_code == 200


@pytest.mark.parametrize(
    "query", ["offset=-1", "offset=9223372036854775808", "limit=0", "limit=1001"]
)
def test_api_products_rejects_out_of_range_pagination(client: TestClient, query: str) -> None:
    assert client.get(f"/api/products?{query}").status_code == 422


@pytest.mark.parametrize("legacy", [False, True])
def test_product_detail_shows_no_direction_for_percentages_that_round_to_zero(
    settings: Settings, db: Database, make_snapshot: Callable[..., ProductSnapshot], legacy: bool
) -> None:
    db.record_snapshot(make_snapshot(price="1000.00"), bucket=T0)
    later = T0 + timedelta(minutes=5)
    obs = db.record_snapshot(make_snapshot(price="999.99", scraped_at=later), bucket=later)
    assert obs.change is not None
    assert obs.change.change_pct != 0
    if legacy:
        with db.connect() as conn:
            conn.execute(
                "UPDATE price_history SET change_pct=? WHERE id=?",
                (float(obs.change.change_pct), obs.history_id),
            )
    else:
        assert db.price_history(obs.product_id)[-1]["change_pct"] == 0

    client = TestClient(create_app(settings, db))
    detail = client.get(f"/products/{obs.product_id}").text
    assert "▼" not in detail
    assert "▲" not in detail
    assert "-0.00%" not in detail
    assert client.get(f"/api/products/{obs.product_id}").json()["change_pct"] == 0

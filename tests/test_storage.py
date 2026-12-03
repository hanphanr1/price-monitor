from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

from price_monitor.changes import bucket_start
from price_monitor.models import ProductSnapshot, RunSummary
from price_monitor.storage import Database
from tests.conftest import T0

Snap = Callable[..., ProductSnapshot]


def test_init_schema_is_idempotent(db: Database) -> None:
    db.init_schema()
    db.init_schema()
    assert db.count("products") == 0


def test_same_bucket_rescrape_updates_instead_of_duplicating(
    db: Database, make_snapshot: Snap
) -> None:
    bucket = bucket_start(T0, 5)
    first = db.record_snapshot(make_snapshot(), bucket=bucket)
    again = db.record_snapshot(
        make_snapshot(price="95.00", scraped_at=T0 + timedelta(minutes=2)), bucket=bucket
    )
    assert first.created is True
    assert again.created is False
    assert again.history_id == first.history_id
    assert db.count("products") == 1
    assert db.count("price_history") == 1
    history = db.price_history(first.product_id)
    assert history[0]["price"] == "95.00"  # last observation in the bucket wins


def test_new_bucket_appends_history_and_tracks_previous_price(
    db: Database, make_snapshot: Snap
) -> None:
    db.record_snapshot(make_snapshot(), bucket=bucket_start(T0, 5))
    later = T0 + timedelta(minutes=5)
    obs = db.record_snapshot(
        make_snapshot(price="80.00", scraped_at=later), bucket=bucket_start(later, 5)
    )
    assert obs.created is True
    assert obs.change is not None
    assert obs.change.old_price == Decimal("100.00")
    assert obs.change.change_pct == Decimal("-20.00")
    product = db.get_product(obs.product_id)
    assert product is not None
    assert product["last_price"] == "80.00"
    assert product["prev_price"] == "100.00"
    assert product["observations"] == 2


def test_rerun_of_old_bucket_does_not_overwrite_latest_price(
    db: Database, make_snapshot: Snap
) -> None:
    later = T0 + timedelta(minutes=10)
    db.record_snapshot(
        make_snapshot(price="90.00", scraped_at=later), bucket=bucket_start(later, 5)
    )
    obs = db.record_snapshot(make_snapshot(price="100.00"), bucket=bucket_start(T0, 5))
    product = db.get_product(obs.product_id)
    assert product is not None
    assert product["last_price"] == "90.00"


def test_products_are_unique_per_source(db: Database, make_snapshot: Snap) -> None:
    bucket = bucket_start(T0, 5)
    db.record_snapshot(make_snapshot(source="demo"), bucket=bucket)
    db.record_snapshot(make_snapshot(source="books", currency="GBP"), bucket=bucket)
    assert db.count("products") == 2
    assert db.sources() == ["books", "demo"]


def test_alert_upsert_is_idempotent(db: Database, make_snapshot: Snap) -> None:
    db.record_snapshot(make_snapshot(), bucket=bucket_start(T0, 5))
    later = T0 + timedelta(minutes=5)
    obs = db.record_snapshot(
        make_snapshot(price="50.00", scraped_at=later), bucket=bucket_start(later, 5)
    )
    assert obs.change is not None
    kwargs = {
        "product_id": obs.product_id,
        "bucket": bucket_start(later, 5),
        "change": obs.change,
        "threshold_pct": 10.0,
        "created_at": later,
    }
    first_id, created = db.upsert_alert(**kwargs)
    second_id, created_again = db.upsert_alert(**kwargs)
    assert (created, created_again) == (True, False)
    assert first_id == second_id
    assert db.count("alerts") == 1


def test_search_escapes_like_wildcards(db: Database, make_snapshot: Snap) -> None:
    bucket = bucket_start(T0, 5)
    db.record_snapshot(make_snapshot(external_id="A", title="100% Cotton Tee"), bucket=bucket)
    db.record_snapshot(make_snapshot(external_id="B", title="Plain Tee"), bucket=bucket)
    assert [p["title"] for p in db.list_products(query="100%")] == ["100% Cotton Tee"]
    assert [p["title"] for p in db.list_products(query="%")] == ["100% Cotton Tee"]
    assert len(db.list_products(query="tee")) == 2


def test_run_bookkeeping(db: Database) -> None:
    run_id = db.start_run("demo", T0)
    db.finish_run(
        RunSummary(
            run_id=run_id,
            source="demo",
            status="success",
            started_at=T0,
            finished_at=T0 + timedelta(seconds=5),
            items_scraped=20,
            price_changes=3,
        )
    )
    runs = db.list_runs()
    assert runs[0]["status"] == "success"
    assert runs[0]["items_scraped"] == 20
    assert db.stats()["last_run"]["id"] == run_id

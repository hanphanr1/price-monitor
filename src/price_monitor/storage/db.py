"""SQLite persistence layer (stdlib ``sqlite3``).

Idempotency rule
----------------
``price_history`` holds **at most one row per product per time bucket** (``HISTORY_BUCKET_MINUTES``,
default 5 min, epoch aligned) enforced by ``UNIQUE(product_id, bucket_start)``. Re-scraping inside
the same bucket - a retried job, a manual run right after a scheduled one - *updates* that row
(``INSERT ... ON CONFLICT DO UPDATE``, last observation wins) instead of adding a duplicate.
Each row stores ``prev_price`` from the latest *earlier* bucket. Backfills also update the
immediately following bucket. ``alerts`` follow the same key.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from price_monitor.alerts import should_alert
from price_monitor.changes import compute_change, round_change_pct
from price_monitor.models import PriceChange, ProductSnapshot, RunSummary, ensure_utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id            INTEGER PRIMARY KEY,
    source        TEXT    NOT NULL,
    external_id   TEXT    NOT NULL,
    title         TEXT    NOT NULL,
    url           TEXT    NOT NULL,
    image_url     TEXT,
    category      TEXT,
    rating        INTEGER,
    currency      TEXT    NOT NULL,
    in_stock      INTEGER NOT NULL,
    last_price    TEXT    NOT NULL,
    first_seen_at TEXT    NOT NULL,
    last_seen_at  TEXT    NOT NULL,
    UNIQUE (source, external_id)
);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id                   INTEGER PRIMARY KEY,
    source               TEXT    NOT NULL,
    status               TEXT    NOT NULL DEFAULT 'running',
    started_at           TEXT    NOT NULL,
    finished_at          TEXT,
    items_scraped        INTEGER NOT NULL DEFAULT 0,
    items_invalid        INTEGER NOT NULL DEFAULT 0,
    history_rows_written INTEGER NOT NULL DEFAULT 0,
    price_changes        INTEGER NOT NULL DEFAULT 0,
    alerts               INTEGER NOT NULL DEFAULT 0,
    error                TEXT
);

CREATE TABLE IF NOT EXISTS price_history (
    id           INTEGER PRIMARY KEY,
    product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    run_id       INTEGER REFERENCES scrape_runs(id) ON DELETE SET NULL,
    bucket_start TEXT    NOT NULL,
    scraped_at   TEXT    NOT NULL,
    price        TEXT    NOT NULL,
    prev_price   TEXT,
    change_abs   TEXT,
    change_pct   REAL,
    in_stock     INTEGER NOT NULL,
    UNIQUE (product_id, bucket_start)
);
CREATE INDEX IF NOT EXISTS ix_history_product_time ON price_history (product_id, bucket_start);
CREATE INDEX IF NOT EXISTS ix_history_scraped_at ON price_history (scraped_at);

CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY,
    product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    run_id        INTEGER REFERENCES scrape_runs(id) ON DELETE SET NULL,
    bucket_start  TEXT    NOT NULL,
    created_at    TEXT    NOT NULL,
    old_price     TEXT    NOT NULL,
    new_price     TEXT    NOT NULL,
    change_pct    REAL    NOT NULL,
    threshold_pct REAL    NOT NULL,
    notified      INTEGER NOT NULL DEFAULT 0,
    UNIQUE (product_id, bucket_start)
);
CREATE INDEX IF NOT EXISTS ix_alerts_created ON alerts (created_at);

-- An alert may disappear or reappear as prices are corrected. Delivery belongs to the bucket.
CREATE TABLE IF NOT EXISTS alert_notifications (
    product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    bucket_start TEXT    NOT NULL,
    delivered    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (product_id, bucket_start)
);
"""


def _ts(value: datetime) -> str:
    return ensure_utc(value).isoformat(timespec="seconds")


def _dec(value: str | None) -> Decimal | None:
    return Decimal(value) if value is not None else None


@dataclass(frozen=True, slots=True)
class ObservationResult:
    product_id: int
    history_id: int
    created: bool  # False when an existing row for the same bucket was updated
    change: PriceChange | None
    alert_id: int | None = None
    notification_claimed: bool = False


class Database:
    """Thin repository around a SQLite file. Each method opens a short-lived connection."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    # ------------------------------------------------------------------ plumbing
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")  # dashboard reads while the scheduler writes
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ runs
    def start_run(self, source: str, started_at: datetime) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO scrape_runs (source, started_at) VALUES (?, ?)",
                (source, _ts(started_at)),
            )
            return int(cur.lastrowid or 0)

    def finish_run(self, summary: RunSummary) -> None:
        with self.connect() as conn:
            conn.execute(
                """UPDATE scrape_runs SET status=?, finished_at=?, items_scraped=?,
                       items_invalid=?, history_rows_written=?, price_changes=?, alerts=?, error=?
                   WHERE id=?""",
                (
                    summary.status,
                    _ts(summary.finished_at) if summary.finished_at else None,
                    summary.items_scraped,
                    summary.items_invalid,
                    summary.history_rows_written,
                    summary.price_changes,
                    summary.alerts,
                    summary.error,
                    summary.run_id,
                ),
            )

    # ------------------------------------------------------------------ writes
    def record_snapshot(
        self,
        snapshot: ProductSnapshot,
        *,
        bucket: datetime,
        run_id: int | None = None,
        alert_threshold_pct: float | None = None,
    ) -> ObservationResult:
        """Upsert history, correct the successor, and reconcile alerts in one transaction.

        A threshold enables alert evaluation for both buckets. Without one, an existing successor
        alert is re-evaluated at its stored threshold. Return alert metadata for the written bucket.
        """
        scraped = _ts(snapshot.scraped_at)
        bucket_s = _ts(bucket)
        with self.connect() as conn:
            row = conn.execute(
                """INSERT INTO products (source, external_id, title, url, image_url, category,
                       rating, currency, in_stock, last_price, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (source, external_id) DO UPDATE SET
                       title=excluded.title, url=excluded.url,
                       image_url=COALESCE(excluded.image_url, products.image_url),
                       category=COALESCE(excluded.category, products.category),
                       rating=COALESCE(excluded.rating, products.rating),
                       currency=excluded.currency, in_stock=excluded.in_stock,
                       last_price=CASE WHEN excluded.last_seen_at >= products.last_seen_at
                                       THEN excluded.last_price ELSE products.last_price END,
                       last_seen_at=MAX(products.last_seen_at, excluded.last_seen_at),
                       first_seen_at=MIN(products.first_seen_at, excluded.first_seen_at)
                   RETURNING id""",
                (
                    snapshot.source,
                    snapshot.external_id,
                    snapshot.title,
                    snapshot.url,
                    snapshot.image_url,
                    snapshot.category,
                    snapshot.rating,
                    snapshot.currency,
                    int(snapshot.in_stock),
                    str(snapshot.price),
                    scraped,
                    scraped,
                ),
            ).fetchone()
            product_id = int(row["id"])

            prev = conn.execute(
                """SELECT price FROM price_history WHERE product_id=? AND bucket_start < ?
                   ORDER BY bucket_start DESC LIMIT 1""",
                (product_id, bucket_s),
            ).fetchone()
            change = compute_change(_dec(prev["price"]) if prev else None, snapshot.price)
            existed = conn.execute(
                "SELECT 1 FROM price_history WHERE product_id=? AND bucket_start=?",
                (product_id, bucket_s),
            ).fetchone()
            hist = conn.execute(
                """INSERT INTO price_history (product_id, run_id, bucket_start, scraped_at, price,
                       prev_price, change_abs, change_pct, in_stock)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (product_id, bucket_start) DO UPDATE SET
                       run_id=excluded.run_id, scraped_at=excluded.scraped_at,
                       price=excluded.price, prev_price=excluded.prev_price,
                       change_abs=excluded.change_abs, change_pct=excluded.change_pct,
                       in_stock=excluded.in_stock
                   RETURNING id""",
                (
                    product_id,
                    run_id,
                    bucket_s,
                    scraped,
                    str(snapshot.price),
                    str(change.old_price) if change else None,
                    str(change.change_abs) if change else None,
                    float(round_change_pct(change.change_pct)) if change else None,
                    int(snapshot.in_stock),
                ),
            ).fetchone()
            alert_id, notification_claimed = None, False
            if alert_threshold_pct is not None:
                alert_id, alert_created = self._reconcile_alert(
                    conn, product_id, bucket_s, change, alert_threshold_pct, scraped, run_id
                )
                if alert_created:
                    claim = conn.execute(
                        """INSERT INTO alert_notifications (product_id, bucket_start)
                           VALUES (?, ?) ON CONFLICT (product_id, bucket_start) DO NOTHING""",
                        (product_id, bucket_s),
                    )
                    notification_claimed = claim.rowcount == 1
            self._update_successor(conn, product_id, bucket_s, snapshot.price, alert_threshold_pct)
        return ObservationResult(
            product_id, int(hist["id"]), existed is None, change, alert_id, notification_claimed
        )

    def _update_successor(
        self,
        conn: sqlite3.Connection,
        product_id: int,
        bucket: str,
        price: Decimal,
        alert_threshold_pct: float | None,
    ) -> None:
        successor = conn.execute(
            """SELECT h.id, h.bucket_start, h.price, h.scraped_at, h.run_id, a.threshold_pct
               FROM price_history h LEFT JOIN alerts a
                   ON a.product_id=h.product_id AND a.bucket_start=h.bucket_start
               WHERE h.product_id=? AND h.bucket_start > ? ORDER BY h.bucket_start LIMIT 1""",
            (product_id, bucket),
        ).fetchone()
        if successor is None:
            return

        change = compute_change(price, Decimal(successor["price"]))
        assert change is not None  # snapshot prices are positive
        conn.execute(
            "UPDATE price_history SET prev_price=?, change_abs=?, change_pct=? WHERE id=?",
            (
                str(price),
                str(change.change_abs),
                float(round_change_pct(change.change_pct)),
                successor["id"],
            ),
        )
        threshold = (
            alert_threshold_pct if alert_threshold_pct is not None else successor["threshold_pct"]
        )
        if threshold is not None:
            self._reconcile_alert(
                conn,
                product_id,
                successor["bucket_start"],
                change,
                threshold,
                successor["scraped_at"],
                successor["run_id"],
            )

    def _reconcile_alert(
        self,
        conn: sqlite3.Connection,
        product_id: int,
        bucket: str,
        change: PriceChange | None,
        threshold_pct: float,
        created_at: str,
        run_id: int | None,
    ) -> tuple[int | None, bool]:
        if change is None or not should_alert(change, threshold_pct):
            self._delete_alert(conn, product_id, bucket)
            return None, False
        return self._upsert_alert(
            conn, product_id, bucket, change, threshold_pct, created_at, run_id
        )

    def upsert_alert(
        self,
        *,
        product_id: int,
        bucket: datetime,
        change: PriceChange,
        threshold_pct: float,
        created_at: datetime,
        run_id: int | None = None,
    ) -> tuple[int, bool]:
        """Insert (or refresh) the alert for ``(product, bucket)``. Returns ``(id, created)``."""
        with self.connect() as conn:
            return self._upsert_alert(
                conn, product_id, _ts(bucket), change, threshold_pct, _ts(created_at), run_id
            )

    @staticmethod
    def _upsert_alert(
        conn: sqlite3.Connection,
        product_id: int,
        bucket: str,
        change: PriceChange,
        threshold_pct: float,
        created_at: str,
        run_id: int | None,
    ) -> tuple[int, bool]:
        existed = conn.execute(
            "SELECT id FROM alerts WHERE product_id=? AND bucket_start=?",
            (product_id, bucket),
        ).fetchone()
        delivery = conn.execute(
            "SELECT delivered FROM alert_notifications WHERE product_id=? AND bucket_start=?",
            (product_id, bucket),
        ).fetchone()
        row = conn.execute(
            """INSERT INTO alerts (product_id, run_id, bucket_start, created_at, old_price,
                   new_price, change_pct, threshold_pct, notified)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (product_id, bucket_start) DO UPDATE SET
                   run_id=excluded.run_id, old_price=excluded.old_price,
                   new_price=excluded.new_price, change_pct=excluded.change_pct,
                   threshold_pct=excluded.threshold_pct
               RETURNING id""",
            (
                product_id,
                run_id,
                bucket,
                created_at,
                str(change.old_price),
                str(change.new_price),
                float(round_change_pct(change.change_pct)),
                threshold_pct,
                delivery["delivered"] if delivery else 0,
            ),
        ).fetchone()
        return int(row["id"]), existed is None

    def delete_alert(self, product_id: int, bucket: datetime) -> None:
        with self.connect() as conn:
            self._delete_alert(conn, product_id, _ts(bucket))

    @staticmethod
    def _delete_alert(conn: sqlite3.Connection, product_id: int, bucket: str) -> None:
        deleted = conn.execute(
            "DELETE FROM alerts WHERE product_id=? AND bucket_start=? RETURNING notified",
            (product_id, bucket),
        ).fetchone()
        if deleted and deleted["notified"]:
            # Alerts from before the delivery table still carry their delivery state.
            Database._remember_delivery(conn, product_id, bucket)

    @staticmethod
    def _remember_delivery(conn: sqlite3.Connection, product_id: int, bucket: str) -> None:
        conn.execute(
            """INSERT INTO alert_notifications (product_id, bucket_start, delivered)
               VALUES (?, ?, 1) ON CONFLICT (product_id, bucket_start) DO UPDATE SET delivered=1""",
            (product_id, bucket),
        )

    def mark_alert_notified(self, alert_id: int) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "UPDATE alerts SET notified=1 WHERE id=? RETURNING product_id, bucket_start",
                (alert_id,),
            ).fetchone()
            if row:
                self._remember_delivery(conn, row["product_id"], row["bucket_start"])

    def mark_bucket_notified(self, product_id: int, bucket: datetime) -> None:
        """Record delivery even if the alert row changed while the message was in flight."""
        bucket_s = _ts(bucket)
        with self.connect() as conn:
            self._remember_delivery(conn, product_id, bucket_s)
            conn.execute(
                "UPDATE alerts SET notified=1 WHERE product_id=? AND bucket_start=?",
                (product_id, bucket_s),
            )

    # ------------------------------------------------------------------ reads
    _PRODUCT_COLUMNS = """
        p.id, p.source, p.external_id, p.title, p.url, p.image_url, p.category, p.rating,
        p.currency, p.in_stock, p.last_price, p.first_seen_at, p.last_seen_at,
        (SELECT h.prev_price FROM price_history h WHERE h.product_id = p.id
            ORDER BY h.bucket_start DESC LIMIT 1) AS prev_price,
        (SELECT h.change_pct FROM price_history h WHERE h.product_id = p.id
            ORDER BY h.bucket_start DESC LIMIT 1) AS change_pct,
        (SELECT COUNT(*) FROM price_history h WHERE h.product_id = p.id) AS observations
    """

    def list_products(
        self,
        *,
        query: str | None = None,
        source: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where, params = [], []
        if query:
            where.append("(p.title LIKE ? ESCAPE '\\' OR p.external_id LIKE ? ESCAPE '\\')")
            like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            params += [like, like]
        if source:
            where.append("p.source = ?")
            params.append(source)
        sql = f"SELECT {self._PRODUCT_COLUMNS} FROM products p"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY p.source, p.title LIMIT ? OFFSET ?"
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, [*params, limit, offset])]

    def get_product(self, product_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {self._PRODUCT_COLUMNS} FROM products p WHERE p.id=?", (product_id,)
            ).fetchone()
        return dict(row) if row else None

    def price_history(self, product_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT bucket_start, scraped_at, price, prev_price, change_abs, change_pct,
                          in_stock, run_id
                   FROM price_history WHERE product_id=? ORDER BY bucket_start""",
                (product_id,),
            )
            return [dict(r) for r in rows]

    def recent_changes(
        self, *, limit: int = 100, source: str | None = None, drops_only: bool = False
    ) -> list[dict[str, Any]]:
        sql = """SELECT h.id, h.product_id, p.title, p.source, p.url, p.currency, h.scraped_at,
                        h.bucket_start, h.prev_price AS old_price, h.price AS new_price,
                        h.change_abs, h.change_pct
                 FROM price_history h JOIN products p ON p.id = h.product_id
                 WHERE h.prev_price IS NOT NULL AND h.prev_price != h.price"""
        params: list[Any] = []
        if source:
            sql += " AND p.source = ?"
            params.append(source)
        if drops_only:
            sql += " AND h.change_pct < 0"
        sql += " ORDER BY h.scraped_at DESC, ABS(h.change_pct) DESC LIMIT ?"
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, [*params, limit])]

    def list_alerts(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT a.id, a.product_id, p.title, p.source, p.url, p.currency, a.created_at,
                          a.bucket_start, a.old_price, a.new_price, a.change_pct,
                          a.threshold_pct, a.notified
                   FROM alerts a JOIN products p ON p.id = a.product_id
                   ORDER BY a.bucket_start DESC, a.change_pct ASC LIMIT ?""",
                (limit,),
            )
            return [dict(r) for r in rows]

    def list_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM scrape_runs ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(r) for r in rows]

    def sources(self) -> list[str]:
        with self.connect() as conn:
            return [r[0] for r in conn.execute("SELECT DISTINCT source FROM products ORDER BY 1")]

    def stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
            last_run = conn.execute(
                "SELECT * FROM scrape_runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return {
                "products": one("SELECT COUNT(*) FROM products"),
                "sources": one("SELECT COUNT(DISTINCT source) FROM products"),
                "observations": one("SELECT COUNT(*) FROM price_history"),
                "price_changes": one(
                    "SELECT COUNT(*) FROM price_history "
                    "WHERE prev_price IS NOT NULL AND prev_price != price"
                ),
                "alerts": one("SELECT COUNT(*) FROM alerts"),
                "runs": one("SELECT COUNT(*) FROM scrape_runs"),
                "in_stock": one("SELECT COUNT(*) FROM products WHERE in_stock = 1"),
                "last_run": dict(last_run) if last_run else None,
            }

    def count(self, table: str) -> int:
        if table not in {"products", "price_history", "alerts", "scrape_runs"}:
            raise ValueError(f"unknown table {table}")
        with self.connect() as conn:
            return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

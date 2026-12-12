from __future__ import annotations

import sqlite3
import time
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices(
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id  TEXT NOT NULL,
    ts       REAL NOT NULL,
    price    REAL NOT NULL,
    currency TEXT,
    title    TEXT,
    url      TEXT
);
CREATE INDEX IF NOT EXISTS idx_prices_item_ts ON prices(item_id, ts);

CREATE TABLE IF NOT EXISTS alerts(
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id  TEXT NOT NULL,
    ts       REAL NOT NULL,
    kind     TEXT NOT NULL,
    price    REAL,
    message  TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_item_kind ON alerts(item_id, kind, ts);

CREATE TABLE IF NOT EXISTS checks(
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id  TEXT NOT NULL,
    ts       REAL NOT NULL,
    ok       INTEGER NOT NULL,
    error    TEXT
);
CREATE INDEX IF NOT EXISTS idx_checks_item_ts ON checks(item_id, ts);
"""


class Store:
    def __init__(self, path: str = "pricewatch.db"):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---- prices ----
    def add_price(self, item_id: str, ts: float, price: float,
                  currency: str = "", title: str = "", url: str = "") -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO prices(item_id, ts, price, currency, title, url) VALUES (?,?,?,?,?,?)",
                (item_id, ts, price, currency, title, url),
            )

    def recent_prices(self, item_id: str, limit: int) -> list[float]:
        """Last `limit` prices in chronological order (oldest → newest)."""
        rows = self.conn.execute(
            "SELECT price FROM prices WHERE item_id=? ORDER BY ts DESC, id DESC LIMIT ?",
            (item_id, limit),
        ).fetchall()
        return [r["price"] for r in reversed(rows)]

    def history(self, item_id: str, limit: int = 20) -> list[sqlite3.Row]:
        """Most recent records, newest first."""
        return self.conn.execute(
            "SELECT * FROM prices WHERE item_id=? ORDER BY ts DESC, id DESC LIMIT ?",
            (item_id, limit),
        ).fetchall()

    def aggregate(self, item_id: str) -> dict:
        r = self.conn.execute(
            "SELECT COUNT(*) n, AVG(price) avg, MIN(price) min, MAX(price) max, "
            "MIN(ts) first_ts, MAX(ts) last_ts FROM prices WHERE item_id=?",
            (item_id,),
        ).fetchone()
        return dict(r)

    # ---- alerts ----
    def add_alert(self, item_id: str, ts: float, kind: str, price: float, message: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO alerts(item_id, ts, kind, price, message) VALUES (?,?,?,?,?)",
                (item_id, ts, kind, price, message),
            )

    def last_alert(self, item_id: str, kind) -> Optional[sqlite3.Row]:
        """Latest alert for the item; kind is a string or a tuple of kinds."""
        kinds = (kind,) if isinstance(kind, str) else tuple(kind)
        marks = ",".join("?" * len(kinds))
        return self.conn.execute(
            f"SELECT * FROM alerts WHERE item_id=? AND kind IN ({marks}) ORDER BY ts DESC, id DESC LIMIT 1",
            (item_id, *kinds),
        ).fetchone()

    def recent_alerts(self, limit: int = 20) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM alerts ORDER BY ts DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()

    # ---- check journal (success/failure of every poll) ----
    def add_check(self, item_id: str, ts: float, ok: bool, error: str = "") -> None:
        with self.conn:
            self.conn.execute("INSERT INTO checks(item_id, ts, ok, error) VALUES (?,?,?,?)",
                              (item_id, ts, int(ok), error))

    def check_stats(self, item_id: str, limit: int = 20) -> dict:
        rows = self.conn.execute(
            "SELECT ts, ok, error FROM checks WHERE item_id=? ORDER BY ts DESC, id DESC LIMIT ?",
            (item_id, limit)).fetchall()
        last_ok = next((r for r in rows if r["ok"]), None)
        last_err = next((r for r in rows if not r["ok"]), None)
        return {"n": len(rows), "ok": sum(r["ok"] for r in rows),
                "last_ok_ts": last_ok["ts"] if last_ok else None,
                "last_err_ts": last_err["ts"] if last_err else None,
                "last_err": last_err["error"] if last_err else None,
                "latest_ok": bool(rows[0]["ok"]) if rows else None}

    # ---- maintenance ----
    def purge(self, days: int, now: Optional[float] = None) -> int:
        cutoff = (now if now is not None else time.time()) - days * 86400
        with self.conn:
            c1 = self.conn.execute("DELETE FROM prices WHERE ts < ?", (cutoff,)).rowcount
            c2 = self.conn.execute("DELETE FROM alerts WHERE ts < ?", (cutoff,)).rowcount
            c3 = self.conn.execute("DELETE FROM checks WHERE ts < ?", (cutoff,)).rowcount
        return c1 + c2 + c3

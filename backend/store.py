"""SQLite storage: metric ring history + latest ingest payload per server."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics (
    server_id INTEGER NOT NULL,
    ts        INTEGER NOT NULL,
    cpu       REAL, mem  REAL, disk REAL,
    net_in    REAL, net_out REAL,
    load1     REAL, temp REAL
);
CREATE INDEX IF NOT EXISTS idx_metrics_server_ts ON metrics(server_id, ts);
CREATE TABLE IF NOT EXISTS ingest (
    server_key TEXT PRIMARY KEY,
    ts         INTEGER NOT NULL,
    payload    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    server_key  TEXT NOT NULL,
    action      TEXT NOT NULL,
    target      TEXT,
    status      TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    claimed_at  INTEGER,
    finished_at INTEGER,
    result      TEXT
);
CREATE INDEX IF NOT EXISTS idx_actions_pending
  ON actions(server_key, status, created_at);
CREATE TABLE IF NOT EXISTS capacity (server_key TEXT PRIMARY KEY, ts INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS traffic_daily (server_key TEXT NOT NULL, day TEXT NOT NULL,      -- UTC 'YYYY-MM-DD'
    rx INTEGER NOT NULL DEFAULT 0, tx INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (server_key, day));
CREATE TABLE IF NOT EXISTS traffic_last (server_key TEXT PRIMARY KEY, iface TEXT NOT NULL,
    rx INTEGER NOT NULL, tx INTEGER NOT NULL, ts INTEGER NOT NULL);
"""


def utc_day(ts: float) -> str:
    # ponytail: UTC day buckets; month edge may differ from the owner's local time by a few hours
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


class Store:
    def __init__(self, path: str) -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._lock = threading.Lock()

    def record_metrics(self, rows: list[tuple]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT INTO metrics VALUES (?,?,?,?,?,?,?,?,?)", rows
            )
            self._conn.commit()

    def prune(self, keep_seconds: int = 48 * 3600) -> None:
        cutoff = int(time.time()) - keep_seconds
        with self._lock:
            self._conn.execute("DELETE FROM metrics WHERE ts < ?", (cutoff,))
            self._conn.commit()

    def history(self, server_id: int, hours: float = 1.0) -> list[dict[str, Any]]:
        cutoff = int(time.time() - hours * 3600)
        with self._lock:
            cursor = self._conn.execute(
                "SELECT ts, cpu, mem, disk, net_in, net_out, load1, temp"
                " FROM metrics WHERE server_id=? AND ts>=? ORDER BY ts",
                (server_id, cutoff),
            )
            rows = cursor.fetchall()
        keys = ("ts", "cpu", "mem", "disk", "net_in", "net_out", "load1", "temp")
        return [dict(zip(keys, row)) for row in rows]

    def save_ingest(self, server_key: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO ingest(server_key, ts, payload) VALUES (?,?,?)"
                " ON CONFLICT(server_key) DO UPDATE SET ts=excluded.ts,"
                " payload=excluded.payload",
                (server_key, int(time.time()), json.dumps(payload)),
            )
            self._conn.commit()

    def load_ingest(self, server_key: str) -> dict[str, Any] | None:
        with self._lock:
            cursor = self._conn.execute(
                "SELECT ts, payload FROM ingest WHERE server_key=?", (server_key,)
            )
            row = cursor.fetchone()
        if not row:
            return None
        data = json.loads(row[1])
        data["_received_at"] = row[0]
        return data

    def load_all_ingest(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            cursor = self._conn.execute("SELECT server_key, ts, payload FROM ingest")
            rows = cursor.fetchall()
        result: dict[str, dict[str, Any]] = {}
        for key, ts, payload in rows:
            data = json.loads(payload)
            data["_received_at"] = ts
            result[key] = data
        return result

    def enqueue_action(
        self, server_key: str, action: str, target: str | None = None
    ) -> int:
        now = int(time.time())
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO actions(server_key, action, target, status, created_at)"
                " VALUES (?,?,?,?,?)",
                (server_key, action, target, "pending", now),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def claim_actions(self, server_key: str, limit: int = 5) -> list[dict[str, Any]]:
        now = int(time.time())
        with self._lock:
            cursor = self._conn.execute(
                "SELECT id, action, target, created_at FROM actions"
                " WHERE server_key=? AND status='pending'"
                " ORDER BY created_at ASC LIMIT ?",
                (server_key, limit),
            )
            rows = cursor.fetchall()
            claimed: list[dict[str, Any]] = []
            for row in rows:
                self._conn.execute(
                    "UPDATE actions SET status='claimed', claimed_at=? WHERE id=? AND status='pending'",
                    (now, row[0]),
                )
                claimed.append(
                    {
                        "id": row[0],
                        "action": row[1],
                        "target": row[2],
                        "created_at": row[3],
                    }
                )
            self._conn.commit()
        return claimed

    def finish_action(self, action_id: int, status: str, result: str) -> bool:
        now = int(time.time())
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE actions SET status=?, finished_at=?, result=?"
                " WHERE id=? AND status IN ('pending','claimed')",
                (status, now, result[:4000], action_id),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    def recent_actions(self, server_key: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            cursor = self._conn.execute(
                "SELECT id, action, target, status, created_at, claimed_at,"
                " finished_at, result FROM actions"
                " WHERE server_key=? ORDER BY id DESC LIMIT ?",
                (server_key, limit),
            )
            rows = cursor.fetchall()
        keys = (
            "id",
            "action",
            "target",
            "status",
            "created_at",
            "claimed_at",
            "finished_at",
            "result",
        )
        return [dict(zip(keys, row)) for row in rows]

    def pending_count(self, server_key: str) -> int:
        with self._lock:
            cursor = self._conn.execute(
                "SELECT COUNT(*) FROM actions"
                " WHERE server_key=? AND status IN ('pending','claimed')",
                (server_key,),
            )
            return int(cursor.fetchone()[0])

    def save_capacity(self, server_key: str, doc: dict[str, Any], now: int) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO capacity(server_key, ts, payload) VALUES (?,?,?)"
                " ON CONFLICT(server_key) DO UPDATE SET ts=excluded.ts,"
                " payload=excluded.payload",
                (server_key, int(now), json.dumps(doc)),
            )
            self._conn.commit()

    def load_capacity(self, server_key: str) -> tuple[int, dict[str, Any]] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT ts, payload FROM capacity WHERE server_key=?", (server_key,)
            ).fetchone()
        if not row:
            return None
        return int(row[0]), json.loads(row[1])

    def capacity_key_set(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute("SELECT server_key FROM capacity").fetchall()
        return {row[0] for row in rows}

    def add_traffic(self, server_key: str, iface: str, rx: int, tx: int, now: int) -> None:
        """Accumulate WAN counter deltas into the UTC day bucket of `now`.

        No previous sample or a changed iface -> baseline only (delta 0).
        A counter smaller than last time means a reset: count it from zero.
        """
        day = utc_day(now)
        with self._lock, self._conn:  # one transaction: commit, or rollback on error
            last = self._conn.execute(
                "SELECT iface, rx, tx FROM traffic_last WHERE server_key=?",
                (server_key,),
            ).fetchone()
            if last is None or last[0] != iface:
                d_rx = d_tx = 0
            else:
                d_rx = rx - last[1] if rx >= last[1] else rx
                d_tx = tx - last[2] if tx >= last[2] else tx
            self._conn.execute(
                "INSERT INTO traffic_daily(server_key, day, rx, tx) VALUES (?,?,?,?)"
                " ON CONFLICT(server_key, day) DO UPDATE SET"
                " rx=traffic_daily.rx+excluded.rx, tx=traffic_daily.tx+excluded.tx",
                (server_key, day, d_rx, d_tx),
            )
            self._conn.execute(
                "INSERT INTO traffic_last(server_key, iface, rx, tx, ts) VALUES (?,?,?,?,?)"
                " ON CONFLICT(server_key) DO UPDATE SET iface=excluded.iface,"
                " rx=excluded.rx, tx=excluded.tx, ts=excluded.ts",
                (server_key, iface, rx, tx, int(now)),
            )

    def traffic_summary(self, server_key: str, now: int) -> dict[str, Any] | None:
        day = utc_day(now)
        month = day[:7]
        with self._lock:
            since, month_rx, month_tx = self._conn.execute(
                "SELECT MIN(day), SUM(rx), SUM(tx) FROM traffic_daily"
                " WHERE server_key=? AND substr(day, 1, 7)=?",
                (server_key, month),
            ).fetchone()
            today = self._conn.execute(
                "SELECT rx, tx FROM traffic_daily WHERE server_key=? AND day=?",
                (server_key, day),
            ).fetchone()
        if since is None:
            return None
        return {
            "month": month,
            "day": day,
            "since": since,
            "month_rx": int(month_rx),
            "month_tx": int(month_tx),
            "today_rx": int(today[0]) if today else 0,
            "today_tx": int(today[1]) if today else 0,
        }

    def peaks(self, server_id: int, hours: float = 24.0) -> dict[str, Any]:
        cutoff = int(time.time() - hours * 3600)
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(cpu), MAX(net_in), MAX(net_out) FROM metrics"
                " WHERE server_id=? AND ts>=?",
                (server_id, cutoff),
            ).fetchone()
        return {"cpu": row[0], "net_in": row[1], "net_out": row[2]}

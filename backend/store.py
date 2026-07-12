"""SQLite storage: metric ring history + latest ingest payload per server."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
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
"""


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

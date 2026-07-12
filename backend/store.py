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

"""Background task: keep a live snapshot from the Nezha v2 WebSocket stream."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import math
import re
import time
from typing import Any

import websockets

from store import Store

log = logging.getLogger("nezha")

# Friendly display names keyed by the raw Nezha server name.
# Customize this map for your fleet — examples only, no real inventory.
SERVER_DISPLAY_NAMES = {
    "edge-nas-01": "Edge NAS",
    "lab-nuc-01": "Lab NUC",
    "workstation-gpu": "GPU Workstation",
    "cloud-primary": "Cloud Primary",
    "cloud-standby": "Cloud Standby",
    "pi-cluster-a": "Raspberry Pi A",
    "pi-cluster-b": "Raspberry Pi B",
}

LOCAL_PREFIX = "loc-"


def safe_float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def normalize_rfc3339(value: str) -> str:
    # Nezha emits nanosecond timestamps; Python only parses up to microseconds.
    normalized = value.replace("Z", "+00:00")
    return re.sub(r"(\.\d{6})\d+(?=[+-]\d{2}:\d{2}$)", r"\1", normalized)


def parse_timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value:
        return 0.0
    try:
        return dt.datetime.fromisoformat(normalize_rfc3339(value)).timestamp()
    except ValueError:
        return 0.0


def max_temperature(state: dict[str, Any]) -> float | None:
    sensors = state.get("temperatures")
    if not isinstance(sensors, list):
        return None
    values = [
        safe_float(s.get("Temperature", s.get("temperature")))
        for s in sensors
        if isinstance(s, dict)
    ]
    values = [v for v in values if v]
    return max(values) if values else None


def health_level(cpu: float, mem: float, disk: float, temp: float | None) -> str:
    t = temp or 0.0
    if cpu >= 90 or mem >= 95 or disk >= 95 or t >= 85:
        return "critical"
    if cpu >= 75 or mem >= 85 or disk >= 85 or t >= 70:
        return "warning"
    return "ok"


def summarize_server(
    server: dict[str, Any], now: float, offline_after: int
) -> dict[str, Any]:
    raw_name = str(server.get("name") or f"Server-{server.get('id', '?')}")
    host = server.get("host") if isinstance(server.get("host"), dict) else {}
    state = server.get("state") if isinstance(server.get("state"), dict) else {}
    last_active = parse_timestamp(server.get("last_active"))
    online = bool(state) and last_active > 0 and now - last_active <= offline_after

    mem_total = safe_float(host.get("mem_total"))
    disk_total = safe_float(host.get("disk_total"))
    cpu = safe_float(state.get("cpu"))
    mem_used = safe_float(state.get("mem_used"))
    disk_used = safe_float(state.get("disk_used"))
    temp = max_temperature(state)

    mem_pct = mem_used * 100 / mem_total if mem_total else 0.0
    disk_pct = disk_used * 100 / disk_total if disk_total else 0.0

    return {
        "id": server.get("id"),
        "key": raw_name,
        "name": SERVER_DISPLAY_NAMES.get(raw_name, raw_name),
        "group": "local" if raw_name.startswith(LOCAL_PREFIX) else "cloud",
        "online": online,
        "last_active": last_active,
        "uptime": safe_float(state.get("uptime")),
        "cpu": round(cpu, 1),
        "mem_pct": round(mem_pct, 1),
        "mem_used": mem_used,
        "mem_total": mem_total,
        "disk_pct": round(disk_pct, 1),
        "disk_used": disk_used,
        "disk_total": disk_total,
        "net_in": safe_float(state.get("net_in_speed")),
        "net_out": safe_float(state.get("net_out_speed")),
        "transfer_in": safe_float(state.get("net_in_transfer")),
        "transfer_out": safe_float(state.get("net_out_transfer")),
        "load1": safe_float(state.get("load_1")),
        "load5": safe_float(state.get("load_5")),
        "load15": safe_float(state.get("load_15")),
        "temp": temp,
        "tcp": safe_float(state.get("tcp_conn_count")),
        "udp": safe_float(state.get("udp_conn_count")),
        "processes": safe_float(state.get("process_count")),
        "health": (
            health_level(cpu, mem_pct, disk_pct, temp) if online else "offline"
        ),
        "platform": str(host.get("platform") or ""),
        "platform_version": str(host.get("platform_version") or ""),
        "cpu_model": ", ".join(host.get("cpu") or [])
        if isinstance(host.get("cpu"), list)
        else str(host.get("cpu") or ""),
        "arch": str(host.get("arch") or ""),
        "virtualization": str(host.get("virtualization") or ""),
        "boot_time": safe_float(host.get("boot_time")),
    }


def snapshot_now(snapshot: dict[str, Any]) -> float:
    raw = snapshot.get("now")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return time.time()
    return value / 1000.0 if value > 100_000_000_000 else value


class NezhaFeed:
    """Holds the latest processed snapshot and persists history points."""

    def __init__(
        self,
        ws_url: str,
        token: str,
        origin: str,
        store: Store,
        offline_after: int = 120,
        history_interval: int = 15,
    ) -> None:
        self.ws_url = ws_url
        self.token = token
        self.origin = origin
        self.store = store
        self.offline_after = offline_after
        self.history_interval = history_interval
        self.servers: list[dict[str, Any]] = []
        self.updated_at: float = 0.0
        self._last_history_write = 0.0
        self._listeners: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=4)
        self._listeners.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._listeners.discard(queue)

    def _notify(self) -> None:
        for queue in list(self._listeners):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(True)

    def _handle_snapshot(self, snapshot: dict[str, Any]) -> None:
        now = snapshot_now(snapshot)
        raw_servers = [
            s for s in (snapshot.get("servers") or []) if isinstance(s, dict)
        ]
        self.servers = sorted(
            (summarize_server(s, now, self.offline_after) for s in raw_servers),
            key=lambda item: int(safe_float(item["id"])),
        )
        self.updated_at = time.time()

        if time.time() - self._last_history_write >= self.history_interval:
            rows = [
                (
                    int(safe_float(s["id"])),
                    int(time.time()),
                    s["cpu"],
                    s["mem_pct"],
                    s["disk_pct"],
                    s["net_in"],
                    s["net_out"],
                    s["load1"],
                    s["temp"],
                )
                for s in self.servers
                if s["online"]
            ]
            if rows:
                self.store.record_metrics(rows)
            self._last_history_write = time.time()
        self._notify()

    async def run(self) -> None:
        prune_at = 0.0
        while True:
            try:
                async with websockets.connect(
                    self.ws_url,
                    additional_headers={"Authorization": f"Bearer {self.token}"},
                    origin=self.origin,
                    ping_interval=30,
                    ping_timeout=15,
                ) as connection:
                    log.info("connected to nezha ws")
                    async for raw in connection:
                        if isinstance(raw, bytes):
                            raw = raw.decode()
                        try:
                            payload = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(payload, dict):
                            data = payload.get("data")
                            if isinstance(data, dict) and "servers" in data:
                                payload = data
                            if "servers" in payload:
                                self._handle_snapshot(payload)
                        if time.time() > prune_at:
                            self.store.prune()
                            prune_at = time.time() + 3600
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # reconnect on any transport error
                log.warning("nezha ws disconnected: %s; retrying in 5s", exc)
                await asyncio.sleep(5)

"""Capacity document ingest + GET assembly (pure logic; never imports main)."""

from __future__ import annotations

from typing import Any

MAX_CAPACITY_BYTES = 512 * 1024
MAX_KEY_CHARS = 128
MAX_IFACE_CHARS = 32
PEAK_HOURS = 24

_DICT_FIELDS = ("host", "orphans", "plan")
_LIST_FIELDS = ("projects", "ports", "shared", "errors")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_capacity(payload: dict) -> tuple[str, dict]:
    """Trust boundary: return (server_key, doc) or raise ValueError(reason)."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    key = payload.get("capacity_key")
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_CHARS:
        raise ValueError("capacity_key must be a 1-128 char string")
    doc = payload.get("capacity")
    if not isinstance(doc, dict):
        raise ValueError("capacity must be an object")
    if not _is_int(doc.get("schema")) or doc["schema"] != 1:
        raise ValueError("unsupported capacity schema")
    for field in _DICT_FIELDS:
        if field in doc and not isinstance(doc[field], dict):
            raise ValueError(f"{field} must be an object")
    for field in _LIST_FIELDS:
        if field in doc and not isinstance(doc[field], list):
            raise ValueError(f"{field} must be a list")
    collected = doc.get("collected_at")
    if isinstance(collected, bool) or not isinstance(collected, (int, float)):
        raise ValueError("collected_at must be a number")
    return key, doc


def _valid_counters(counters: Any) -> bool:
    if not isinstance(counters, dict):
        return False
    iface = counters.get("iface")
    if not isinstance(iface, str) or not 1 <= len(iface) <= MAX_IFACE_CHARS:
        return False
    return all(
        _is_int(counters.get(name)) and counters[name] >= 0
        for name in ("rx_bytes", "tx_bytes")
    )


def ingest_capacity(store: Any, payload: dict, now: float) -> dict[str, str]:
    key, doc = validate_capacity(payload)
    store.save_capacity(key, doc, int(now))
    counters = doc.get("counters")
    # Bad counters never reject the document; they only skip traffic accumulation.
    if _valid_counters(counters):
        store.add_traffic(
            key, counters["iface"], counters["rx_bytes"], counters["tx_bytes"], int(now)
        )
    return {"status": "ok", "kind": "capacity"}


def capacity_response(store: Any, server: dict, now: float) -> dict[str, Any] | None:
    loaded = store.load_capacity(server["key"])
    if loaded is None:
        return None
    received_at, doc = loaded
    return {
        "server_id": server["id"],
        "received_at": received_at,
        "age": round(max(0.0, now - received_at), 1),
        "capacity": doc,
        "traffic": store.traffic_summary(server["key"], int(now)),
        "peaks": {"hours": PEAK_HOURS, **store.peaks(server["id"], float(PEAK_HOURS))},
    }

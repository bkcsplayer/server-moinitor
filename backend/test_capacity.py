"""Self-check for the capacity backend: Store traffic/capacity methods + capacity.py.

Run: MONITOR_STATIC_DIR=/nonexistent python backend/test_capacity.py
"""

from __future__ import annotations

import os
import time

os.environ.setdefault("MONITOR_DB", ":memory:")
os.environ.setdefault("MONITOR_INGEST_TOKEN", "test-only-not-a-real-token")

from store import Store  # noqa: E402


def test_traffic_accumulates_across_utc_days_resets_and_iface_change() -> None:
    s = Store(":memory:")
    key = "Mock-node"
    t0, t1, t2, t3, t4 = 1796083080, 1796083140, 1796083230, 1796083290, 1796083350
    s.add_traffic(key, "eth0", 1000, 2000, t0)
    assert s.traffic_summary(key, t0) == {
        "month": "2026-11",
        "day": "2026-11-30",
        "since": "2026-11-30",
        "month_rx": 0,
        "month_tx": 0,
        "today_rx": 0,
        "today_tx": 0,
    }, s.traffic_summary(key, t0)
    s.add_traffic(key, "eth0", 1500, 2600, t1)
    summary = s.traffic_summary(key, t1)
    assert summary["month"] == "2026-11", summary
    assert summary["day"] == "2026-11-30", summary
    assert summary["since"] == "2026-11-30", summary
    assert summary["month_rx"] == 500 and summary["month_tx"] == 600, summary
    s.add_traffic(key, "eth0", 1700, 2900, t2)
    s.add_traffic(key, "eth0", 100, 50, t3)  # counter reset -> counted from zero
    s.add_traffic(key, "eth1", 5000, 5000, t4)  # iface change -> baseline only
    assert s.traffic_summary(key, t4) == {
        "month": "2026-12",
        "day": "2026-12-01",
        "since": "2026-12-01",
        "month_rx": 300,
        "month_tx": 350,
        "today_rx": 300,
        "today_tx": 350,
    }, s.traffic_summary(key, t4)
    assert s.traffic_summary("Mock-none", t4) is None


def test_capacity_roundtrip_and_key_set() -> None:
    s = Store(":memory:")
    assert s.capacity_key_set() == set()
    s.save_capacity("Mock-node", {"schema": 1, "x": 1}, 1000)
    assert s.capacity_key_set() == {"Mock-node"}
    assert s.load_capacity("Mock-node") == (1000, {"schema": 1, "x": 1})
    assert s.load_capacity("Mock-other") is None
    s.save_capacity("Mock-node", {"schema": 1, "x": 2}, 2000)
    assert s.load_capacity("Mock-node") == (2000, {"schema": 1, "x": 2})
    assert s.capacity_key_set() == {"Mock-node"}


def test_peaks_last_24h() -> None:
    s = Store(":memory:")
    now = int(time.time())
    s.record_metrics(
        [
            (1, now - 100, 10.0, 0, 0, 100.0, 50.0, 0, None),
            (1, now - 200, 46.7, 0, 0, 4750000.0, 1200000.0, 0, None),
            (1, now - 300, 20.0, 0, 0, 200.0, 900.0, 0, None),
            (1, now - 2 * 86400, 99.0, 0, 0, 9e9, 9e9, 0, None),
        ]
    )
    assert s.peaks(1) == {"cpu": 46.7, "net_in": 4750000.0, "net_out": 1200000.0}, s.peaks(1)
    assert s.peaks(2) == {"cpu": None, "net_in": None, "net_out": None}, s.peaks(2)


OK_DOC = {
    "schema": 1,
    "collected_at": 1796083080,
    "host": {},
    "projects": [],
    "ports": [],
    "counters": {"iface": "eth0", "rx_bytes": 1000, "tx_bytes": 2000},
}


def _payload(doc: dict, key: str = "Mock-node") -> dict:
    return {"kind": "capacity", "capacity_key": key, "capacity": doc}


def test_validate_capacity_accepts_ok_and_rejects_bad_shapes() -> None:
    from capacity import validate_capacity

    assert validate_capacity(_payload(OK_DOC)) == ("Mock-node", OK_DOC)
    bad = [
        _payload(dict(OK_DOC, schema=2)),
        {"kind": "capacity", "capacity_key": "Mock-node", "capacity": [OK_DOC]},
        _payload(dict(OK_DOC, projects={})),
        _payload(OK_DOC, key=""),
        _payload(OK_DOC, key="M" * 129),
        _payload(dict(OK_DOC, collected_at="x")),
    ]
    for payload in bad:
        try:
            validate_capacity(payload)
        except ValueError:
            continue
        raise AssertionError(f"accepted bad payload: {payload!r}")


def test_ingest_accumulates_and_response_shape() -> None:
    from capacity import capacity_response, ingest_capacity

    s = Store(":memory:")
    assert ingest_capacity(s, _payload(OK_DOC), 1796083080) == {"status": "ok", "kind": "capacity"}
    second = dict(OK_DOC, counters={"iface": "eth0", "rx_bytes": 1500, "tx_bytes": 2600})
    assert ingest_capacity(s, _payload(second), 1796083140) == {"status": "ok", "kind": "capacity"}
    body = capacity_response(s, {"id": 1, "key": "Mock-node"}, 1796083163.4)
    assert body["traffic"]["month_rx"] == 500, body
    assert body["traffic"]["month_tx"] == 600, body
    assert body["age"] == 23.4, body
    assert body["peaks"]["hours"] == 24, body
    assert body["capacity"] == second, body
    assert body["server_id"] == 1, body


def test_bad_counters_store_doc_but_skip_traffic() -> None:
    from capacity import ingest_capacity

    for value in (-1, True, "5"):
        s = Store(":memory:")
        doc = dict(OK_DOC, counters={"iface": "eth0", "rx_bytes": value, "tx_bytes": 2000})
        assert ingest_capacity(s, _payload(doc), 1796083080) == {"status": "ok", "kind": "capacity"}
        assert s.load_capacity("Mock-node")[1] == doc, value
        assert s.traffic_summary("Mock-node", 1796083080) is None, value


def test_capacity_response_none_without_data() -> None:
    from capacity import capacity_response

    s = Store(":memory:")
    assert capacity_response(s, {"id": 1, "key": "Mock-never"}, 1796083080) is None



def test_mock_doc_shape() -> None:
    import json
    import pathlib

    path = pathlib.Path(__file__).resolve().parent / "capacity_mock.json"
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    assert set(doc) == {
        "schema", "is_mock", "collected_at", "probe_at", "sizes_at", "host", "plan",
        "counters", "sites", "projects", "orphans", "shared", "ports",
        "disk_projects_bytes", "reservations", "errors",
    }, sorted(doc)
    assert set(doc["host"]) == {
        "cpus", "load", "mem_total", "mem_available", "mem_free", "disk_total",
        "disk_used", "disk_free", "wan_iface", "ipv4", "ipv6", "tailscale",
    }, sorted(doc["host"])
    assert set(doc["plan"]) == {"quota_bytes", "bandwidth_bps", "quota_basis"}, doc["plan"]
    project_keys = {
        "name", "kind", "domains", "running", "expected", "pm2_status", "restarts",
        "unhealthy", "cpu", "mem_bytes", "disk_bytes", "dbs", "workloads", "ports", "note",
    }
    for project in doc["projects"]:
        assert set(project) == project_keys, (project["name"], sorted(project))
    port_keys = {"port", "proto", "scope", "v4", "v6", "owner", "owner_type", "project", "tag"}
    for port in doc["ports"]:
        assert set(port) == port_keys, port
    assert set(doc["orphans"]) == {"workloads", "domains", "nginx_bak", "dbs"}, doc["orphans"]

    assert doc["schema"] == 1
    assert doc["is_mock"] is True
    assert len(doc["projects"]) == 18, len(doc["projects"])
    assert len(doc["orphans"]["workloads"]) == 3
    assert len(doc["orphans"]["domains"]) == 2
    assert doc["orphans"]["nginx_bak"] == 7
    assert len(doc["shared"]) == 3
    assert len(doc["ports"]) == 25, len(doc["ports"])
    assert doc["plan"] == {"quota_bytes": None, "bandwidth_bps": None, "quota_basis": "out"}
    assert doc["reservations"] is None

    names = [p["name"] for p in doc["projects"]]
    names += [w["name"] for p in doc["projects"] for w in p["workloads"]]
    names += [w["name"] for w in doc["orphans"]["workloads"]]
    names += [s["name"] for s in doc["shared"]]
    for name in names:
        assert name.startswith("Mock-"), name
    domains = [d["name"] for p in doc["projects"] for d in p["domains"]]
    domains += [d["name"] for d in doc["orphans"]["domains"]]
    for domain in domains:
        assert domain.endswith(".example.com"), domain

    assert doc["host"]["mem_total"] == 8268000000
    assert doc["host"]["disk_total"] == 240000000000
    assert doc["disk_projects_bytes"] == 63000000000


if __name__ == "__main__":
    tests = [
        (name, fn)
        for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    assert len(tests) >= 8, len(tests)
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print("all checks passed")

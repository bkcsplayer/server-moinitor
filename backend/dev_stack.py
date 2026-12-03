"""Local dev stack: fake Nezha WebSocket + the real backend (uvicorn) + Mock capacity seed.

Usage:
  python backend/dev_stack.py --check
      Temp DB, random free ports, runtime-random tokens; drives the real HTTP API
      end to end and prints DEV-STACK-CHECK-OK (exit 0) or the failed check (exit 1).
  python backend/dev_stack.py --serve [--configured] [--port 5850]
      Same stack, kept running: fake Nezha on 127.0.0.1:5851, frontend/dist served,
      Mock capacity re-seeded every 15 s. Open the printed URL; Ctrl-C to stop.

Only ever talks to 127.0.0.1. Every seeded name carries the visible `Mock-` marker.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import pathlib
import secrets
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request

import uvicorn
import websockets

try:
    from websockets.asyncio.server import serve as ws_serve
except ImportError:  # websockets < 13; reported with exit 3 in main()
    ws_serve = None

NODE_ID = 1
NODE_KEY = "Mock-cloud-node-01"
FAKE_NEZHA_PORT = 5851
DEFAULT_SERVE_PORT = 5850
HOST = "127.0.0.1"
MOCK_PATH = pathlib.Path(__file__).resolve().parent / "capacity_mock.json"
ROOT = pathlib.Path(__file__).resolve().parent.parent

USAGE = "usage: python backend/dev_stack.py --check | --serve [--configured] [--port N]"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def seed_body(now: int, configured: bool, rx: int, tx: int) -> dict:
    """Ingest body for the Mock capacity doc (a fresh parse = a deep copy every call)."""
    with open(MOCK_PATH, encoding="utf-8") as fh:
        doc = json.load(fh)
    doc["collected_at"] = now - 23
    doc["probe_at"] = now - 180
    doc["sizes_at"] = now - 2460
    doc["counters"] = {"iface": "eth0", "rx_bytes": rx, "tx_bytes": tx}
    if configured:
        doc["plan"] = {"quota_bytes": 5000000000000, "bandwidth_bps": 1000000000, "quota_basis": "out"}
        doc["reservations"] = {"entries": [{"start": 5820, "end": 5822, "name": "Mock-lab"}], "skipped": 0}
    return {"kind": "capacity", "capacity_key": NODE_KEY, "capacity": doc}


def nezha_frame(now: float) -> dict:
    """One fake Nezha v2 snapshot; mild sine variation so history sparklines are not flat."""
    wave = math.sin(now * 2 * math.pi / 600)
    return {
        "now": int(now * 1000),
        "servers": [
            {
                "id": NODE_ID,
                "name": NODE_KEY,
                "host": {
                    "mem_total": 8268000000,
                    "disk_total": 240000000000,
                    "platform": "ubuntu",
                    "arch": "x86_64",
                },
                "state": {
                    "cpu": 20 + 5 * wave,
                    "mem_used": 1933000000 + 100000000 * wave,
                    "disk_used": 101000000000,
                    "net_in_speed": 75000 + 25000 * wave,
                    "net_out_speed": 262500 + 100000 * math.cos(now * 2 * math.pi / 600),
                    "uptime": 3600 * 24 * 41 + int(now) % 86400,
                    "load_1": 0.52,
                },
                "last_active": int(now),
            }
        ],
    }


async def fake_nezha_handler(connection) -> None:
    try:
        while True:
            await connection.send(json.dumps(nezha_frame(time.time())))
            await asyncio.sleep(2)
    except websockets.exceptions.ConnectionClosed:
        pass  # the backend disconnected (shutdown); nothing to clean up


_base_url = ""
# Never route loopback calls through a system HTTP proxy.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_sync(method: str, path: str, body: dict | bytes | None, token: str | None) -> tuple[int, object]:
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(_base_url + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token is not None:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with _opener.open(req, timeout=10) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, None


async def http(method: str, path: str, body: dict | bytes | None = None, token: str | None = None) -> tuple[int, object]:
    """(status, parsed JSON or None). POSTs default to the runtime ingest token."""
    if token is None and method == "POST":
        token = os.environ["MONITOR_INGEST_TOKEN"]
    return await asyncio.to_thread(_http_sync, method, path, body, token)


async def wait_node(timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            status, data = await http("GET", "/api/servers")
        except OSError:
            status, data = 0, None
        if status == 200 and any(s.get("id") == NODE_ID for s in data["servers"]):
            return
        await asyncio.sleep(0.5)
    raise CheckFailed(f"node {NODE_ID} did not appear in /api/servers within {timeout}s")


class CheckFailed(Exception):
    pass


def prepare_env(fake_port: int, static_dir: str, db_dir: str) -> None:
    """Must run BEFORE `import main`: main reads these at import time."""
    os.environ["MONITOR_DB"] = os.path.join(db_dir, "dev-capacity.db")
    os.environ["MONITOR_INGEST_TOKEN"] = secrets.token_hex(16)
    os.environ["NEZHA_API_TOKEN"] = secrets.token_hex(16)
    os.environ["NEZHA_WS_URL"] = f"ws://{HOST}:{fake_port}/api/v1/ws/server"
    os.environ["MONITOR_STATIC_DIR"] = static_dir


async def run_stack(port: int, fake_port: int, body) -> int:
    """Start fake Nezha + uvicorn(main.app) in this loop, run `body()`, then stop both."""
    global _base_url
    import main as backend  # noqa: PLC0415 -- env must be prepared first

    _base_url = f"http://{HOST}:{port}"
    async with ws_serve(fake_nezha_handler, HOST, fake_port):
        server = uvicorn.Server(uvicorn.Config(backend.app, host=HOST, port=port, log_level="warning"))
        serving = asyncio.create_task(server.serve())
        try:
            while not server.started:
                if serving.done():
                    raise CheckFailed(f"backend failed to start on port {port}")
                await asyncio.sleep(0.05)
            return await body()
        finally:
            server.should_exit = True
            await serving


LEGACY_ROW_KEYS = (
    "id key name group online last_active uptime cpu mem_pct mem_used mem_total disk_pct"
    " disk_used disk_total net_in net_out transfer_in transfer_out load1 load5 load15 temp"
    " tcp udp processes health platform platform_version cpu_model arch virtualization boot_time"
).split()
SEED_COUNTERS = ((10000000000, 20000000000), (122000000000, 320000000000))
MONTH_TOTAL = 412000000000


def expect(cond: bool, message: str) -> None:
    if not cond:
        raise CheckFailed(message)


async def seed(configured: bool, rx: int, tx: int) -> int:
    status, _ = await http("POST", "/api/ingest", seed_body(int(time.time()), configured, rx, tx))
    return status


async def check_body() -> int:
    cap = f"/api/servers/{NODE_ID}/capacity"
    await wait_node()  # (a)
    status, _ = await http("GET", cap)  # (b)
    expect(status == 404, f"(b) capacity before seeding: expected 404, got {status}")
    status, _ = await http("GET", "/api/servers/99/capacity")
    expect(status == 404, f"(b) unknown server capacity: expected 404, got {status}")
    status, _ = await http("POST", "/api/ingest", {"server_key": NODE_KEY, "system": {"os": "Mock-OS"}})
    expect(status == 200, f"(c) plain ingest: expected 200, got {status}")
    for rx, tx in SEED_COUNTERS:  # (d)
        status = await seed(False, rx, tx)
        expect(status == 200, f"(d) seed: expected 200, got {status}")

    status, data = await http("GET", cap)  # (e)
    expect(status == 200, f"(e) capacity after seeding: expected 200, got {status}")
    doc = data["capacity"]
    expect(doc.get("is_mock") is True, "(e) capacity.is_mock is not True")
    expect(any(p["name"].startswith("Mock-") for p in doc["projects"]), "(e) no Mock- project name")
    traffic = data["traffic"] or {}
    total = traffic.get("month_rx", 0) + traffic.get("month_tx", 0)
    expect(total == MONTH_TOTAL, f"(e) month rx+tx: expected {MONTH_TOTAL}, got {total}")
    expect(doc["plan"]["quota_bytes"] is None, "(e) plan.quota_bytes should be None")
    expect(doc["plan"]["quota_basis"] == "out", "(e) plan.quota_basis should be out")
    expect(data["peaks"]["hours"] == 24, "(e) peaks.hours should be 24")

    status, data = await http("GET", "/api/servers")  # (f)
    row = next((s for s in data["servers"] if s.get("id") == NODE_ID), {})
    expect(row.get("has_capacity") is True, "(f) /api/servers has_capacity is not True")
    expect(row.get("has_detail") is True, "(f) /api/servers has_detail is not True")
    missing = [k for k in LEGACY_ROW_KEYS if k not in row]
    expect(not missing, f"(f) /api/servers row lost legacy keys: {missing}")

    status, data = await http("GET", f"/api/servers/{NODE_ID}")  # (g)
    expect(data.get("has_capacity") is True, "(g) detail has_capacity is not True")
    ingest = data.get("ingest") or {}
    expect((ingest.get("system") or {}).get("os") == "Mock-OS", "(g) plain ingest was overwritten")

    status = await seed(True, *SEED_COUNTERS[-1])  # (h)
    expect(status == 200, f"(h) configured seed: expected 200, got {status}")
    status, data = await http("GET", cap)
    expect(data["capacity"]["plan"]["quota_bytes"] == 5000000000000, "(h) quota_bytes not configured")
    expect(bool((data["capacity"]["reservations"] or {}).get("entries")), "(h) reservations empty")

    bad = seed_body(int(time.time()), False, *SEED_COUNTERS[-1])  # (i)
    bad["capacity"]["schema"] = 2
    status, _ = await http("POST", "/api/ingest", bad)
    expect(status == 400, f"(i) schema 2: expected 400, got {status}")
    status, _ = await http("POST", "/api/ingest", seed_body(int(time.time()), False, 0, 0), token="wrong-" + secrets.token_hex(8))
    expect(status == 401, f"(i) wrong token: expected 401, got {status}")
    big = seed_body(int(time.time()), False, *SEED_COUNTERS[-1])
    big["capacity"]["errors"] = ["Mock-padding " + "x" * (600 * 1024)]
    status, _ = await http("POST", "/api/ingest", big)
    expect(status == 413, f"(i) oversized body: expected 413, got {status}")
    return 0


def run_check() -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as db_dir:
        port, fake_port = free_port(), free_port()
        prepare_env(fake_port, str(ROOT / "nonexistent-static-dir"), db_dir)
        try:
            asyncio.run(run_stack(port, fake_port, check_body))
        except CheckFailed as exc:
            print(f"DEV-STACK-CHECK-FAILED: {exc}")
            return 1
    print("DEV-STACK-CHECK-OK")
    return 0


RESEED_EVERY = 15


def serve_body(port: int, configured: bool):
    async def body() -> int:
        for rx, tx in SEED_COUNTERS:
            expect(await seed(configured, rx, tx) == 200, "initial seed rejected")
        print(f"serving http://{HOST}:{port}/#/capacity/{NODE_ID}", flush=True)
        while True:  # same final counters: refreshes freshness only, month total stays 412 GB
            await asyncio.sleep(RESEED_EVERY)
            await seed(configured, *SEED_COUNTERS[-1])

    return body


def run_serve(port: int, configured: bool) -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as db_dir:
        prepare_env(FAKE_NEZHA_PORT, str(ROOT / "frontend" / "dist"), db_dir)
        try:
            return asyncio.run(run_stack(port, FAKE_NEZHA_PORT, serve_body(port, configured)))
        except KeyboardInterrupt:
            return 0
        except CheckFailed as exc:
            print(f"DEV-STACK-SERVE-FAILED: {exc}")
            return 1


def parse_args(argv: list[str]) -> argparse.Namespace | None:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--configured", action="store_true")
    parser.add_argument("--port", type=int, default=DEFAULT_SERVE_PORT)
    try:
        args, extra = parser.parse_known_args(argv)
    except SystemExit:
        return None
    if extra or args.check == args.serve:
        return None
    if args.check and (args.configured or "--port" in argv):
        return None
    return args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args is None:
        print(USAGE, file=sys.stderr)
        return 2
    major = int(websockets.__version__.split(".")[0])
    if major < 14 or ws_serve is None:
        print(
            f"websockets >= 14 required (found {websockets.__version__}); "
            "pip install -U websockets",
            file=sys.stderr,
        )
        return 3
    if args.check:
        return run_check()
    return run_serve(args.port, args.configured)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

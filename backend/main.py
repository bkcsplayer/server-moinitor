"""Monitor dashboard backend: Nezha aggregation + node ingest + frontend API."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import pathlib
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from capacity import MAX_CAPACITY_BYTES, capacity_response, ingest_capacity
from nezha import NezhaFeed, health_level
from store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("main")

BASE_DIR = pathlib.Path(__file__).resolve().parent
STATIC_DIR = pathlib.Path(
    os.environ.get("MONITOR_STATIC_DIR", BASE_DIR.parent / "frontend" / "dist")
)
DB_PATH = os.environ.get("MONITOR_DB", str(BASE_DIR / "monitor.db"))
INGEST_TOKEN = os.environ.get("MONITOR_INGEST_TOKEN", "")
NEZHA_WS_URL = os.environ.get(
    "NEZHA_WS_URL", "ws://127.0.0.1:8008/api/v1/ws/server"
)
NEZHA_ORIGIN = os.environ.get("NEZHA_ORIGIN", "http://127.0.0.1:8008")
NEZHA_TOKEN = os.environ.get("NEZHA_API_TOKEN", "")

# Every collector pushes once a minute (systemd timer 60s+10s jitter, Windows
# scheduled task 1min, Synology loop 60s). 300s = four missed cycles, so a slow
# cycle never flaps, but a dead collector surfaces in minutes instead of never.
INGEST_STALE_AFTER = 300

ALLOWED_ACTIONS = {
    "reboot",
    "shutdown",
    "system_update",
    "runtime_update",
}
ALLOWED_RUNTIME_TARGETS = {
    "python",
    "node",
    "npm",
    "docker",
    "go",
    "rust",
    "java",
    "php",
    "ruby",
    "dotnet",
    "cuda",
    "pip",
    "pnpm",
    "yarn",
    "bun",
    "poetry",
    "uv",
    "conda",
    "gcc",
    "clang",
    "cmake",
    "git",
    "kubectl",
    "helm",
    "terraform",
    "ansible",
}

store = Store(DB_PATH)
feed = NezhaFeed(NEZHA_WS_URL, NEZHA_TOKEN, NEZHA_ORIGIN, store)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not NEZHA_TOKEN:
        log.warning("NEZHA_API_TOKEN is empty; nezha feed will fail to auth")
    task = asyncio.create_task(feed.run())
    yield
    task.cancel()


app = FastAPI(title="monitor-dashboard", lifespan=lifespan)


def check_ingest_auth(request: Request) -> None:
    if not INGEST_TOKEN:
        raise HTTPException(503, "ingest disabled: MONITOR_INGEST_TOKEN not set")
    header = request.headers.get("authorization", "")
    token = header.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(token, INGEST_TOKEN):
        raise HTTPException(401, "bad token")


def _overlay_storage(item: dict[str, Any], extra: dict[str, Any] | None) -> None:
    """Merge agent ingest into a server row, flagging how old that ingest is.

    A node whose collector died keeps rendering its last payload (pools, disks,
    logs, runtimes) as if it were current -- one Synology node showed a
    believable 5.2% disk figure for 15 days. Age travels with the data so the UI
    can mark it instead of the backend silently dropping it: a stale number the
    user can see is stale beats no number at all.
    """
    if not extra:
        return
    received = extra.get("_received_at")
    try:
        age = max(0.0, time.time() - float(received))
    except (TypeError, ValueError):
        age = None  # no timestamp -> unknown, and unknown is never treated as fresh
    item["ingest_age"] = age
    item["ingest_stale"] = age is None or age > INGEST_STALE_AFTER
    summary = extra.get("storage_summary") or {}
    pools = extra.get("pools") or []
    total = int(summary.get("total_bytes") or summary.get("total") or 0)
    used = int(summary.get("used_bytes") or summary.get("used") or 0)
    if not total and pools:
        total = sum(int(p.get("total_bytes") or p.get("total") or 0) for p in pools)
        used = sum(int(p.get("used_bytes") or p.get("used") or 0) for p in pools)
    if total > 0:
        item["disk_total"] = total
        item["disk_used"] = used
        item["disk_pct"] = round(used * 100 / total, 1)
        item["storage_source"] = "ingest"


def _overlay_ingest_liveness(item: dict[str, Any], extra: dict[str, Any] | None) -> None:
    """Keep nodes online when the collector is alive but the Nezha probe died.

    Synology nezha-agent can exit after self-update with no rc.d restart; the
    minute loop collector keeps pushing. Without this, a healthy NAS looks dead.
    """
    if not extra or item.get("ingest_stale") or item.get("online"):
        return
    item["nezha_offline"] = True
    item["online"] = True
    system = extra.get("system") or {}
    mem_total = int(system.get("mem_total") or 0)
    mem_avail = int(system.get("mem_available") or 0)
    if mem_total > 0:
        mem_used = max(mem_total - mem_avail, 0)
        item["mem_total"] = float(mem_total)
        item["mem_used"] = float(mem_used)
        item["mem_pct"] = round(mem_used * 100 / mem_total, 1)
    for key in ("load1", "load5", "load15"):
        if key in system:
            item[key] = float(system[key])
    item["health"] = health_level(
        float(item.get("cpu") or 0),
        float(item.get("mem_pct") or 0),
        float(item.get("disk_pct") or 0),
        item.get("temp"),
    )


def merged_servers() -> list[dict[str, Any]]:
    ingest_map = store.load_all_ingest()
    keys = store.capacity_key_set()
    servers = []
    for server in feed.servers:
        item = dict(server)
        extra = ingest_map.get(server["key"])
        item["has_detail"] = bool(extra)
        item["has_capacity"] = server["key"] in keys
        _overlay_storage(item, extra)
        _overlay_ingest_liveness(item, extra)
        servers.append(item)
    return servers


@app.get("/api/servers")
def api_servers() -> dict[str, Any]:
    return {"updated_at": feed.updated_at, "servers": merged_servers()}


@app.get("/api/servers/{server_id}")
def api_server_detail(server_id: int) -> dict[str, Any]:
    for server in feed.servers:
        if server["id"] == server_id:
            detail = dict(server)
            ingest = store.load_ingest(server["key"])
            detail["ingest"] = ingest
            detail["actions"] = store.recent_actions(server["key"], 15)
            detail["pending_actions"] = store.pending_count(server["key"])
            _overlay_storage(detail, ingest)
            _overlay_ingest_liveness(detail, ingest)
            detail["has_capacity"] = server["key"] in store.capacity_key_set()
            return detail
    raise HTTPException(404, "unknown server")


@app.get("/api/servers/{server_id}/history")
def api_server_history(server_id: int, hours: float = 1.0) -> dict[str, Any]:
    hours = max(0.1, min(hours, 48.0))
    return {"points": store.history(server_id, hours)}


@app.get("/api/servers/{server_id}/capacity")
def api_server_capacity(server_id: int) -> dict[str, Any]:
    server = _server_by_id(server_id)
    body = capacity_response(store, server, time.time())
    if body is None:
        raise HTTPException(404, "no capacity data")
    return body


def _server_by_id(server_id: int) -> dict[str, Any]:
    for server in feed.servers:
        if server["id"] == server_id:
            return server
    raise HTTPException(404, "unknown server")


@app.post("/api/servers/{server_id}/actions")
async def api_enqueue_action(server_id: int, request: Request) -> dict[str, Any]:
    """UI enqueues a whitelisted remote action for the agent to claim."""
    try:
        payload = json.loads(await request.body())
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "invalid json") from exc
    if not payload.get("confirm"):
        raise HTTPException(400, "confirm required")
    action = str(payload.get("action", "")).strip()
    target = str(payload.get("target") or "").strip() or None
    if action not in ALLOWED_ACTIONS:
        raise HTTPException(400, f"action not allowed: {action}")
    if action == "runtime_update":
        if not target or target not in ALLOWED_RUNTIME_TARGETS:
            raise HTTPException(400, "runtime target required / invalid")
    server = _server_by_id(server_id)
    if store.pending_count(server["key"]) >= 8:
        raise HTTPException(429, "too many pending actions")
    action_id = store.enqueue_action(server["key"], action, target)
    log.info(
        "action queued id=%s key=%s action=%s target=%s",
        action_id,
        server["key"],
        action,
        target,
    )
    return {
        "status": "queued",
        "id": action_id,
        "action": action,
        "target": target,
        "server_key": server["key"],
    }


@app.get("/api/servers/{server_id}/actions")
def api_list_actions(server_id: int) -> dict[str, Any]:
    server = _server_by_id(server_id)
    return {
        "actions": store.recent_actions(server["key"], 30),
        "pending": store.pending_count(server["key"]),
    }


@app.post("/api/actions/claim")
async def api_claim_actions(request: Request) -> dict[str, Any]:
    """Agents claim pending actions for their server_key."""
    check_ingest_auth(request)
    try:
        payload = json.loads(await request.body())
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "invalid json") from exc
    server_key = str(payload.get("server_key", "")).strip()
    if not server_key:
        raise HTTPException(400, "server_key required")
    claimed = store.claim_actions(server_key, limit=5)
    return {"actions": claimed}


@app.post("/api/actions/{action_id}/result")
async def api_action_result(action_id: int, request: Request) -> dict[str, str]:
    check_ingest_auth(request)
    try:
        payload = json.loads(await request.body())
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "invalid json") from exc
    status = str(payload.get("status", "")).strip()
    if status not in {"done", "failed"}:
        raise HTTPException(400, "status must be done|failed")
    result = str(payload.get("result") or "")
    if not store.finish_action(action_id, status, result):
        raise HTTPException(404, "action not found or already finished")
    return {"status": "ok"}


@app.post("/api/ingest")
async def api_ingest(request: Request) -> dict[str, str]:
    check_ingest_auth(request)
    body = await request.body()
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "invalid json") from exc
    if isinstance(payload, dict) and payload.get("kind") == "capacity":
        if len(body) > MAX_CAPACITY_BYTES:
            raise HTTPException(413, "capacity payload too large")
        try:
            return ingest_capacity(store, payload, time.time())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    server_key = str(payload.get("server_key", "")).strip()
    if not server_key:
        raise HTTPException(400, "server_key required")
    store.save_ingest(server_key, payload)
    return {"status": "ok"}


@app.websocket("/api/live")
async def api_live(ws: WebSocket) -> None:
    await ws.accept()
    queue = feed.subscribe()
    try:
        await ws.send_json({"updated_at": feed.updated_at, "servers": merged_servers()})
        while True:
            await queue.get()
            await ws.send_json(
                {"updated_at": feed.updated_at, "servers": merged_servers()}
            )
    except WebSocketDisconnect:
        pass
    finally:
        feed.unsubscribe(queue)


if STATIC_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str) -> FileResponse:
        candidate = STATIC_DIR / path
        if path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")

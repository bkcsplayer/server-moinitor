"""Monitor dashboard backend: Nezha aggregation + node ingest + frontend API."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import pathlib
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from nezha import NezhaFeed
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
    if not extra:
        return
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


def merged_servers() -> list[dict[str, Any]]:
    ingest_map = store.load_all_ingest()
    servers = []
    for server in feed.servers:
        item = dict(server)
        extra = ingest_map.get(server["key"])
        item["has_detail"] = bool(extra)
        _overlay_storage(item, extra)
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
            _overlay_storage(detail, ingest)
            return detail
    raise HTTPException(404, "unknown server")


@app.get("/api/servers/{server_id}/history")
def api_server_history(server_id: int, hours: float = 1.0) -> dict[str, Any]:
    hours = max(0.1, min(hours, 48.0))
    return {"points": store.history(server_id, hours)}


@app.post("/api/ingest")
async def api_ingest(request: Request) -> dict[str, str]:
    check_ingest_auth(request)
    try:
        payload = json.loads(await request.body())
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "invalid json") from exc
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

from __future__ import annotations

import asyncio
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import websockets
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIST = ROOT / "frontend" / "dist"


@dataclass
class Config:
    agent_url: str = "http://100.75.25.33:8787"
    token: str = ""
    host: str = "127.0.0.1"
    port: int = 8788
    dist_dir: str = str(DEFAULT_DIST)


def load_config(path: str | None = None) -> Config:
    cfg_path = Path(
        path or os.environ.get("NAS_DASHBOARD_CONFIG", "~/.config/nas-dashboard/config.toml")
    ).expanduser()
    data: dict[str, Any] = {}
    if cfg_path.exists():
        with open(cfg_path, "rb") as f:
            data = tomllib.load(f)
    return Config(
        agent_url=str(data.get("agent_url", "http://100.75.25.33:8787")).rstrip("/"),
        token=str(data.get("token", "")),
        host=str(data.get("host", "127.0.0.1")),
        port=int(data.get("port", 8788)),
        dist_dir=str(data.get("dist_dir", str(DEFAULT_DIST))),
    )


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or load_config()
    app = FastAPI(title="NAS Dashboard UI", version="0.1.0")
    dist = Path(cfg.dist_dir)
    allowed_hosts = {f"{cfg.host}:{cfg.port}"}
    if cfg.host in ("127.0.0.1", "localhost"):
        allowed_hosts |= {f"127.0.0.1:{cfg.port}", f"localhost:{cfg.port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}

    client = httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=5.0))

    @app.middleware("http")
    async def host_origin_guard(request: Request, call_next):
        host = request.headers.get("host", "")
        if host not in allowed_hosts:
            return JSONResponse({"detail": "invalid host"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin not in allowed_origins:
            return JSONResponse({"detail": "invalid origin"}, status_code=403)
        return await call_next(request)

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "service": "nas-dashboard-ui", "agent_url": cfg.agent_url}

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def proxy_api(path: str, request: Request) -> Response:
        if not cfg.token:
            return JSONResponse({"detail": "PC config missing agent token"}, status_code=503)
        url = f"{cfg.agent_url}/api/{path}"
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in ("host", "content-length", "connection", "authorization")
        }
        headers["Authorization"] = f"Bearer {cfg.token}"
        body = await request.body()
        try:
            r = await client.request(
                request.method,
                url,
                params=request.query_params,
                content=body,
                headers=headers,
            )
        except httpx.HTTPError as e:
            return JSONResponse(
                {"detail": f"NAS agent unreachable at {cfg.agent_url}: {e}"},
                status_code=502,
            )
        skip = {"content-encoding", "transfer-encoding", "connection", "content-length"}
        resp_headers = {k: v for k, v in r.headers.items() if k.lower() not in skip}
        return Response(
            content=r.content,
            status_code=r.status_code,
            headers=resp_headers,
            media_type=r.headers.get("content-type"),
        )

    @app.websocket("/ws/{path:path}")
    async def proxy_ws(websocket: WebSocket, path: str):
        if not cfg.token:
            await websocket.close(code=1011)
            return
        await websocket.accept()
        base = cfg.agent_url.replace("https://", "wss://").replace("http://", "ws://")
        query = websocket.url.query
        agent_ws_url = f"{base}/ws/{path}" + (f"?{query}" if query else "")
        try:
            async with websockets.connect(
                agent_ws_url,
                additional_headers={"Authorization": f"Bearer {cfg.token}"},
                max_size=None,
                open_timeout=10,
            ) as upstream:
                async def browser_to_agent():
                    try:
                        while True:
                            msg = await websocket.receive()
                            if msg["type"] == "websocket.disconnect":
                                break
                            if msg.get("text") is not None:
                                await upstream.send(msg["text"])
                            elif msg.get("bytes") is not None:
                                await upstream.send(msg["bytes"])
                    except Exception:
                        pass

                async def agent_to_browser():
                    try:
                        async for msg in upstream:
                            if isinstance(msg, bytes):
                                await websocket.send_bytes(msg)
                            else:
                                await websocket.send_text(msg)
                    except Exception:
                        pass

                t1 = asyncio.create_task(browser_to_agent())
                t2 = asyncio.create_task(agent_to_browser())
                done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                for p in pending:
                    p.cancel()
        except Exception:
            try:
                await websocket.close(code=1011)
            except Exception:
                pass

    assets = dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/{full_path:path}")
    async def spa(full_path: str):
        if full_path:
            candidate = (dist / full_path).resolve()
            try:
                candidate.relative_to(dist.resolve())
                if candidate.is_file():
                    return FileResponse(candidate)
            except ValueError:
                pass
        index = dist / "index.html"
        if not index.exists():
            return JSONResponse(
                {"detail": "frontend not built — run npm run build in frontend/"},
                status_code=503,
            )
        return FileResponse(index)

    app.state.config = cfg
    app.state.client = client
    return app


if __name__ == "__main__":
    import uvicorn

    cfg = load_config()
    uvicorn.run(create_app(cfg), host=cfg.host, port=cfg.port)

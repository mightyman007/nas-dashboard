from __future__ import annotations

import asyncio
import os
import tomllib
from urllib.parse import parse_qsl, urlencode
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import websockets
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .osu import OsuBackupService, make_osu_router

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIST = ROOT / "frontend" / "dist"


@dataclass
class AgentConfig:
    id: str
    label: str
    url: str
    token: str = ""


@dataclass
class Config:
    agent_url: str = "http://100.75.25.33:8787"
    token: str = ""
    host: str = "127.0.0.1"
    port: int = 8788
    dist_dir: str = str(DEFAULT_DIST)
    osu_data_dir: str = "~/.local/share/osu"
    osu_backup_dest: str = "/mnt/nas/hd backup/osu-backups"
    osu_backup_script: str = "~/homelab-scripts/osu-backup.sh"
    enable_osu: bool = True
    allowed_hosts: list[str] = field(default_factory=list)
    allowed_origins: list[str] = field(default_factory=list)
    agents: dict[str, AgentConfig] = field(default_factory=dict)
    default_agent: str = ""


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def load_config(path: str | None = None) -> Config:
    cfg_path = Path(
        path or os.environ.get("NAS_DASHBOARD_CONFIG", "~/.config/nas-dashboard/config.toml")
    ).expanduser()
    data: dict[str, Any] = {}
    if cfg_path.exists():
        with open(cfg_path, "rb") as f:
            data = tomllib.load(f)
    legacy_url = str(data.get("agent_url", "http://100.75.25.33:8787")).rstrip("/")
    legacy_token = str(data.get("token", ""))
    agents: dict[str, AgentConfig] = {}
    raw_agents = data.get("agents")
    if isinstance(raw_agents, dict):
        for aid, raw in raw_agents.items():
            if not isinstance(raw, dict):
                continue
            url = str(raw.get("url", "")).rstrip("/")
            if not url:
                continue
            agents[str(aid)] = AgentConfig(
                id=str(aid),
                label=str(raw.get("label", aid)),
                url=url,
                token=str(raw.get("token", "")),
            )
    return Config(
        agent_url=legacy_url,
        token=legacy_token,
        host=str(data.get("host", "127.0.0.1")),
        port=int(data.get("port", 8788)),
        dist_dir=str(data.get("dist_dir", str(DEFAULT_DIST))),
        osu_data_dir=str(data.get("osu_data_dir", "~/.local/share/osu")),
        osu_backup_dest=str(data.get("osu_backup_dest", "/mnt/nas/hd backup/osu-backups")),
        osu_backup_script=str(data.get("osu_backup_script", "~/homelab-scripts/osu-backup.sh")),
        enable_osu=bool(data.get("enable_osu", True)),
        allowed_hosts=_str_list(data.get("allowed_hosts", [])),
        allowed_origins=_str_list(data.get("allowed_origins", [])),
        agents=agents,
        default_agent=str(data.get("default_agent", "")),
    )


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or load_config()
    agents: dict[str, AgentConfig] = dict(cfg.agents)
    if not agents:
        aid = cfg.default_agent or "nas"
        agents[aid] = AgentConfig(id=aid, label=aid.upper(), url=cfg.agent_url.rstrip("/"), token=cfg.token)
    default_agent = cfg.default_agent if cfg.default_agent in agents else next(iter(agents))
    app = FastAPI(title="NAS Dashboard UI", version="0.1.0")
    dist = Path(cfg.dist_dir)
    allowed_hosts = {
        f"{cfg.host}:{cfg.port}",
        f"127.0.0.1:{cfg.port}",
        f"localhost:{cfg.port}",
    }
    allowed_hosts.update(cfg.allowed_hosts)
    allowed_origins = (
        {f"http://{h}" for h in allowed_hosts}
        | {f"https://{h}" for h in allowed_hosts}
        | set(cfg.allowed_origins)
    )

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

    def _select_agent(host_id: str | None) -> AgentConfig | None:
        if host_id:
            return agents.get(host_id)
        return agents.get(default_agent)

    @app.get("/api/ui-config")
    async def ui_config() -> dict[str, Any]:
        return {
            "osu_enabled": cfg.enable_osu,
            "agents": [
                {"id": a.id, "label": a.label, "default": a.id == default_agent}
                for a in agents.values()
            ],
            "default_agent": default_agent,
        }

    if cfg.enable_osu:
        osu_service = OsuBackupService(
            data_dir=Path(cfg.osu_data_dir).expanduser(),
            backup_dest=Path(cfg.osu_backup_dest).expanduser(),
            script_path=Path(cfg.osu_backup_script).expanduser(),
        )
        app.include_router(make_osu_router(osu_service))
        app.state.osu_service = osu_service
    else:
        app.state.osu_service = None

        @app.api_route(
            "/api/osu/{path:path}",
            methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
        )
        async def osu_disabled(path: str, request: Request) -> Response:
            return JSONResponse(
                {"detail": "osu! backups are disabled on this dashboard instance"},
                status_code=404,
            )

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def proxy_api(path: str, request: Request) -> Response:
        agent = _select_agent(request.headers.get("x-dashboard-host"))
        if not agent:
            return JSONResponse({"detail": "unknown dashboard host"}, status_code=404)
        if not agent.token:
            return JSONResponse({"detail": f"{agent.label} agent token missing"}, status_code=503)
        url = f"{agent.url}/api/{path}"
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in ("host", "content-length", "connection", "authorization", "x-dashboard-host")
        }
        headers["Authorization"] = f"Bearer {agent.token}"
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
                {"detail": f"{agent.label} agent unreachable at {agent.url}: {e}"},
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
        pairs = parse_qsl(websocket.url.query, keep_blank_values=True)
        host_id = next((v for k, v in pairs if k == "host"), None)
        pairs = [(k, v) for k, v in pairs if k != "host"]
        agent = _select_agent(host_id)
        if not agent or not agent.token:
            await websocket.close(code=1011)
            return
        await websocket.accept()
        base = agent.url.replace("https://", "wss://").replace("http://", "ws://")
        query = urlencode(pairs)
        agent_ws_url = f"{base}/ws/{path}" + (f"?{query}" if query else "")
        try:
            async with websockets.connect(
                agent_ws_url,
                additional_headers={"Authorization": f"Bearer {agent.token}"},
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

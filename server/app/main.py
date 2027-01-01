from __future__ import annotations

import asyncio
import json
import os
import time
import tomllib
from datetime import datetime, timezone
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
from .skills_troubleshoot import SkillsTroubleshootService, make_skills_troubleshoot_router

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIST = ROOT / "frontend" / "dist"
ALL_HOST_ID = "all"


def _requested_host(host_id: str | None, agents: dict[str, "AgentConfig"], default_agent: str) -> str:
    if host_id:
        return host_id
    return default_agent


def merge_overviews(payloads: list[tuple["AgentConfig", dict[str, Any]]]) -> dict[str, Any]:
    """Merge per-agent overview payloads into one combined All-hosts overview."""
    containers: list[dict[str, Any]] = []
    active_jobs: list[dict[str, Any]] = []
    settings: dict[str, Any] = {}
    last_check: str | None = None
    checking = False
    errors: list[str] = []

    for agent, data in payloads:
        if not settings:
            settings = data.get("settings") or {}
        checking = checking or bool(data.get("checking"))
        lc = data.get("last_check")
        if lc and (last_check is None or lc > last_check):
            last_check = lc
        if data.get("last_error"):
            errors.append(f"{agent.label}: {data['last_error']}")
        for job in data.get("active_jobs") or []:
            jj = dict(job)
            jj["id"] = f"{agent.id}:{jj.get('id', '')}"
            jj["host_id"] = agent.id
            jj["host_label"] = agent.label
            active_jobs.append(jj)
        for container in data.get("containers") or []:
            cc = dict(container)
            orig_id = cc.get("id", "")
            cc["id"] = f"{agent.id}:{orig_id}"
            cc["host_id"] = agent.id
            cc["host_label"] = agent.label
            containers.append(cc)

    stack_map: dict[str, dict[str, Any]] = {}
    for c in containers:
        stack_name = c.get("project") or "standalone"
        st = stack_map.setdefault(
            stack_name,
            {
                "name": stack_name,
                "containers": 0,
                "running": 0,
                "unhealthy": 0,
                "inactive": 0,
                "updates_available": 0,
                "auto_ready": 0,
                "pinned": 0,
                "ignored": 0,
            },
        )
        st["containers"] += 1
        if c.get("running"):
            st["running"] += 1
        if c.get("attention"):
            st["unhealthy"] += 1
        if c.get("inactive"):
            st["inactive"] += 1
        upd = c.get("update") or {}
        pol = c.get("policy") or {}
        if upd.get("available"):
            st["updates_available"] += 1
            if upd.get("auto_ready") and pol.get("mode") == "auto":
                st["auto_ready"] += 1
        if upd.get("status") == "pinned":
            st["pinned"] += 1
        if upd.get("status") == "ignored":
            st["ignored"] += 1

    containers.sort(
        key=lambda c: (
            str(c.get("project") or "").lower(),
            str(c.get("name") or "").lower(),
            str(c.get("host_id") or ""),
        )
    )
    counts = {
        "total": len(containers),
        "running": sum(1 for c in containers if c.get("running")),
        "unhealthy": sum(1 for c in containers if c.get("attention")),
        "inactive": sum(1 for c in containers if c.get("inactive")),
        "updates_available": sum(1 for c in containers if (c.get("update") or {}).get("available")),
        "auto_ready": sum(
            1
            for c in containers
            if (c.get("update") or {}).get("available")
            and (c.get("update") or {}).get("auto_ready")
            and (c.get("policy") or {}).get("mode") == "auto"
        ),
        "pinned": sum(1 for c in containers if (c.get("update") or {}).get("status") == "pinned"),
        "ignored": sum(1 for c in containers if (c.get("update") or {}).get("status") == "ignored"),
        "errors": sum(1 for c in containers if (c.get("update") or {}).get("status") == "error"),
        "active_jobs": len(active_jobs),
    }
    return {
        "generated_at": max(
            (str(d.get("generated_at")) for _, d in payloads if d.get("generated_at")),
            default="",
        ),
        "agent": {"version": "all"},
        "checking": checking,
        "last_check": last_check,
        "last_error": "; ".join(errors) or None,
        "counts": counts,
        "settings": settings,
        "containers": containers,
        "stacks": sorted(stack_map.values(), key=lambda s: s["name"].lower()),
        "active_jobs": active_jobs,
    }


@dataclass
class AgentConfig:
    id: str
    label: str
    url: str
    token: str = ""


# Default service link catalog: local (LAN) and remote (Tailscale) entry points.
# Override or extend with [[services]] in config.toml.
DEFAULT_SERVICES: list[dict[str, str]] = [
    {"name": "Media Dashboard", "group": "Dashboard", "host": "NAS",
     "local": "http://127.0.0.1:8788/", "remote": "https://ugreen-nas-dns.tailfa3155.ts.net:8444/",
     "description": "This dashboard (PC UI / NAS Tailscale UI)"},
    {"name": "Plex", "group": "Media", "host": "PC",
     "local": "http://192.168.0.49:32400/web", "remote": "http://jpeezy.tailfa3155.ts.net:32400/web",
     "description": "Anime Shoko library + other media"},
    {"name": "Shoko", "group": "Media", "host": "PC",
     "local": "http://192.168.0.49:8111/webui", "remote": "https://jpeezy.tailfa3155.ts.net:8111/webui",
     "description": "Anime library manager (LAN bind + Tailscale Serve)"},
    {"name": "Sonarr", "group": "Automation", "host": "PC",
     "local": "http://192.168.0.49:8989", "remote": "http://jpeezy.tailfa3155.ts.net:8989",
     "description": "TV/anime series automation"},
    {"name": "Radarr", "group": "Automation", "host": "PC",
     "local": "http://192.168.0.49:7878", "remote": "http://jpeezy.tailfa3155.ts.net:7878",
     "description": "Movie automation"},
    {"name": "Prowlarr", "group": "Automation", "host": "PC",
     "local": "http://192.168.0.49:9696", "remote": "http://jpeezy.tailfa3155.ts.net:9696",
     "description": "Indexer manager"},
    {"name": "Lidarr", "group": "Automation", "host": "PC",
     "local": "http://192.168.0.49:8686", "remote": "http://jpeezy.tailfa3155.ts.net:8686",
     "description": "Music automation"},
    {"name": "qBittorrent (NAS)", "group": "Automation", "host": "NAS",
     "local": "http://192.168.0.191:8080", "remote": "http://ugreen-nas-dns.tailfa3155.ts.net:8080",
     "description": "Torrent client on the NAS"},
    {"name": "Syncthing", "group": "Infrastructure", "host": "PC",
     "local": "http://192.168.0.49:8384", "remote": "http://jpeezy.tailfa3155.ts.net:8384",
     "description": "File sync (PC native service)"},
    {"name": "Immich", "group": "Media", "host": "PC",
     "local": "http://192.168.0.49:2283", "remote": "https://jpeezy.tailfa3155.ts.net:10000",
     "description": "Photo/video backup"},
    {"name": "Navidrome", "group": "Media", "host": "PC",
     "local": "http://192.168.0.49:4533", "remote": "http://jpeezy.tailfa3155.ts.net:4533",
     "description": "Music streaming"},
    {"name": "Suwayomi", "group": "Media", "host": "PC",
     "local": "http://192.168.0.49:4567", "remote": "http://jpeezy.tailfa3155.ts.net:4567",
     "description": "Manga reader/server"},
    {"name": "Audiobookshelf", "group": "Media", "host": "PC",
     "local": "http://192.168.0.49:13378", "remote": "http://jpeezy.tailfa3155.ts.net:13378",
     "description": "Audiobook server"},
    {"name": "manga-video", "group": "Media", "host": "PC",
     "local": "http://192.168.0.49:8080", "remote": "http://jpeezy.tailfa3155.ts.net:8080",
     "description": "Manga/video tooling"},
    {"name": "Gitea", "group": "Infrastructure", "host": "PC",
     "local": "http://192.168.0.49:3100", "remote": "http://jpeezy.tailfa3155.ts.net:3100",
     "description": "Git server (homelab repos)"},
    {"name": "Grafana", "group": "Infrastructure", "host": "PC",
     "local": "https://jpeezy.tailfa3155.ts.net:3000/", "remote": "https://jpeezy.tailfa3155.ts.net:3000/",
     "description": "Metrics dashboards (Tailscale Serve)"},
    {"name": "AdGuard Home", "group": "Infrastructure", "host": "NAS",
     "local": "http://192.168.0.191:3000", "remote": "http://ugreen-nas-dns.tailfa3155.ts.net:3000",
     "description": "LAN + tailnet DNS / ad blocking"},
    {"name": "UGOS Pro", "group": "Infrastructure", "host": "NAS",
     "local": "http://192.168.0.191:9999", "remote": "http://ugreen-nas-dns.tailfa3155.ts.net:9999",
     "description": "NAS admin UI"},
    {"name": "Chess Trainer", "group": "Infrastructure", "host": "PC",
     "local": "http://127.0.0.1:3200", "remote": "",
     "description": "Localhost-only training app"},
]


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
    grafana_url: str = ""
    services: list[dict[str, str]] = field(
        default_factory=lambda: [dict(item) for item in DEFAULT_SERVICES]
    )
    allowed_hosts: list[str] = field(default_factory=list)
    allowed_origins: list[str] = field(default_factory=list)
    agents: dict[str, AgentConfig] = field(default_factory=dict)
    default_agent: str = ""


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


SERVICE_STATUS_TTL_SECONDS = 60.0
SERVICE_STATUS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _probe_service(client: httpx.AsyncClient, service: dict[str, str]) -> dict[str, Any]:
    """HEAD-probe a service URL and classify it as up/down/unknown."""
    name = str(service.get("name", ""))
    url = str(service.get("local") or service.get("remote") or "")
    if not url:
        return {
            "name": name,
            "status": "unknown",
            "http_status": None,
            "latency_ms": None,
            "checked_at": _utcnow_iso(),
        }
    started = time.monotonic()
    http_status: int | None = None
    try:
        response = await client.head(url)
        http_status = response.status_code
        status = "up" if response.status_code < 500 else "down"
    except Exception:
        status = "down"
    latency_ms = int((time.monotonic() - started) * 1000)
    return {
        "name": name,
        "status": status,
        "http_status": http_status,
        "latency_ms": latency_ms,
        "checked_at": _utcnow_iso(),
    }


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
    services = [dict(item) for item in DEFAULT_SERVICES]
    raw_services = data.get("services")
    if isinstance(raw_services, list):
        custom = [
            {str(k): str(v) for k, v in item.items() if isinstance(item, dict)}
            for item in raw_services
            if isinstance(item, dict) and str(item.get("name", "")).strip()
        ]
        if custom:
            by_name = {str(item.get("name", "")): item for item in services}
            for item in custom:
                name = str(item.get("name", ""))
                if name in by_name:
                    by_name[name].update(item)
                else:
                    services.append(item)
    grafana_url = str(data.get("grafana_url", ""))
    if grafana_url:
        for item in services:
            if item.get("name") == "Grafana" and not item.get("remote"):
                item["remote"] = grafana_url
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
        grafana_url=grafana_url,
        services=services,
        allowed_hosts=_str_list(data.get("allowed_hosts", [])),
        allowed_origins=_str_list(data.get("allowed_origins", [])),
        agents=agents,
        default_agent=str(data.get("default_agent", "")),
    )


def create_app(
    cfg: Config | None = None,
    troubleshoot_service: SkillsTroubleshootService | None = None,
) -> FastAPI:
    cfg = cfg or load_config()
    agents: dict[str, AgentConfig] = dict(cfg.agents)
    if not agents:
        aid = cfg.default_agent or "nas"
        agents[aid] = AgentConfig(id=aid, label=aid.upper(), url=cfg.agent_url.rstrip("/"), token=cfg.token)
    multi_agent = len(agents) > 1
    if multi_agent and cfg.default_agent == ALL_HOST_ID:
        default_agent = ALL_HOST_ID
    elif cfg.default_agent in agents:
        default_agent = cfg.default_agent
    else:
        default_agent = next(iter(agents))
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
        if host_id == ALL_HOST_ID:
            return None
        if host_id:
            return agents.get(host_id)
        if default_agent == ALL_HOST_ID:
            return None
        return agents.get(default_agent)

    @app.get("/api/ui-config")
    async def ui_config() -> dict[str, Any]:
        agent_list = [
            {"id": a.id, "label": a.label, "default": a.id == default_agent}
            for a in agents.values()
        ]
        if multi_agent:
            agent_list.append(
                {"id": ALL_HOST_ID, "label": "All hosts", "default": default_agent == ALL_HOST_ID}
            )
        return {
            "osu_enabled": cfg.enable_osu,
            "grafana_url": cfg.grafana_url,
            "services": cfg.services,
            "agents": agent_list,
            "default_agent": default_agent,
        }

    @app.get("/api/services/status")
    async def services_status(refresh: bool = False) -> dict[str, Any]:
        """HEAD-probe every configured service link and report up/down status."""
        services = cfg.services
        cache_key = json.dumps(services, sort_keys=True)
        now = time.time()
        cached = SERVICE_STATUS_CACHE.get(cache_key)
        if cached and not refresh and now - cached[0] < SERVICE_STATUS_TTL_SECONDS:
            return {
                "checked_at": _utcnow_iso(),
                "cached": True,
                "services": cached[1],
            }
        async with httpx.AsyncClient(timeout=httpx.Timeout(3.0, connect=2.0)) as probe_client:
            results = await asyncio.gather(
                *(_probe_service(probe_client, service) for service in services)
            )
        SERVICE_STATUS_CACHE[cache_key] = (now, list(results))
        return {"checked_at": _utcnow_iso(), "cached": False, "services": list(results)}

    async def _agent_json(agent: AgentConfig, path: str, method: str = "GET") -> dict[str, Any]:
        r = await client.request(
            method,
            f"{agent.url}/api/{path}",
            headers={"Authorization": f"Bearer {agent.token}"},
        )
        r.raise_for_status()
        return r.json()

    async def _aggregate_overview() -> dict[str, Any]:
        results = await asyncio.gather(
            *(_agent_json(a, "overview") for a in agents.values()),
            return_exceptions=True,
        )
        payloads: list[tuple[AgentConfig, dict[str, Any]]] = []
        errors: list[str] = []
        for agent, result in zip(agents.values(), results):
            if isinstance(result, Exception):
                errors.append(f"{agent.label} agent unreachable: {result}")
            else:
                payloads.append((agent, result))
        if not payloads:
            raise HTTPException(status_code=502, detail="; ".join(errors) or "no agents available")
        merged = merge_overviews(payloads)
        if errors:
            merged["last_error"] = "; ".join(errors)
        return merged

    async def _forward_to_agent(
        agent: AgentConfig,
        path: str,
        request: Request,
        *,
        rewrite_container_id: str | None = None,
    ) -> Response:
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
        if rewrite_container_id and r.status_code == 200:
            try:
                data = r.json()
                if isinstance(data, dict) and isinstance(data.get("container"), dict):
                    data["container"]["id"] = rewrite_container_id
                    data["container"]["host_id"] = agent.id
                    data["container"]["host_label"] = agent.label
                    return JSONResponse(content=data, status_code=r.status_code)
            except Exception:
                pass
        skip = {"content-encoding", "transfer-encoding", "connection", "content-length"}
        resp_headers = {k: v for k, v in r.headers.items() if k.lower() not in skip}
        return Response(
            content=r.content,
            status_code=r.status_code,
            headers=resp_headers,
            media_type=r.headers.get("content-type"),
        )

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

    if troubleshoot_service is None:
        home = Path.home()
        troubleshoot_service = SkillsTroubleshootService(
            config_path=Path(
                os.environ.get("NAS_DASHBOARD_CONFIG", "~/.config/nas-dashboard/config.toml")
            ).expanduser(),
            repo_dir=home / ".claude" / "skills",
            status_file=home / ".local" / "share" / "skills-sync" / "status.json",
            dashboard_root=ROOT,
            home=home,
        )
    app.include_router(make_skills_troubleshoot_router(troubleshoot_service))
    app.state.troubleshoot_service = troubleshoot_service

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def proxy_api(path: str, request: Request) -> Response:
        host_id = _requested_host(request.headers.get("x-dashboard-host"), agents, default_agent)
        if host_id == ALL_HOST_ID and path == "skills/status" and request.method == "GET":
            results = await asyncio.gather(
                *(_agent_json(a, "skills/status") for a in agents.values()),
                return_exceptions=True,
            )
            hosts_out: list[dict[str, Any]] = []
            for agent, result in zip(agents.values(), results):
                if isinstance(result, Exception):
                    hosts_out.append(
                        {
                            "id": agent.id,
                            "label": agent.label,
                            "reachable": False,
                            "error": str(result),
                        }
                    )
                else:
                    entry = dict(result)
                    entry["id"] = agent.id
                    entry["label"] = agent.label
                    entry["reachable"] = True
                    hosts_out.append(entry)
            return JSONResponse({"hosts": hosts_out})
        if path == "resources" and request.method == "GET":
            if multi_agent and host_id == ALL_HOST_ID:
                target_agents = list(agents.values())
            else:
                agent = _select_agent(host_id)
                if not agent:
                    return JSONResponse({"detail": "unknown dashboard host"}, status_code=404)
                target_agents = [agent]
            results = await asyncio.gather(
                *(_agent_json(a, "resources") for a in target_agents),
                return_exceptions=True,
            )
            hosts_out: list[dict[str, Any]] = []
            for agent, result in zip(target_agents, results):
                if isinstance(result, Exception):
                    hosts_out.append(
                        {
                            "id": agent.id,
                            "label": agent.label,
                            "reachable": False,
                            "error": str(result),
                        }
                    )
                else:
                    entry = dict(result)
                    entry["id"] = agent.id
                    entry["label"] = agent.label
                    entry["reachable"] = True
                    hosts_out.append(entry)
            return JSONResponse(
                {
                    "hosts": hosts_out,
                    "timestamp": max(
                        (str(h.get("timestamp") or "") for h in hosts_out),
                        default="",
                    ),
                }
            )
        if multi_agent and host_id == ALL_HOST_ID:
            if path == "overview" and request.method == "GET":
                return JSONResponse(content=await _aggregate_overview())
            if path == "refresh" and request.method == "POST":
                await asyncio.gather(
                    *(_agent_json(a, "refresh", "POST") for a in agents.values()),
                    return_exceptions=True,
                )
                merged = await _aggregate_overview()
                return JSONResponse(
                    {
                        "ok": True,
                        "last_check": merged.get("last_check"),
                        "counts": merged.get("counts", {}),
                        "last_error": merged.get("last_error"),
                    }
                )
            if path == "policies" and request.method == "GET":
                results = await asyncio.gather(
                    *(_agent_json(a, "policies") for a in agents.values()),
                    return_exceptions=True,
                )
                overrides: list[dict[str, Any]] = []
                for agent, result in zip(agents.values(), results):
                    if isinstance(result, Exception):
                        continue
                    for item in result.get("overrides") or []:
                        oo = dict(item)
                        oo["host_id"] = agent.id
                        overrides.append(oo)
                return JSONResponse({"overrides": overrides})
            if path == "jobs" and request.method == "GET":
                results = await asyncio.gather(
                    *(_agent_json(a, "jobs") for a in agents.values()),
                    return_exceptions=True,
                )
                jobs: list[dict[str, Any]] = []
                for agent, result in zip(agents.values(), results):
                    if isinstance(result, Exception):
                        continue
                    for item in result.get("jobs") or []:
                        jj = dict(item)
                        jj["id"] = f"{agent.id}:{jj.get('id', '')}"
                        jj["host_id"] = agent.id
                        jj["host_label"] = agent.label
                        jobs.append(jj)
                jobs.sort(key=lambda j: str(j.get("created_at") or ""), reverse=True)
                return JSONResponse({"jobs": jobs})
            parts = path.split("/")
            if len(parts) >= 2 and ":" in parts[1]:
                aid, real_ref = parts[1].split(":", 1)
                agent = agents.get(aid)
                if not agent:
                    return JSONResponse({"detail": "unknown dashboard host"}, status_code=404)
                if parts[0] == "containers":
                    new_path = "/".join(["containers", real_ref] + parts[2:])
                    rewrite = f"{aid}:{real_ref}" if request.method == "GET" and len(parts) == 2 else None
                    return await _forward_to_agent(agent, new_path, request, rewrite_container_id=rewrite)
                if parts[0] == "jobs":
                    new_path = "/".join(["jobs", real_ref] + parts[2:])
                    return await _forward_to_agent(agent, new_path, request)
            return JSONResponse(
                {"detail": "Select NAS or PC in the Host menu for this action."},
                status_code=400,
            )
        agent = _select_agent(host_id)
        if not agent:
            return JSONResponse({"detail": "unknown dashboard host"}, status_code=404)
        return await _forward_to_agent(agent, path, request)

    @app.websocket("/ws/{path:path}")
    async def proxy_ws(websocket: WebSocket, path: str):
        pairs = parse_qsl(websocket.url.query, keep_blank_values=True)
        host_id = next((v for k, v in pairs if k == "host"), None)
        pairs = [(k, v) for k, v in pairs if k != "host"]
        host_id = _requested_host(host_id, agents, default_agent)
        if multi_agent and host_id == ALL_HOST_ID:
            parts = path.split("/")
            if len(parts) >= 2 and ":" in parts[1]:
                aid, real_ref = parts[1].split(":", 1)
                agent = agents.get(aid)
                if not agent:
                    await websocket.close(code=1011)
                    return
                path = "/".join([parts[0], real_ref] + parts[2:])
            else:
                await websocket.close(code=1011)
                return
        else:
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

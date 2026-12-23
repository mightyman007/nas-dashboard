from __future__ import annotations

import asyncio
import fcntl
import hmac
import json
import os
import pty
import re
import signal
import struct
import termios
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from .config import Settings
from .docker_ops import DockerOps
from .health import classify_container
from .jobs import JobManager
from .notify import notify
from .policies import MODES, default_policy, is_within_window, resolve_policy
from .registry import RegistryChecker
from .store import Store
from .updates import UpdateChecker
from .versioning import GitHubReleases
from .workflows import (
    run_generic_update,
    run_immich_update,
    run_plex_update,
)

AGENT_VERSION = "0.1.0"
SECRET_RE = re.compile(r"(PASS|TOKEN|SECRET|KEY|AUTH|CREDENTIAL|WEBHOOK)", re.I)
TIME_RE = re.compile(r"^\d{2}:\d{2}$")


def _iso(ts: float | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _redact_env(env_list: list[str]) -> list[dict[str, str]]:
    out = []
    for entry in env_list or []:
        if "=" not in entry:
            continue
        k, v = entry.split("=", 1)
        out.append({"key": k, "value": "<redacted>" if SECRET_RE.search(k) else v})
    return out


def create_app(
    settings: Settings | None = None,
    ops: DockerOps | None = None,
    store: Store | None = None,
    registry: RegistryChecker | None = None,
    github: GitHubReleases | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    store = store or Store(settings.db_path)
    ops = ops or DockerOps()
    registry = registry or RegistryChecker(store, ttl_seconds=settings.registry_ttl_seconds)
    github = github or GitHubReleases(settings.github_ttl_seconds)
    checker = UpdateChecker(settings, ops, registry, store, github=github)
    ctx = {
        "settings": settings,
        "ops": ops,
        "store": store,
        "registry": registry,
        "github": github,
    }

    def _on_job_finish(job: dict[str, Any]) -> None:
        try:
            checker.refresh(force=False)
        except Exception:
            pass
        if job.get("kind") != "update":
            return
        if job.get("status") == "success":
            result = job.get("result") or {}
            if result.get("deferred"):
                notify(settings, "homelab: update deferred", f"{job['title']} deferred", "3")
            else:
                notify(settings, "homelab: update complete", f"{job['title']} succeeded", "3")
        else:
            notify(
                settings,
                "homelab: update FAILED",
                f"{job['title']}: {job.get('error') or 'unknown error'}",
                "4",
            )

    jobs = JobManager(store, on_finish=_on_job_finish)
    stop_event = threading.Event()
    recent_auto: dict[str, float] = {}

    def _runner_for(workflow: str, name: str):
        if workflow == "immich":
            return lambda job_id, log: run_immich_update(ctx, name, log)
        if workflow == "plex":
            return lambda job_id, log: run_plex_update(ctx, name, log)
        return lambda job_id, log: run_generic_update(ctx, name, log)

    def _enqueue_update(name: str, title: str | None = None) -> dict[str, Any]:
        attrs = ops.get_container_attrs(name)
        if not attrs:
            raise HTTPException(status_code=404, detail="container not found")
        cname = (attrs.get("Name") or "").lstrip("/")
        labels = (attrs.get("Config") or {}).get("Labels") or {}
        project = labels.get("com.docker.compose.project") or "standalone"
        service = labels.get("com.docker.compose.service") or cname
        image_ref = (attrs.get("Config") or {}).get("Image") or ""
        default = default_policy(cname, project, service, image_ref)
        policy = resolve_policy(store.get_policy_overrides(), cname, project, default)
        if policy["mode"] in ("pinned", "ignored"):
            raise HTTPException(
                status_code=409,
                detail=f"{cname} policy is '{policy['mode']}' — change its policy to auto/notify to update",
            )
        workflow = policy["workflow"]
        target = "immich" if workflow == "immich" else ("plex" if workflow == "plex" else cname)
        if workflow == "immich" and cname not in ("immich_server", "immich_machine_learning"):
            raise HTTPException(status_code=409, detail=f"{cname} is updated by the Immich workflow")
        existing = [j for j in store.active_jobs() if j["target"] == target]
        if existing:
            return {"job_id": existing[0]["id"], "existing": True, "job": existing[0]}
        job_title = title or (f"Update Immich ({cname})" if workflow == "immich" else f"Update {cname}")
        job_id = jobs.submit("update", target, job_title, _runner_for(workflow, cname))
        store.audit("update_requested", cname, f"job={job_id} workflow={workflow}")
        return {"job_id": job_id, "existing": False, "job": store.get_job(job_id)}

    def _eligible_update_targets(containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen_targets: set[str] = set()
        out: list[dict[str, Any]] = []
        for c in containers:
            pol = c["policy"]
            upd = c["update"]
            if pol["mode"] not in ("auto", "notify"):
                continue
            if not upd.get("available") or not upd.get("auto_ready"):
                continue
            wf = pol["workflow"]
            if wf == "immich" and c["name"] not in ("immich_server", "immich_machine_learning"):
                continue
            target = "immich" if wf == "immich" else ("plex" if wf == "plex" else c["name"])
            if target in seen_targets:
                continue
            # prefer immich_server as the reference container for the Immich workflow
            if wf == "immich" and c["name"] == "immich_machine_learning":
                server = next(
                    (x for x in containers if x["name"] == "immich_server"), None
                )
                if server:
                    out.append(server)
                    seen_targets.add(target)
                    continue
            seen_targets.add(target)
            out.append(c)
        return out

    def _background_loop() -> None:
        last_refresh = 0.0
        while not stop_event.is_set():
            try:
                now = time.time()
                if now - last_refresh >= settings.check_interval_seconds:
                    checker.refresh(force=False)
                    last_refresh = time.time()
                db_settings = store.get_settings()
                if db_settings["auto_enabled"]:
                    local_now = datetime.now(ZoneInfo(settings.tz))
                    if is_within_window(
                        db_settings["window_start"], db_settings["window_end"], local_now
                    ):
                        snap = checker.snapshot()
                        for c in _eligible_update_targets(snap.get("containers", [])):
                            wf = c["policy"]["workflow"]
                            target = (
                                "immich" if wf == "immich"
                                else ("plex" if wf == "plex" else c["name"])
                            )
                            if any(j["target"] == target for j in store.active_jobs()):
                                continue
                            if time.time() - recent_auto.get(target, 0) < 6 * 3600:
                                continue
                            recent_auto[target] = time.time()
                            try:
                                res = _enqueue_update(c["name"])
                                store.audit(
                                    "auto_update_enqueued",
                                    c["name"],
                                    f"job={res.get('job_id')}",
                                )
                            except HTTPException:
                                pass
            except Exception:
                pass
            stop_event.wait(15)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.mark_orphaned_jobs()
        t = threading.Thread(target=_background_loop, name="dashboard-background", daemon=True)
        t.start()
        try:
            yield
        finally:
            stop_event.set()
            jobs.shutdown()

    app = FastAPI(title="NAS Dashboard Agent", version=AGENT_VERSION, lifespan=lifespan)

    def require_auth(authorization: str | None = Header(default=None)) -> None:
        if not settings.token:
            raise HTTPException(status_code=503, detail="agent token not configured")
        expected = f"Bearer {settings.token}"
        if not authorization or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="unauthorized")

    def _ws_authorized(ws: WebSocket) -> bool:
        if not settings.token:
            return False
        auth = ws.headers.get("authorization", "")
        return hmac.compare_digest(auth, f"Bearer {settings.token}")

    @app.get("/api/health")
    def health(_: None = Depends(require_auth)) -> dict[str, Any]:
        try:
            docker_info = ops.ping()
        except Exception as e:
            docker_info = {"error": str(e)}
        return {"ok": True, "service": "nas-dashboard-agent", "version": AGENT_VERSION,
                "docker": docker_info}

    @app.get("/api/overview")
    def overview(_: None = Depends(require_auth)) -> dict[str, Any]:
        snap = checker.snapshot()
        db_settings = store.get_settings()
        active_jobs = store.active_jobs()
        counts = dict(snap.get("counts") or {})
        counts["active_jobs"] = len(active_jobs)
        return {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "agent": {"version": AGENT_VERSION},
            "checking": snap.get("checking", False),
            "last_check": snap.get("last_check"),
            "last_error": snap.get("last_error"),
            "counts": counts,
            "settings": db_settings,
            "containers": snap.get("containers", []),
            "stacks": snap.get("stacks", []),
            "active_jobs": active_jobs,
        }

    @app.post("/api/refresh")
    async def refresh(_: None = Depends(require_auth)) -> dict[str, Any]:
        await run_in_threadpool(checker.refresh, True)
        snap = checker.snapshot()
        return {"ok": True, "last_check": snap.get("last_check"),
                "counts": snap.get("counts", {}), "last_error": snap.get("last_error")}

    def _summary_for(name: str) -> dict[str, Any] | None:
        snap = checker.snapshot()
        for c in snap.get("containers", []):
            if c["name"] == name or c["id"] == name[:12]:
                return c
        return None

    @app.get("/api/containers/{ref}")
    def container_detail(ref: str, _: None = Depends(require_auth)) -> dict[str, Any]:
        attrs = ops.get_container_attrs(ref)
        if not attrs:
            # Container may have been recreated since the last inventory snapshot.
            checker.refresh(force=False)
            snap = checker.snapshot()
            for s in snap.get("containers", []):
                if s["id"] == ref[:12]:
                    attrs = ops.get_container_attrs(s["name"])
                    if attrs:
                        break
        if not attrs:
            raise HTTPException(status_code=404, detail="container not found")
        name = (attrs.get("Name") or "").lstrip("/")
        summary = _summary_for(name)
        labels = (attrs.get("Config") or {}).get("Labels") or {}
        state = attrs.get("State") or {}
        mounts = [
            {
                "type": m.get("Type"),
                "source": m.get("Source") or m.get("Name"),
                "destination": m.get("Destination"),
                "mode": m.get("Mode"),
                "rw": bool(m.get("RW")),
            }
            for m in (attrs.get("Mounts") or [])
        ]
        health_log = [
            {
                "exit_code": x.get("ExitCode"),
                "output": (x.get("Output") or "").strip()[:1000],
                "start": x.get("Start"),
                "end": x.get("End"),
            }
            for x in ((state.get("Health") or {}).get("Log") or [])[-5:]
        ]
        detail = {
            "id": (attrs.get("Id") or "")[:12],
            "name": name,
            "image": (attrs.get("Config") or {}).get("Image"),
            "image_id": attrs.get("Image"),
            "created": attrs.get("Created"),
            "state": state.get("Status"),
            "running": bool(state.get("Running")),
            "started_at": state.get("StartedAt"),
            "finished_at": state.get("FinishedAt"),
            "restart_count": attrs.get("RestartCount", 0),
            "health": (state.get("Health") or {}).get("Status"),
            "health_log": health_log,
            "ports": ((attrs.get("NetworkSettings") or {}).get("Ports") or {}),
            "mounts": mounts,
            "labels": labels,
            "env": _redact_env((attrs.get("Config") or {}).get("Env") or []),
            "command": (attrs.get("Config") or {}).get("Cmd"),
            "networks": list(((attrs.get("NetworkSettings") or {}).get("Networks") or {}).keys()),
            "issue": classify_container(attrs),
            "policy": summary["policy"] if summary else None,
            "update": summary["update"] if summary else None,
        }
        recent_jobs = [
            j for j in store.list_jobs(80)
            if j["target"] == name or (summary and j["target"] in ("immich", "plex") and summary["policy"]["workflow"] == j["target"])
        ][:10]
        return {"container": detail, "policy": detail["policy"],
                "update": detail["update"], "recent_jobs": recent_jobs}

    @app.get("/api/containers/{ref}/logs")
    def container_logs(
        ref: str,
        tail: int = Query(default=300, ge=1, le=5000),
        _: None = Depends(require_auth),
    ) -> dict[str, Any]:
        attrs = ops.get_container_attrs(ref)
        if not attrs:
            raise HTTPException(status_code=404, detail="container not found")
        text = ops.logs_tail(attrs.get("Id") or ref, tail=tail)
        return {"text": text, "tail": tail}

    @app.get("/api/containers/{ref}/diagnostics")
    def container_diagnostics(ref: str, _: None = Depends(require_auth)) -> dict[str, Any]:
        attrs = ops.get_container_attrs(ref)
        if not attrs:
            raise HTTPException(status_code=404, detail="container not found")
        name = (attrs.get("Name") or "").lstrip("/")
        summary = _summary_for(name)
        state = attrs.get("State") or {}
        lines = [
            f"NAS Dashboard diagnostics — {name}",
            f"generated: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
            f"image: {(attrs.get('Config') or {}).get('Image')}",
            f"state: {state.get('Status')}  health: {(state.get('Health') or {}).get('Status')}",
            f"restart_count: {attrs.get('RestartCount', 0)}",
            f"policy: {json.dumps(summary['policy']) if summary else 'unknown'}",
            f"update: {json.dumps(summary['update']) if summary else 'unknown'}",
            "",
            "--- recent container logs ---",
            ops.logs_tail(attrs.get("Id") or ref, tail=200),
        ]
        detail = container_detail(ref, None)  # type: ignore[arg-type]
        lines += ["", "--- sanitized inspect (env redacted) ---", json.dumps(detail["container"], indent=2, default=str)]
        return {"text": "\n".join(lines)}

    @app.post("/api/containers/{ref}/action")
    async def container_action(
        ref: str,
        body: dict[str, Any],
        _: None = Depends(require_auth),
    ) -> dict[str, Any]:
        action = str(body.get("action") or "")
        if action not in ("start", "stop", "restart"):
            raise HTTPException(status_code=400, detail="invalid action")
        attrs = ops.get_container_attrs(ref)
        if not attrs:
            raise HTTPException(status_code=404, detail="container not found")
        name = (attrs.get("Name") or "").lstrip("/")
        if any(j["target"] == name for j in store.active_jobs()):
            raise HTTPException(status_code=409, detail="an update job is active for this container")
        try:
            res = await run_in_threadpool(ops.container_action, attrs["Id"], action)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        store.audit(f"container_{action}", name, "")
        await run_in_threadpool(checker.refresh, False)
        return {"ok": True, "result": res}

    @app.post("/api/containers/{ref}/update")
    def container_update(ref: str, _: None = Depends(require_auth)) -> dict[str, Any]:
        attrs = ops.get_container_attrs(ref)
        if not attrs:
            raise HTTPException(status_code=404, detail="container not found")
        name = (attrs.get("Name") or "").lstrip("/")
        return _enqueue_update(name)

    @app.post("/api/stacks/{project}/update")
    def stack_update(project: str, _: None = Depends(require_auth)) -> dict[str, Any]:
        snap = checker.snapshot()
        containers = [c for c in snap.get("containers", []) if c["project"] == project]
        if not containers:
            raise HTTPException(status_code=404, detail="stack not found")
        jobs_out = []
        for c in _eligible_update_targets(containers):
            try:
                jobs_out.append(_enqueue_update(c["name"]))
            except HTTPException as e:
                jobs_out.append({"error": str(e.detail), "container": c["name"]})
        return {"jobs": jobs_out}

    @app.post("/api/updates/apply-all")
    def apply_all_updates(_: None = Depends(require_auth)) -> dict[str, Any]:
        snap = checker.snapshot()
        jobs_out = []
        for c in _eligible_update_targets(snap.get("containers", [])):
            try:
                jobs_out.append(_enqueue_update(c["name"]))
            except HTTPException as e:
                jobs_out.append({"error": str(e.detail), "container": c["name"]})
        return {"jobs": jobs_out}

    @app.get("/api/policies")
    def get_policies(_: None = Depends(require_auth)) -> dict[str, Any]:
        return {"overrides": store.list_policies()}

    @app.post("/api/policies")
    async def set_policies(
        body: dict[str, Any],
        _: None = Depends(require_auth),
    ) -> dict[str, Any]:
        updates = body.get("updates")
        if not isinstance(updates, list):
            raise HTTPException(status_code=400, detail="expected {'updates': [...]}")
        for item in updates:
            scope = item.get("scope")
            key = str(item.get("key") or "")
            mode = item.get("mode")
            if scope not in ("container", "stack") or not key:
                raise HTTPException(status_code=400, detail="invalid policy scope/key")
            if mode in (None, "", "default"):
                store.delete_policy(scope, key)
            elif mode in MODES:
                store.set_policy(scope, key, mode)
            else:
                raise HTTPException(status_code=400, detail=f"invalid mode: {mode}")
            store.audit("policy_update", f"{scope}:{key}", f"mode={mode or 'default'}")
        await run_in_threadpool(checker.refresh, False)
        return {"ok": True}

    @app.get("/api/jobs")
    def list_jobs(limit: int = Query(default=50, ge=1, le=200), _: None = Depends(require_auth)) -> dict[str, Any]:
        jobs = store.list_jobs(limit)
        return {"jobs": [
            {
                "id": j["id"], "kind": j["kind"], "target": j["target"], "title": j["title"],
                "status": j["status"], "created_at": _iso(j["created_at"]),
                "started_at": _iso(j["started_at"]), "finished_at": _iso(j["finished_at"]),
                "error": j["error"], "result": j["result"],
                "output": j.get("output", ""),
            }
            for j in jobs
        ]}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, _: None = Depends(require_auth)) -> dict[str, Any]:
        j = store.get_job(job_id)
        if not j:
            raise HTTPException(status_code=404, detail="job not found")
        return {"job": {
            "id": j["id"], "kind": j["kind"], "target": j["target"], "title": j["title"],
            "status": j["status"], "created_at": _iso(j["created_at"]),
            "started_at": _iso(j["started_at"]), "finished_at": _iso(j["finished_at"]),
            "error": j["error"], "result": j["result"], "output": j.get("output", ""),
        }}

    @app.get("/api/audit")
    def list_audit(limit: int = Query(default=100, ge=1, le=500), _: None = Depends(require_auth)) -> dict[str, Any]:
        return {"audit": [
            {"id": a["id"], "ts": _iso(a["ts"]), "action": a["action"],
             "target": a["target"], "detail": a["detail"]}
            for a in store.list_audit(limit)
        ]}

    @app.get("/api/settings")
    def get_settings(_: None = Depends(require_auth)) -> dict[str, Any]:
        return {"settings": store.get_settings()}

    @app.put("/api/settings")
    def put_settings(body: dict[str, Any], _: None = Depends(require_auth)) -> dict[str, Any]:
        for k in ("window_start", "window_end"):
            if k in body and (not isinstance(body[k], str) or not TIME_RE.match(body[k])):
                raise HTTPException(status_code=400, detail=f"{k} must be HH:MM")
        try:
            updated = store.update_settings(body)
        except (TypeError, ValueError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        store.audit("settings_update", "global", json.dumps(updated))
        return {"settings": updated}

    # ---------- WebSockets ----------
    @app.websocket("/ws/logs/{ref}")
    async def ws_logs(websocket: WebSocket, ref: str, tail: int = 200):
        if not _ws_authorized(websocket):
            await websocket.close(code=1008)
            return
        attrs = await run_in_threadpool(ops.get_container_attrs, ref)
        if not attrs:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        proc = await asyncio.create_subprocess_exec(
            "docker", "logs", "--tail", str(max(1, min(tail, 2000))), "--timestamps",
            "--follow", attrs["Id"],
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                await websocket.send_text(line.decode(errors="replace"))
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5)
                except Exception:
                    proc.kill()
            try:
                await websocket.close()
            except Exception:
                pass

    @app.websocket("/ws/terminal/{ref}")
    async def ws_terminal(websocket: WebSocket, ref: str):
        if not _ws_authorized(websocket):
            await websocket.close(code=1008)
            return
        attrs = await run_in_threadpool(ops.get_container_attrs, ref)
        if not attrs:
            await websocket.close(code=1008)
            return
        name = (attrs.get("Name") or "").lstrip("/")
        await websocket.accept()
        store.audit("terminal_open", name, "")
        master_fd, slave_fd = pty.openpty()
        proc = await asyncio.create_subprocess_exec(
            "docker", "exec", "-it", attrs["Id"], "/bin/sh", "-c",
            "if command -v bash >/dev/null 2>&1; then exec bash; else exec sh; fi",
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            close_fds=True,
        )
        os.close(slave_fd)
        loop = asyncio.get_running_loop()

        def _read() -> bytes:
            try:
                return os.read(master_fd, 4096)
            except OSError:
                return b""

        read_task = loop.run_in_executor(None, _read)
        recv_task = asyncio.create_task(websocket.receive_text())
        try:
            await websocket.send_text(json.dumps({"type": "output",
                                                  "data": f"Connected to {name} shell.\r\n"}))
            while True:
                done, _ = await asyncio.wait(
                    {read_task, recv_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if read_task in done:
                    data = read_task.result()
                    if not data:
                        await websocket.send_text(json.dumps({"type": "exit", "code": proc.returncode}))
                        break
                    await websocket.send_text(
                        json.dumps({"type": "output", "data": data.decode(errors="replace")})
                    )
                    read_task = loop.run_in_executor(None, _read)
                if recv_task in done:
                    try:
                        raw = recv_task.result()
                    except WebSocketDisconnect:
                        break
                    try:
                        msg = json.loads(raw)
                    except Exception:
                        msg = {"type": "input", "data": raw}
                    if msg.get("type") == "input":
                        data = str(msg.get("data") or "")
                        if data:
                            os.write(master_fd, data.encode())
                    elif msg.get("type") == "resize":
                        try:
                            cols = int(msg.get("cols") or 80)
                            rows = int(msg.get("rows") or 24)
                            fcntl.ioctl(master_fd, termios.TIOCSWINSZ,
                                        struct.pack("HHHH", rows, cols, 0, 0))
                            if proc.pid:
                                os.kill(proc.pid, signal.SIGWINCH)
                        except Exception:
                            pass
                    recv_task = asyncio.create_task(websocket.receive_text())
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass
        finally:
            for t in (read_task, recv_task):
                t.cancel()
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5)
                except Exception:
                    proc.kill()
            try:
                os.close(master_fd)
            except OSError:
                pass
            store.audit("terminal_close", name, "")
            try:
                await websocket.close()
            except Exception:
                pass

    app.state.store = store
    app.state.checker = checker
    app.state.jobs = jobs
    app.state.ops = ops
    return app

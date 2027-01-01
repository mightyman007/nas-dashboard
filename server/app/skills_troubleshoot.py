from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import APIRouter, HTTPException

JOB_MAX_OUTPUT = 20000
MAX_JOBS = 20
AGENT_TIMEOUT = 150.0
DEFAULT_MODEL = "opencode-go/hy4-flash"

SECRET_RE = re.compile(r"(?i)(token|secret|password|api[_-]?key)\s*[:=]\s*[\"']?[A-Za-z0-9._-]{12,}")
BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]{12,}")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TOML_TOKEN_RE = re.compile(r"(?im)^\s*token\s*=\s*[\"']([^\"']+)[\"']")

PROMPT_TEMPLATE = """You are diagnosing why the Skills Sync tab in the NAS Dashboard is not working.

STRICT RULES:
- READ-ONLY INVESTIGATION ONLY. Do NOT edit files, commit, push, pull, restart containers, or change configuration.
- Do NOT print bearer tokens, passwords, or other secrets.
- Be concise and evidence-based. Reference exact paths, endpoints, and error strings.

The dashboard itself provides this preflight snapshot (already collected, read-only):

<preflight>
{preflight}
</preflight>

Typical root causes to evaluate:
1. The PC UI server's default host / X-Dashboard-Host selection points at an unreachable NAS agent (502 Bad Gateway, "All connection attempts failed").
2. The NAS-hosted UI serves a stale frontend bundle and/or lacks the /api/skills/status route or its `agent` Docker service.
3. skills-sync.timer failed, checker_ok is false, or the skills repo diverged from origin/gitea.
4. OpenCode plugin installation drift between sync.sh maps and installed files.

Produce a short report with:
- Root cause(s) ranked by confidence, citing the exact evidence.
- Whether the underlying git/plugin skills sync itself is healthy.
- Concrete fix commands for the user to run manually (do not run them).
"""
OnLine = Callable[[str], None]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact(text: str, secrets: set[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<redacted>")
    text = SECRET_RE.sub(r"\1=<redacted>", text)
    return BEARER_RE.sub("Bearer <redacted>", text)


def _collect_secrets(config_path: Path) -> set[str]:
    try:
        content = config_path.read_text(encoding="utf-8")
    except OSError:
        return set()
    return set(TOML_TOKEN_RE.findall(content))


async def _run_cmd(argv: list[str], cwd: Path | None = None, timeout: float = 5.0) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd) if cwd else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return out.decode("utf-8", errors="replace")[:2000].strip()
    except (OSError, asyncio.TimeoutError) as exc:
        return f"command failed: {exc}"


def _opencode_bin() -> str | None:
    found = shutil.which("opencode")
    if found:
        return found
    candidate = Path.home() / ".opencode" / "bin" / "opencode"
    return str(candidate) if candidate.is_file() else None


async def collect_preflight(
    home: Path,
    config_path: Path,
    repo_dir: Path,
    status_file: Path,
    dashboard_root: Path,
) -> dict[str, Any]:
    """Gather read-only facts about the skills repo, plugin installs, timer, and dashboard agents."""
    config: dict[str, Any] = {"path": str(config_path), "exists": config_path.is_file()}
    agents: list[dict[str, Any]] = []
    if config_path.is_file():
        import tomllib

        try:
            with config_path.open("rb") as handle:
                data = tomllib.load(handle)
            config["default_agent"] = data.get("default_agent")
            config["host"] = data.get("host")
            config["port"] = data.get("port")
            raw_agents = data.get("agents") or {}
            if isinstance(raw_agents, dict):
                for aid, raw in raw_agents.items():
                    if isinstance(raw, dict) and raw.get("url"):
                        agents.append(
                            {"id": aid, "label": raw.get("label", aid), "url": str(raw["url"]).rstrip("/")}
                        )
            elif data.get("agent_url"):
                agents.append({"id": "default", "label": "DEFAULT", "url": str(data["agent_url"]).rstrip("/")})
        except (OSError, ValueError) as exc:
            config["error"] = str(exc)

    git_checks = {
        "status": await _run_cmd(["git", "-C", str(repo_dir), "status", "--porcelain"]),
        "branch": await _run_cmd(["git", "-C", str(repo_dir), "rev-parse", "--abbrev-ref", "HEAD"]),
        "head": await _run_cmd(["git", "-C", str(repo_dir), "log", "-1", "--format=%h %s"]),
        "remotes": await _run_cmd(["git", "-C", str(repo_dir), "remote", "-v"]),
        "divergence": await _run_cmd(
            ["git", "-C", str(repo_dir), "rev-list", "--left-right", "--count", "@{u}...HEAD"]
        ),
    }
    try:
        last_sync = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last_sync = None

    opencode_dir = home / ".config" / "opencode"
    checker = home / ".local" / "bin" / "oc-plugin-check"
    plugin_check = await _run_cmd([str(checker)]) if checker.is_file() else "checker not installed"

    timer = await _run_cmd(
        ["systemctl", "--user", "list-timers", "skills-sync.timer", "--no-pager"], timeout=6.0
    )
    journal = await _run_cmd(
        ["journalctl", "--user", "-u", "skills-sync.service", "--no-pager", "-n", "20"], timeout=6.0
    )

    probes: list[dict[str, Any]] = []
    if agents:
        import tomllib

        tokens: dict[str, str] = {}
        if config_path.is_file():
            try:
                with config_path.open("rb") as handle:
                    data = tomllib.load(handle)
                raw_agents = data.get("agents") or {}
                if isinstance(raw_agents, dict):
                    for aid, raw in raw_agents.items():
                        if isinstance(raw, dict):
                            tokens[aid] = str(raw.get("token", ""))
                tokens["default"] = str(data.get("token", ""))
            except (OSError, ValueError):
                pass
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=3.0)) as client:
            for agent in agents:
                token = tokens.get(agent["id"], "")
                entry: dict[str, Any] = {"id": agent["id"], "url": agent["url"]}
                try:
                    resp = await client.get(
                        f"{agent['url']}/api/skills/status",
                        headers={"Authorization": f"Bearer {token}"} if token else None,
                    )
                    entry["status_code"] = resp.status_code
                    entry["body"] = resp.text[:1500]
                except httpx.HTTPError as exc:
                    entry["error"] = str(exc)
                probes.append(entry)

    dist_index = dashboard_root / "frontend" / "dist" / "index.html"
    dashboard_git = await _run_cmd(["git", "-C", str(dashboard_root), "status", "--short"], timeout=6.0)
    dashboard_head = await _run_cmd(
        ["git", "-C", str(dashboard_root), "log", "-1", "--format=%h %s"], timeout=6.0
    )
    containers = await _run_cmd(
        ["docker", "ps", "--format", "{{.Names}} {{.Status}} {{.Ports}}"], timeout=6.0
    )
    dashboard = {
        "root": str(dashboard_root),
        "head": dashboard_head,
        "git_status": dashboard_git,
        "dist_index_mtime": (
            datetime.fromtimestamp(dist_index.stat().st_mtime, tz=timezone.utc).isoformat()
            if dist_index.is_file()
            else None
        ),
        "containers": "\n".join(
            line for line in containers.splitlines() if "nas-dashboard" in line
        ),
    }

    return {
        "collected_at": _now_iso(),
        "config": config,
        "agents": agents,
        "agent_probes": probes,
        "skills_repo": {"dir": str(repo_dir), **git_checks},
        "last_sync": last_sync,
        "plugin_check": plugin_check,
        "opencode_dir": str(opencode_dir),
        "sync_timer": timer,
        "sync_journal": journal,
        "dashboard": dashboard,
    }


class SkillsTroubleshootService:
    """Run a timeboxed, read-only OpenCode diagnosis of the Skills Sync tab."""

    def __init__(
        self,
        config_path: Path,
        repo_dir: Path,
        status_file: Path,
        dashboard_root: Path,
        home: Path | None = None,
        model: str | None = None,
    ) -> None:
        self.home = home or Path.home()
        self.config_path = config_path
        self.repo_dir = repo_dir
        self.status_file = status_file
        self.dashboard_root = dashboard_root
        self.model = model or os.environ.get("NAS_DASHBOARD_TROUBLESHOOT_MODEL", DEFAULT_MODEL)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active_id: str | None = None
        self._task: asyncio.Task[None] | None = None

    def current_job(self) -> dict[str, Any] | None:
        job_id = self._active_id or (next(reversed(self._jobs), None))
        return self.get_job(job_id) if job_id else None

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        job = self._jobs.get(job_id)
        return dict(job) if job else None

    async def start(self) -> dict[str, Any]:
        if self._active_id and self._jobs.get(self._active_id, {}).get("status") == "running":
            raise HTTPException(status_code=409, detail="A skills troubleshooting run is already in progress.")
        job_id = uuid.uuid4().hex[:12]
        job: dict[str, Any] = {
            "id": job_id,
            "status": "running",
            "started_at": _now_iso(),
            "finished_at": None,
            "model": self.model,
            "output": "",
            "error": None,
        }
        self._jobs[job_id] = job
        self._active_id = job_id
        for old in list(self._jobs):
            if old != job_id and len(self._jobs) > MAX_JOBS:
                self._jobs.pop(old, None)
        self._task = asyncio.create_task(self._run(job_id))
        return {"job": dict(job)}

    async def _run(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        secrets = _collect_secrets(self.config_path)
        chunks: list[str] = []

        def log(line: str) -> None:
            clean = ANSI_RE.sub("", line).rstrip("\n")
            chunks.append(_redact(clean, secrets) + "\n")
            job["output"] = "".join(chunks)[-JOB_MAX_OUTPUT:]

        try:
            log("==> Collecting read-only diagnostics...")
            preflight = await collect_preflight(
                self.home, self.config_path, self.repo_dir, self.status_file, self.dashboard_root
            )
            preflight_text = _redact(json.dumps(preflight, indent=2, default=str), secrets)
            log(f"==> Dashboard config: {self.config_path}")
            log(f"==> Skills repo: {self.repo_dir}")
            log("==> Launching OpenCode (read-only, no auto-approve)...")
            rc = await self._run_opencode(
                PROMPT_TEMPLATE.format(preflight=preflight_text[:12000]), log
            )
            if rc == 0:
                job["status"] = "success"
                log("==> Troubleshooting complete.")
            else:
                job["status"] = "error"
                job["error"] = f"OpenCode exited with code {rc}."
                log(job["error"])
        except Exception as exc:
            job["status"] = "error"
            job["error"] = str(exc)
            log(f"ERROR: {exc}")
        finally:
            job["finished_at"] = _now_iso()
            if self._active_id == job_id:
                self._active_id = None

    async def _run_opencode(self, prompt: str, log: OnLine) -> int:
        binary = _opencode_bin()
        if not binary:
            log("OpenCode binary not found; returning preflight diagnostics only.")
            return 127
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        path_entries = [str(Path.home() / ".opencode" / "bin"), env.get("PATH", "")]
        env["PATH"] = os.pathsep.join(p for p in path_entries if p)
        # Pass the prompt on stdin and consume JSON events so neither the
        # preflight payload nor raw tool traces flood the job output.
        cmd = [
            binary,
            "run",
            "--archived",
            "--format",
            "json",
            "--model",
            self.model,
            "--title",
            "Dashboard skills sync troubleshoot",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(self.repo_dir),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )

        async def consume() -> int:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                try:
                    event = json.loads(line.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                part = event.get("part") if isinstance(event, dict) else None
                if not isinstance(part, dict):
                    continue
                etype = event.get("type")
                if etype == "tool_use":
                    tool = str(part.get("tool") or "tool")
                    state = part.get("state") if isinstance(part.get("state"), dict) else {}
                    title = str(state.get("title") or "").strip()
                    log(f"→ {title}" if title and title.lower() != tool.lower() else f"→ {tool}")
                elif etype == "text":
                    text = part.get("text")
                    if text:
                        log(str(text))
            return await proc.wait()

        reader = asyncio.create_task(consume())
        try:
            assert proc.stdin is not None
            proc.stdin.write(prompt.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
            return await asyncio.wait_for(reader, timeout=AGENT_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            reader.cancel()
            log(f"ERROR: OpenCode timed out after {AGENT_TIMEOUT:.0f}s.")
            return 124


def make_skills_troubleshoot_router(service: SkillsTroubleshootService) -> APIRouter:
    router = APIRouter(prefix="/api/skills/troubleshoot", tags=["skills"])

    @router.get("")
    async def skills_troubleshoot_current() -> dict[str, Any]:
        return {"job": service.current_job()}

    @router.post("")
    async def skills_troubleshoot_start() -> dict[str, Any]:
        return await service.start()

    @router.get("/{job_id}")
    async def skills_troubleshoot_job(job_id: str) -> dict[str, Any]:
        job = service.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="unknown troubleshooting job")
        return {"job": job}

    return router

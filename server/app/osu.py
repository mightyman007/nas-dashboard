from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

JOB_MAX_OUTPUT = 20000


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def find_osu_processes() -> list[int]:
    """Return PIDs of running osu!lazer processes owned by the current user."""
    pids: list[int] = []
    uid = os.getuid()
    proc = Path("/proc")
    try:
        entries = list(proc.iterdir())
    except OSError:
        return pids
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            comm = (entry / "comm").read_text().strip()
        except (OSError, ValueError):
            continue
        if comm == "osu!":
            pids.append(int(entry.name))
    return pids


def _backup_data_size(data_dir: Path) -> int:
    """Size of the osu! data that backup captures (cache/ and logs/ excluded)."""
    total = 0
    if not data_dir.is_dir():
        return 0
    for root, dirs, files in os.walk(data_dir):
        rel = Path(root).relative_to(data_dir)
        if rel.parts and rel.parts[0] in {"cache", "logs"}:
            dirs[:] = []
            continue
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


def _dest_writable(dest: Path) -> bool:
    try:
        if dest.is_dir():
            return os.access(dest, os.W_OK)
        return dest.parent.is_dir() and os.access(dest.parent, os.W_OK)
    except OSError:
        return False


class OsuBackupService:
    def __init__(
        self,
        data_dir: Path,
        backup_dest: Path,
        script_path: Path,
        osu_running_check: Callable[[], bool] | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.backup_dest = backup_dest
        self.script_path = script_path
        self._osu_running_check = osu_running_check
        self._job: dict[str, Any] | None = None
        self._task: asyncio.Task[None] | None = None

    def is_osu_running(self) -> bool:
        if self._osu_running_check is not None:
            return self._osu_running_check()
        return bool(find_osu_processes())

    @property
    def script_available(self) -> bool:
        try:
            return self.script_path.is_file() and os.access(self.script_path, os.X_OK)
        except OSError:
            return False

    def _read_latest(self) -> str | None:
        latest_file = self.backup_dest / "LATEST"
        try:
            if latest_file.is_file():
                value = latest_file.read_text(encoding="utf-8").strip()
                return value or None
        except OSError:
            return None
        return None

    def _list_snapshots(self) -> list[dict[str, Any]]:
        snapshots: list[dict[str, Any]] = []
        try:
            if not self.backup_dest.is_dir():
                return snapshots
            latest_name = self._read_latest()
            paths = sorted(self.backup_dest.glob("osu-*.tar.gz"), key=lambda p: p.name, reverse=True)
            for path in paths:
                try:
                    st = path.stat()
                except OSError:
                    continue
                snapshots.append(
                    {
                        "name": path.name,
                        "size_bytes": st.st_size,
                        "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                        "is_latest": path.name == latest_name,
                    }
                )
            if latest_name is None and snapshots:
                snapshots[0]["is_latest"] = True
        except OSError:
            return []
        return snapshots

    def current_job(self) -> dict[str, Any] | None:
        return dict(self._job) if self._job is not None else None

    def status(self) -> dict[str, Any]:
        snapshots = self._list_snapshots()
        latest_name = self._read_latest()
        if latest_name is None and snapshots:
            latest_name = snapshots[0]["name"]
        last_backup = next((s for s in snapshots if s["name"] == latest_name), None)
        if last_backup is None and snapshots:
            last_backup = snapshots[0]
        return {
            "osu_running": self.is_osu_running(),
            "data_dir": str(self.data_dir),
            "data_exists": self.data_dir.is_dir(),
            "data_size_bytes": _backup_data_size(self.data_dir),
            "backup_dest": str(self.backup_dest),
            "nas_available": _dest_writable(self.backup_dest),
            "snapshots": snapshots,
            "latest": latest_name,
            "last_backup": last_backup,
            "retention_keep": 7,
            "schedule": "Daily at 07:05",
            "script_available": self.script_available,
            "job": self.current_job(),
        }

    def _resolve_snapshot(self, name: str) -> Path:
        if not name or Path(name).name != name or not name.endswith(".tar.gz"):
            raise HTTPException(status_code=400, detail="invalid snapshot name")
        path = (self.backup_dest / name).resolve()
        try:
            path.relative_to(self.backup_dest.resolve())
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid snapshot name")
        return path

    def _ensure_not_busy(self) -> None:
        if self._job is not None and self._job.get("status") == "running":
            raise HTTPException(status_code=409, detail="A backup or restore is already running.")

    async def start_backup(self) -> dict[str, Any]:
        self._ensure_not_busy()
        if self.is_osu_running():
            raise HTTPException(status_code=409, detail="osu! is running — close it before backing up.")
        if not self.script_available:
            raise HTTPException(
                status_code=503, detail=f"Backup script not found or not executable: {self.script_path}"
            )
        return self._start_job("backup", None, [str(self.script_path)])

    async def start_restore(self, snapshot: str) -> dict[str, Any]:
        self._ensure_not_busy()
        path = self._resolve_snapshot(snapshot)
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"Snapshot not found: {snapshot}")
        if self.is_osu_running():
            raise HTTPException(status_code=409, detail="osu! is running — close it before restoring.")
        if not self.script_available:
            raise HTTPException(
                status_code=503, detail=f"Backup script not found or not executable: {self.script_path}"
            )
        return self._start_job("restore", snapshot, [str(self.script_path), "--restore", str(path)])

    def _start_job(self, action: str, target: str | None, argv: list[str]) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        self._job = {
            "id": job_id,
            "action": action,
            "target": target,
            "status": "running",
            "started_at": _now_iso(),
            "finished_at": None,
            "output": "",
            "error": None,
        }
        self._task = asyncio.create_task(self._run_job(job_id, argv))
        return {"job": self.current_job()}

    async def _run_job(self, job_id: str, argv: list[str]) -> None:
        job = self._job
        if job is None or job["id"] != job_id:
            return
        env = os.environ.copy()
        env["OSU_DATA_DIR"] = str(self.data_dir)
        env["OSU_BACKUP_DEST"] = str(self.backup_dest)
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
            output, _ = await proc.communicate()
            job["output"] = output.decode("utf-8", errors="replace")[-JOB_MAX_OUTPUT:]
            if proc.returncode == 0:
                job["status"] = "success"
            else:
                job["status"] = "error"
                if proc.returncode == 2:
                    job["error"] = "osu! is running — close it and try again."
                else:
                    label = "Backup" if job["action"] == "backup" else "Restore"
                    job["error"] = f"{label} failed (exit code {proc.returncode})."
        except Exception as exc:  # surface unexpected spawn errors to the UI
            job["status"] = "error"
            job["error"] = str(exc)
        finally:
            job["finished_at"] = _now_iso()
            self._job = job


class RestoreRequest(BaseModel):
    snapshot: str


def make_osu_router(service: OsuBackupService) -> APIRouter:
    router = APIRouter(prefix="/api/osu", tags=["osu"])

    @router.get("/status")
    async def osu_status() -> dict[str, Any]:
        return await asyncio.to_thread(service.status)

    @router.post("/backup")
    async def osu_backup() -> dict[str, Any]:
        return await service.start_backup()

    @router.post("/restore")
    async def osu_restore(body: RestoreRequest) -> dict[str, Any]:
        return await service.start_restore(body.snapshot)

    return router

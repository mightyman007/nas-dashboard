from __future__ import annotations

import os
import subprocess
import threading
import time
from typing import Any, Callable

import docker


class DockerOps:
    def __init__(self, client: Any | None = None):
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = docker.from_env()
        return self._client

    def ping(self) -> dict[str, Any]:
        v = self.client.version()
        return {"version": v.get("Version"), "api_version": v.get("ApiVersion")}

    def list_container_attrs(self) -> list[dict[str, Any]]:
        containers = self.client.containers.list(all=True)
        return sorted((c.attrs for c in containers), key=lambda a: a.get("Name", ""))

    def get_container_attrs(self, ref: str) -> dict[str, Any] | None:
        try:
            return self.client.containers.get(ref).attrs
        except Exception:
            for attrs in self.list_container_attrs():
                cid = attrs.get("Id", "")
                name = (attrs.get("Name") or "").lstrip("/")
                if cid.startswith(ref) or name == ref:
                    return attrs
            return None

    def image_attrs(self, image_id: str | None) -> dict[str, Any] | None:
        if not image_id:
            return None
        try:
            return self.client.images.get(image_id).attrs
        except Exception:
            return None

    def find_compose_containers(self, project: str, service: str) -> list[dict[str, Any]]:
        try:
            containers = self.client.containers.list(
                all=True,
                filters={
                    "label": [
                        f"com.docker.compose.project={project}",
                        f"com.docker.compose.service={service}",
                    ]
                },
            )
            return sorted((c.attrs for c in containers), key=lambda a: a.get("Created", ""))
        except Exception:
            return []

    def container_action(self, ref: str, action: str) -> dict[str, Any]:
        if action not in ("start", "stop", "restart"):
            raise ValueError(f"unsupported action: {action}")
        c = self.client.containers.get(ref)
        getattr(c, action)()
        c.reload()
        return {"id": c.id[:12], "name": c.name, "status": c.status}

    def logs_tail(self, ref: str, tail: int = 300, timestamps: bool = True) -> str:
        cmd = ["docker", "logs", "--tail", str(max(1, min(tail, 5000)))]
        if timestamps:
            cmd.append("--timestamps")
        cmd.append(ref)
        try:
            r = subprocess.run(
                cmd, stdout=subprocess.PIPE, text=True, timeout=30, stderr=subprocess.STDOUT
            )
            return r.stdout or (r.stderr or "")
        except Exception as e:
            return f"error reading logs: {e}"

    def tag_image(self, image_id: str, ref: str) -> bool:
        r = subprocess.run(["docker", "tag", image_id, ref], capture_output=True, text=True, timeout=60)
        return r.returncode == 0

    def run_streaming(
        self,
        args: list[str],
        log: Callable[[str], None] | None = None,
        cwd: str | None = None,
        timeout: int = 1800,
    ) -> int:
        env = dict(os.environ)
        try:
            proc = subprocess.Popen(
                args,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                errors="replace",
            )
        except OSError as e:
            if log:
                log(f"failed to run {' '.join(args)}: {e}")
            return 127

        timed_out = threading.Event()

        def _kill():
            timed_out.set()
            try:
                proc.kill()
            except Exception:
                pass

        timer = threading.Timer(timeout, _kill)
        timer.daemon = True
        timer.start()
        try:
            if proc.stdout is not None:
                for line in proc.stdout:
                    if log:
                        log(line.rstrip("\n"))
            rc = proc.wait()
        finally:
            timer.cancel()
        if timed_out.is_set():
            if log:
                log(f"command timed out after {timeout}s")
            return 124
        return rc

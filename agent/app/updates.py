from __future__ import annotations

import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

import httpx

from .config import Settings
from .docker_ops import DockerOps
from .health import classify_container
from .policies import (
    default_policy,
    resolve_policy,
    split_image_ref,
)
from .registry import RegistryChecker, extract_repo_digests, parse_image_ref
from .store import Store
from .versioning import GitHubReleases, format_version, parse_version, soak_status


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _health_of(attrs: dict[str, Any]) -> str | None:
    st = attrs.get("State") or {}
    h = (st.get("Health") or {}).get("Status")
    return h


def _ports_of(attrs: dict[str, Any]) -> list[str]:
    ports = ((attrs.get("NetworkSettings") or {}).get("Ports") or {})
    out = []
    for container_port, bindings in ports.items():
        if bindings:
            for b in bindings:
                host = b.get("HostIp") or "0.0.0.0"
                hp = b.get("HostPort")
                out.append(f"{host}:{hp}->{container_port}")
        else:
            out.append(str(container_port))
    return out


def _update_info(status: str, **kwargs: Any) -> dict[str, Any]:
    base = {
        "status": status,
        "available": False,
        "auto_ready": False,
        "soak_pending": False,
        "current_version": None,
        "latest_version": None,
        "local_digest": None,
        "remote_digest": None,
        "checked_at": _iso_now(),
        "error": None,
        "note": None,
    }
    base.update(kwargs)
    return base


class UpdateChecker:
    def __init__(
        self,
        settings: Settings,
        ops: DockerOps,
        registry: RegistryChecker,
        store: Store,
        github: GitHubReleases | None = None,
    ):
        self.settings = settings
        self.ops = ops
        self.registry = registry
        self.store = store
        self.github = github or GitHubReleases(settings.github_ttl_seconds)
        self._refresh_lock = threading.Lock()
        self._snap_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=8)
        self._snapshot: dict[str, Any] = {
            "containers": [],
            "stacks": [],
            "counts": {},
            "last_check": None,
            "checking": False,
            "last_error": None,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._snap_lock:
            return copy.deepcopy(self._snapshot)

    def _set_snapshot(self, patch: dict[str, Any]) -> None:
        with self._snap_lock:
            self._snapshot.update(patch)

    def refresh(self, force: bool = False) -> dict[str, Any]:
        if not self._refresh_lock.acquire(blocking=False):
            return self.snapshot()
        try:
            self._set_snapshot({"checking": True, "last_error": None})
            snap = self._build(force=force)
            self._set_snapshot(snap)
            return snap
        except Exception as e:
            self._set_snapshot({"checking": False, "last_error": str(e)[:400]})
            return self.snapshot()
        finally:
            self._refresh_lock.release()

    def _plex_version(self) -> str | None:
        try:
            r = httpx.get(
                f"{self.settings.plex_url}/identity",
                headers={"Accept": "application/json", "User-Agent": "nas-dashboard-agent"},
                timeout=3,
            )
            if r.status_code == 200:
                return (r.json().get("MediaContainer") or {}).get("version")
        except Exception:
            pass
        return None

    def _build(self, force: bool = False) -> dict[str, Any]:
        settings_db = self.store.get_settings()
        overrides = self.store.get_policy_overrides()
        raw_list = self.ops.list_container_attrs()

        items: list[dict[str, Any]] = []
        need_github_immich = False
        need_plex_version = False
        for attrs in raw_list:
            name = (attrs.get("Name") or "").lstrip("/")
            labels = (attrs.get("Config") or {}).get("Labels") or {}
            project = labels.get("com.docker.compose.project") or "standalone"
            service = labels.get("com.docker.compose.service") or name
            image_ref = (attrs.get("Config") or {}).get("Image") or ""
            image_id = attrs.get("Image") or ""
            image_attrs = self.ops.image_attrs(image_id)
            default = default_policy(name, project, service, image_ref)
            policy = resolve_policy(overrides, name, project, default)
            if policy["workflow"] == "immich" and policy["mode"] in ("auto", "notify"):
                need_github_immich = True
            if policy["workflow"] == "plex" and policy["mode"] in ("auto", "notify"):
                need_plex_version = True
            items.append(
                {
                    "attrs": attrs,
                    "image_attrs": image_attrs,
                    "name": name,
                    "project": project,
                    "service": service,
                    "image_ref": image_ref,
                    "image_id": image_id,
                    "labels": labels,
                    "default": default,
                    "policy": policy,
                    "image_tag": split_image_ref(image_ref)[0],
                    "image_digests": extract_repo_digests(image_attrs),
                }
            )

        github_info: dict[str, Any] | None = None
        github_error: str | None = None
        if need_github_immich:
            try:
                github_info = self.github.latest("immich-app/immich", force=force)
            except Exception as e:
                github_error = str(e)[:300]
        plex_version = self._plex_version() if need_plex_version else None

        # Registry checks needed (generic + plex floating refs)
        refs_to_check: set[str] = set()
        for it in items:
            pol = it["policy"]
            if pol["mode"] not in ("auto", "notify"):
                continue
            if pol["workflow"] == "immich":
                continue
            it_tag, it_digest, is_digest_pin = split_image_ref(it["image_ref"])
            if is_digest_pin or it_tag == "local":
                continue
            if not it["image_digests"]:
                continue
            refs_to_check.add(it["image_ref"])

        remote_results: dict[str, dict[str, Any]] = {}
        if refs_to_check:
            futures = {
                ref: self._executor.submit(self.registry.check, ref, force)
                for ref in refs_to_check
            }
            for ref, fut in futures.items():
                try:
                    remote_results[ref] = fut.result(timeout=30)
                except Exception as e:
                    remote_results[ref] = {
                        "ref": ref,
                        "digest": None,
                        "error": str(e)[:300],
                        "checked_at": _iso_now(),
                    }

        containers: list[dict[str, Any]] = []
        current_immich_version: str | None = None
        for it in items:
            update = self._compute_update(
                it,
                remote_results,
                github_info,
                github_error,
                plex_version,
                settings_db["major_soak_days"],
            )
            if it["policy"]["workflow"] == "immich" and update.get("current_version"):
                current_immich_version = update["current_version"]
            attrs = it["attrs"]
            state = attrs.get("State") or {}
            labels = it["labels"]
            issue = classify_container(attrs)
            if issue["code"] in ("restart_loop", "restarting"):
                try:
                    recent_logs = self.ops.logs_tail(attrs.get("Id") or it["name"], tail=120, timestamps=False)
                except Exception:
                    recent_logs = ""
                issue = classify_container(attrs, recent_logs=recent_logs)
            containers.append(
                {
                    "id": (attrs.get("Id") or "")[:12],
                    "name": it["name"],
                    "project": it["project"],
                    "service": it["service"],
                    "image": it["image_ref"],
                    "image_id": (attrs.get("Image") or "")[:19],
                    "version_label": (labels.get("org.opencontainers.image.version") or ""),
                    "state": state.get("Status") or "unknown",
                    "running": bool(state.get("Running")),
                    "health": _health_of(attrs),
                    "status_text": attrs.get("Status") or state.get("Status") or "",
                    "created_at": attrs.get("Created"),
                    "started_at": state.get("StartedAt"),
                    "restart_count": attrs.get("RestartCount", 0),
                    "ports": _ports_of(attrs),
                    "policy": it["policy"],
                    "update": update,
                    "issue": issue,
                    "attention": issue["attention"],
                    "inactive": issue["inactive"],
                    "compose": {
                        "working_dir": labels.get("com.docker.compose.project.working_dir"),
                        "config_files": [
                            f for f in (labels.get("com.docker.compose.project.config_files") or "").split(",") if f
                        ],
                    },
                }
            )

        # Fix up: ensure Immich ML shows same current version if label missing
        if current_immich_version:
            for c in containers:
                if c["policy"]["workflow"] == "immich" and c["name"] in (
                    "immich_server", "immich_machine_learning"
                ) and not c["update"].get("current_version"):
                    c["update"]["current_version"] = current_immich_version

        containers.sort(key=lambda c: (c["project"].lower(), c["name"].lower()))
        stack_map: dict[str, dict[str, Any]] = {}
        for c in containers:
            st = stack_map.setdefault(
                c["project"],
                {
                    "name": c["project"],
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
            if c["running"]:
                st["running"] += 1
            if c["attention"]:
                st["unhealthy"] += 1
            if c["inactive"]:
                st["inactive"] += 1
            u = c["update"]
            if u.get("available"):
                st["updates_available"] += 1
                if u.get("auto_ready") and c["policy"]["mode"] == "auto":
                    st["auto_ready"] += 1
            if u.get("status") == "pinned":
                st["pinned"] += 1
            if u.get("status") == "ignored":
                st["ignored"] += 1

        counts = {
            "total": len(containers),
            "running": sum(1 for c in containers if c["running"]),
            "unhealthy": sum(1 for c in containers if c["attention"]),
            "inactive": sum(1 for c in containers if c["inactive"]),
            "updates_available": sum(1 for c in containers if c["update"].get("available")),
            "auto_ready": sum(
                1
                for c in containers
                if c["update"].get("available")
                and c["update"].get("auto_ready")
                and c["policy"]["mode"] == "auto"
            ),
            "pinned": sum(1 for c in containers if c["update"].get("status") == "pinned"),
            "ignored": sum(1 for c in containers if c["update"].get("status") == "ignored"),
            "errors": sum(1 for c in containers if c["update"].get("status") == "error"),
        }
        return {
            "containers": containers,
            "stacks": sorted(stack_map.values(), key=lambda s: s["name"].lower()),
            "counts": counts,
            "last_check": _iso_now(),
            "checking": False,
            "last_error": None,
        }

    def _compute_update(
        self,
        it: dict[str, Any],
        remote_results: dict[str, dict[str, Any]],
        github_info: dict[str, Any] | None,
        github_error: str | None,
        plex_version: str | None,
        soak_days: int,
    ) -> dict[str, Any]:
        policy = it["policy"]
        mode = policy["mode"]
        workflow = policy["workflow"]
        image_ref = it["image_ref"]
        label_version = it["labels"].get("org.opencontainers.image.version")
        if mode == "ignored":
            return _update_info("ignored", note=policy["note"], current_version=label_version)
        if mode == "pinned":
            return _update_info("pinned", note=policy["note"], current_version=label_version)

        if workflow == "immich":
            current = format_version(label_version or it["image_tag"])
            if github_error:
                return _update_info(
                    "error",
                    note=policy["note"],
                    current_version=current,
                    error=github_error,
                )
            latest = github_info["tag"] if github_info else None
            cur_v = parse_version(current)
            lat_v = parse_version(latest)
            if not lat_v:
                return _update_info(
                    "error",
                    note=policy["note"],
                    current_version=current,
                    error="could not parse latest Immich release",
                )
            if cur_v and lat_v <= cur_v:
                return _update_info(
                    "up_to_date",
                    note=policy["note"],
                    current_version=current,
                    latest_version=format_version(latest),
                )
            ready, reason = soak_status(
                current, latest, github_info.get("published_at") if github_info else None, soak_days
            )
            return _update_info(
                "update_available",
                available=True,
                auto_ready=ready,
                soak_pending=not ready,
                current_version=current,
                latest_version=format_version(latest),
                note=reason,
            )

        tag, digest, is_digest_pin = split_image_ref(image_ref)
        local_digests = it["image_digests"]
        local_display = sorted(local_digests)[0] if local_digests else None
        if is_digest_pin:
            return _update_info("pinned", note="Digest-pinned image", current_version=label_version)
        if tag == "local" or not local_digests:
            return _update_info(
                "local",
                note="Local build or no registry digest — update tracking unavailable",
                current_version=label_version or tag,
            )
        res = remote_results.get(image_ref)
        if res is None:
            return _update_info("local", note=policy["note"], local_digest=local_display)
        if res.get("error"):
            return _update_info(
                "error",
                note=policy["note"],
                local_digest=local_display,
                error=res["error"],
            )
        remote = res.get("digest")
        available = bool(remote and remote not in local_digests)
        current_version = plex_version if workflow == "plex" else (label_version or tag)
        return _update_info(
            "update_available" if available else "up_to_date",
            available=available,
            auto_ready=available,
            current_version=current_version,
            local_digest=local_display,
            remote_digest=remote,
            note=policy["note"],
        )

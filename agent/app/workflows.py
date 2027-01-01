from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from .versioning import parse_api_version, parse_version


PULL_MAX_ATTEMPTS = 3
PULL_RETRY_DELAY_SECONDS = 5.0


class WorkflowError(Exception):
    pass


def _compose_files_from_env(working_dir: str) -> list[str]:
    env_file = Path(working_dir) / ".env"
    if not env_file.exists():
        return []
    try:
        text = env_file.read_text(errors="replace")
    except OSError:
        return []
    m = re.search(r"(?m)^COMPOSE_FILE=(.+)$", text)
    if not m:
        return []
    raw = m.group(1).strip().strip('"').strip("'")
    files = []
    for part in raw.split(":"):
        part = part.strip()
        if not part:
            continue
        p = Path(part)
        if not p.is_absolute():
            p = Path(working_dir) / p
        files.append(str(p))
    if files and all(Path(f).exists() for f in files):
        return files
    return []


def compose_context(ops, attrs: dict[str, Any]) -> tuple[str, str, list[str], list[str]]:
    labels = (attrs.get("Config") or {}).get("Labels") or {}
    project = labels.get("com.docker.compose.project")
    working_dir = labels.get("com.docker.compose.project.working_dir")
    config_files = [
        f for f in (labels.get("com.docker.compose.project.config_files") or "").split(",") if f
    ]
    if not project or not working_dir:
        raise WorkflowError("container has no docker compose project metadata")
    if not Path(working_dir).exists():
        raise WorkflowError(f"compose working dir not accessible inside agent: {working_dir}")
    env_files = _compose_files_from_env(working_dir)
    if env_files:
        config_files = env_files
    if not config_files:
        raise WorkflowError("container has no docker compose config files")
    for f in config_files:
        if not Path(f).exists():
            raise WorkflowError(f"compose file not accessible inside agent: {f}")
    base = ["docker", "compose", "-p", project, "--project-directory", working_dir]
    for f in config_files:
        base += ["-f", f]
    return project, working_dir, config_files, base


def wait_service_healthy(
    ops,
    project: str,
    service: str,
    timeout: int = 300,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    deadline = time.time() + timeout
    last_log = 0.0
    bad_since: float | None = None
    last_desc = ""
    while time.time() < deadline:
        containers = ops.find_compose_containers(project, service)
        attrs = containers[-1] if containers else None
        status = "absent"
        health = None
        if attrs:
            state = attrs.get("State") or {}
            status = state.get("Status") or "unknown"
            health = (state.get("Health") or {}).get("Status")
            last_desc = f"status={status} health={health or 'none'}"
            if status == "running" and health in (None, "healthy"):
                if health == "healthy":
                    return attrs
                time.sleep(3)
                current = ops.get_container_attrs(attrs.get("Id"))
                if current and (current.get("State") or {}).get("Running"):
                    return current
            if status in ("exited", "dead"):
                bad_since = bad_since or time.time()
                if time.time() - bad_since > 8:
                    raise WorkflowError(f"{service} is {status} during health wait")
            else:
                bad_since = None
        if log and time.time() - last_log >= 15:
            log(f"waiting for {service}: {last_desc or status}")
            last_log = time.time()
        time.sleep(2)
    raise WorkflowError(f"timeout waiting for {service} to become healthy")


def wait_api_version(
    url: str,
    target: str,
    timeout: int = 300,
    log: Callable[[str], None] | None = None,
) -> bool:
    deadline = time.time() + timeout
    last_log = 0.0
    last = "unreachable"
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=5)
            if r.status_code == 200:
                last = parse_api_version(r.text) or "unparseable"
                if last == target:
                    return True
        except Exception as e:
            last = f"error: {e}"
        if log and time.time() - last_log >= 15:
            log(f"waiting for API version {target}: currently {last}")
            last_log = time.time()
        time.sleep(3)
    return False


def _rollback_generic(ops, base, working_dir, service, old_image_id, old_image_ref, log):
    if old_image_id and "@" not in old_image_ref:
        if ops.tag_image(old_image_id, old_image_ref):
            log(f"rollback: retagged {old_image_ref} to previous image {old_image_id[:12]}")
            rc = ops.run_streaming(
                base + ["up", "-d", "--no-deps", service],
                log=log,
                cwd=working_dir,
                timeout=300,
            )
            if rc != 0:
                log(f"rollback: compose up failed (rc={rc})")
            else:
                log("rollback: recreated previous container")
        else:
            log("rollback: could not retag previous image")
    else:
        log("rollback: skipped (digest-pinned image reference)")


def run_generic_update(ctx: dict[str, Any], container_ref: str, log: Callable[[str], None]) -> dict[str, Any]:
    ops = ctx["ops"]
    attrs = ops.get_container_attrs(container_ref)
    if not attrs:
        raise WorkflowError(f"container not found: {container_ref}")
    name = (attrs.get("Name") or "").lstrip("/")
    labels = (attrs.get("Config") or {}).get("Labels") or {}
    service = labels.get("com.docker.compose.service") or name
    old_image_ref = (attrs.get("Config") or {}).get("Image") or ""
    old_image_id = attrs.get("Image") or ""
    project, working_dir, _files, base = compose_context(ops, attrs)
    log(f"{name}: project={project} service={service} image={old_image_ref}")
    log(f"{name}: pulling image...")
    rc = 1
    for attempt in range(1, PULL_MAX_ATTEMPTS + 1):
        rc = ops.run_streaming(
            base + ["pull", service], log=log, cwd=working_dir, timeout=ctx["settings"].compose_timeout_seconds
        )
        if rc == 0:
            break
        if attempt < PULL_MAX_ATTEMPTS:
            log(
                f"{name}: pull failed (rc={rc}), retrying in {PULL_RETRY_DELAY_SECONDS:.0f}s "
                f"({attempt}/{PULL_MAX_ATTEMPTS})"
            )
            time.sleep(PULL_RETRY_DELAY_SECONDS)
    if rc != 0:
        raise WorkflowError(f"docker compose pull failed (rc={rc}) after {PULL_MAX_ATTEMPTS} attempts")
    log(f"{name}: recreating container...")
    rc = ops.run_streaming(
        base + ["up", "-d", "--no-deps", service],
        log=log,
        cwd=working_dir,
        timeout=600,
    )
    if rc != 0:
        raise WorkflowError(f"docker compose up failed (rc={rc})")
    try:
        new_attrs = wait_service_healthy(
            ops, project, service, timeout=ctx["settings"].health_timeout_seconds, log=log
        )
    except WorkflowError as e:
        log(f"{name}: health check failed: {e}")
        _rollback_generic(ops, base, working_dir, service, old_image_id, old_image_ref, log)
        raise WorkflowError(f"update failed health check: {e} (rollback attempted)")
    new_image_id = (new_attrs.get("Image") or "")[:19]
    log(f"{name}: healthy (image {new_image_id})")
    return {"container": name, "service": service, "project": project,
            "image": old_image_ref, "old_image_id": old_image_id[:19], "new_image_id": new_image_id}


def plex_sessions(ctx: dict[str, Any]) -> tuple[int | None, str | None]:
    settings = ctx["settings"]
    token_file = Path(settings.pipeline_dir) / "plex-token"
    try:
        token = token_file.read_text().strip()
    except OSError as e:
        return None, f"plex token unavailable: {e}"
    if not token:
        return None, "plex token file is empty"
    try:
        r = httpx.get(
            f"{settings.plex_url}/status/sessions",
            params={"X-Plex-Token": token},
            headers={"Accept": "application/json"},
            timeout=10,
        )
        if r.status_code != 200:
            return None, f"plex sessions HTTP {r.status_code}"
        data = r.json()
        size = (data.get("MediaContainer") or {}).get("size", 0)
        return int(size), None
    except Exception as e:
        return None, str(e)


def run_plex_update(ctx: dict[str, Any], container_ref: str, log: Callable[[str], None]) -> dict[str, Any]:
    sessions, err = plex_sessions(ctx)
    if sessions is None:
        log(f"WARNING: could not check active Plex playback sessions: {err}")
    elif sessions > 0:
        log(f"Deferred: {sessions} active playback session(s)")
        return {"deferred": True, "sessions": sessions}
    return run_generic_update(ctx, container_ref, log)


def _read_env_version(path: Path) -> str | None:
    try:
        text = path.read_text()
    except OSError:
        return None
    m = re.search(r"(?m)^IMMICH_VERSION=(\S+)\s*$", text)
    return m.group(1) if m else None


def _write_env_version(path: Path, new_tag: str) -> str:
    old_text = path.read_text()
    backup = path.with_name(
        f".env.bak-pre-update-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    )
    backup.write_text(old_text)
    new_text = re.sub(
        r"(?m)^IMMICH_VERSION=.*$", f"IMMICH_VERSION={new_tag}", old_text, count=1
    )
    path.write_text(new_text)
    return old_text


def run_immich_update(ctx: dict[str, Any], container_ref: str, log: Callable[[str], None]) -> dict[str, Any]:
    ops = ctx["ops"]
    settings = ctx["settings"]
    attrs = ops.get_container_attrs(container_ref)
    if not attrs:
        raise WorkflowError(f"container not found: {container_ref}")
    server_attrs = ops.get_container_attrs("immich_server") or attrs
    ml_attrs = ops.get_container_attrs("immich_machine_learning")
    project, working_dir, _files, base = compose_context(ops, server_attrs)
    if project != "immich":
        raise WorkflowError(f"unexpected compose project for Immich: {project}")
    current_label = ((server_attrs.get("Config") or {}).get("Labels") or {}).get(
        "org.opencontainers.image.version"
    )
    current_v = parse_version(current_label)
    try:
        info = ctx["github"].latest("immich-app/immich", force=True)
    except Exception as e:
        raise WorkflowError(f"could not fetch latest Immich release: {e}") from e
    target = info.get("tag")
    target_v = parse_version(target)
    if not target_v:
        raise WorkflowError(f"invalid Immich release tag: {target!r}")
    if current_v and target_v <= current_v:
        log(f"Immich is already up to date ({current_label})")
        return {"up_to_date": True, "version": current_label}
    if current_v and target_v[0] > current_v[0]:
        log(f"WARNING: major Immich upgrade {current_label} -> {target}; proceeding with manual trigger")
    log(f"Immich update: {current_label} -> {target}")

    backup_script = Path(settings.immich_dir) / "backup-db.sh"
    if not backup_script.exists():
        raise WorkflowError(f"backup script missing: {backup_script}")
    log("backing up database...")
    rc = ops.run_streaming(["bash", str(backup_script)], log=log, cwd=settings.immich_dir, timeout=1800)
    if rc != 0:
        raise WorkflowError(f"pre-update DB backup failed (rc={rc})")

    env_path = Path(settings.immich_dir) / ".env"
    if not env_path.exists():
        raise WorkflowError(f".env missing: {env_path}")
    old_env_text = _write_env_version(env_path, target)
    log(f"pinned IMMICH_VERSION={target} in {env_path}")

    old_server_id = server_attrs.get("Image") or ""
    old_server_ref = (server_attrs.get("Config") or {}).get("Image") or ""
    old_ml_id = (ml_attrs or {}).get("Image") or ""
    old_ml_ref = ((ml_attrs or {}).get("Config") or {}).get("Image") or ""

    log("pulling Immich images...")
    rc = ops.run_streaming(
        base + ["pull", "immich-server", "immich-machine-learning"],
        log=log,
        cwd=working_dir,
        timeout=settings.compose_timeout_seconds,
    )
    if rc != 0:
        env_path.write_text(old_env_text)
        log("restored previous .env pin after pull failure")
        raise WorkflowError(f"docker compose pull failed (rc={rc})")
    log("recreating Immich containers...")
    rc = ops.run_streaming(base + ["up", "-d"], log=log, cwd=working_dir, timeout=600)
    if rc != 0:
        log("WARNING: docker compose up failed; .env pin remains updated")
        raise WorkflowError(f"docker compose up failed (rc={rc})")

    try:
        wait_service_healthy(ops, project, "immich-server", timeout=settings.health_timeout_seconds, log=log)
        wait_service_healthy(ops, project, "immich-machine-learning", timeout=settings.health_timeout_seconds, log=log)
        ok = wait_api_version(
            f"{settings.immich_api_url}/api/server/version",
            target,
            timeout=settings.health_timeout_seconds,
            log=log,
        )
        if not ok:
            raise WorkflowError(f"API did not report {target} in time")
    except WorkflowError as e:
        log(f"Immich update failed health verification: {e}")
        log("attempting rollback to previous Immich images...")
        try:
            env_path.write_text(old_env_text)
            if old_server_id and old_server_ref and "@" not in old_server_ref:
                ops.tag_image(old_server_id, old_server_ref)
            if old_ml_id and old_ml_ref and "@" not in old_ml_ref:
                ops.tag_image(old_ml_id, old_ml_ref)
            ops.run_streaming(base + ["up", "-d"], log=log, cwd=working_dir, timeout=600)
            wait_service_healthy(ops, project, "immich-server", timeout=120, log=log)
            log("rollback completed; check DB compatibility if the server fails to start")
        except Exception as re_err:
            log(f"rollback failed: {re_err}")
        raise WorkflowError(f"Immich update failed: {e} (rollback attempted)")

    log(f"Immich updated successfully: {current_label} -> {target}")
    return {"from": current_label, "to": target, "backup_script": str(backup_script)}

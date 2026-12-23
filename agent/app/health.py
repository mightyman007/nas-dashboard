from __future__ import annotations

from typing import Any


def _issue(
    severity: str,
    code: str,
    summary: str,
    detail: str,
    actions: list[str],
    *,
    inactive: bool = False,
) -> dict[str, Any]:
    return {
        "severity": severity,
        "code": code,
        "summary": summary,
        "detail": detail,
        "suggested_actions": actions,
        "attention": severity == "problem",
        "inactive": inactive,
    }


def classify_container(attrs: dict[str, Any]) -> dict[str, Any]:
    """Classify a container's runtime condition into ok / info / problem.

    Intentionally dormant one-shot/toolbox containers (state=created or clean
    exit 0) are reported as inactive/info, not as unhealthy problems.
    """
    state = attrs.get("State") or {}
    status = (state.get("Status") or "unknown").lower()
    labels = ((attrs.get("Config") or {}).get("Labels") or {})
    name = (attrs.get("Name") or "").lstrip("/")
    project = labels.get("com.docker.compose.project") or ""
    health_obj = state.get("Health") or {}
    health = (health_obj.get("Status") or "").lower() or None
    exit_code = state.get("ExitCode")
    error = (state.get("Error") or "").strip()
    restart_count = int(attrs.get("RestartCount") or 0)
    health_log = health_obj.get("Log") or []
    last_health_output = ""
    if health_log:
        last_health_output = (health_log[-1].get("Output") or "").strip()

    if status == "running":
        if health == "unhealthy":
            detail = last_health_output or "Docker health check is reporting unhealthy."
            return _issue(
                "problem",
                "unhealthy",
                "Health check is failing",
                detail,
                ["view_logs", "diagnostics", "restart"],
            )
        if health == "starting":
            return _issue(
                "ok",
                "starting",
                "Health check is starting",
                "Docker is still running the initial health checks.",
                [],
            )
        return _issue(
            "ok",
            "healthy",
            "Running normally",
            "Container is running" + (" and healthy" if health == "healthy" else ""),
            [],
        )

    if status == "restarting":
        detail = f"Restart count: {restart_count}." + (f" Last error: {error}" if error else "")
        return _issue(
            "problem",
            "restarting",
            "Container is restarting repeatedly",
            detail.strip(),
            ["view_logs", "diagnostics", "restart"],
        )
    if status in ("dead", "removing"):
        return _issue(
            "problem",
            status,
            f"Container is {status}",
            error or f"Docker reports state '{status}'.",
            ["view_logs", "diagnostics", "start"],
        )
    if status == "exited":
        if exit_code not in (None, 0) or error:
            code_part = f"exit code {exit_code}" if exit_code is not None else "an error"
            return _issue(
                "problem",
                "exited_error",
                f"Container exited with {code_part}",
                error or f"Last exit code was {exit_code}. Check the logs for the failure cause.",
                ["view_logs", "diagnostics", "start"],
            )
        detail = "Last exit code was 0. This is expected for scheduled or one-shot containers"
        if project == "nextcloud-aio" or name.startswith("nextcloud-aio-"):
            detail = (
                "Managed by the Nextcloud AIO mastercontainer (for example the borg backup job). "
                "It stays Created/Exited between runs; manage it from the Nextcloud AIO admin UI."
            )
        else:
            detail += " (for example scheduled backup jobs). It will run again when scheduled."
        return _issue(
            "info",
            "exited_cleanly",
            "Exited cleanly (one-shot / scheduled job)",
            detail,
            ["view_logs"],
            inactive=True,
        )
    if status == "created":
        if name == "anime-fix":
            return _issue(
                "info",
                "created",
                "Toolbox container — starts on demand (inactive)",
                "Part of the homelab-media tools profile. It is intentionally created but not running; "
                "it only runs when you invoke the plex-anime-fix toolbox.",
                ["diagnostics"],
                inactive=True,
            )
        if project == "nextcloud-aio" or name.startswith("nextcloud-aio-"):
            return _issue(
                "info",
                "created",
                "Nextcloud AIO helper — inactive between runs",
                "Managed by the Nextcloud AIO mastercontainer. This container is intentionally not "
                "running right now; start or configure it through the Nextcloud AIO admin UI rather "
                "than starting it manually.",
                ["diagnostics"],
                inactive=True,
            )
        return _issue(
            "info",
            "created",
            "Created but not started (inactive)",
            "This container exists in Docker but was never started (or is stopped). "
            "Toolbox/one-shot containers are meant to be started on demand.",
            ["start", "diagnostics"],
            inactive=True,
        )
    if status == "paused":
        return _issue(
            "info",
            "paused",
            "Container is paused",
            "Docker reports the container as paused (not stopped).",
            ["start", "diagnostics"],
            inactive=True,
        )
    return _issue(
        "info",
        "unknown",
        f"Container state: {status}",
        error or "Docker did not report a standard state.",
        ["diagnostics"],
        inactive=True,
    )

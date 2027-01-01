from datetime import datetime, timedelta, timezone

from app.health import classify_container


def _attrs(
    status="running",
    health=None,
    exit_code=0,
    error="",
    name="/demo",
    project="demo",
    restart_count=0,
    started_at=None,
):
    if started_at is None and status == "running":
        started_at = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ"
        )
    state = {
        "Status": status,
        "Running": status == "running",
        "ExitCode": exit_code,
        "Error": error,
        "StartedAt": started_at or "",
    }
    if health:
        state["Health"] = {"Status": health, "Log": [{"Output": "probe failed: connection refused"}]}
    return {
        "Name": name,
        "RestartCount": restart_count,
        "State": state,
        "Config": {"Labels": {"com.docker.compose.project": project}},
    }


def test_should_mark_created_anime_fix_inactive_not_problem_when_created():
    # Precondition.
    attrs = _attrs(status="created", name="/anime-fix", project="homelab-media")

    # Under test.
    issue = classify_container(attrs)

    # Postcondition.
    assert issue["severity"] == "info"
    assert issue["inactive"] is True
    assert issue["attention"] is False
    assert "tools" in issue["detail"].lower()


def test_should_mark_nextcloud_aio_borgbackup_inactive_when_created():
    # Precondition.
    attrs = _attrs(status="created", name="/nextcloud-aio-borgbackup", project="nextcloud-aio")

    # Under test.
    issue = classify_container(attrs)

    # Postcondition.
    assert issue["severity"] == "info"
    assert issue["inactive"] is True
    assert issue["attention"] is False
    assert "Nextcloud AIO" in issue["detail"]


def test_should_mark_failed_health_check_as_problem_with_reason():
    # Precondition.
    attrs = _attrs(status="running", health="unhealthy")

    # Under test.
    issue = classify_container(attrs)

    # Postcondition.
    assert issue["severity"] == "problem"
    assert issue["attention"] is True
    assert issue["code"] == "unhealthy"
    assert "connection refused" in issue["detail"]
    assert "view_logs" in issue["suggested_actions"]


def test_should_mark_exited_nonzero_as_problem_and_zero_as_inactive():
    # Precondition.
    bad = _attrs(status="exited", exit_code=137)
    ok = _attrs(status="exited", exit_code=0, name="/backup", project="backup")

    # Under test.
    bad_issue = classify_container(bad)
    ok_issue = classify_container(ok)

    # Postcondition.
    assert bad_issue["attention"] is True
    assert bad_issue["code"] == "exited_error"
    assert "137" in bad_issue["summary"]
    assert ok_issue["attention"] is False
    assert ok_issue["inactive"] is True


def test_should_report_healthy_running_container_as_ok():
    # Precondition.
    attrs = _attrs(status="running", health="healthy")

    # Under test.
    issue = classify_container(attrs)

    # Postcondition.
    assert issue["severity"] == "ok"
    assert issue["attention"] is False
    assert issue["inactive"] is False


def test_should_mark_recent_restart_loop_as_problem():
    # Precondition: running briefly after many restarts.
    started = (datetime.now(timezone.utc) - timedelta(seconds=5)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ"
    )
    attrs = _attrs(status="running", restart_count=40, started_at=started)

    # Under test.
    issue = classify_container(attrs)

    # Postcondition.
    assert issue["severity"] == "problem"
    assert issue["attention"] is True
    assert issue["code"] == "restart_loop"
    assert "40" in issue["detail"]
    assert "view_logs" in issue["suggested_actions"]


def test_should_not_flag_historical_restart_count_once_container_has_been_stable():
    # Precondition: high count but uptime is well beyond the restart-loop window.
    started = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ"
    )
    attrs = _attrs(status="running", restart_count=40, started_at=started)

    # Under test.
    issue = classify_container(attrs)

    # Postcondition.
    assert issue["code"] == "healthy"
    assert issue["attention"] is False


def test_should_identify_locked_database_in_restart_loop_logs():
    # Precondition: recent restart loop with H2/NFS lock error in logs.
    started = (datetime.now(timezone.utc) - timedelta(seconds=2)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ"
    )
    attrs = _attrs(status="running", restart_count=12, started_at=started)
    logs = "MVStoreException: The file is locked: /home/suwayomi/.local/share/Tachidesk/database.mv.db"

    # Under test.
    issue = classify_container(attrs, recent_logs=logs)

    # Postcondition.
    assert issue["attention"] is True
    assert issue["code"] == "restart_loop"
    assert "Database locked" in issue["summary"]
    assert "NFS" in issue["detail"]

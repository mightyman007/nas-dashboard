import time
from pathlib import Path

from fastapi.testclient import TestClient

from server.app.main import Config, create_app


def make_fake_script(path: Path, sleep: float = 0.05) -> Path:
    path.write_text(
        f"""#!/usr/bin/env bash
set -e
printf '%s\\n' "${{*:-backup}}" >> "$OSU_BACKUP_DEST/calls.txt"
if [ "${{1:-}}" = "--restore" ]; then
  sleep {sleep}
  echo "fake restore done: $2"
else
  sleep {sleep}
  echo "fake snapshot" > "$OSU_BACKUP_DEST/osu-20990101-000000.tar.gz"
  echo "osu-20990101-000000.tar.gz" > "$OSU_BACKUP_DEST/LATEST"
  echo "fake backup done"
fi
"""
    )
    path.chmod(0o755)
    return path


def make_client(tmp_path: Path, script: Path, running: bool = False, monkeypatch=None, sleep: float = 0.05):
    data_dir = tmp_path / "osu"
    dest = tmp_path / "backups"
    data_dir.mkdir(exist_ok=True)
    dest.mkdir(exist_ok=True)
    (data_dir / "game.ini").write_text("settings")
    (data_dir / "files").mkdir(exist_ok=True)
    (data_dir / "files" / "beatmap.osu").write_text("beatmap-data")
    (data_dir / "cache").mkdir(exist_ok=True)
    (data_dir / "cache" / "junk.bin").write_bytes(b"x" * 100)
    (data_dir / "logs").mkdir(exist_ok=True)
    (data_dir / "logs" / "run.log").write_text("log data")
    if monkeypatch is not None:
        monkeypatch.setattr("server.app.osu.find_osu_processes", lambda: [12345] if running else [])
    cfg = Config(
        token="",
        dist_dir=str(tmp_path),
        osu_data_dir=str(data_dir),
        osu_backup_dest=str(dest),
        osu_backup_script=str(script),
    )
    app = create_app(cfg)
    return TestClient(app, base_url="http://127.0.0.1:8788"), data_dir, dest


def wait_for_job(client: TestClient, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get("/api/osu/status").json()
        job = data["job"]
        if job and job["status"] != "running":
            return job
        time.sleep(0.03)
    raise AssertionError("job did not finish in time")


def test_osu_status_lists_snapshots_and_reports_data_size(tmp_path, monkeypatch):
    script = make_fake_script(tmp_path / "osu-backup.sh")
    client, data_dir, dest = make_client(tmp_path, script, monkeypatch=monkeypatch)
    (dest / "osu-20261221-070000.tar.gz").write_bytes(b"old")
    (dest / "osu-20261222-070000.tar.gz").write_bytes(b"newer")
    (dest / "LATEST").write_text("osu-20261222-070000.tar.gz\n")

    with client:
        response = client.get("/api/osu/status")

    assert response.status_code == 200
    data = response.json()
    assert data["osu_running"] is False
    assert data["data_exists"] is True
    # cache/ and logs/ are excluded from the reported backup size.
    assert data["data_size_bytes"] == len("settings") + len("beatmap-data")
    assert data["nas_available"] is True
    assert data["script_available"] is True
    assert data["retention_keep"] == 7
    assert [s["name"] for s in data["snapshots"]] == [
        "osu-20261222-070000.tar.gz",
        "osu-20261221-070000.tar.gz",
    ]
    assert data["latest"] == "osu-20261222-070000.tar.gz"
    assert data["snapshots"][0]["is_latest"] is True
    assert data["snapshots"][1]["is_latest"] is False
    assert data["last_backup"]["name"] == "osu-20261222-070000.tar.gz"
    assert data["job"] is None


def test_osu_backup_refused_while_osu_running(tmp_path, monkeypatch):
    script = make_fake_script(tmp_path / "osu-backup.sh")
    client, data_dir, dest = make_client(tmp_path, script, running=True, monkeypatch=monkeypatch)

    with client:
        response = client.post("/api/osu/backup")

    assert response.status_code == 409
    assert "osu!" in response.json()["detail"]
    assert not (dest / "calls.txt").exists()


def test_osu_backup_runs_script_and_records_job(tmp_path, monkeypatch):
    script = make_fake_script(tmp_path / "osu-backup.sh")
    client, data_dir, dest = make_client(tmp_path, script, monkeypatch=monkeypatch)

    with client:
        response = client.post("/api/osu/backup")
        assert response.status_code == 200
        assert response.json()["job"]["status"] == "running"
        assert response.json()["job"]["action"] == "backup"

        job = wait_for_job(client)
        status = client.get("/api/osu/status").json()

    assert job["status"] == "success"
    assert "fake backup done" in job["output"]
    assert status["latest"] == "osu-20990101-000000.tar.gz"
    assert status["last_backup"]["name"] == "osu-20990101-000000.tar.gz"
    assert (dest / "calls.txt").read_text().strip() == "backup"


def test_osu_backup_rejects_concurrent_job(tmp_path, monkeypatch):
    script = make_fake_script(tmp_path / "osu-backup.sh", sleep=0.4)
    client, data_dir, dest = make_client(tmp_path, script, monkeypatch=monkeypatch)

    with client:
        first = client.post("/api/osu/backup")
        assert first.status_code == 200
        second = client.post("/api/osu/backup")
        assert second.status_code == 409
        assert "already running" in second.json()["detail"]
        job = wait_for_job(client)

    assert job["status"] == "success"


def test_osu_restore_validates_names_and_invokes_script(tmp_path, monkeypatch):
    script = make_fake_script(tmp_path / "osu-backup.sh")
    client, data_dir, dest = make_client(tmp_path, script, monkeypatch=monkeypatch)
    snapshot = dest / "osu-20261222-070000.tar.gz"
    snapshot.write_bytes(b"fake")

    with client:
        traversal = client.post("/api/osu/restore", json={"snapshot": "../osu-20261222-070000.tar.gz"})
        assert traversal.status_code == 400
        missing = client.post("/api/osu/restore", json={"snapshot": "osu-20990101-000000.tar.gz"})
        assert missing.status_code == 404

        started = client.post("/api/osu/restore", json={"snapshot": snapshot.name})
        assert started.status_code == 200
        assert started.json()["job"]["action"] == "restore"
        assert started.json()["job"]["target"] == snapshot.name
        job = wait_for_job(client)

    assert job["status"] == "success"
    assert f"fake restore done: {snapshot}" in job["output"]
    calls = (dest / "calls.txt").read_text().strip().splitlines()
    assert calls == [f"--restore {snapshot}"]


def test_osu_restore_refused_while_osu_running(tmp_path, monkeypatch):
    script = make_fake_script(tmp_path / "osu-backup.sh")
    client, data_dir, dest = make_client(tmp_path, script, running=True, monkeypatch=monkeypatch)
    (dest / "osu-20261222-070000.tar.gz").write_bytes(b"fake")

    with client:
        response = client.post("/api/osu/restore", json={"snapshot": "osu-20261222-070000.tar.gz"})

    assert response.status_code == 409
    assert "osu!" in response.json()["detail"]
    assert not (dest / "calls.txt").exists()


def test_osu_backup_returns_503_when_script_missing(tmp_path, monkeypatch):
    script = tmp_path / "missing.sh"
    client, data_dir, dest = make_client(tmp_path, script, monkeypatch=monkeypatch)

    with client:
        response = client.post("/api/osu/backup")

    assert response.status_code == 503
    assert "script" in response.json()["detail"]

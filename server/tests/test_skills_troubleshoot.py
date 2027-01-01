import asyncio
import threading
import time

from fastapi.testclient import TestClient

from server.app.main import Config, create_app
from server.app.skills_troubleshoot import (
    SkillsTroubleshootService,
    _collect_secrets,
    _redact,
)


def _make_service(tmp_path, monkeypatch):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        'default_agent = "nas"\n\n'
        '[agents.nas]\nlabel = "NAS"\nurl = "http://nas.test:8787"\n'
        'token = "secrettoken1234567890abcdef"\n'
    )
    service = SkillsTroubleshootService(
        config_path=config_path,
        repo_dir=tmp_path / "skills",
        status_file=tmp_path / "status.json",
        dashboard_root=tmp_path,
        home=tmp_path,
    )
    monkeypatch.setattr(
        "server.app.skills_troubleshoot.collect_preflight",
        lambda *args: asyncio.sleep(0, result={"config": {}, "agents": []}),
    )
    return service


def _client(tmp_path, service):
    return TestClient(
        create_app(Config(token="t", dist_dir=str(tmp_path)), troubleshoot_service=service),
        base_url="http://127.0.0.1:8788",
    )


def _wait_for_job(client, job_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/skills/troubleshoot/{job_id}")
        assert resp.status_code == 200
        job = resp.json()["job"]
        if job["status"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish in time")


def test_should_start_and_finish_troubleshoot_job(tmp_path, monkeypatch):
    # Precondition.
    service = _make_service(tmp_path, monkeypatch)

    async def fake_opencode(self, prompt, log):
        log("==> Root cause: NAS agent unreachable\n")
        assert "secrettoken1234567890abcdef" not in prompt
        return 0

    monkeypatch.setattr(SkillsTroubleshootService, "_run_opencode", fake_opencode)

    # Under test.
    with _client(tmp_path, service) as client:
        started = client.post("/api/skills/troubleshoot")
        assert started.status_code == 200
        job_id = started.json()["job"]["id"]
        job = _wait_for_job(client, job_id)

    # Postcondition.
    assert job["status"] == "success"
    assert job["error"] is None
    assert "NAS agent unreachable" in job["output"]
    assert job["finished_at"] is not None
    assert service.current_job()["id"] == job_id


def test_should_reject_concurrent_troubleshoot_runs(tmp_path, monkeypatch):
    # Precondition: block the first run until the event is set.
    service = _make_service(tmp_path, monkeypatch)
    gate = threading.Event()

    async def blocking_opencode(self, prompt, log):
        await asyncio.to_thread(gate.wait)
        return 0

    monkeypatch.setattr(SkillsTroubleshootService, "_run_opencode", blocking_opencode)

    with _client(tmp_path, service) as client:
        first = client.post("/api/skills/troubleshoot")
        assert first.status_code == 200

        # Under test.
        second = client.post("/api/skills/troubleshoot")

        # Postcondition.
        assert second.status_code == 409
        assert "already in progress" in second.json()["detail"]
        gate.set()
        job = _wait_for_job(client, first.json()["job"]["id"])
        assert job["status"] == "success"


def test_should_return_error_status_when_opencode_fails(tmp_path, monkeypatch):
    # Precondition.
    service = _make_service(tmp_path, monkeypatch)

    async def failing_opencode(self, prompt, log):
        log("token = secrettoken1234567890abcdef\n")
        return 1

    monkeypatch.setattr(SkillsTroubleshootService, "_run_opencode", failing_opencode)

    # Under test.
    with _client(tmp_path, service) as client:
        job_id = client.post("/api/skills/troubleshoot").json()["job"]["id"]
        job = _wait_for_job(client, job_id)

    # Postcondition.
    assert job["status"] == "error"
    assert "code 1" in job["error"]
    assert "secrettoken1234567890abcdef" not in job["output"]
    assert "token = <redacted>" in job["output"]


def test_should_return_404_for_unknown_job_id(tmp_path, monkeypatch):
    # Precondition.
    service = _make_service(tmp_path, monkeypatch)

    # Under test / postcondition.
    with _client(tmp_path, service) as client:
        assert client.get("/api/skills/troubleshoot/missing").status_code == 404


def test_should_redact_known_secrets_and_token_patterns(tmp_path):
    # Precondition.
    config = tmp_path / "config.toml"
    config.write_text('token = "aVeryLongSecretValue123"\n')
    text = 'Bearer aVeryLongSecretValue123 and token = "anotherLongSecret999"'

    # Under test.
    redacted = _redact(text, _collect_secrets(config))

    # Postcondition.
    assert "aVeryLongSecretValue123" not in redacted
    assert "anotherLongSecret999" not in redacted
    assert redacted.count("<redacted>") == 2

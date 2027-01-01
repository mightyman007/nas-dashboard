from pathlib import Path

import pytest

from app import workflows


def test_should_build_compose_context_from_labels_when_files_exist(tmp_path):
    # Precondition.
    compose_file = tmp_path / "docker-compose.yml"
    compose_file.write_text("name: demo\nservices: {}\n")
    attrs = {
        "Config": {
            "Labels": {
                "com.docker.compose.project": "demo",
                "com.docker.compose.project.working_dir": str(tmp_path),
                "com.docker.compose.project.config_files": str(compose_file),
            }
        }
    }

    # Under test.
    project, working_dir, files, base = workflows.compose_context(None, attrs)

    # Postcondition.
    assert project == "demo"
    assert working_dir == str(tmp_path)
    assert files == [str(compose_file)]
    assert base[:4] == ["docker", "compose", "-p", "demo"]


def test_should_reject_compose_context_when_label_missing():
    # Precondition.
    attrs = {"Config": {"Labels": {}}}

    # Under test / Postcondition.
    with pytest.raises(workflows.WorkflowError):
        workflows.compose_context(None, attrs)


def test_should_roundtrip_immich_env_pin_and_keep_backup(tmp_path):
    # Precondition.
    env = tmp_path / ".env"
    env.write_text("# comment\nIMMICH_VERSION=v4.0.1\nDB_USERNAME=postgres\n")
    assert workflows._read_env_version(env) == "v4.0.1"

    # Under test.
    old = workflows._write_env_version(env, "v4.2.0")

    # Postcondition.
    assert "IMMICH_VERSION=v4.2.0" in env.read_text()
    assert "IMMICH_VERSION=v4.0.1" in old
    backups = list(tmp_path.glob(".env.bak-pre-update-*"))
    assert len(backups) == 1


def test_should_run_generic_update_pull_up_and_wait_when_healthy(tmp_path):
    # Precondition.
    compose_file = tmp_path / "docker-compose.yml"
    compose_file.write_text("name: demo\nservices: {}\n")

    class FakeOps:
        def __init__(self):
            self.calls = []
            self.healthy = False

        def get_container_attrs(self, ref):
            return {
                "Id": "abc123",
                "Name": "/sonarr",
                "Image": "sha256:old",
                "Config": {
                    "Image": "lscr.io/linuxserver/sonarr:latest",
                    "Labels": {
                        "com.docker.compose.project": "homelab-media",
                        "com.docker.compose.service": "sonarr",
                        "com.docker.compose.project.working_dir": str(tmp_path),
                        "com.docker.compose.project.config_files": str(compose_file),
                    },
                },
                "State": {"Status": "running", "Running": True},
            }

        def run_streaming(self, args, log=None, cwd=None, timeout=1800):
            self.calls.append((args, cwd))
            self.healthy = True
            return 0

        def find_compose_containers(self, project, service):
            if not self.healthy:
                return []
            return [{"Id": "newid", "Image": "sha256:new", "State": {"Status": "running", "Health": {"Status": "healthy"}}}]

    ops = FakeOps()
    logs = []
    ctx = {"ops": ops, "settings": type("S", (), {"compose_timeout_seconds": 30, "health_timeout_seconds": 2})()}

    # Under test.
    result = workflows.run_generic_update(ctx, "sonarr", logs.append)

    # Postcondition.
    assert result["service"] == "sonarr"
    assert result["new_image_id"] == "sha256:new"
    assert any("pull" in c[0] for c in ops.calls)
    assert any("up" in c[0] for c in ops.calls)


def test_should_retry_generic_update_pull_after_transient_failure(tmp_path, monkeypatch):
    # Precondition.
    compose_file = tmp_path / "docker-compose.yml"
    compose_file.write_text("name: demo\nservices: {}\n")
    monkeypatch.setattr(workflows, "PULL_RETRY_DELAY_SECONDS", 0)

    class FakeOps:
        def __init__(self):
            self.calls = []
            self.pull_rcs = [1, 0]
            self.healthy = False

        def get_container_attrs(self, ref):
            return {
                "Id": "abc123",
                "Name": "/lidarr",
                "Image": "sha256:old",
                "Config": {
                    "Image": "lscr.io/linuxserver/lidarr:latest",
                    "Labels": {
                        "com.docker.compose.project": "homelab-media-pc",
                        "com.docker.compose.service": "lidarr",
                        "com.docker.compose.project.working_dir": str(tmp_path),
                        "com.docker.compose.project.config_files": str(compose_file),
                    },
                },
                "State": {"Status": "running", "Running": True},
            }

        def run_streaming(self, args, log=None, cwd=None, timeout=1800):
            self.calls.append(args)
            if "pull" in args:
                return self.pull_rcs.pop(0)
            self.healthy = True
            return 0

        def find_compose_containers(self, project, service):
            if not self.healthy:
                return []
            return [
                {
                    "Id": "newid",
                    "Image": "sha256:new",
                    "State": {"Status": "running", "Health": {"Status": "healthy"}},
                }
            ]

    ops = FakeOps()
    logs = []
    ctx = {
        "ops": ops,
        "settings": type("S", (), {"compose_timeout_seconds": 30, "health_timeout_seconds": 2})(),
    }

    # Under test.
    result = workflows.run_generic_update(ctx, "lidarr", logs.append)

    # Postcondition.
    assert result["service"] == "lidarr"
    pull_calls = [c for c in ops.calls if "pull" in c]
    assert len(pull_calls) == 2
    assert any("retrying" in line for line in logs)


def test_should_fail_generic_update_after_exhausting_pull_retries(tmp_path, monkeypatch):
    # Precondition.
    compose_file = tmp_path / "docker-compose.yml"
    compose_file.write_text("name: demo\nservices: {}\n")
    monkeypatch.setattr(workflows, "PULL_RETRY_DELAY_SECONDS", 0)

    class FakeOps:
        def __init__(self):
            self.pull_calls = 0

        def get_container_attrs(self, ref):
            return {
                "Id": "abc123",
                "Name": "/lidarr",
                "Image": "sha256:old",
                "Config": {
                    "Image": "lscr.io/linuxserver/lidarr:latest",
                    "Labels": {
                        "com.docker.compose.project": "homelab-media-pc",
                        "com.docker.compose.service": "lidarr",
                        "com.docker.compose.project.working_dir": str(tmp_path),
                        "com.docker.compose.project.config_files": str(compose_file),
                    },
                },
                "State": {"Status": "running", "Running": True},
            }

        def run_streaming(self, args, log=None, cwd=None, timeout=1800):
            if "pull" in args:
                self.pull_calls += 1
            return 1

        def find_compose_containers(self, project, service):
            return []

    ops = FakeOps()
    ctx = {
        "ops": ops,
        "settings": type("S", (), {"compose_timeout_seconds": 30, "health_timeout_seconds": 2})(),
    }

    # Under test / Postcondition.
    with pytest.raises(workflows.WorkflowError, match="after 3 attempts"):
        workflows.run_generic_update(ctx, "lidarr", [].append)
    assert ops.pull_calls == 3

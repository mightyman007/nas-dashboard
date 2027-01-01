from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.skills import SkillsStatusService


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    )


def _git_repo(tmp_path: Path) -> tuple[Path, Path]:
    """Create a work repo with an origin bare repo, one commit pushed to main."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(work)], check=True, capture_output=True)
    _run(work, "config", "user.email", "test@example.com")
    _run(work, "config", "user.name", "Test")
    (work / "file.txt").write_text("hello\n")
    _run(work, "add", "-A")
    _run(work, "commit", "-m", "initial commit")
    _run(work, "remote", "add", "origin", str(bare))
    _run(work, "push", "-u", "origin", "main")
    return work, bare


def test_not_configured_when_repo_missing(tmp_path: Path) -> None:
    svc = SkillsStatusService(
        repo_dir=tmp_path / "does-not-exist",
        status_file=tmp_path / "status.json",
        opencode_dir=tmp_path / "opencode",
    )
    status = svc.status()
    assert status["configured"] is False
    assert status["last_sync"] is None


def test_repo_and_plugins_status(tmp_path: Path) -> None:
    work, _ = _git_repo(tmp_path)
    repo_plugin = work / "opencode-go-usage" / "peak-model-switch.ts"
    repo_plugin.parent.mkdir(parents=True)
    repo_plugin.write_text("export const a = 1\n")
    tui_repo = work / "opencode-go-usage" / "tui.tsx"
    tui_repo.write_text("export const tui = 1\n")

    opencode = tmp_path / "opencode"
    installed = opencode / "plugins" / "peak-model-switch" / "index.ts"
    installed.parent.mkdir(parents=True)
    installed.write_text("export const a = 1\n")
    tui_installed = opencode / "token-usage" / "tui.tsx"
    tui_installed.parent.mkdir(parents=True)
    tui_installed.symlink_to(tui_repo)

    status_file = tmp_path / "skills-sync" / "status.json"
    status_file.parent.mkdir(parents=True)
    status_file.write_text(
        json.dumps(
            {
                "timestamp": "2026-12-29T04:00:00Z",
                "host": "pc",
                "mode": "auto",
                "commit": "abc1234",
                "checker_ok": True,
                "checker_summary": "OK",
                "model": "opencode-go/hy4-flash",
            }
        )
    )

    svc = SkillsStatusService(repo_dir=work, status_file=status_file, opencode_dir=opencode)
    status = svc.status()

    assert status["configured"] is True
    assert status["branch"] == "main"
    assert status["upstream"] == "origin/main"
    assert status["ahead"] == 0
    assert status["behind"] == 0
    assert status["dirty_count"] == 1  # untracked opencode-go-usage/ dir
    assert status["commit_subject"] == "initial commit"
    assert status["last_sync"]["checker_ok"] is True
    assert status["last_sync"]["model"] == "opencode-go/hy4-flash"

    plugins = {p["name"]: p for p in status["plugins"]}
    switch = plugins["opencode-go-usage/peak-model-switch.ts"]
    assert switch["in_sync"] is True
    assert switch["is_symlink"] is False
    tui = plugins["opencode-go-usage/tui.tsx"]
    assert tui["is_symlink"] is True
    assert tui["in_sync"] is True
    assert tui["target"] == str(tui_repo)

    # Editing the installed copy makes it drift.
    installed.write_text("export const a = 2\n")
    switch2 = {p["name"]: p for p in svc.status()["plugins"]}["opencode-go-usage/peak-model-switch.ts"]
    assert switch2["in_sync"] is False


def test_behind_origin_and_dirty(tmp_path: Path) -> None:
    work, bare = _git_repo(tmp_path)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(bare), str(other)], check=True, capture_output=True)
    _run(other, "config", "user.email", "test@example.com")
    _run(other, "config", "user.name", "Test")
    (other / "new.txt").write_text("new\n")
    _run(other, "add", "-A")
    _run(other, "commit", "-m", "remote change")
    _run(other, "push", "origin", "main")

    _run(work, "fetch", "origin")
    _run(work, "remote", "set-head", "origin", "main")
    (work / "dirty.txt").write_text("dirty\n")

    svc = SkillsStatusService(
        repo_dir=work,
        status_file=tmp_path / "missing.json",
        opencode_dir=tmp_path / "opencode",
    )
    status = svc.status()
    assert status["behind"] == 1
    assert status["ahead"] == 0
    assert status["dirty_count"] == 1
    assert any("dirty.txt" in line for line in status["dirty_files"])

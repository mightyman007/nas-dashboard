from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

# Repo-relative source file -> path under ~/.config/opencode (installed copy/link).
PLUGIN_MAP: dict[str, str] = {
    "opencode-go-usage/peak-model-switch.ts": "plugins/peak-model-switch/index.ts",
    "opencode-go-usage/tui.tsx": "token-usage/tui.tsx",
}

DIRTY_FILES_LIMIT = 50


def _git(repo: Path, *args: str, timeout: float = 10.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-c", f"safe.directory={repo}", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", "git not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "git timed out"
    except OSError as exc:
        return 1, "", str(exc)


def _sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


class SkillsStatusService:
    """Read-only view of the personal skills repo, OpenCode plugins, and last sync."""

    def __init__(self, repo_dir: Path, status_file: Path, opencode_dir: Path) -> None:
        self.repo_dir = repo_dir
        self.status_file = status_file
        self.opencode_dir = opencode_dir

    def status(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "configured": self.repo_dir.is_dir(),
            "repo_path": str(self.repo_dir),
            "opencode_dir": str(self.opencode_dir),
            "status_file": str(self.status_file),
            "last_sync": self._read_last_sync(),
        }
        if not result["configured"]:
            return result
        result.update(self._repo_status())
        result["plugins"] = self._plugin_status()
        return result

    def _read_last_sync(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.status_file.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        return data

    def _repo_status(self) -> dict[str, Any]:
        rc, out, err = _git(self.repo_dir, "rev-parse", "--is-inside-work-tree")
        if rc != 0 or out != "true":
            return {"git_error": err or out or "not a git repository"}

        info: dict[str, Any] = {}

        rc, branch, err = _git(self.repo_dir, "rev-parse", "--abbrev-ref", "HEAD")
        info["branch"] = branch if rc == 0 and branch else None

        rc, log_out, err = _git(self.repo_dir, "log", "-1", "--format=%H%x00%h%x00%s%x00%cI")
        parts = log_out.split("\x00") if rc == 0 else []
        if len(parts) == 4:
            info["commit"] = parts[0]
            info["commit_short"] = parts[1]
            info["commit_subject"] = parts[2]
            info["commit_date"] = parts[3]
        else:
            info["commit"] = info["commit_short"] = info["commit_subject"] = info["commit_date"] = None

        rc, upstream, _ = _git(
            self.repo_dir, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"
        )
        info["upstream"] = upstream if rc == 0 and upstream else None
        ahead = behind = None
        if info["upstream"]:
            rc, counts, _ = _git(
                self.repo_dir, "rev-list", "--left-right", "--count", "@{u}...HEAD"
            )
            if rc == 0 and counts:
                try:
                    behind_str, ahead_str = counts.split()
                    behind = int(behind_str)
                    ahead = int(ahead_str)
                except ValueError:
                    ahead = behind = None
        info["ahead"] = ahead
        info["behind"] = behind

        rc, porcelain, _ = _git(self.repo_dir, "status", "--porcelain")
        entries = [line for line in porcelain.splitlines() if line.strip()] if rc == 0 else []
        info["dirty_count"] = len(entries)
        info["dirty_files"] = entries[:DIRTY_FILES_LIMIT]
        return info

    def _plugin_status(self) -> list[dict[str, Any]]:
        plugins: list[dict[str, Any]] = []
        for repo_rel, install_rel in PLUGIN_MAP.items():
            repo_file = self.repo_dir / repo_rel
            installed = self.opencode_dir / install_rel
            entry: dict[str, Any] = {
                "name": repo_rel,
                "install_path": str(installed),
                "repo_exists": repo_file.is_file(),
                "installed": installed.exists() or installed.is_symlink(),
                "is_symlink": installed.is_symlink(),
                "target": None,
                "in_sync": False,
            }
            if entry["installed"] and entry["is_symlink"]:
                try:
                    entry["target"] = str(installed.resolve())
                except OSError:
                    entry["target"] = None
                if entry["repo_exists"]:
                    try:
                        entry["in_sync"] = installed.resolve() == repo_file.resolve()
                    except OSError:
                        entry["in_sync"] = False
            elif entry["installed"] and entry["repo_exists"]:
                repo_hash = _sha256(repo_file)
                inst_hash = _sha256(installed)
                entry["in_sync"] = repo_hash is not None and repo_hash == inst_hash
            plugins.append(entry)
        return plugins

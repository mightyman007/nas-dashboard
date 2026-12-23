from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone
from typing import Any

import httpx

VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")


def parse_version(tag: str | None) -> tuple[int, int, int] | None:
    if not tag:
        return None
    m = VERSION_RE.fullmatch(str(tag).strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def parse_api_version(text: str) -> str | None:
    import json

    try:
        d = json.loads(text)
        major, minor, patch = int(d["major"]), int(d["minor"]), int(d["patch"])
        pre = d.get("prerelease")
        tag = f"v{major}.{minor}.{patch}"
        return f"{tag}-{pre}" if pre else tag
    except Exception:
        return None


def format_version(tag: str | None) -> str:
    if not tag:
        return "unknown"
    t = parse_version(tag)
    return "v" + ".".join(map(str, t)) if t else str(tag)


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def soak_status(
    current: str | None,
    latest: str | None,
    latest_published_at: str | None,
    soak_days: int,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Return (auto_ready, reason) for a semver update.

    Minor/patch updates are always ready. A new major is only ready once a
    follow-up patch exists (x.y.z with z > 0) or the .0 release has soaked for
    soak_days.
    """
    cur = parse_version(current)
    lat = parse_version(latest)
    if not cur or not lat:
        return False, "cannot compare versions"
    if lat <= cur:
        return False, "already current"
    if lat[0] <= cur[0]:
        return True, "minor/patch update"
    if lat[2] > 0:
        return True, "major has a follow-up patch"
    pub = parse_iso_datetime(latest_published_at)
    now = now or datetime.now(timezone.utc)
    if not pub:
        return False, "major release date unknown"
    age_days = (now - pub).total_seconds() / 86400.0
    if age_days >= soak_days:
        return True, f"major soaked {age_days:.1f}d >= {soak_days}d"
    return False, f"major soaking {age_days:.1f}d of {soak_days}d"


class GitHubReleases:
    def __init__(self, ttl_seconds: int = 900, timeout: float = 15.0):
        self.ttl = ttl_seconds
        self.timeout = timeout
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def latest(self, repo: str, force: bool = False) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            hit = self._cache.get(repo)
            if hit and not force and now - hit[0] < self.ttl:
                return hit[1]
        url = f"https://api.github.com/repos/{repo}/releases/latest"
        r = httpx.get(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "nas-dashboard-agent/0.1",
            },
            timeout=self.timeout,
            follow_redirects=True,
        )
        if r.status_code != 200:
            raise RuntimeError(f"GitHub API HTTP {r.status_code}")
        d = r.json()
        info = {
            "tag": d.get("tag_name"),
            "published_at": d.get("published_at"),
            "html_url": d.get("html_url"),
            "name": d.get("name"),
        }
        with self._lock:
            self._cache[repo] = (now, info)
        return info

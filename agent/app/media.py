from __future__ import annotations

import collections
import datetime as dt
import html
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import httpx

from .store import Store

VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".m4v", ".webm", ".mov", ".ts"}
SEASON_RE = re.compile(r"(?i)^(season\s*\d+|specials?|extras?|ova|s\d+)$")
DUAL_AUDIO_RE = re.compile(r"(?i)(?:dual|multi)[\s._-]*audio|dualaudio|multiaudio")
RESOLUTION_RE = re.compile(r"(?i)\b1080p\b|1920\s*[x×]\s*1080")
EXTRAS_RE = re.compile(
    r"(?i)\b(?:ncop|nced|clean[ ._-]*(?:opening|closing)|menu|sample|extra|trailer|preview|teaser)\b"
)
RESOLUTION_RANK = {"2160p": 4, "4k": 4, "1440p": 3, "1080p": 2, "720p": 1, "480p": 0}
BATCH_RE = re.compile(
    r"(?i)\b(?:batch|complete|full[ ._-]?season|bd[ ._-]?box|season\s*\d+|part\s*\d+|cour|"
    r"series\s*\+\s*movies)\b|\b\d{1,3}\s*[-~]\s*\d{1,3}\b"
)


def norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "").lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def parse_episode(filename: str) -> tuple[int | None, str | None, int | None]:
    """Return (episode_type, display_key, episode_number) from a filename/title."""
    name = filename
    m = re.search(r"(?i)(?<![A-Za-z0-9])S(\d{1,2})[ ._-]?E(\d{1,4})(?![0-9])", name)
    if m:
        season, ep = int(m.group(1)), int(m.group(2))
        return (2 if season == 0 else 1), f"S{season:02d}E{ep:02d}", ep
    # Check " - 05" before Exx so CRC-like tokens don't win.
    m = re.search(r"\s-\s(\d{1,4})(?:v\d+)?(?=\s|\[|\(|$|\.)", name)
    if m:
        return 1, m.group(1), int(m.group(1))
    m = re.search(r"(?i)(?<![A-Za-z0-9\[])(?:EP?|E)[ ._-]?(\d{1,4})(?![A-Za-z0-9])", name)
    if m:
        return 1, f"E{int(m.group(1))}", int(m.group(1))
    m = re.search(
        r"(?:^|[\s._-])(\d{1,4})(?:v\d+)?(?=\s*\[|\s*\(|\.(?:mkv|mp4|avi|m4v|webm|mov)\b)",
        name,
        re.I,
    )
    if m:
        return 1, m.group(1), int(m.group(1))
    m = re.match(r"^\s*(\d{1,4})\s*(?:\[[^\]]*\])?\s*\.(?:mkv|mp4|avi|m4v|webm|mov)\b", name, re.I)
    if m:
        return 1, m.group(1), int(m.group(1))
    return None, None, None


def extract_title_episodes(title: str) -> set[int]:
    found: set[int] = set()
    for m in re.finditer(r"(?i)\bS(\d{1,2})[ ._-]?E(\d{1,4})\b", title):
        found.add(int(m.group(2)))
    for m in re.finditer(r"\s-\s(\d{1,4})(?:v\d+)?(?=\s|\[|\(|$)", title):
        found.add(int(m.group(1)))
    for m in re.finditer(r"(?i)(?<![A-Za-z0-9\[])(?:E|EP)[ ._-]?(\d{1,4})(?![A-Za-z0-9])", title):
        found.add(int(m.group(1)))
    for m in re.finditer(
        r"(?<![A-Za-z0-9])(\d{1,3})(?:v\d+)?(?=\s*[\[(]|\s+(?:1080p|BD|WEB|HEVC|H264|H\.264|AAC|Dual|Multi|$))",
        title,
    ):
        found.add(int(m.group(1)))
    return found


def extract_title_from_filename(filename: str) -> str:
    """Best-effort show title from a loose filename (for root-level drops)."""
    stem = Path(filename).stem
    stem = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", stem)
    stem = re.split(
        r"(?i)(?:\bS\d{1,2}[ ._-]?E\d{1,4}\b|\bEP?\d{1,4}\b|\s-\s\d{1,4}(?:v\d+)?\b)",
        stem,
        maxsplit=1,
    )[0]
    stem = re.sub(r"[._]+", " ", stem)
    stem = re.sub(r"[\s._-]+$", "", stem)
    return " ".join(stem.split())


def is_batch_title(title: str) -> bool:
    return bool(BATCH_RE.search(title))


def passes_quality_filters(title: str, description: str = "", min_seeders: int = 0) -> bool:
    text = f"{title}\n{description}"
    if not RESOLUTION_RE.search(text):
        return False
    if not DUAL_AUDIO_RE.search(text):
        return False
    return True


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip().strip('"').strip("'")
            out[key.strip()] = value
    except OSError:
        pass
    return out


def _split_size(size_text: str) -> int | None:
    m = re.match(r"(?i)^\s*([\d.]+)\s*([KMGT]?i?B)\s*$", size_text or "")
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2).upper()
    mult = {"B": 1, "KB": 1024, "KIB": 1024, "MB": 1024**2, "MIB": 1024**2,
            "GB": 1024**3, "GIB": 1024**3, "TB": 1024**4, "TIB": 1024**4}
    return int(value * mult.get(unit, 1))


class QBittorrentClient:
    def __init__(self, url: str, username: str = "", password: str = "", timeout: float = 15.0):
        self.url = url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.url, timeout=self.timeout, follow_redirects=True)

    def _login(self, client: httpx.Client) -> None:
        r = client.post(
            "/api/v2/auth/login",
            data={"username": self.username, "password": self.password},
            headers={"Referer": self.url, "Origin": self.url},
        )
        # qBittorrent 5.x returns 204 with an empty body on a successful login.
        text = r.text.strip().lower()
        if r.status_code == 204 or (r.status_code == 200 and text in ("ok.", "ok", "")):
            return
        raise RuntimeError(f"qBittorrent login failed (HTTP {r.status_code}: {text[:80]})")

    def check(self) -> dict[str, Any]:
        with self._client() as client:
            self._login(client)
            r = client.get("/api/v2/app/version")
            r.raise_for_status()
            return {"ok": True, "version": r.text.strip()}

    def ensure_category(self, category: str, save_path: str) -> None:
        if not category:
            return
        with self._client() as client:
            self._login(client)
            client.post(
                "/api/v2/torrents/createCategory",
                data={"category": category, "savePath": save_path},
                headers={"Referer": self.url},
            )

    def add_torrent(self, url: str, category: str, save_path: str) -> dict[str, Any] | str:
        with self._client() as client:
            self._login(client)
            r = client.post(
                "/api/v2/torrents/add",
                data={
                    "urls": url,
                    "category": category,
                    "savepath": save_path,
                    "paused": "false",
                    "autoTMM": "false",
                },
                headers={"Referer": self.url},
            )
            raw = r.text.strip()
            if r.status_code not in (200, 201):
                raise RuntimeError(f"qBittorrent add failed (HTTP {r.status_code}: {raw[:300]})")
            if raw.lower() in ("ok.", "ok", ""):
                return raw
            try:
                data = json.loads(raw)
            except Exception:
                raise RuntimeError(f"qBittorrent add failed (HTTP {r.status_code}: {raw[:300]})")
            if isinstance(data, dict):
                if int(data.get("success_count") or 0) > 0 or data.get("added_torrent_ids"):
                    return data
                if int(data.get("failure_count") or 0) > 0:
                    raise RuntimeError(f"qBittorrent add failed (HTTP {r.status_code}: {raw[:300]})")
            raise RuntimeError(f"qBittorrent add failed (HTTP {r.status_code}: {raw[:300]})")

    def torrent_info(self, info_hash: str) -> dict[str, Any] | None:
        if not info_hash:
            return None
        with self._client() as client:
            self._login(client)
            r = client.get("/api/v2/torrents/info", params={"hashes": info_hash})
            r.raise_for_status()
            rows = r.json()
        return rows[0] if isinstance(rows, list) and rows else None

    def torrents_info(self) -> list[dict[str, Any]]:
        with self._client() as client:
            self._login(client)
            r = client.get("/api/v2/torrents/info")
            r.raise_for_status()
            rows = r.json()
        return rows if isinstance(rows, list) else []

    def torrent_files(self, info_hash: str) -> list[dict[str, Any]]:
        with self._client() as client:
            self._login(client)
            r = client.get("/api/v2/torrents/files", params={"hash": info_hash})
            r.raise_for_status()
            rows = r.json()
        return rows if isinstance(rows, list) else []


class MediaService:
    def __init__(
        self,
        store: Store,
        *,
        shoko_db: str = "/home/jpeezy/homelab-media/config/shoko/Shoko.CLI/SQLite/Shoko.db3",
        shoko_api_url: str = "http://192.168.0.49:8111/api/v3",
        library_root: str = "/mnt/nas-nfs/hd backup/anime",
        staging_dir: str = "/mnt/nas-nfs/hd backup/anime/_downloads",
        ugreen_anime_root: str = "/mnt/ugreen/media/hd backup/anime",
        desktop_downloads_dir: str = "/mnt/ugreen/media/torrents/completed",
        qb_url: str = "http://192.168.0.191:8080",
        qb_username: str = "",
        qb_password: str = "",
        qb_save_path: str = "/data/hd backup/anime/_downloads",
        env_file: str = "/home/jpeezy/homelab-media/.env",
        nyaa_fetcher: Any = None,
    ):
        self.store = store
        self.shoko_db = Path(shoko_db)
        self.shoko_api_url = shoko_api_url.rstrip("/")
        self.library_root = Path(library_root)
        self.staging_dir = Path(staging_dir)
        self.ugreen_anime_root = Path(ugreen_anime_root)
        self.desktop_downloads_dir = Path(desktop_downloads_dir)
        self.qb_url = qb_url.rstrip("/")
        self.qb_username = qb_username
        self.qb_password = qb_password
        self.qb_save_path = qb_save_path
        self.env_file = Path(env_file)
        self._nyaa_fetcher = nyaa_fetcher
        self._nyaa_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._last_auto_search = 0.0
        self._last_auto_approve_poll = 0.0
        self._last_auto_fix_poll = 0.0
        self._last_desktop_scan = 0.0
        self._last_qb_poll = 0.0
        self._scan_pending = False
        self._scan_reason = ""
        self._scan_detail: Any = None
        self._scan_attempts = 0
        self._scan_retry_at = 0.0
        self._desktop_logged_skips: set[str] = set()
        self._ban_paused = False
        self._prefetch_timer_paused = False
        self._last_ban_check = 0.0
        self._ban_clear_first_at: float | None = None
        self._holds_released_once = False
        self._last_library_signature: tuple[int, float] | None = None
        self._ban_lock = threading.Lock()
        self._prefetch_lock = threading.Lock()
        self._ban_info: dict[str, Any] = {
            "http_banned": False,
            "udp_banned": False,
            "banned": False,
            "paused": False,
            "prefetch_held": False,
            "checked_at": None,
            "http_ban_duration": None,
            "queue_waiting": 0,
            "queue_blocked": 0,
            "queue_total": 0,
        }
        self.logger = logging.getLogger("nas_dashboard.media")

    def request_shoko_scan(self, reason: str, detail: Any = None) -> None:
        """Coalesce a request to scan the Shoko managed folder for new files."""
        self._scan_pending = True
        self._scan_reason = reason
        self._scan_detail = detail
        self._scan_attempts = 0
        self._scan_retry_at = 0.0

    def poll_shoko_scan(self) -> None:
        if not self._scan_pending:
            return
        now = time.time()
        if now < self._scan_retry_at:
            return
        try:
            token = self._shoko_token()
            url = f"{self.shoko_api_url}/Action/ImportNewFiles"
            r = httpx.get(url, headers={"apikey": token}, timeout=20)
            if r.status_code >= 300:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
            self._log(
                "info",
                "shoko_scan_triggered",
                f"Triggered Shoko import/scan: {self._scan_reason}",
                detail={"reason": self._scan_reason, "detail": self._scan_detail, "status": r.status_code},
            )
            self.store.audit("media_shoko_scan", "shoko", self._scan_reason)
            self._scan_pending = False
            self._scan_reason = ""
            self._scan_detail = None
            self._scan_attempts = 0
            self._scan_retry_at = 0.0
        except Exception as e:
            self._scan_attempts += 1
            self._log(
                "error",
                "shoko_scan_trigger_failed",
                f"Shoko scan trigger failed ({self._scan_attempts}/5): {e}",
                detail={"reason": self._scan_reason, "attempt": self._scan_attempts, "error": str(e)},
            )
            if self._scan_attempts >= 5:
                self._scan_pending = False
                self._scan_reason = ""
                self._scan_detail = None
                self._scan_attempts = 0
                self._scan_retry_at = 0.0
            else:
                self._scan_retry_at = now + 30

    def _library_signature(self) -> tuple[int, float]:
        """Cheap change detector for the Shoko managed folder (NFS watcher does not see NAS-side writes)."""
        root = self.library_root
        if not root.is_dir():
            return (0, 0.0)
        count = 0
        latest = 0.0
        try:
            with os.scandir(root) as top:
                entries = list(top)
        except OSError:
            return (0, 0.0)
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if entry.is_file(follow_symlinks=False):
                if entry.name.lower().endswith(tuple(VIDEO_EXTS)):
                    count += 1
                    latest = max(latest, st.st_mtime)
                continue
            if not entry.is_dir(follow_symlinks=False) or entry.name.startswith(("!", ".", "_")):
                continue
            try:
                with os.scandir(entry.path) as sub:
                    for child in sub:
                        try:
                            cs = child.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        count += 1
                        latest = max(latest, cs.st_mtime)
            except OSError:
                continue
        return (count, latest)

    def poll_library_changes(self) -> None:
        """Request a Shoko ImportNewFiles scan when the library changes or on startup."""
        sig = self._library_signature()
        if self._last_library_signature is None:
            self._last_library_signature = sig
            self.request_shoko_scan("startup library check")
            return
        if sig != self._last_library_signature:
            self._last_library_signature = sig
            self.request_shoko_scan("new/changed files in anime library", detail={"signature": sig})

    def _queue_autolink(self, rel_path: str, episode_id: int, series_title: str) -> None:
        try:
            self.store.add_media_autolink(rel_path, int(episode_id), series_title)
        except Exception:
            pass

    def _log(
        self,
        level: str,
        action: str,
        message: str,
        target: str = "",
        detail: Any = None,
    ) -> None:
        try:
            getattr(self.logger, "warning" if level == "warn" else level, self.logger.info)(
                "[%s] %s %s", action, target, message
            )
        except Exception:
            pass
        try:
            self.store.log_media(level, action, message, target=target, detail=detail)
        except Exception:
            pass

    def _load_qb_creds(self) -> tuple[str, str]:
        if self.qb_username and self.qb_password:
            return self.qb_username, self.qb_password
        env = _read_env_file(self.env_file)
        return (
            self.qb_username or env.get("QBITTORRENT_USER", "admin"),
            self.qb_password or env.get("QBITTORRENT_PASS", ""),
        )

    def _qb(self) -> QBittorrentClient:
        user, password = self._load_qb_creds()
        return QBittorrentClient(self.qb_url, user, password)

    def _connect(self) -> sqlite3.Connection:
        if not self.shoko_db.is_file():
            raise RuntimeError(f"Shoko DB not found: {self.shoko_db}")
        return sqlite3.connect(f"file:{self.shoko_db}?mode=ro", uri=True, timeout=5)

    def _shoko_json_request(self, method: str, path: str, body: Any = None) -> Any:
        r = httpx.request(
            method,
            f"{self.shoko_api_url}{path}",
            headers={"apikey": self._shoko_token(), "Content-Type": "application/json"},
            json=body,
            timeout=20,
        )
        if r.status_code >= 300:
            raise RuntimeError(f"Shoko API {method} {path} failed: HTTP {r.status_code} {r.text[:160]}")
        return r.json() if r.content else None

    def _set_prefetch_timer(self, active: bool) -> None:
        try:
            proc = subprocess.run(
                ["systemctl", "--user", "start" if active else "stop", "shoko-prefetch-similar.timer"],
                check=False,
                capture_output=True,
                timeout=15,
            )
            if proc.returncode != 0:
                self._log(
                    "error", "anidb_ban_timer_failed",
                    f"Could not {'start' if active else 'stop'} shoko-prefetch-similar.timer: "
                    f"{(proc.stderr or proc.stdout).decode(errors='replace')[:160]}",
                )
                return
            self._prefetch_timer_paused = not active
        except Exception as e:
            self._log("error", "anidb_ban_timer_failed", f"Timer command failed: {e}", detail={"error": str(e)})

    def _cancel_bulk_anidb_jobs(self, keep_anidb_ids: set[int] | None = None) -> int:
        """Cancel bulk prefetch/creator jobs that would re-trigger an AniDB ban."""
        keep = keep_anidb_ids or {14792, 13430}
        cancelled = 0
        for page in range(1, 10):
            data = self._shoko_json_request("GET", f"/Queue/Items?pageSize=1000&page={page}") or {}
            items = data.get("List") or []
            if not items:
                break
            for item in items:
                jtype = str(item.get("Type") or "")
                key = str(item.get("Key") or "")
                if not key:
                    continue
                if jtype == "Fetch AniDB Creator Details":
                    should_cancel = True
                elif jtype == "Get AniDB Anime Data (Force Remote)":
                    m = re.search(r"AnimeID:(\d+)", key)
                    should_cancel = not (m and int(m.group(1)) in keep)
                else:
                    continue
                try:
                    self._shoko_json_request(
                        "POST", "/Queue/Items/Cancel?" + urllib.parse.urlencode({"key": key})
                    )
                    cancelled += 1
                except Exception:
                    pass
            if len(items) < 1000:
                break
        return cancelled

    def prefetch_similar(self) -> dict[str, Any]:
        """Run the manual incremental AniDB similar-anime prefetch script."""
        script = Path("/home/jpeezy/homelab-scripts/shoko-prefetch-similar.py")
        state = Path("/cache/shoko-similar-prefetch.json")
        if not state.parent.is_dir():
            state = Path("/home/jpeezy/.cache/shoko-similar-prefetch.json")
        ban = self.poll_anidb_ban(force=True)
        if ban.get("banned"):
            self._log("warn", "prefetch_similar_aborted", "AniDB ban active — prefetch skipped")
            return {"ok": False, "aborted": "anidb_ban", "queued": 0, "ban": ban, "output": ""}
        if not script.is_file():
            return {"ok": False, "error": f"script not found: {script}", "queued": 0}
        with self._prefetch_lock:
            try:
                proc = subprocess.run(
                    [
                        sys.executable, str(script), "--apply",
                        "--db", str(self.shoko_db),
                        "--api", str(self.shoko_api_url),
                        "--state", str(state), "--delay", "2.0",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
                output = (proc.stdout + proc.stderr).strip()
                rc = proc.returncode
            except Exception as e:
                return {"ok": False, "error": str(e), "queued": 0, "output": ""}
        m = re.search(r"Queued (\d+)/(\d+)", output)
        queued = int(m.group(1)) if m else 0
        result = {
            "ok": rc == 0,
            "returncode": rc,
            "queued": queued,
            "aborted": "anidb_ban" if rc == 2 else None,
            "output": output[-1500:],
            "ban": ban,
        }
        self._log(
            "info" if result["ok"] else "warn",
            "prefetch_similar",
            f"Manual similar-anime prefetch: queued {queued} AniDB refresh(es) (rc={rc})",
            detail={"queued": queued, "returncode": rc, "output": output[-1000:]},
        )
        return result

    def poll_anidb_ban(self, force: bool = False, clear_cooldown: float = 120.0) -> dict[str, Any]:
        """Thread-safe wrapper around the AniDB ban guard."""
        with self._ban_lock:
            return self._poll_anidb_ban(force=force, clear_cooldown=clear_cooldown)

    def _poll_anidb_ban(self, force: bool = False, clear_cooldown: float = 120.0) -> dict[str, Any]:
        """Hold AniDB queue pools while Shoko reports a ban; release after two clear checks."""
        now = time.time()
        if not force and now - self._last_ban_check < 60:
            return dict(self._ban_info)
        self._last_ban_check = now
        info: dict[str, Any] = {"checked_at": int(now)}
        try:
            data = self._shoko_json_request("GET", "/AniDB/BanStatus") or {}
            http = data.get("HTTP") or {}
            udp = data.get("UDP") or {}
            info["http_banned"] = bool(http.get("IsBanned"))
            info["udp_banned"] = bool(udp.get("IsBanned"))
            info["http_ban_duration"] = http.get("BanDuration")
            queue = self._shoko_json_request("GET", "/Queue") or {}
            info["queue_waiting"] = int(queue.get("WaitingCount") or 0)
            info["queue_blocked"] = int(queue.get("BlockedCount") or 0)
            info["queue_total"] = int(queue.get("TotalCount") or 0)
        except Exception as e:
            # Keep the last known ban state; do not claim a fresh check.
            stale = dict(self._ban_info)
            stale["stale"] = True
            stale["error"] = str(e)
            self._ban_info = stale
            return dict(stale)
        banned = bool(info["http_banned"] or info["udp_banned"])
        info["banned"] = banned
        ban_pools = ["AniDB_HTTP", "AniDB_UDP"]
        prefetch_type = ["GetRemoteAniDBAnimeJob"]
        if banned:
            self._ban_clear_first_at = None
            if not self._ban_paused:
                try:
                    self._shoko_json_request(
                        "POST", "/Queue/Holds", {"Pools": ban_pools, "JobTypes": prefetch_type}
                    )
                    self._set_prefetch_timer(False)
                    cancelled = self._cancel_bulk_anidb_jobs()
                    self._ban_paused = True
                    self._log(
                        "warn", "anidb_ban_paused",
                        f"AniDB ban detected — held AniDB pools and cancelled {cancelled} bulk job(s)",
                        detail={"http": info["http_banned"], "udp": info["udp_banned"],
                                "duration": info.get("http_ban_duration"), "cancelled": cancelled},
                    )
                except Exception as e:
                    self._log("error", "anidb_ban_pause_failed", f"Failed to hold AniDB pools: {e}",
                              detail={"error": str(e)})
        elif self._ban_paused:
            if self._ban_clear_first_at is None:
                self._ban_clear_first_at = now
            if now - self._ban_clear_first_at >= clear_cooldown:
                try:
                    self._shoko_json_request(
                        "DELETE", "/Queue/Holds", {"Pools": ban_pools, "JobTypes": prefetch_type}
                    )
                    self._ban_paused = False
                    self._holds_released_once = True
                    self._ban_clear_first_at = None
                    self._log(
                        "info", "anidb_ban_resumed",
                        "AniDB ban cleared (2 checks) — released AniDB queue pools",
                    )
                except Exception as e:
                    self._log("error", "anidb_ban_resume_failed", f"Failed to release AniDB pools: {e}",
                              detail={"error": str(e)})
            else:
                info["clear_pending"] = True
        elif not self._holds_released_once:
            # Holds live in Shoko, but _ban_paused is in-memory only; an agent restart
            # while a ban is active can leave stale holds after the ban clears.
            try:
                self._shoko_json_request(
                    "DELETE", "/Queue/Holds", {"Pools": ban_pools, "JobTypes": prefetch_type}
                )
                self._holds_released_once = True
                self._log("info", "anidb_holds_cleared", "Cleared stale AniDB queue holds on startup")
            except Exception as e:
                self._log("error", "anidb_holds_clear_failed", f"Failed to clear stale AniDB holds: {e}",
                          detail={"error": str(e)})
        info["paused"] = self._ban_paused
        info["prefetch_held"] = self._ban_paused or bool(getattr(self, "_prefetch_timer_paused", False))
        self._ban_info = info
        return dict(info)

    def status(self) -> dict[str, Any]:
        qb_state: dict[str, Any]
        try:
            qb_state = self._qb().check()
        except Exception as e:
            qb_state = {"ok": False, "error": str(e)}
        shoko_ok = self.shoko_db.is_file()
        return {
            "shoko_db": str(self.shoko_db),
            "shoko_db_exists": shoko_ok,
            "library_root": str(self.library_root),
            "library_root_exists": self.library_root.is_dir(),
            "staging_dir": str(self.staging_dir),
            "staging_dir_exists": self.staging_dir.is_dir(),
            "ugreen_anime_root": str(self.ugreen_anime_root),
            "ugreen_anime_root_exists": self.ugreen_anime_root.is_dir(),
            "desktop_downloads_dir": str(self.desktop_downloads_dir),
            "desktop_downloads_dir_exists": self.desktop_downloads_dir.is_dir(),
            "qb_url": self.qb_url,
            "qb": qb_state,
            "anidb_ban": dict(self._ban_info),
            "auto_approve": self.auto_approve_status(),
            "auto_fix": self.auto_fix_status(),
            "settings": self.store.get_media_settings(),
        }

    # ----- Shoko VFS health -----
    def _count_symlinks(self, root: Path) -> int:
        count = 0
        try:
            for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
                for name in filenames:
                    if os.path.islink(os.path.join(dirpath, name)):
                        count += 1
        except OSError:
            return count
        return count

    def _last_vfs_report(self) -> dict[str, Any] | None:
        cache_root = self.shoko_db.parent.parent / "cache"
        try:
            reports = list(cache_root.glob("*/reports/shoko-vfs-build.report"))
        except OSError:
            reports = []
        if not reports:
            return None
        report = max(reports, key=lambda p: p.stat().st_mtime)
        out: dict[str, Any] = {"path": str(report), "modified_at": int(report.stat().st_mtime)}
        try:
            text = report.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return out
        m = re.search(r"VFS Generation Report - ([^-]+?)\s+- Shoko Relay", text)
        if m:
            out["generated_at"] = m.group(1).strip()
        for key, label in (
            ("series_processed", "Series Processed"),
            ("links_created", "Links Created"),
            ("links_skipped", "Links Skipped"),
            ("errors", "Errors"),
        ):
            m = re.search(rf"{label}\s*:\s*(\d+)", text)
            if m:
                out[key] = int(m.group(1))
        return out

    def _vfs_blueprint_counts(self) -> dict[int, int]:
        """Return {series_id: link_count} from ShokoRelay's local VFS blueprint cache."""
        cache_root = self.shoko_db.parent.parent / "cache"
        try:
            caches = list(cache_root.glob("*/vfs_blueprint.cache"))
        except OSError:
            return {}
        if not caches:
            return {}
        cache = max(caches, key=lambda p: p.stat().st_mtime)
        try:
            data = json.loads(cache.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        counts: dict[int, int] = {}
        for roots in data.values():
            if not isinstance(roots, dict):
                continue
            for sid, entry in roots.items():
                try:
                    sid_i = int(sid)
                except (TypeError, ValueError):
                    continue
                if not isinstance(entry, dict):
                    continue
                total = len(entry.get("rootFiles") or [])
                for season in entry.get("seasons") or []:
                    if isinstance(season, dict):
                        total += len(season.get("files") or [])
                counts[sid_i] = total
        return counts

    def shoko_vfs_health(self) -> dict[str, Any]:
        vfs_root = self.library_root / "!ShokoRelayVFS"
        con = self._connect()
        try:
            rows = con.execute(
                """SELECT s.AnimeSeriesID, a.MainTitle, a.BeginYear,
                          COUNT(DISTINCT c.EpisodeID) AS linked_eps,
                          COUNT(DISTINCT c.Hash) AS linked_files
                   FROM AnimeSeries s
                   JOIN AniDB_Anime a ON a.AnimeID = s.AniDB_ID
                   JOIN AnimeEpisode e ON e.AnimeSeriesID = s.AnimeSeriesID
                   JOIN CrossRef_File_Episode c ON c.EpisodeID = e.AniDB_EpisodeID
                   GROUP BY s.AnimeSeriesID
                   ORDER BY s.AnimeSeriesID"""
            ).fetchall()
        finally:
            con.close()

        blueprint_counts = self._vfs_blueprint_counts()
        missing: list[dict[str, Any]] = []
        empty: list[dict[str, Any]] = []
        present = 0
        total_links = 0
        for sid, title, year, linked_eps, linked_files in rows:
            sid_i = int(sid)
            series_dir = vfs_root / str(sid_i)
            entry = {
                "series_id": sid_i,
                "title": title or "",
                "year": int(year) if year else None,
                "episode_count": int(linked_eps or 0),
                "file_count": int(linked_files or 0),
            }
            if not series_dir.is_dir():
                missing.append(entry)
                continue
            try:
                has_entries = next(series_dir.iterdir(), None) is not None
            except OSError:
                has_entries = False
            if not has_entries:
                empty.append(entry)
                continue
            links = blueprint_counts.get(sid_i)
            if links is None:
                links = self._count_symlinks(series_dir)
            if links <= 0:
                empty.append(entry)
            else:
                present += 1
                total_links += links

        vfs_dirs = 0
        if vfs_root.is_dir():
            try:
                vfs_dirs = sum(
                    1 for p in vfs_root.iterdir() if p.is_dir() and p.name.isdigit()
                )
            except OSError:
                vfs_dirs = 0

        report = self._last_vfs_report()
        return {
            "vfs_root": str(vfs_root),
            "vfs_root_exists": vfs_root.is_dir(),
            "shoko_series_with_files": len(rows),
            "series_with_links": present,
            "missing_count": len(missing),
            "empty_count": len(empty),
            "missing": missing,
            "empty": empty,
            "vfs_series_dirs": vfs_dirs,
            "total_symlinks": total_links,
            "last_build": report,
        }

    def trigger_vfs_rebuild(self, clean: bool = True) -> dict[str, Any]:
        base = self.shoko_api_url
        if base.endswith("/api/v3"):
            base = base[: -len("/api/v3")]
        url = f"{base}/api/plugin/ShokoRelay/vfs"
        token = self._shoko_token()
        params = {"run": "true", "queue": "true", "clean": "true" if clean else "false"}
        r = httpx.get(url, params=params, headers={"apikey": token}, timeout=20)
        if r.status_code >= 300:
            raise RuntimeError(
                f"ShokoRelay VFS rebuild failed: HTTP {r.status_code} {r.text[:200]}"
            )
        try:
            data = r.json()
        except Exception:
            data = {"raw": r.text[:500]}
        self._log(
            "info",
            "vfs_rebuild",
            f"Queued ShokoRelay VFS rebuild (clean={str(clean).lower()})",
            detail=data,
        )
        self.store.audit("media_vfs_rebuild", "shoko", f"clean={clean} response={data}")
        return {"ok": True, "clean": clean, "response": data}

    # ----- Shoko catalog helpers -----
    def _series_catalog(self, con: sqlite3.Connection) -> dict[str, Any]:
        titles: dict[int, str] = {}
        years: dict[int, int] = {}
        by_anidb: dict[int, int] = {}
        for sid, aid, title, begin_year in con.execute(
            "SELECT s.AnimeSeriesID, s.AniDB_ID, a.MainTitle, a.BeginYear FROM AnimeSeries s "
            "JOIN AniDB_Anime a ON a.AnimeID = s.AniDB_ID"
        ):
            sid_i = int(sid)
            titles[sid_i] = title or ""
            if begin_year:
                years[sid_i] = int(begin_year)
            by_anidb[int(aid)] = sid_i
        aliases: dict[int, set[str]] = collections.defaultdict(set)
        for aid, value in con.execute(
            "SELECT EntityID, Value FROM Metadata_Title "
            "WHERE EntityType = 2 AND EntitySource = 0 AND Value IS NOT NULL AND IsEnabled = 1"
        ):
            try:
                sid_i = by_anidb.get(int(aid))
            except Exception:
                continue
            if sid_i is not None and value:
                aliases[sid_i].add(str(value))
        for sid_i, title in titles.items():
            if title:
                aliases[sid_i].add(title)
        return {
            "titles": titles,
            "years": years,
            "by_anidb": by_anidb,
            "aliases": aliases,
        }

    def _episode_files(self, con: sqlite3.Connection) -> dict[int, list[dict[str, Any]]]:
        out: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
        for vlid, rp, eid, sid in con.execute(
            """SELECT vl.VideoLocalID, vlp.RelativePath, e.AnimeEpisodeID, e.AnimeSeriesID
               FROM CrossRef_File_Episode c
               JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize
               JOIN VideoLocal_Place vlp ON vlp.VideoID = vl.VideoLocalID
               JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID"""
        ):
            out[int(eid)].append({"file_id": int(vlid), "path": rp or "", "series_id": int(sid)})
        return out

    def duplicates(self) -> dict[str, Any]:
        con = self._connect()
        try:
            catalog = self._series_catalog(con)
            series_episodes: dict[int, dict[tuple[int, int], int]] = collections.defaultdict(dict)
            for sid, eid, number, etype in con.execute(
                "SELECT e.AnimeSeriesID, e.AnimeEpisodeID, ae.EpisodeNumber, ae.EpisodeType "
                "FROM AnimeEpisode e JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID"
            ):
                try:
                    n = int(str(number).split("-")[0])
                    t = int(etype)
                except Exception:
                    continue
                series_episodes[int(sid)][(t, n)] = int(eid)
            folder_series: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
            subdir_series: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
            episode_files = self._episode_files(con)
            for rp, sid, eid, number, etype in con.execute(
                """SELECT vlp.RelativePath, e.AnimeSeriesID, e.AnimeEpisodeID, ae.EpisodeNumber, ae.EpisodeType
                   FROM CrossRef_File_Episode c
                   JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize
                   JOIN VideoLocal_Place vlp ON vlp.VideoID = vl.VideoLocalID
                   JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID
                   JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID"""
            ):
                rp = rp or ""
                parts = rp.split("/")
                folder = parts[0] if parts else ""
                subdir = parts[1] if len(parts) > 2 else ""
                folder_series[folder][int(sid)] += 1
                subdir_series[(folder, subdir)][int(sid)] += 1

            # Unrecognized files from Shoko's SQLite DB.
            unrec: dict[int, dict[str, Any]] = {}
            for vlid, fsize, rp in con.execute(
                """SELECT vl.VideoLocalID, vl.FileSize, vlp.RelativePath
                   FROM VideoLocal vl
                   JOIN VideoLocal_Place vlp ON vlp.VideoID = vl.VideoLocalID
                   WHERE vl.IsIgnored = 0
                     AND NOT EXISTS (
                       SELECT 1 FROM CrossRef_File_Episode c
                       WHERE c.Hash = vl.Hash AND c.FileSize = vl.FileSize
                     )
                   ORDER BY vl.VideoLocalID, vlp.ID"""
            ):
                fid = int(vlid)
                if fid in unrec:
                    continue
                unrec[fid] = {"file_id": fid, "size_bytes": int(fsize or 0), "path": rp or ""}

            rows: list[dict[str, Any]] = []
            for fid, f in unrec.items():
                rp = (f["path"] or "").lstrip("/")
                parts = rp.split("/")
                folder = parts[0] if parts else ""
                subdir = parts[1] if len(parts) > 2 else ""
                if not folder or folder == "_downloads":
                    continue
                subcand: collections.Counter = collections.Counter(subdir_series.get((folder, subdir), {}))
                foldercand: collections.Counter = collections.Counter(folder_series.get(folder, {}))
                is_season_subdir = bool(SEASON_RE.match(subdir))
                titlecand: collections.Counter = collections.Counter()
                fm = re.match(r"^(.*?)\s*\((\d{4})\)\s*$", folder)
                fbase, fyear = (fm.group(1), int(fm.group(2))) if fm else (folder, None)
                fbase = re.sub(r"^\[[^\]]*\]\s*", "", fbase).strip()
                nb = norm(fbase)
                nospace = nb.replace(" ", "")
                if nb:
                    matched = []
                    for sid_i, aliases in catalog["aliases"].items():
                        if nb in {norm(a) for a in aliases} or nospace in {
                            norm(a).replace(" ", "") for a in aliases
                        }:
                            matched.append(sid_i)
                    if fyear is not None:
                        year_matches = [sid_i for sid_i in matched if catalog["years"].get(sid_i) == fyear]
                        if year_matches:
                            matched = year_matches
                    titlecand = collections.Counter({sid_i: 1 for sid_i in matched})
                if subcand:
                    cand = subcand
                elif is_season_subdir:
                    if titlecand:
                        cand = titlecand
                    elif foldercand:
                        continue
                    else:
                        continue
                else:
                    cand = foldercand if foldercand else titlecand
                    if not cand:
                        continue
                filename = parts[-1]
                etype, key, number = parse_episode(filename)
                if etype is None or number is None:
                    continue
                matches: list[tuple[int, int]] = []
                for sid_i, _count in cand.most_common():
                    ep_id = series_episodes.get(sid_i, {}).get((etype, number))
                    if ep_id is not None:
                        matches.append((sid_i, ep_id))
                if len(matches) > 1:
                    ordered = [sid_i for sid_i, _ in cand.most_common()]
                    top_sid = ordered[0]
                    top = [m for m in matches if m[0] == top_sid]
                    if len(top) == 1:
                        matches = top
                if len(matches) != 1:
                    continue
                sid, ep_id = matches[0]
                existing = episode_files.get(ep_id, [])
                if not existing:
                    continue
                rows.append(
                    {
                        "file_id": fid,
                        "path": rp,
                        "size_bytes": f.get("size_bytes", 0),
                        "series_id": sid,
                        "series_title": catalog["titles"].get(sid, ""),
                        "episode_key": key,
                        "episode_number": number,
                        "existing_files": existing,
                    }
                )
            # Linked-file duplicates: several files mapped to the same regular episode.
            # Keep the largest file as the primary and surface the rest for review.
            seen_ids = {int(r["file_id"]) for r in rows}
            by_episode: dict[int, list[tuple[int, int, str, int, int]]] = collections.defaultdict(list)
            for eid, fid, fsize, rp, sid, number in con.execute(
                """SELECT e.AnimeEpisodeID, vl.VideoLocalID, vl.FileSize, vlp.RelativePath,
                          e.AnimeSeriesID, ae.EpisodeNumber
                   FROM CrossRef_File_Episode c
                   JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize
                   JOIN VideoLocal_Place vlp ON vlp.VideoID = vl.VideoLocalID
                   JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID
                   JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID
                   WHERE vl.IsIgnored = 0 AND ae.EpisodeType = 1"""
            ):
                rp = rp or ""
                if rp.startswith("_downloads/") or rp.startswith("!ShokoRelayVFS/"):
                    continue
                try:
                    num = int(str(number).split("-")[0])
                except (TypeError, ValueError):
                    continue
                by_episode[int(eid)].append((int(fid), int(fsize or 0), rp, int(sid), num))
            for eid, items in by_episode.items():
                if len(items) < 2:
                    continue
                items.sort(key=lambda x: (-x[1], x[2]))
                primary = items[0]
                for fid, fsize, rp, sid, num in items[1:]:
                    if fid in seen_ids:
                        continue
                    seen_ids.add(fid)
                    sm = re.search(r"(?i)season\s*(\d+)", "/".join(rp.split("/")[:2]))
                    season = int(sm.group(1)) if sm else 1
                    rows.append(
                        {
                            "file_id": fid,
                            "path": rp,
                            "size_bytes": fsize,
                            "series_id": sid,
                            "series_title": catalog["titles"].get(sid, ""),
                            "episode_key": f"S{season:02d}E{num:02d}",
                            "episode_number": num,
                            "existing_files": [{
                                "file_id": primary[0],
                                "path": primary[2],
                                "series_id": primary[3],
                            }],
                        }
                    )
            rows.sort(key=lambda r: (r["series_title"].lower(), r["episode_number"], r["path"]))
            return {"duplicates": rows, "total": len(rows)}
        finally:
            con.close()

    def duplicates_summary(self) -> dict[str, Any]:
        """Lightweight duplicate count/size for dashboard alerts."""
        try:
            result = self.duplicates()
        except Exception as e:
            return {
                "count": 0, "total_bytes": 0, "threshold": 5,
                "alert": False, "error": str(e),
            }
        rows = result.get("duplicates") or []
        threshold = int(self.store.get_media_settings().get("duplicate_alert_threshold", 5) or 0)
        return {
            "count": len(rows),
            "total_bytes": sum(int(r.get("size_bytes") or 0) for r in rows),
            "threshold": threshold,
            "alert": threshold > 0 and len(rows) >= threshold,
        }

    def duplicate_action_bulk(self, file_ids: list[int], action: str = "delete") -> dict[str, Any]:
        """Apply one action to several duplicate files with a single DB backup."""
        if action not in ("delete", "remove_shoko", "ignore", "variation"):
            raise RuntimeError(f"unsupported action: {action}")
        ids: list[int] = []
        for raw in file_ids or []:
            try:
                fid = int(raw)
            except (TypeError, ValueError):
                continue
            if fid > 0 and fid not in ids:
                ids.append(fid)
        if not ids:
            raise RuntimeError("no valid file IDs provided")
        self._log("info", "duplicate_action_bulk", f"Applying {action} to {len(ids)} file(s)")
        token = self._shoko_token()
        backup = self.backup_shoko_db()
        base = self.shoko_api_url
        done: list[int] = []
        errors: list[str] = []
        for fid in ids:
            query = "?removeFiles=true&removeFolder=false" if action == "delete" else (
                "?removeFiles=false&removeFolder=false" if action == "remove_shoko" else "?value=true"
            )
            path = f"/File/{fid}/Ignore" if action == "ignore" else (
                f"/File/{fid}/Variation" if action == "variation" else f"/File/{fid}"
            )
            method = "PUT" if action in ("ignore", "variation") else "DELETE"
            try:
                r = httpx.request(
                    method,
                    f"{base}{path}{query}",
                    headers={"apikey": token, "Content-Type": "application/json"},
                    timeout=30,
                )
                if r.status_code >= 300:
                    raise RuntimeError(f"HTTP {r.status_code}: {r.text[:120]}")
                done.append(fid)
            except Exception as e:
                errors.append(f"#{fid}: {e}")
        self._log(
            "info" if not errors else "warn",
            "duplicate_action_bulk_done",
            f"Applied {action} to {len(done)}/{len(ids)} file(s)",
            detail={"action": action, "done": done, "errors": errors[:20], "backup": str(backup)},
        )
        self.store.audit(
            "media_duplicate_action_bulk",
            action,
            f"count={len(done)} errors={len(errors)} backup={backup}",
        )
        return {"ok": not errors, "done": done, "errors": errors, "backup": str(backup)}

    @staticmethod
    def _title_season(title: str) -> int | None:
        m = re.search(r"(?i)\b(\d+)(?:st|nd|rd|th)\s+season\b", title or "")
        if m:
            return int(m.group(1))
        m = re.search(r"(?i)\bseason\s*(\d+)\b", title or "")
        if m:
            return int(m.group(1))
        m = re.search(r"(?i)\bs(\d{1,2})\b", title or "")
        if m:
            return int(m.group(1))
        return None

    @classmethod
    def _base_title(cls, title: str) -> str:
        s = re.sub(r"\s*\(\d{4}\)\s*$", "", title or "").strip()
        s = re.sub(r"(?i)\s+\d+(?:st|nd|rd|th)\s+season\b.*$", "", s)
        s = re.sub(r"(?i)\s+season\s*\d+\b.*$", "", s)
        s = re.sub(r"(?i)\s+\bs\d{1,2}\b.*$", "", s)
        return norm(s)

    def _series_target(self, con: sqlite3.Connection, sid: int, catalog: dict[str, Any]) -> dict[str, str]:
        def _paths_for(series_id: int) -> list[str]:
            return [
                r[0] or ""
                for r in con.execute(
                    """SELECT vlp.RelativePath
                       FROM CrossRef_File_Episode c
                       JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize
                       JOIN VideoLocal_Place vlp ON vlp.VideoID = vl.VideoLocalID
                       JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID
                       WHERE e.AnimeSeriesID = ?""",
                    (series_id,),
                )
            ]

        def _folder_for(paths: list[str]) -> tuple[str, collections.Counter]:
            folder_counts: collections.Counter = collections.Counter()
            subdir_counts: collections.Counter = collections.Counter()
            for rp in paths:
                parts = rp.split("/")
                if parts and parts[0]:
                    folder_counts[parts[0]] += 1
                if len(parts) > 2 and re.match(r"(?i)^season\s*\d+$", parts[1]):
                    subdir_counts[parts[1]] += 1
            return (folder_counts.most_common(1)[0][0] if folder_counts else ""), subdir_counts

        paths = _paths_for(sid)
        folder, subdir_counts = _folder_for(paths)
        title = catalog["titles"].get(sid, f"Series {sid}")
        clean_title = re.sub(r"\s*\(\d{4}\)\s*$", "", title).strip() or title
        season_num = self._title_season(title)
        related_folder = ""
        if not folder:
            aid_row = con.execute("SELECT AniDB_ID FROM AnimeSeries WHERE AnimeSeriesID = ?", (sid,)).fetchone()
            if aid_row:
                aid = int(aid_row[0])
                related_aids = [
                    int(r[0])
                    for r in con.execute(
                        """SELECT RelatedAnimeID FROM AniDB_Anime_Relation
                           WHERE AnimeID = ? AND lower(RelationType) = 'prequel'
                           UNION
                           SELECT AnimeID FROM AniDB_Anime_Relation
                           WHERE RelatedAnimeID = ? AND lower(RelationType) = 'sequel'""",
                        (aid, aid),
                    )
                ]
                base = self._base_title(title)
                for paid in related_aids:
                    psid = catalog["by_anidb"].get(paid)
                    if not psid:
                        continue
                    if base and self._base_title(catalog["titles"].get(psid, "")) != base:
                        continue
                    pfolder, _ = _folder_for(_paths_for(psid))
                    if pfolder:
                        related_folder = pfolder
                        break
        if not folder and related_folder:
            folder = related_folder
        elif not folder and self.library_root.is_dir():
            wanted = {norm(a) for a in catalog["aliases"].get(sid, set()) if a}
            wanted.add(norm(clean_title))
            wanted |= {w.replace(" ", "") for w in wanted}
            for child in self.library_root.iterdir():
                if not child.is_dir():
                    continue
                cn = norm(child.name)
                if cn in wanted or cn.replace(" ", "") in wanted:
                    folder = child.name
                    break
        if not folder:
            year = catalog["years"].get(sid)
            folder = f"{clean_title} ({year})" if year else clean_title
        if subdir_counts:
            subdir = subdir_counts.most_common(1)[0][0]
        elif related_folder and season_num:
            subdir = f"Season {season_num:02d}"
        else:
            subdir = f"Season {season_num:02d}" if season_num else "Season 01"
        return {"folder": folder, "subdir": subdir, "library_root": str(self.library_root)}

    def missing(self, include_specials: bool = False) -> dict[str, Any]:
        con = self._connect()
        try:
            catalog = self._series_catalog(con)
            today = dt.date.today().isoformat()
            series_rows = con.execute(
                """SELECT s.AnimeSeriesID, s.AniDB_ID, a.MainTitle, a.BeginYear, a.EndDate,
                          s.MissingEpisodeCount
                   FROM AnimeSeries s JOIN AniDB_Anime a ON a.AnimeID = s.AniDB_ID
                   WHERE s.MissingEpisodeCount > 0 AND a.EndDate IS NOT NULL AND a.EndDate <= ?
                   ORDER BY s.MissingEpisodeCount DESC, a.MainTitle COLLATE NOCASE""",
                (today,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for sid, aid, title, year, end_date, missing_count in series_rows:
                sid_i = int(sid)
                missing_regular: list[int] = []
                missing_specials: list[int] = []
                for etype, num in con.execute(
                    """SELECT ae.EpisodeType, ae.EpisodeNumber
                       FROM AnimeEpisode e JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID
                       WHERE e.AnimeSeriesID = ? AND e.IsHidden = 0
                         AND NOT EXISTS (
                           SELECT 1 FROM CrossRef_File_Episode c
                           WHERE c.EpisodeID = e.AniDB_EpisodeID AND c.Hash IS NOT NULL
                         )
                       ORDER BY ae.EpisodeType, CAST(ae.EpisodeNumber AS INTEGER)""",
                    (sid_i,),
                ):
                    try:
                        n = int(str(num).split("-")[0])
                    except Exception:
                        continue
                    if int(etype) == 1:
                        missing_regular.append(n)
                    elif int(etype) == 2:
                        missing_specials.append(n)
                if not missing_regular and not include_specials:
                    continue
                if not missing_regular and not missing_specials:
                    continue
                target = self._series_target(con, sid_i, catalog)
                raw_aliases = sorted(catalog["aliases"].get(sid_i, set()))
                search_titles = self._search_titles(raw_aliases, title or "")
                out.append(
                    {
                        "series_id": sid_i,
                        "anidb_id": int(aid),
                        "title": title or f"Series {sid_i}",
                        "year": int(year) if year else None,
                        "end_date": end_date,
                        "missing_count": int(missing_count),
                        "missing_regular": missing_regular,
                        "missing_specials": missing_specials if include_specials else [],
                        "missing_specials_count": len(missing_specials),
                        "search_titles": search_titles,
                        "target": target,
                    }
                )
            return {"series": out, "total": len(out)}
        finally:
            con.close()

    def _series_info(self, sid: int) -> dict[str, Any]:
        missing = self.missing(include_specials=True)
        for s in missing["series"]:
            if int(s["series_id"]) == int(sid):
                return s
        # Series may have no missing regular episodes (e.g. specials only); build minimal info.
        con = self._connect()
        try:
            catalog = self._series_catalog(con)
            row = con.execute(
                "SELECT s.AnimeSeriesID, s.AniDB_ID, a.MainTitle, a.BeginYear, a.EndDate "
                "FROM AnimeSeries s JOIN AniDB_Anime a ON a.AnimeID=s.AniDB_ID WHERE s.AnimeSeriesID=?",
                (sid,),
            ).fetchone()
            if not row:
                raise RuntimeError(f"series {sid} not found")
            aidsid, aid, title, year, end_date = row
            raw_aliases = sorted(catalog["aliases"].get(int(aidsid), set()))
            return {
                "series_id": int(aidsid),
                "anidb_id": int(aid),
                "title": title or f"Series {sid}",
                "year": int(year) if year else None,
                "end_date": end_date,
                "missing_regular": [],
                "missing_specials": [],
                "search_titles": self._search_titles(raw_aliases, title or ""),
                "target": self._series_target(con, int(aidsid), catalog),
            }
        finally:
            con.close()

    @staticmethod
    def _search_titles(aliases: list[str], main_title: str) -> list[str]:
        cleaned: list[str] = []
        for value in [*aliases, main_title]:
            s = re.sub(r"\s*\(\d{4}\)\s*$", "", value or "").strip()
            if not s or len(s) < 3:
                continue
            if s not in cleaned:
                cleaned.append(s)
        # Prefer mostly-ASCII titles, then shorter ones.
        cleaned.sort(key=lambda s: (-(sum(ch.isascii() for ch in s) / max(len(s), 1)), len(s)))
        return cleaned[:2]

    # ----- Nyaa search -----
    def _fetch_nyaa(self, query: str) -> list[dict[str, Any]]:
        now = time.time()
        cached = self._nyaa_cache.get(query)
        if cached and now - cached[0] < 600:
            return cached[1]
        if self._nyaa_fetcher is not None:
            rows = self._nyaa_fetcher(query)
        else:
            r = httpx.get(
                "https://nyaa.si/",
                params={"page": "rss", "q": query, "c": "1_0", "f": "0"},
                timeout=25,
                headers={"User-Agent": "nas-dashboard/0.1 media-audit"},
                follow_redirects=True,
            )
            r.raise_for_status()
            rows = self._parse_nyaa_rss(r.text)
        self._nyaa_cache[query] = (now, rows)
        return rows

    @staticmethod
    def _parse_nyaa_rss(xml_text: str) -> list[dict[str, Any]]:
        root = ET.fromstring(xml_text)
        channel = root.find("channel")
        if channel is None:
            return []
        ns = "{https://nyaa.si/xmlns/nyaa}"
        out: list[dict[str, Any]] = []
        for item in channel.findall("item"):
            def text(tag: str) -> str:
                el = item.find(tag)
                return (el.text or "").strip() if el is not None else ""

            def ntext(tag: str) -> str:
                el = item.find(f"{ns}{tag}")
                return (el.text or "").strip() if el is not None else ""

            info_hash = ntext("infoHash")
            title = text("title")
            guid = text("guid")
            link = text("link")
            magnet = ""
            if info_hash:
                magnet = (
                    f"magnet:?xt=urn:btih:{info_hash}&dn={urllib.parse.quote(title)}"
                    "&tr=udp%3A%2F%2Fopen.stealth.si%3A80%2Fannounce"
                    "&tr=udp%3A%2F%2Ftracker.opentrackr.org%3A1337%2Fannounce"
                )
            description_raw = text("description")
            description = html.unescape(re.sub(r"<[^>]+>", " ", description_raw))
            out.append(
                {
                    "title": title,
                    "link": link,
                    "guid": guid,
                    "magnet": magnet,
                    "info_hash": info_hash,
                    "size_text": ntext("size"),
                    "size_bytes": _split_size(ntext("size")),
                    "seeders": int(ntext("seeders") or 0),
                    "leechers": int(ntext("leechers") or 0),
                    "downloads": int(ntext("downloads") or 0),
                    "trusted": ntext("trusted").lower() == "yes",
                    "category": ntext("category"),
                    "category_id": ntext("categoryId"),
                    "description": description,
                    "published": text("pubDate"),
                }
            )
        return out

    def search_nyaa(
        self,
        series_id: int,
        episodes: list[int] | None = None,
        include_batches: bool | None = None,
        min_seeders: int | None = None,
    ) -> dict[str, Any]:
        settings = self.store.get_media_settings()
        if include_batches is None:
            include_batches = bool(settings.get("include_batches", True))
        if min_seeders is None:
            min_seeders = int(settings.get("min_seeders", 0))
        info = self._series_info(int(series_id))
        missing_eps = [int(e) for e in (info.get("missing_regular") or [])]
        if episodes:
            wanted = {int(e) for e in episodes}
            if missing_eps:
                wanted &= set(missing_eps)
            if not wanted:
                wanted = {int(e) for e in episodes}
        else:
            wanted = set(missing_eps)
        if not wanted:
            return {"added": 0, "results": [], "message": "No missing regular episodes for this series."}

        offset = 0
        try:
            con = self._connect()
            try:
                offset = int(self._desktop_catalog(con)["offsets"].get(int(series_id), 0) or 0)
            finally:
                con.close()
        except Exception:
            offset = 0

        base_titles = (
            info.get("search_titles")
            or [re.sub(r"\s*\(\d{4}\)\s*$", "", info["title"]).strip() or info["title"]]
        )[:2]
        queries: list[str] = list(base_titles)
        if len(wanted) <= 3 and base_titles:
            for ep in sorted(wanted):
                eq = f"{base_titles[0]} {ep:02d}"
                if eq not in queries:
                    queries.append(eq)
        self._log(
            "info",
            "nyaa_search",
            f"Searching Nyaa for {info['title']}",
            target=str(series_id),
            detail={"queries": queries, "episodes": sorted(wanted), "min_seeders": min_seeders, "include_batches": include_batches},
        )
        found_items: dict[str, dict[str, Any]] = {}
        for idx, q in enumerate(queries):
            try:
                items = self._fetch_nyaa(q)
            except Exception as e:
                self._log(
                    "error", "nyaa_search_failed", f"Nyaa search failed for {q!r}: {e}",
                    target=str(series_id), detail={"query": q, "error": str(e)},
                )
                if idx == 0:
                    raise RuntimeError(f"Nyaa search failed for {q!r}: {e}") from e
                continue
            for item in items:
                if item.get("info_hash"):
                    found_items.setdefault(str(item["info_hash"]).lower(), item)
            if idx < len(queries) - 1:
                time.sleep(0.8)

        added = 0
        results: list[dict[str, Any]] = []
        for item in found_items.values():
            title = item.get("title") or ""
            desc = item.get("description") or ""
            if not passes_quality_filters(title, desc):
                continue
            if int(item.get("seeders") or 0) < min_seeders:
                continue
            batch = is_batch_title(title)
            if batch and not include_batches:
                continue
            eps_found = extract_title_episodes(title)
            matched = set(eps_found & wanted)
            if offset:
                for n in eps_found:
                    local = n - offset
                    if n > offset and local in wanted:
                        matched.add(local)
            matched_sorted = sorted(matched)
            if not matched_sorted and not batch:
                continue
            if batch:
                if matched_sorted:
                    episode_numbers = matched_sorted
                    episode_key = ",".join(str(e) for e in matched_sorted)
                else:
                    episode_numbers = sorted(wanted)
                    episode_key = "batch"
            else:
                episode_numbers = matched_sorted
                episode_key = ",".join(str(e) for e in matched_sorted)
            rec = self.store.add_media_review(
                {
                    "series_id": info["series_id"],
                    "series_title": info["title"],
                    "episode_key": episode_key,
                    "episode_numbers": episode_numbers,
                    "result_title": title,
                    "magnet": item.get("magnet") or "",
                    "torrent_url": item.get("link") or "",
                    "info_hash": str(item.get("info_hash") or "").lower(),
                    "size_text": item.get("size_text") or "",
                    "size_bytes": item.get("size_bytes"),
                    "seeders": int(item.get("seeders") or 0),
                    "leechers": int(item.get("leechers") or 0),
                    "trusted": bool(item.get("trusted")),
                    "is_batch": bool(batch),
                    "category": item.get("category") or "",
                    "published": item.get("published") or "",
                    "raw": item,
                }
            )
            if rec.get("created"):
                added += 1
            results.append(rec)

        results.sort(
            key=lambda r: (
                not bool(r.get("trusted")),
                -int(r.get("seeders") or 0),
                r.get("result_title") or "",
            )
        )
        self._log(
            "info",
            "nyaa_search_done",
            f"{info['title']}: {added} new candidate(s), {len(results)} matching result(s)",
            target=str(series_id),
            detail={"added": added, "results": len(results), "found_items": len(found_items)},
        )
        return {"added": added, "results": results, "searched_queries": queries}

    # ----- Contact sheet / review queue -----
    def list_reviews(self, status: str | None = None, limit: int = 200) -> dict[str, Any]:
        rows = self.store.list_media_reviews(status=status, limit=limit)
        return {"reviews": rows, "pending": self.store.count_media_reviews("pending_review")}

    def approve_review(self, review_id: str) -> dict[str, Any]:
        rec = self.store.get_media_review(review_id)
        if not rec:
            raise RuntimeError("review not found")
        if rec["status"] not in ("pending_review", "failed"):
            raise RuntimeError(f"review is {rec['status']}, not pending_review")
        settings = self.store.get_media_settings()
        url = rec.get("magnet") or rec.get("torrent_url") or ""
        if not url:
            raise RuntimeError("review has no magnet or torrent URL")
        category = str(settings.get("qb_category") or "shoko-dashboard")
        qb_hash = str(rec.get("info_hash") or "").lower()
        if not qb_hash:
            m = re.search(r"btih:([a-zA-Z0-9]+)", url)
            qb_hash = m.group(1).lower() if m else ""
        self._log(
            "info",
            "approve_start",
            f"Approving torrent for {rec.get('series_title', '')} ({rec.get('episode_key', '')})",
            target=review_id,
            detail={
                "title": rec.get("result_title"),
                "info_hash": qb_hash,
                "category": category,
                "save_path": self.qb_save_path,
                "url": url[:300],
            },
        )
        qb = self._qb()
        try:
            qb.ensure_category(category, self.qb_save_path)
            qb_response = qb.add_torrent(url, category, self.qb_save_path)
        except Exception as e:
            self._log(
                "error",
                "approve_failed",
                f"qBittorrent add failed: {e}",
                target=review_id,
                detail={
                    "title": rec.get("result_title"),
                    "info_hash": qb_hash,
                    "category": category,
                    "save_path": self.qb_save_path,
                    "error": str(e),
                },
            )
            self.store.update_media_review(review_id, status="failed", error=str(e))
            raise
        updated = self.store.update_media_review(
            review_id,
            status="downloading",
            approved_at=time.time(),
            qb_hash=qb_hash,
            error=None,
        )
        self._log(
            "info",
            "approve_done",
            f"Sent to qBittorrent: {rec.get('series_title', '')} ({rec.get('episode_key', '')})",
            target=review_id,
            detail={"info_hash": qb_hash, "qbit_response": qb_response},
        )
        self.store.audit("media_torrent_approved", rec.get("series_title", ""), f"id={review_id} hash={qb_hash}")
        return {"review": updated}

    def reject_review(self, review_id: str) -> dict[str, Any]:
        rec = self.store.get_media_review(review_id)
        if not rec:
            raise RuntimeError("review not found")
        updated = self.store.update_media_review(review_id, status="rejected", error=None)
        self._log(
            "info", "reject", f"Rejected candidate: {rec.get('result_title')}",
            target=review_id, detail={"series": rec.get("series_title"), "episode": rec.get("episode_key")},
        )
        self.store.audit("media_torrent_rejected", rec.get("series_title", ""), f"id={review_id}")
        return {"review": updated}

    def _match_video_files(self, rec: dict[str, Any], files: list[dict[str, Any]]) -> list[Path]:
        ep_nums = {int(e) for e in (rec.get("episode_numbers") or [])}
        desc = rec.get("result_title") or ""
        out: list[Path] = []
        videos: list[str] = []
        for f in files:
            name = str(f.get("name") or "")
            if Path(name).suffix.lower() in VIDEO_EXTS:
                videos.append(name)
        if not videos:
            return []
        for name in videos:
            p = self.staging_dir / name.lstrip("/")
            if not p.is_file():
                # Some qB responses include the torrent root; scan by basename fallback.
                candidates = list(self.staging_dir.rglob(Path(name).name))
                if candidates:
                    p = candidates[0]
                else:
                    continue
            etype, _key, num = parse_episode(Path(name).name)
            if rec.get("is_batch"):
                if num is not None and num in ep_nums:
                    out.append(p)
            else:
                if num is not None and num in ep_nums:
                    out.append(p)
                elif len(videos) == 1 and num is None:
                    out.append(p)
        return out

    def _import_review(self, rec: dict[str, Any]) -> dict[str, Any]:
        sid = int(rec["series_id"])
        con = self._connect()
        try:
            catalog = self._series_catalog(con)
            desktop_cat = self._desktop_catalog(con)
            target = self._series_target(con, sid, catalog)
        finally:
            con.close()
        qb_hash = rec.get("qb_hash") or rec.get("info_hash") or ""
        files = self._qb().torrent_files(qb_hash)
        matched = self._match_video_files(rec, files)
        if not matched:
            return {"ok": False, "error": "no matching video files found in completed torrent"}
        dest_dir = self.library_root / target["folder"] / target["subdir"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        imported: list[str] = []
        errors: list[str] = []
        for src in matched:
            dest = dest_dir / src.name
            if dest.exists():
                try:
                    if dest.stat().st_ino == src.stat().st_ino:
                        imported.append(str(dest))
                        continue
                except OSError:
                    pass
                errors.append(f"destination already exists: {dest}")
                continue
            try:
                os.link(src, dest)
            except OSError:
                try:
                    shutil.copy2(src, dest)
                except OSError as e:
                    errors.append(f"{src.name}: {e}")
                    continue
            imported.append(str(dest))
            etype, _key, enum = parse_episode(dest.name)
            if enum is not None:
                local_num = enum
                if etype == 1:
                    offset = int(desktop_cat["offsets"].get(sid, 0) or 0)
                    if offset and (sid, etype, enum) not in desktop_cat["episodes"] and (sid, etype, enum - offset) in desktop_cat["episodes"]:
                        local_num = enum - offset
                ep_id = desktop_cat["episodes"].get((sid, etype, local_num))
                if ep_id is not None:
                    self._queue_autolink(
                        f"{target['folder']}/{target['subdir']}/{dest.name}",
                        ep_id,
                        catalog["titles"].get(sid, ""),
                    )
        if errors and not imported:
            return {"ok": False, "error": "; ".join(errors[:3])}
        return {"ok": True, "paths": imported, "errors": errors}

    def poll_downloads(self) -> None:
        reviews = self.store.list_media_reviews(status=None, limit=500)
        downloading = [r for r in reviews if r["status"] in ("downloading", "completed")]
        if not downloading:
            return
        try:
            qb = self._qb()
        except Exception:
            return
        for rec in downloading:
            qb_hash = str(rec.get("qb_hash") or rec.get("info_hash") or "").lower()
            if not qb_hash:
                continue
            try:
                info = qb.torrent_info(qb_hash)
            except Exception as e:
                self._log(
                    "error", "poll_error", f"qBittorrent poll failed: {e}",
                    target=rec["id"], detail={"hash": qb_hash, "error": str(e)},
                )
                self.store.update_media_review(rec["id"], error=str(e))
                continue
            if not info:
                continue
            progress = float(info.get("progress") or 0)
            state = str(info.get("state") or "")
            if progress < 1:
                if rec.get("status") != "downloading" or rec.get("torrent_state") != state:
                    self._log(
                        "info", "download_progress",
                        f"{rec.get('series_title', '')}: {round(progress * 100)}% ({state})",
                        target=rec["id"], detail={"hash": qb_hash, "progress": progress, "state": state},
                    )
                self.store.update_media_review(
                    rec["id"], status="downloading", progress=progress, torrent_state=state
                )
                continue
            self._log(
                "info", "download_complete",
                f"Download complete: {rec.get('result_title', '')}",
                target=rec["id"], detail={"hash": qb_hash, "state": state},
            )
            self.store.update_media_review(
                rec["id"], status="completed", progress=1.0, torrent_state=state
            )
            rec = self.store.get_media_review(rec["id"]) or rec
            try:
                result = self._import_review(rec)
            except Exception as e:
                result = {"ok": False, "error": str(e)}
            if result.get("ok"):
                self.store.update_media_review(
                    rec["id"],
                    status="imported",
                    imported_paths=result.get("paths") or [],
                    error="; ".join(result.get("errors") or []) or None,
                )
                self._log(
                    "info", "import_done",
                    f"Imported {len(result.get('paths') or [])} file(s) for {rec.get('series_title', '')}",
                    target=rec["id"],
                    detail={"paths": result.get("paths") or [], "errors": result.get("errors") or []},
                )
                self.store.audit(
                    "media_torrent_imported",
                    rec.get("series_title", ""),
                    f"id={rec['id']} files={len(result.get('paths') or [])}",
                )
                self.request_shoko_scan(
                    f"review download: {rec.get('series_title', '')}",
                    {"hash": qb_hash, "files": result.get("paths") or []},
                )
            else:
                self._log(
                    "error", "import_failed",
                    f"Import failed: {result.get('error') or 'import failed'}",
                    target=rec["id"],
                    detail={"hash": qb_hash, "error": result.get("error"), "errors": result.get("errors")},
                )
                self.store.update_media_review(
                    rec["id"], status="import_failed", error=result.get("error") or "import failed"
                )

    def maybe_auto_search(self) -> None:
        settings = self.store.get_media_settings()
        if not settings.get("auto_search"):
            return
        now = time.time()
        if now - self._last_auto_search < 6 * 3600:
            return
        self._last_auto_search = now
        self._log("info", "auto_search", "Starting automatic Nyaa search for missing completed-series episodes")
        try:
            missing = self.missing(include_specials=False)
        except Exception as e:
            self._log("error", "auto_search_failed", f"Missing audit failed: {e}", detail={"error": str(e)})
            return
        searched = 0
        for s in missing["series"]:
            if searched >= 8:
                break
            if self.store.count_media_reviews_for_series(int(s["series_id"])) > 0:
                continue
            try:
                self.search_nyaa(
                    int(s["series_id"]),
                    episodes=s["missing_regular"],
                    include_batches=bool(settings.get("include_batches", True)),
                    min_seeders=int(settings.get("min_seeders", 0)),
                )
                searched += 1
            except Exception as e:
                self._log(
                    "error", "auto_search_failed",
                    f"Nyaa search failed for {s.get('title')}: {e}",
                    target=str(s.get("series_id")), detail={"error": str(e)},
                )
                continue
            time.sleep(0.8)
        self._log("info", "auto_search_done", f"Automatic search completed ({searched} series searched)")

    # ----- Auto-approval of high-confidence Nyaa review candidates -----
    def _linked_episode_numbers(self, con: sqlite3.Connection, series_id: int) -> set[int]:
        out: set[int] = set()
        rows = con.execute(
            """SELECT ae.EpisodeNumber FROM CrossRef_File_Episode c
               JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID
               JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID
               WHERE e.AnimeSeriesID = ? AND ae.EpisodeType = 1
                 AND c.Hash IS NOT NULL AND c.Hash != ''""",
            (int(series_id),),
        ).fetchall()
        for (number,) in rows:
            try:
                out.add(int(str(number).split("-")[0]))
            except (TypeError, ValueError):
                continue
        return out

    def _auto_approve_score(self, rec: dict[str, Any], episode_count: int) -> float:
        score = 100.0 if rec.get("trusted") else 0.0
        score += min(int(rec.get("seeders") or 0), 200) * 0.5
        size = int(rec.get("size_bytes") or 0)
        if size and episode_count:
            target = 1.2 * 1024**3 * episode_count
            score += (1.0 - min(abs(size - target) / target, 1.0)) * 10.0
        return score

    def auto_approve_status(self) -> dict[str, Any]:
        settings = self.store.get_media_settings()
        state = self.store.get_auto_approve_state()
        return {
            "enabled": bool(settings.get("auto_approve")),
            "dry_run": bool(settings.get("auto_approve_dry_run")),
            "paused": bool(state.get("paused")),
            "failures": int(state.get("failures") or 0),
            "approved_today": int(state.get("approved_today") or 0),
            "day": state.get("day") or "",
            "watermark": state.get("watermark"),
            "daily_cap": int(settings.get("auto_approve_daily_cap") or 0),
            "max_per_run": int(settings.get("auto_approve_max_per_run") or 1),
        }

    def reset_auto_approve(self) -> dict[str, Any]:
        state = self.store.get_auto_approve_state()
        state["paused"] = False
        state["failures"] = 0
        self.store.set_auto_approve_state(state)
        self._log("info", "auto_approve_reset", "Cleared auto-approval pause/failure state")
        return self.auto_approve_status()

    def poll_auto_approvals(self, force: bool = False) -> dict[str, Any]:
        """Auto-approve only high-confidence pending Nyaa candidates (or log them in dry-run)."""
        settings = self.store.get_media_settings()
        summary: dict[str, Any] = {
            "enabled": bool(settings.get("auto_approve")),
            "dry_run": bool(settings.get("auto_approve_dry_run")),
            "approved": 0,
            "would_approve": 0,
            "eligible": 0,
            "paused": False,
            "approved_today": 0,
        }
        if not settings.get("auto_approve"):
            return summary
        now = time.time()
        if not force and now - self._last_auto_approve_poll < 300:
            return {**summary, "throttled": True}
        self._last_auto_approve_poll = now
        state = self.store.get_auto_approve_state()
        day = time.strftime("%Y-%m-%d")
        if state.get("day") != day:
            state["day"] = day
            state["approved_today"] = 0
        summary["approved_today"] = int(state.get("approved_today") or 0)
        if state.get("paused"):
            summary["paused"] = True
            return summary
        if int(state.get("failures") or 0) >= 3:
            state["paused"] = True
            self.store.set_auto_approve_state(state)
            self._log("warn", "auto_approve_paused",
                      "Auto-approval paused after 3 consecutive failures — reset from Media → Settings")
            summary["paused"] = True
            return summary
        daily_cap = int(settings.get("auto_approve_daily_cap") or 0)
        remaining = max(0, daily_cap - int(state.get("approved_today") or 0))
        cap = min(int(settings.get("auto_approve_max_per_run") or 1), remaining)
        if cap <= 0:
            return {**summary, "cap_reached": True}
        min_free_gb = int(settings.get("auto_approve_min_free_gb") or 0)
        if min_free_gb > 0 and self.library_root.is_dir():
            try:
                free_gb = shutil.disk_usage(self.library_root).free / 1024**3
                if free_gb < min_free_gb:
                    self._log("warn", "auto_approve_low_disk",
                              f"Auto-approval skipped: only {free_gb:.1f} GiB free on library volume "
                              f"(minimum {min_free_gb} GiB)",
                              detail={"free_gb": round(free_gb, 1), "min_free_gb": min_free_gb})
                    return {**summary, "low_disk": True}
            except OSError:
                pass
        try:
            missing = self.missing(include_specials=False)
        except Exception as e:
            self._log("error", "auto_approve_audit_failed", f"Missing audit failed: {e}", detail={"error": str(e)})
            return {**summary, "error": str(e)}
        missing_map = {
            int(s["series_id"]): {int(x) for x in (s.get("missing_regular") or [])}
            for s in (missing.get("series") or [])
        }
        watermark = float(state.get("watermark") or 0)
        active_eps: set[tuple[int, int]] = set()
        for rec in self.store.list_media_reviews(status=None, limit=1000):
            if rec.get("status") in ("downloading", "completed", "imported", "import_failed"):
                try:
                    sid = int(rec.get("series_id"))
                except (TypeError, ValueError):
                    continue
                for ep in rec.get("episode_numbers") or []:
                    try:
                        active_eps.add((sid, int(ep)))
                    except (TypeError, ValueError):
                        continue
        pending = [
            rec for rec in self.store.list_media_reviews(status="pending_review", limit=1000)
            if float(rec.get("created_at") or 0) >= watermark
        ]
        min_seeders = max(int(settings.get("min_seeders") or 0), int(settings.get("auto_approve_min_seeders") or 0))
        min_size = int(settings.get("auto_approve_min_size_mb") or 0) * 1024**2
        max_size = int(settings.get("auto_approve_max_size_mb") or 0) * 1024**2
        trusted_only = bool(settings.get("auto_approve_trusted_only", True))
        allow_batches = bool(settings.get("auto_approve_batches", False))
        linked_cache: dict[int, set[int]] = {}
        con: sqlite3.Connection | None = None
        eligible: list[tuple[float, dict[str, Any], list[int]]] = []
        try:
            for rec in pending:
                try:
                    sid = int(rec.get("series_id"))
                except (TypeError, ValueError):
                    continue
                if sid not in missing_map:
                    continue
                try:
                    eps = [int(x) for x in (rec.get("episode_numbers") or [])]
                except (TypeError, ValueError):
                    continue
                if not eps:
                    continue
                missing_eps = missing_map[sid]
                if set(eps) - missing_eps:
                    continue
                if rec.get("is_batch"):
                    if not allow_batches or set(eps) != missing_eps:
                        continue
                elif len(eps) != 1:
                    continue
                raw = rec.get("raw") if isinstance(rec.get("raw"), dict) else {}
                if not passes_quality_filters(str(rec.get("result_title") or ""), str(raw.get("description") or "")):
                    continue
                if int(rec.get("seeders") or 0) < min_seeders:
                    continue
                if trusted_only and not rec.get("trusted"):
                    continue
                size = int(rec.get("size_bytes") or 0)
                if not size or size < min_size * len(eps) or size > max_size * len(eps):
                    continue
                if sid not in linked_cache:
                    if con is None:
                        con = self._connect()
                    linked_cache[sid] = self._linked_episode_numbers(con, sid)
                if set(eps) & linked_cache[sid]:
                    continue
                if any((sid, ep) in active_eps for ep in eps):
                    continue
                eligible.append((self._auto_approve_score(rec, len(eps)), rec, eps))
        except Exception as e:
            self._log("error", "auto_approve_failed", f"Auto-approval evaluation failed: {e}", detail={"error": str(e)})
            return {**summary, "error": str(e)}
        finally:
            if con is not None:
                con.close()
        eligible.sort(key=lambda item: item[0], reverse=True)
        summary["eligible"] = len(eligible)
        dry_run = bool(settings.get("auto_approve_dry_run", True))
        seen: list[str] = list(state.get("dry_run_seen") or [])
        claimed: set[tuple[int, int]] = set()
        handled = 0
        for score, rec, eps in eligible:
            if handled >= cap:
                break
            sid = int(rec["series_id"])
            if any((sid, ep) in claimed for ep in eps):
                continue
            for ep in eps:
                claimed.add((sid, ep))
            ep_label = rec.get("episode_key") or ",".join(str(e) for e in eps)
            if dry_run:
                if rec["id"] in seen:
                    continue
                handled += 1
                summary["would_approve"] += 1
                seen.append(rec["id"])
                self._log(
                    "info", "auto_approve_would",
                    f"Would auto-approve {rec.get('series_title', '')} [{ep_label}]: {rec.get('result_title', '')}",
                    target=rec["id"],
                    detail={"score": round(score, 1), "seeders": rec.get("seeders"),
                            "trusted": rec.get("trusted"), "size_bytes": rec.get("size_bytes")},
                )
                continue
            try:
                self.approve_review(rec["id"])
            except Exception as e:
                for ep in eps:
                    claimed.discard((sid, ep))
                state["failures"] = int(state.get("failures") or 0) + 1
                self._log("error", "auto_approve_failed",
                          f"Auto-approve failed for {rec.get('series_title', '')} [{ep_label}]: {e}",
                          target=rec["id"], detail={"error": str(e)})
                if state["failures"] >= 3:
                    state["paused"] = True
                    self._log("warn", "auto_approve_paused",
                              "Auto-approval paused after 3 consecutive failures")
                    break
                continue
            handled += 1
            state["failures"] = 0
            state["approved_today"] = int(state.get("approved_today") or 0) + 1
            summary["approved"] += 1
            self.store.audit(
                "media_auto_approved", str(rec.get("series_title") or sid),
                f"review={rec['id']} ep={ep_label} score={score:.1f}",
            )
            self._log(
                "info", "auto_approve_done",
                f"Auto-approved {rec.get('series_title', '')} [{ep_label}]: {rec.get('result_title', '')}",
                target=rec["id"],
                detail={"score": round(score, 1), "seeders": rec.get("seeders"),
                        "trusted": rec.get("trusted"), "size_bytes": rec.get("size_bytes")},
            )
        state["dry_run_seen"] = seen[-500:]
        self.store.set_auto_approve_state(state)
        summary["approved_today"] = int(state.get("approved_today") or 0)
        summary["paused"] = bool(state.get("paused"))
        if summary["approved"] or summary["would_approve"]:
            self._log(
                "info", "auto_approve_summary",
                f"Auto-approval run: approved {summary['approved']}, would-approve {summary['would_approve']} "
                f"({summary['eligible']} eligible, {'dry-run' if dry_run else 'live'})",
            )
        return summary

    # ----- Auto-fix unrecognized files & duplicate cleanup -----
    def _fetch_unrecognized_files(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self._shoko_json_request(
                "GET", f"/File?pageSize=500&page={page}&include_only=Unrecognized"
            ) or {}
            batch = data.get("List") or []
            out.extend(batch)
            total = int(data.get("Total") or len(out))
            if not batch or len(out) >= total:
                break
            page += 1
        return out

    def _shoko_file_details(self, file_id: int, cache: dict[int, dict[str, Any]]) -> dict[str, Any]:
        if file_id in cache:
            return cache[file_id]
        try:
            data = self._shoko_json_request("GET", f"/File/{int(file_id)}") or {}
        except Exception:
            data = {}
        cache[file_id] = data
        return data

    @staticmethod
    def _duration_seconds(details: dict[str, Any]) -> float:
        parts = re.findall(r"[\d.]+", str(details.get("Duration") or ""))
        try:
            if len(parts) >= 3:
                return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
            if len(parts) == 2:
                return float(parts[0]) * 60 + float(parts[1])
        except (TypeError, ValueError):
            pass
        return 0.0

    @staticmethod
    def _has_english_audio(details: dict[str, Any]) -> bool:
        for lang in details.get("AudioLanguages") or []:
            if str(lang).strip().lower() in {"english", "eng", "en"}:
                return True
        return False

    def _quality_score(self, details: dict[str, Any]) -> tuple[float, float, int]:
        res = str(details.get("Resolution") or "").strip().lower()
        rank = float(RESOLUTION_RANK.get(res, 0))
        size = int(details.get("Size") or 0)
        duration = self._duration_seconds(details) or 1.0
        return (rank, size / duration, size)

    def _unrecognized_context(self, con: sqlite3.Connection) -> dict[str, Any]:
        catalog = self._series_catalog(con)
        alias_index: dict[str, set[int]] = collections.defaultdict(set)
        for sid, values in catalog["aliases"].items():
            for value in values:
                n = norm(value)
                if not n:
                    continue
                alias_index[n].add(int(sid))
                alias_index[n.replace(" ", "")].add(int(sid))
        series_episodes: dict[int, dict[tuple[int, int], int]] = collections.defaultdict(dict)
        for sid, eid, number, etype in con.execute(
            "SELECT e.AnimeSeriesID, e.AnimeEpisodeID, ae.EpisodeNumber, ae.EpisodeType "
            "FROM AnimeEpisode e JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID"
        ):
            try:
                series_episodes[int(sid)][(int(etype), int(str(number).split("-")[0]))] = int(eid)
            except (TypeError, ValueError):
                continue
        folder_series: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        subdir_series: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
        for rp, sid in con.execute(
            """SELECT vlp.RelativePath, e.AnimeSeriesID FROM CrossRef_File_Episode c
               JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize
               JOIN VideoLocal_Place vlp ON vlp.VideoID = vl.VideoLocalID
               JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID"""
        ):
            rp = rp or ""
            parts = rp.split("/")
            folder = parts[0] if parts else ""
            subdir = parts[1] if len(parts) > 2 else ""
            folder_series[folder][int(sid)] += 1
            subdir_series[(folder, subdir)][int(sid)] += 1
        episode_linked_files: dict[tuple[int, int], set[int]] = collections.defaultdict(set)
        for sid, num, fid in con.execute(
            """SELECT e.AnimeSeriesID, ae.EpisodeNumber, vl.VideoLocalID
               FROM CrossRef_File_Episode c
               JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize
               JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID
               JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID
               WHERE ae.EpisodeType = 1"""
        ):
            try:
                episode_linked_files[(int(sid), int(str(num).split("-")[0]))].add(int(fid))
            except (TypeError, ValueError):
                continue
        return {
            "catalog": catalog,
            "alias_index": alias_index,
            "series_episodes": series_episodes,
            "folder_series": folder_series,
            "subdir_series": subdir_series,
            "episode_files": self._episode_files(con),
            "episode_linked_files": episode_linked_files,
        }

    def _title_candidates(
        self, title: str, ctx: dict[str, Any], year: int | None = None
    ) -> collections.Counter:
        nb = norm(title)
        if not nb:
            return collections.Counter()
        matched = set(ctx["alias_index"].get(nb, set())) | set(
            ctx["alias_index"].get(nb.replace(" ", ""), set())
        )
        if year is not None and matched:
            year_matches = {sid for sid in matched if ctx["catalog"]["years"].get(sid) == year}
            if year_matches:
                matched = year_matches
        return collections.Counter({sid: 1 for sid in matched})

    def _cleanup_stale_crossrefs(self) -> int:
        """Remove CrossRef_File_Episode rows whose VideoLocal was deleted (API DELETE leaves them)."""
        try:
            con = sqlite3.connect(self.shoko_db, timeout=15)
            try:
                cur = con.cursor()
                cur.execute("PRAGMA busy_timeout=15000")
                cur.execute(
                    "DELETE FROM CrossRef_File_Episode WHERE rowid IN ("
                    "SELECT c.rowid FROM CrossRef_File_Episode c "
                    "LEFT JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize "
                    "WHERE vl.VideoLocalID IS NULL)"
                )
                removed = int(cur.rowcount or 0)
                con.commit()
            finally:
                con.close()
            if removed:
                self._log("info", "stale_crossref_cleaned",
                          f"Removed {removed} stale CrossRef rows after duplicate deletion")
            return removed
        except Exception as e:
            self._log("error", "stale_crossref_cleanup_failed",
                      f"Stale CrossRef cleanup failed: {e}", detail={"error": str(e)})
            return 0

    # ----- Unrecognized file cleanup & manual linking -----
    def unrecognized_files(self) -> dict[str, Any]:
        """List Shoko's unrecognized files with staging/library + exists-on-disk flags."""
        items: list[dict[str, Any]] = []
        total_bytes = 0
        for f in self._fetch_unrecognized_files():
            fid = int(f["ID"])
            locs = f.get("Locations") or []
            rel = (locs[0].get("RelativePath") or "").lstrip("/") if locs else ""
            folder = rel.split("/", 1)[0] if rel else ""
            is_staging = folder.startswith(("_", "!"))
            exists = bool(rel) and (self.library_root / rel).exists()
            size = int(f.get("Size") or 0)
            total_bytes += size
            items.append({
                "id": fid,
                "path": rel,
                "folder": folder,
                "is_staging": is_staging,
                "exists": exists,
                "ignored": bool(f.get("IsIgnored")),
                "size": size,
            })
        return {"total": len(items), "total_bytes": total_bytes, "items": items}

    def unrecognized_ignore(self, file_id: int) -> dict[str, Any]:
        self._shoko_json_request("PUT", f"/File/{file_id}/Ignore?value=true")
        self._log("info", "unrecognized_ignored",
                  f"Ignored unrecognized file #{file_id}", target=str(file_id))
        self.store.audit("media_unrecognized_ignore", str(file_id), "")
        return {"ok": True, "file_id": file_id}

    def unrecognized_purge_missing(self, dry_run: bool = False) -> dict[str, Any]:
        items = [i for i in self.unrecognized_files()["items"] if not i["exists"]]
        summary = {
            "dry_run": bool(dry_run),
            "total": len(items),
            "total_bytes": sum(i["size"] for i in items),
            "items": items,
        }
        if dry_run:
            return summary
        backup = self.backup_shoko_db()
        removed: list[int] = []
        errors: list[dict[str, Any]] = []
        for item in items:
            try:
                self._shoko_json_request(
                    "DELETE", f"/File/{item['id']}?removeFiles=false&removeFolder=false"
                )
                removed.append(item["id"])
            except Exception as e:
                errors.append({"id": item["id"], "error": str(e)})
        self._log(
            "info" if not errors else "error",
            "unrecognized_purge_missing",
            f"Purged {len(removed)} stale unrecognized row(s), {len(errors)} error(s)",
            detail={"backup": str(backup), "removed": removed, "errors": errors},
        )
        self.store.audit(
            "media_unrecognized_purge", "", f"removed={len(removed)} errors={len(errors)}"
        )
        return {**summary, "ok": not errors, "removed": removed, "errors": errors, "backup": str(backup)}

    def unrecognized_link(self, file_id: int, episode_id: int) -> dict[str, Any]:
        self._shoko_json_request("POST", f"/File/{file_id}/Link", {"EpisodeIDs": [int(episode_id)]})
        self._log("info", "unrecognized_linked",
                  f"Linked unrecognized file #{file_id} to episode #{episode_id}",
                  target=str(file_id), detail={"episode_id": episode_id})
        self.store.audit("media_unrecognized_link", str(file_id), f"episode_id={episode_id}")
        return {"ok": True, "file_id": file_id, "episode_id": episode_id}

    def unrecognized_series_search(self, query: str) -> dict[str, Any]:
        needle = (query or "").strip().lower()
        if not needle:
            return {"series": []}
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT s.AnimeSeriesID, s.AniDB_ID,
                       COALESCE((SELECT t.Value FROM Metadata_Title t
                                 WHERE t.EntitySource = 0 AND t.EntityType = 2
                                   AND CAST(t.EntityID AS INTEGER) = s.AniDB_ID
                                   AND t.LanguageCode = 'en' AND t.IsEnabled = 1
                                 ORDER BY t.TitleType, t.Ordering LIMIT 1), a.MainTitle) AS title,
                       a.BeginYear
                FROM AnimeSeries s
                JOIN AniDB_Anime a ON a.AnimeID = s.AniDB_ID
                WHERE lower(a.MainTitle) LIKE ?
                   OR EXISTS (SELECT 1 FROM Metadata_Title t
                              WHERE t.EntitySource = 0 AND t.EntityType = 2
                                AND CAST(t.EntityID AS INTEGER) = s.AniDB_ID
                                AND t.IsEnabled = 1 AND lower(t.Value) LIKE ?)
                ORDER BY title COLLATE NOCASE
                LIMIT 50
                """,
                (f"%{needle}%", f"%{needle}%"),
            ).fetchall()
        finally:
            con.close()
        return {"series": [
            {"series_id": int(r[0]), "anidb_id": int(r[1]), "title": r[2], "year": r[3]}
            for r in rows
        ]}

    def unrecognized_series_episodes(self, series_id: int) -> dict[str, Any]:
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT e.AnimeEpisodeID AS EpisodeID, ae.EpisodeNumber, ae.EpisodeType, ae.AirDate,
                       (SELECT t.Value FROM Metadata_Title t
                        WHERE t.EntitySource = 0 AND t.EntityType = 4
                          AND t.EntityID = CAST(ae.EpisodeID AS TEXT)
                          AND t.LanguageCode = 'en' AND t.IsEnabled = 1
                        ORDER BY t.TitleType, t.Ordering LIMIT 1)
                FROM AnimeSeries s
                JOIN AnimeEpisode e ON e.AnimeSeriesID = s.AnimeSeriesID
                JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID
                WHERE s.AnimeSeriesID = ?
                ORDER BY ae.EpisodeType, ae.EpisodeNumber
                """,
                (series_id,),
            ).fetchall()
        finally:
            con.close()
        return {"series_id": int(series_id), "episodes": [
            {
                "episode_id": int(r[0]),
                "number": int(r[1]),
                "type": int(r[2]),
                "air_date": r[3],
                "title": r[4] or "",
            }
            for r in rows
        ]}

    def auto_fix_status(self) -> dict[str, Any]:
        settings = self.store.get_media_settings()
        state = self.store.get_auto_fix_state()
        return {
            "enabled": bool(settings.get("auto_fix_unrecognized")),
            "dry_run": bool(settings.get("auto_fix_dry_run")),
            "keep_english_audio": bool(settings.get("auto_fix_keep_english_audio")),
            "delete_duplicates": bool(settings.get("auto_fix_delete_duplicates")),
            "ignore_extras": bool(settings.get("auto_fix_ignore_extras")),
            "last_run": state.get("last_run"),
            "last_summary": state.get("last_summary") or {},
            "last_report": state.get("last_report") or None,
        }

    def poll_unrecognized_fixes(
        self,
        force: bool = False,
        *,
        dry_run_override: bool | None = None,
        force_enabled: bool = False,
    ) -> dict[str, Any]:
        """Auto-link safe unrecognized files, ignore extras, and resolve duplicates by audio/quality."""
        settings = self.store.get_media_settings()
        summary: dict[str, Any] = {
            "enabled": bool(settings.get("auto_fix_unrecognized")),
            "dry_run": bool(settings.get("auto_fix_dry_run")),
            "linked": 0,
            "ignored": 0,
            "duplicates_removed": 0,
            "duplicates_flagged": 0,
        }
        if not force_enabled and not settings.get("auto_fix_unrecognized"):
            return summary
        now = time.time()
        if not force and now - self._last_auto_fix_poll < 300:
            return {**summary, "throttled": True}
        self._last_auto_fix_poll = now
        dry_run = (
            bool(settings.get("auto_fix_dry_run"))
            if dry_run_override is None
            else bool(dry_run_override)
        )
        keep_english = bool(settings.get("auto_fix_keep_english_audio"))
        delete_dups = bool(settings.get("auto_fix_delete_duplicates"))
        ignore_extras = bool(settings.get("auto_fix_ignore_extras"))
        try:
            con = self._connect()
            try:
                ctx = self._unrecognized_context(con)
            finally:
                con.close()
            unrecognized = self._fetch_unrecognized_files()
        except Exception as e:
            self._log("error", "auto_fix_failed", f"Auto-fix unrecognized failed: {e}", detail={"error": str(e)})
            self.store.set_auto_fix_state({"last_run": now, "last_summary": {**summary, "error": str(e)}})
            return {**summary, "error": str(e)}

        proposals: list[dict[str, Any]] = []
        extras: list[dict[str, Any]] = []
        for f in unrecognized:
            try:
                fid = int(f["ID"])
            except (TypeError, ValueError):
                continue
            locs = f.get("Locations") or []
            if not locs:
                continue
            locs_sorted = sorted(
                locs,
                key=lambda x: (
                    not x.get("IsAccessible", True),
                    x.get("IsSymbolicLink", False),
                    x.get("ID", 0),
                ),
            )
            rp = (locs_sorted[0].get("RelativePath") or "").lstrip("/")
            if not rp:
                continue
            parts = rp.split("/")
            folder = parts[0] if parts else ""
            if folder.startswith(("_", "!", ".")):
                continue
            filename = parts[-1]
            subdir = parts[1] if len(parts) > 2 else ""
            cand: collections.Counter = collections.Counter()
            if len(parts) == 1:
                cand = self._title_candidates(extract_title_from_filename(filename), ctx)
            else:
                subcand = collections.Counter(ctx["subdir_series"].get((folder, subdir), {}))
                foldercand = collections.Counter(ctx["folder_series"].get(folder, {}))
                fm = re.match(r"^(.*?)\s*\((\d{4})\)\s*$", folder)
                fbase, fyear = (fm.group(1), int(fm.group(2))) if fm else (folder, None)
                fbase = re.sub(r"^\[[^\]]*\]\s*", "", fbase).strip()
                titlecand = self._title_candidates(fbase, ctx, fyear)
                is_season_subdir = bool(SEASON_RE.match(subdir))
                if subcand:
                    cand = subcand
                elif is_season_subdir:
                    cand = titlecand if titlecand else foldercand
                else:
                    cand = foldercand if foldercand else titlecand
            if not cand:
                if ignore_extras and EXTRAS_RE.search(filename):
                    extras.append({"file_id": fid, "path": rp})
                continue
            etype, key, number = parse_episode(filename)
            if etype is None or number is None:
                if ignore_extras and EXTRAS_RE.search(filename):
                    extras.append({"file_id": fid, "path": rp})
                continue
            matches: list[tuple[int, int]] = []
            for sid, _count in cand.most_common():
                ep_id = ctx["series_episodes"].get(sid, {}).get((etype, number))
                if ep_id is not None:
                    matches.append((sid, ep_id))
            if len(matches) > 1:
                ordered = [sid for sid, _ in cand.most_common()]
                top_sid = ordered[0]
                top = [m for m in matches if m[0] == top_sid]
                if len(top) == 1:
                    matches = top
            if len(matches) != 1:
                continue
            sid, ep_id = matches[0]
            if ctx["episode_files"].get(ep_id):
                continue  # duplicate of an already-linked episode: duplicates() cleanup handles it
            proposals.append(
                {
                    "file_id": fid,
                    "path": rp,
                    "series_id": sid,
                    "series_title": ctx["catalog"]["titles"].get(sid, ""),
                    "episode_id": ep_id,
                    "key": key,
                    "etype": etype,
                }
            )

        try:
            dup_rows = self.duplicates().get("duplicates") or []
        except Exception:
            dup_rows = []
        groups: dict[tuple[int, int], dict[str, Any]] = {}
        for row in dup_rows:
            try:
                sid = int(row.get("series_id"))
                num = int(row.get("episode_number") or 0)
            except (TypeError, ValueError):
                continue
            if not sid or not num:
                continue
            key = (sid, num)
            g = groups.setdefault(
                key, {"series_title": str(row.get("series_title") or ""), "files": {}}
            )
            g["files"][int(row["file_id"])] = str(row.get("path") or "").lstrip("/")
            for ef in row.get("existing_files") or []:
                try:
                    g["files"][int(ef["file_id"])] = str(ef.get("path") or "").lstrip("/")
                except (KeyError, TypeError, ValueError):
                    continue
        detail_cache: dict[int, dict[str, Any]] = {}
        dup_groups: list[dict[str, Any]] = []
        dup_flagged: list[str] = []
        for (sid, num), g in sorted(groups.items()):
            files = {
                fid: path
                for fid, path in g["files"].items()
                if path
                and not path.startswith(("_downloads/", "_staging/", "!ShokoRelayVFS/", "!ShokoRelayVFS"))
            }
            if len(files) < 2:
                continue
            path_episode_keys = set()
            for _fid, _path in files.items():
                _etype, _key, _number = parse_episode(_path.rsplit("/", 1)[-1])
                if _key:
                    path_episode_keys.add(_key)
            if len(path_episode_keys) > 1:
                dup_flagged.append(
                    f"{g['series_title']} ep {num}: path episode numbers disagree "
                    f"({', '.join(sorted(path_episode_keys))}); kept both"
                )
                summary["duplicates_flagged"] += 1
                self._log(
                    "warn",
                    "auto_fix_duplicate_flagged",
                    f"Duplicate kept (ambiguous numbering) for {g['series_title']} ep {num}: "
                    f"{', '.join(sorted(path_episode_keys))}",
                )
                continue
            entries = []
            for fid, path in files.items():
                details = self._shoko_file_details(fid, detail_cache)
                entries.append(
                    {
                        "file_id": fid,
                        "path": path,
                        "english": self._has_english_audio(details),
                        "quality": self._quality_score(details),
                    }
                )
            pool = entries
            losers: list[dict[str, Any]] = []
            if keep_english:
                english_entries = [e for e in entries if e["english"]]
                if not english_entries:
                    dup_flagged.append(f"{g['series_title']} ep {num}: no English audio")
                    continue
                losers.extend(
                    {**e, "reason": "no_english_audio"} for e in entries if not e["english"]
                )
                pool = english_entries
            pool.sort(key=lambda e: e["quality"], reverse=True)
            if len(pool) >= 2 and pool[0]["quality"] == pool[1]["quality"]:
                dup_flagged.append(f"{g['series_title']} ep {num}: equal quality, kept both")
                loser_pool: list[dict[str, Any]] = []
                keeper = None
            else:
                keeper = pool[0]
                loser_pool = [{**e, "reason": "lower_quality"} for e in pool[1:]]
            if loser_pool:
                losers.extend(loser_pool)
            if not losers:
                continue
            if keeper is None:
                # Tie among English copies: only remove the non-English copies.
                losers = [l for l in losers if l.get("reason") == "no_english_audio"]
                if not losers:
                    continue
                dup_groups.append(
                    {
                        "series_title": g["series_title"],
                        "series_id": sid,
                        "episode_number": num,
                        "episode_id": None,
                        "keeper": None,
                        "keeper_linked": True,
                        "losers": losers,
                    }
                )
                continue
            linked_fids = ctx["episode_linked_files"].get((sid, num), set())
            episode_id = ctx["series_episodes"].get(sid, {}).get((1, num))
            if keeper["file_id"] not in linked_fids and not episode_id:
                dup_flagged.append(
                    f"{g['series_title']} ep {num}: winner unlinked and episode id unknown"
                )
                continue
            dup_groups.append(
                {
                    "series_title": g["series_title"],
                    "series_id": sid,
                    "episode_number": num,
                    "episode_id": episode_id,
                    "keeper": keeper,
                    "keeper_linked": keeper["file_id"] in linked_fids,
                    "losers": losers,
                }
            )

        writes = bool(proposals or extras or dup_groups)
        backed_up = False
        if writes and not dry_run:
            try:
                backup = self.backup_shoko_db()
                backed_up = True
                self._log("info", "auto_fix_backup", f"Backed up Shoko DB before auto-fix: {backup.name}")
            except Exception as e:
                self._log("error", "auto_fix_backup_failed",
                          f"Shoko DB backup failed; aborting auto-fix: {e}", detail={"error": str(e)})
                return {**summary, "error": "backup failed"}
        for ex in extras:
            if dry_run:
                summary["ignored"] += 1
                self._log("info", "auto_fix_would_ignore",
                          f"Would ignore extra/unmatched file: {ex['path']}", target=str(ex["file_id"]))
                continue
            try:
                self._shoko_json_request("PUT", f"/File/{ex['file_id']}/Ignore?value=true")
                summary["ignored"] += 1
                self._log("info", "auto_fix_extra_ignored",
                          f"Ignored extra/unmatched file: {ex['path']}", target=str(ex["file_id"]))
            except Exception as e:
                self._log("error", "auto_fix_ignore_failed",
                          f"Ignore failed for {ex['path']}: {e}", target=str(ex["file_id"]))
        for p in proposals:
            if dry_run:
                summary["linked"] += 1
                self._log("info", "auto_fix_would_link",
                          f"Would link {p['series_title']} [{p['key']}]: {p['path']}",
                          target=str(p["file_id"]), detail={"episode_id": p["episode_id"]})
                continue
            try:
                self._shoko_json_request(
                    "POST", f"/File/{p['file_id']}/Link", {"EpisodeIDs": [p["episode_id"]]}
                )
                summary["linked"] += 1
                self._log(
                    "info", "auto_fix_linked",
                    f"Auto-linked {p['series_title']} [{p['key']}]: {p['path']}",
                    target=str(p["file_id"]),
                    detail={"episode_id": p["episode_id"], "series_id": p["series_id"]},
                )
                self.store.audit("media_auto_link", p["series_title"], f"file={p['file_id']} ep={p['key']}")
            except Exception as e:
                self._log("error", "auto_fix_link_failed",
                          f"Auto-link failed for {p['path']}: {e}", target=str(p["file_id"]))
        library_resolved = None
        try:
            library_resolved = self.library_root.resolve()
        except OSError:
            pass
        for group in dup_groups:
            keeper = group.get("keeper")
            losers = group.get("losers") or []
            if dry_run:
                if keeper is not None and not group.get("keeper_linked"):
                    summary["linked"] += 1
                    self._log(
                        "info", "auto_fix_would_link_keeper",
                        f"Would link winning copy before removing duplicates: {keeper['path']}",
                        target=str(keeper["file_id"]), detail={"episode_id": group.get("episode_id")},
                    )
                for loser in losers:
                    summary["duplicates_removed"] += 1
                    self._log(
                        "info", "auto_fix_would_remove_duplicate",
                        f"Would remove duplicate ({loser['reason']}) of {group['series_title']}: {loser['path']}",
                        target=str(loser["file_id"]),
                    )
                continue
            if not delete_dups:
                for loser in losers:
                    summary["duplicates_flagged"] += 1
                    self._log(
                        "info", "auto_fix_duplicate_flagged",
                        f"Duplicate kept ({loser['reason']}): {loser['path']}",
                        target=str(loser["file_id"]),
                    )
                continue
            if keeper is not None and not group.get("keeper_linked"):
                ep_id = group.get("episode_id")
                if not ep_id:
                    continue
                try:
                    self._shoko_json_request(
                        "POST", f"/File/{keeper['file_id']}/Link", {"EpisodeIDs": [int(ep_id)]}
                    )
                    summary["linked"] += 1
                    self._log(
                        "info", "auto_fix_keeper_linked",
                        f"Linked winning copy {group['series_title']} ep {group['episode_number']}: {keeper['path']}",
                        target=str(keeper["file_id"]), detail={"episode_id": ep_id},
                    )
                    self.store.audit(
                        "media_auto_link", group["series_title"],
                        f"file={keeper['file_id']} ep={group['episode_number']} (duplicate winner)",
                    )
                except Exception as e:
                    self._log(
                        "error", "auto_fix_keeper_link_failed",
                        f"Not removing duplicates because linking winner failed for {keeper['path']}: {e}",
                        target=str(keeper["file_id"]),
                    )
                    continue
            for loser in losers:
                fid = loser["file_id"]
                path = loser["path"]
                reason = loser["reason"]
                try:
                    self._shoko_json_request("DELETE", f"/File/{fid}")
                except Exception as e:
                    self._log("error", "auto_fix_delete_failed",
                              f"Failed removing duplicate record {fid}: {e}", target=str(fid))
                    continue
                try:
                    target = self.library_root / path
                    if (
                        library_resolved is not None
                        and str(target.resolve()).startswith(str(library_resolved) + os.sep)
                        and target.is_file()
                    ):
                        target.unlink(missing_ok=True)
                        for parent in (target.parent, target.parent.parent):
                            try:
                                parent.rmdir()
                            except OSError:
                                break
                except OSError as e:
                    self._log("error", "auto_fix_delete_file_failed",
                              f"Removed Shoko record but file delete failed for {path}: {e}", target=str(fid))
                summary["duplicates_removed"] += 1
                self._log("info", "auto_fix_duplicate_removed",
                          f"Removed duplicate ({reason}): {path}", target=str(fid))
                self.store.audit("media_duplicate_auto_removed", path, f"file={fid} reason={reason}")

        if summary["duplicates_removed"] and not dry_run:
            self._cleanup_stale_crossrefs()
        if (
            summary["linked"]
            or summary["ignored"]
            or summary["duplicates_removed"]
            or summary["duplicates_flagged"]
        ):
            self._log(
                "info", "auto_fix_summary",
                f"Auto-fix: linked {summary['linked']}, ignored {summary['ignored']}, "
                f"duplicates removed {summary['duplicates_removed']}, flagged {summary['duplicates_flagged']}"
                + (" (dry-run)" if dry_run else ""),
                detail={
                    **summary,
                    "dry_run": dry_run,
                    "backed_up": backed_up,
                    "duplicate_flagged_samples": dup_flagged[:20],
                },
            )
        if not dry_run:
            self.store.set_auto_fix_state({"last_run": now, "last_summary": summary})
        return summary

    def fix_everything(self, dry_run: bool = True) -> dict[str, Any]:
        """Run the full unrecognized-file cleanup pipeline with a preview mode.

        Order: purge rows whose files are gone -> ignore staging files -> normal safe auto-fix
        (library links, extras, duplicate cleanup). Returns structured notes for the UI report.
        """
        started_at = time.time()
        settings = self.store.get_media_settings()
        items = self.unrecognized_files().get("items") or []
        missing = [i for i in items if not i.get("exists")]
        staging = [i for i in items if i.get("is_staging") and i.get("exists")]

        # Capture the existing auto-fix's dry-run decisions without writing log noise.
        preview_notes: list[dict[str, Any]] = []

        def _capture(level: str, action: str, message: str, target: str = "", detail: Any = None) -> None:
            preview_notes.append({
                "level": level,
                "action": action,
                "message": message,
                "target": target,
            })

        original_log = self._log
        self._log = _capture  # type: ignore[method-assign]
        try:
            preview = self.poll_unrecognized_fixes(
                force=True, dry_run_override=True, force_enabled=True
            )
        finally:
            self._log = original_log  # type: ignore[method-assign]

        ignored_extras_preview = int(preview.get("ignored", 0) or 0)
        summary: dict[str, Any] = {
            "enabled": bool(settings.get("auto_fix_unrecognized")),
            "dry_run": bool(dry_run),
            "purged_missing": len(missing),
            "ignored_staging": len(staging),
            "ignored_extras": ignored_extras_preview,
            "ignored": ignored_extras_preview + len(staging),
            "linked": int(preview.get("linked", 0) or 0),
            "duplicates_removed": int(preview.get("duplicates_removed", 0) or 0),
            "duplicates_flagged": int(preview.get("duplicates_flagged", 0) or 0),
            "purge_errors": 0,
            "staging_ignore_errors": 0,
        }
        preview_report_notes: list[dict[str, Any]] = []
        if missing:
            preview_report_notes.append({
                "level": "info",
                "action": "would_purge_missing",
                "message": f"Purge {len(missing)} stale row(s) whose file is missing from disk",
            })
        if staging:
            preview_report_notes.append({
                "level": "info",
                "action": "would_ignore_staging",
                "message": f"Ignore {len(staging)} staging file(s)",
            })
        for note in preview_notes:
            if note["action"].startswith(("auto_fix_would_", "auto_fix_duplicate_flagged")):
                preview_report_notes.append(note)

        if dry_run:
            report = {
                "run_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "dry_run": True,
                "summary": summary,
                "notes": preview_report_notes,
                "issue_count": sum(1 for n in preview_report_notes if n.get("level") == "error"),
            }
            return {"dry_run": True, "summary": summary, "notes": preview_report_notes, "report": report}

        # Apply: purge stale rows, ignore staging files, then run the normal auto-fix.
        purge = self.unrecognized_purge_missing(dry_run=False)
        purged = len(purge.get("removed", []))
        purge_errors = purge.get("errors", []) or []

        ignored_staging = 0
        staging_errors: list[dict[str, Any]] = []
        for item in staging:
            try:
                self._shoko_json_request("PUT", f"/File/{item['id']}/Ignore?value=true")
                ignored_staging += 1
            except Exception as e:
                staging_errors.append({"id": item["id"], "path": item["path"], "error": str(e)})
        self._log(
            "info" if not staging_errors else "warn",
            "fix_everything_ignored_staging",
            f"Ignored {ignored_staging} staging file(s), {len(staging_errors)} error(s)",
            detail={"ignored": ignored_staging, "errors": staging_errors[:20]},
        )

        fix = self.poll_unrecognized_fixes(force=True, force_enabled=True)

        summary.update({
            "dry_run": False,
            "purged_missing": purged,
            "ignored_staging": ignored_staging,
            "ignored_extras": int(fix.get("ignored", 0) or 0),
            "ignored": int(fix.get("ignored", 0) or 0) + ignored_staging,
            "linked": int(fix.get("linked", 0) or 0),
            "duplicates_removed": int(fix.get("duplicates_removed", 0) or 0),
            "duplicates_flagged": int(fix.get("duplicates_flagged", 0) or 0),
            "purge_errors": len(purge_errors),
            "staging_ignore_errors": len(staging_errors),
        })
        pre_summary_logs = [
            log for log in self.store.list_media_logs(limit=2000)
            if float(log.get("ts") or 0) >= started_at
            and str(log.get("action") or "").startswith(
                ("auto_fix_", "fix_everything_", "unrecognized_purge")
            )
            and str(log.get("action") or "") != "fix_everything_summary"
        ]
        total_errors = sum(1 for n in pre_summary_logs if n.get("level") == "error")
        self._log(
            "info" if total_errors == 0 else "warn",
            "fix_everything_summary",
            f"Fix everything: purged {purged} stale, ignored {ignored_staging} staging, "
            f"linked {summary['linked']}, removed {summary['duplicates_removed']} duplicates, "
            f"flagged {summary['duplicates_flagged']}, errors {total_errors}",
            detail={
                "purged_missing": purged,
                "ignored_staging": ignored_staging,
                "linked": summary["linked"],
                "duplicates_removed": summary["duplicates_removed"],
                "duplicates_flagged": summary["duplicates_flagged"],
                "purge_errors": purge_errors[:20],
                "staging_ignore_errors": staging_errors[:20],
            },
        )
        run_logs = [
            log for log in reversed(self.store.list_media_logs(limit=2000))
            if float(log.get("ts") or 0) >= started_at
            and str(log.get("action") or "").startswith(
                ("auto_fix_", "fix_everything_", "unrecognized_purge")
            )
        ]
        notes = [
            {
                "ts": log.get("ts"),
                "level": log.get("level"),
                "action": log.get("action"),
                "target": log.get("target") or "",
                "message": log.get("message") or "",
                "detail": log.get("detail"),
            }
            for log in run_logs
        ]
        issue_count = sum(1 for n in notes if n.get("level") == "error")
        report = {
            "run_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "dry_run": False,
            "summary": summary,
            "notes": notes,
            "issue_count": issue_count,
        }
        self.store.set_auto_fix_state({
            "last_run": started_at,
            "last_summary": summary,
            "last_report": report,
        })
        return {"dry_run": False, "summary": summary, "notes": notes, "report": report}

    # ----- Desktop qBittorrent completed-folder import -----
    def _desktop_catalog(self, con: sqlite3.Connection) -> dict[str, Any]:
        catalog = self._series_catalog(con)
        norm_aliases: dict[int, set[str]] = collections.defaultdict(set)
        for sid, vals in catalog["aliases"].items():
            for value in vals:
                n = norm(value)
                if len(n) >= 5:
                    norm_aliases[sid].add(n)
        episodes: dict[tuple[int, int, int], int] = {}
        for sid, eid, number, etype in con.execute(
            "SELECT e.AnimeSeriesID, e.AnimeEpisodeID, ae.EpisodeNumber, ae.EpisodeType "
            "FROM AnimeEpisode e JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID"
        ):
            try:
                episodes[(int(sid), int(etype), int(str(number).split("-")[0]))] = int(eid)
            except Exception:
                continue
        linked_episodes: set[int] = {
            int(r[0])
            for r in con.execute(
                "SELECT DISTINCT e.AnimeEpisodeID FROM CrossRef_File_Episode c "
                "JOIN AnimeEpisode e ON e.AniDB_EpisodeID = c.EpisodeID "
                "WHERE c.Hash IS NOT NULL AND c.Hash != ''"
            )
        }
        aid_to_sid = {int(aid): int(sid) for aid, sid in catalog["by_anidb"].items()}
        sid_to_aid = {sid: aid for aid, sid in aid_to_sid.items()}
        normal_counts: collections.Counter = collections.Counter()
        for sid, etype, _num in episodes:
            if etype == 1:
                normal_counts[sid] += 1
        prequel_rows = con.execute(
            """SELECT AnimeID, RelatedAnimeID, lower(RelationType) FROM AniDB_Anime_Relation
               WHERE lower(RelationType) IN ('prequel', 'sequel')"""
        ).fetchall()
        prequels: dict[int, list[int]] = collections.defaultdict(list)
        for aid, related_aid, rtype in prequel_rows:
            aid_i, rel_i = int(aid), int(related_aid)
            if rtype == "prequel":
                prequels[aid_i].append(rel_i)
            else:
                prequels[rel_i].append(aid_i)
        offsets: dict[int, int] = {}

        def _offset(sid: int, seen: set[int]) -> int:
            if sid in offsets:
                return offsets[sid]
            if sid in seen:
                return 0
            aid = sid_to_aid.get(sid)
            if not aid:
                offsets[sid] = 0
                return 0
            base = self._base_title(catalog["titles"].get(sid, ""))
            for paid in prequels.get(aid, []):
                psid = aid_to_sid.get(paid)
                if not psid or psid == sid:
                    continue
                if base and self._base_title(catalog["titles"].get(psid, "")) != base:
                    continue
                offsets[sid] = _offset(psid, seen | {sid}) + normal_counts.get(psid, 0)
                return offsets[sid]
            offsets[sid] = 0
            return 0

        for sid in catalog["titles"]:
            _offset(sid, set())
        seasons = {
            sid: self._title_season(title)
            for sid, title in catalog["titles"].items()
        }
        return {
            "catalog": catalog,
            "norm_aliases": norm_aliases,
            "episodes": episodes,
            "linked_episodes": linked_episodes,
            "offsets": offsets,
            "seasons": seasons,
        }

    def _match_desktop_file(
        self, src: Path, base: Path, cat: dict[str, Any]
    ) -> tuple[int, int, int, int, str, bool, int] | None:
        etype, key, num = parse_episode(src.name)
        if etype is None or num is None:
            return None
        rel = src.relative_to(base).as_posix()
        text = norm(rel)
        text_variants = {text, re.sub(r"\bs(\d{1,2})\b", r"season \1", text)}
        sm = re.search(r"(?i)S(\d{1,2})E\d+", src.name)
        season = int(sm.group(1)) if sm else 1
        catalog = cat["catalog"]
        candidates: dict[int, tuple[int, int, int, int, bool, int]] = {}
        for sid, aliases in cat["norm_aliases"].items():
            best = max(
                (len(a) for a in aliases if any(a in variant for variant in text_variants)),
                default=0,
            )
            if not best:
                continue
            ep_id = cat["episodes"].get((sid, etype, num))
            local_num = num
            used_offset = False
            if ep_id is None and etype == 1:
                offset = int(cat["offsets"].get(sid, 0) or 0)
                if offset and num > offset:
                    local_num = num - offset
                    ep_id = cat["episodes"].get((sid, etype, local_num))
                    if ep_id is not None:
                        used_offset = True
            if ep_id is None:
                continue
            score = 0
            if etype == 1:
                title = catalog["titles"].get(sid, "")
                if re.search(rf"(?i)season\s*{season}\b", title):
                    score += 4
                elif season > 1 and re.search(r"(?i)season\s*[1-9]\b", title):
                    score -= 3
                if season == 1 and re.search(r"(?i)season\s*[2-9]\b", title):
                    score -= 3
            series_season = int(cat["seasons"].get(sid) or season or 1)
            candidates[sid] = (score, best, ep_id, local_num, used_offset, series_season)
        if not candidates:
            return None
        ordered = sorted(
            ((score, best, sid) for sid, (score, best, *_rest) in candidates.items()),
            reverse=True,
        )
        if len(ordered) > 1 and ordered[0][:2] == ordered[1][:2]:
            return None
        _score, _best, sid = ordered[0]
        _score, _best, ep_id, local_num, used_offset, series_season = candidates[sid]
        return sid, etype, local_num, ep_id, key, used_offset, series_season

    def import_desktop_completed(self, dry_run: bool = False) -> dict[str, Any]:
        base = self.desktop_downloads_dir
        if not base.is_dir():
            return {
                "ok": False,
                "error": f"Desktop completed folder not found: {base}",
                "moved": [],
                "duplicates": [],
                "unmatched": [],
                "errors": [],
            }
        con = self._connect()
        try:
            cat = self._desktop_catalog(con)
            targets: dict[int, dict[str, str]] = {}
            moved: list[dict[str, str]] = []
            duplicates: list[str] = []
            unmatched: list[str] = []
            errors: list[str] = []
            now = time.time()
            files = sorted(
                p
                for p in base.rglob("*")
                if p.is_file()
                and p.suffix.lower() in VIDEO_EXTS
                and not any(part.startswith(".") for part in p.relative_to(base).parts)
            )
            for src in files:
                try:
                    st = src.stat()
                except OSError:
                    continue
                # Let qBittorrent finish moving/finalizing a recently completed file.
                if now - st.st_mtime < 10:
                    continue
                rel = src.relative_to(base).as_posix()
                match = self._match_desktop_file(src, base, cat)
                if not match:
                    unmatched.append(rel)
                    continue
                sid, etype, num, ep_id, _key, used_offset, series_season = match
                if ep_id in cat["linked_episodes"]:
                    duplicates.append(rel)
                    continue
                if sid not in targets:
                    targets[sid] = self._series_target(con, sid, cat["catalog"])
                target = targets[sid]
                folder = target["folder"]
                subdir = "Specials" if etype == 2 else target["subdir"]
                dest_dir = self.ugreen_anime_root / folder / subdir
                dest_name = src.name
                if used_offset:
                    renamed = re.sub(
                        r"\s-\s\d{1,4}(?:v\d+)?",
                        f" - S{series_season:02d}E{num:02d}",
                        src.name,
                        count=1,
                    )
                    if renamed != src.name:
                        dest_name = renamed
                dest = dest_dir / dest_name
                if dest.exists():
                    try:
                        if dest.stat().st_size == st.st_size:
                            duplicates.append(rel)
                            continue
                    except OSError:
                        pass
                    errors.append(f"destination exists: {dest}")
                    continue
                if dry_run:
                    moved.append({"src": str(src), "dest": str(dest)})
                    continue
                try:
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dest))
                except Exception as e:
                    errors.append(f"{rel}: {e}")
                    continue
                # Mark the episode as now linked so multiple files for the same
                # episode in the same completed batch don't both get moved.
                cat["linked_episodes"].add(ep_id)
                self._queue_autolink(
                    f"{folder}/{subdir}/{dest_name}",
                    ep_id,
                    cat["catalog"]["titles"].get(sid, ""),
                )
                moved.append({"src": str(src), "dest": str(dest)})

            if not dry_run and moved:
                # Remove now-empty torrent folders, leaving the completed root.
                for root, dirs, _files in os.walk(base, topdown=False):
                    root_p = Path(root)
                    if root_p == base:
                        continue
                    try:
                        root_p.rmdir()
                    except OSError:
                        pass
        finally:
            con.close()

        new_skips: list[str] = []
        current_skips = set(duplicates) | set(unmatched)
        self._desktop_logged_skips &= current_skips
        for item in sorted(current_skips):
            if item not in self._desktop_logged_skips:
                new_skips.append(item)
                self._desktop_logged_skips.add(item)
        if moved or new_skips or errors:
            self._log(
                "info" if not errors else "error",
                "desktop_import",
                f"Desktop completed scan: moved {len(moved)}, skipped {len(duplicates)} duplicate(s), "
                f"{len(unmatched)} unmatched, {len(errors)} error(s)",
                detail={
                    "dry_run": dry_run,
                    "moved": moved,
                    "duplicates": duplicates,
                    "unmatched": unmatched,
                    "errors": errors,
                },
            )
        for err in errors:
            self._log("error", "desktop_import_error", err)
        if not dry_run and moved:
            self.request_shoko_scan(
                "desktop qBittorrent completed import",
                {"moved": len(moved), "destinations": [m["dest"] for m in moved[:10]]},
            )
        return {
            "ok": True,
            "dry_run": dry_run,
            "moved": moved,
            "duplicates": duplicates,
            "unmatched": unmatched,
            "errors": errors,
        }

    def _torrent_video_paths(self, qb: Any, info_hash: str) -> list[Path]:
        files = qb.torrent_files(info_hash)
        out: list[Path] = []
        seen: set[Path] = set()
        for f in files or []:
            if not isinstance(f, dict):
                continue
            name = str(f.get("name") or "")
            if Path(name).suffix.lower() not in VIDEO_EXTS:
                continue
            p = self.staging_dir / name.lstrip("/")
            if not p.is_file():
                candidates = list(self.staging_dir.rglob(Path(name).name))
                if not candidates:
                    continue
                p = candidates[0]
            if p in seen:
                continue
            seen.add(p)
            out.append(p)
        return out

    def poll_qb_completions(self, force: bool = False) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "checked": 0,
            "imported": 0,
            "imported_torrents": 0,
            "unmatched": 0,
            "duplicates": 0,
            "no_video": 0,
            "arr_handled": 0,
            "errors": 0,
        }
        settings = self.store.get_media_settings()
        if not settings.get("qb_auto_import"):
            return {**summary, "disabled": True}
        now = time.time()
        if not force and now - self._last_qb_poll < 15:
            return {**summary, "throttled": True}
        self._last_qb_poll = now
        try:
            qb = self._qb()
            torrents = qb.torrents_info()
        except Exception as e:
            return {**summary, "error": str(e)}
        review_hashes: set[str] = set()
        for rec in self.store.list_media_reviews(status=None, limit=500):
            for key in (rec.get("qb_hash"), rec.get("info_hash")):
                if key:
                    review_hashes.add(str(key).lower())
        inactive_states = {
            "error", "missingFiles", "moving",
            "metaDL", "downloading", "stalledDL", "pausedDL", "queuedDL", "checkingDL", "forcedDL",
        }
        cat: dict[str, Any] | None = None
        con: sqlite3.Connection | None = None
        try:
            for info in torrents:
                if not isinstance(info, dict):
                    continue
                qb_hash = str(info.get("hash") or info.get("infohash") or "").lower()
                if not qb_hash:
                    continue
                progress = float(info.get("progress") or 0)
                state = str(info.get("state") or "")
                if progress < 0.999 or state in inactive_states:
                    continue
                if qb_hash in review_hashes:
                    continue
                if self.store.get_media_qb_event("nas", qb_hash):
                    continue
                name = str(info.get("name") or qb_hash)
                category = str(info.get("category") or "").lower()
                summary["checked"] += 1
                paths = self._torrent_video_paths(qb, qb_hash)
                if not paths:
                    # *arr Completed Download Handling already moved/renamed these files
                    # out of the torrent folder, so an empty content path is expected.
                    if category in {"sonarr", "tv-sonarr", "radarr", "lidarr"}:
                        summary["arr_handled"] = summary.get("arr_handled", 0) + 1
                        self.store.record_media_qb_event(
                            "nas", qb_hash, name, "arr_handled",
                            {"state": state, "category": category},
                        )
                        continue
                    summary["no_video"] += 1
                    self.store.record_media_qb_event(
                        "nas", qb_hash, name, "no_video", {"state": state}
                    )
                    self._log(
                        "info", "qb_unmatched",
                        f"No video files found for completed torrent: {name}",
                        target=qb_hash, detail={"state": state},
                    )
                    continue
                if cat is None:
                    con = self._connect()
                    cat = self._desktop_catalog(con)
                catalog = cat["catalog"]
                targets: dict[int, dict[str, str]] = {}
                imported: list[dict[str, str]] = []
                duplicates: list[str] = []
                unmatched: list[str] = []
                errors: list[str] = []
                for src in paths:
                    try:
                        rel = src.relative_to(self.staging_dir).as_posix()
                    except ValueError:
                        rel = src.name
                    match = self._match_desktop_file(src, self.staging_dir, cat)
                    if not match:
                        unmatched.append(rel)
                        continue
                    sid, etype, num, ep_id, _key, used_offset, series_season = match
                    if ep_id in cat["linked_episodes"]:
                        duplicates.append(rel)
                        continue
                    if sid not in targets:
                        targets[sid] = self._series_target(con, sid, catalog)
                    target = targets[sid]
                    folder = target["folder"]
                    subdir = "Specials" if etype == 2 else target["subdir"]
                    dest_dir = self.library_root / folder / subdir
                    dest_name = src.name
                    if used_offset:
                        renamed = re.sub(
                            r"\s-\s\d{1,4}(?:v\d+)?",
                            f" - S{series_season:02d}E{num:02d}",
                            src.name,
                            count=1,
                        )
                        if renamed != src.name:
                            dest_name = renamed
                    dest = dest_dir / dest_name
                    if dest.exists():
                        try:
                            if dest.stat().st_size == src.stat().st_size:
                                duplicates.append(rel)
                                continue
                        except OSError:
                            pass
                        errors.append(f"destination exists: {dest}")
                        continue
                    try:
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        try:
                            os.link(src, dest)
                        except OSError:
                            shutil.copy2(src, dest)
                    except Exception as e:
                        errors.append(f"{rel}: {e}")
                        continue
                    cat["linked_episodes"].add(ep_id)
                    self._queue_autolink(
                        f"{folder}/{subdir}/{dest_name}",
                        ep_id,
                        catalog["titles"].get(sid, ""),
                    )
                    imported.append({"src": str(src), "dest": str(dest)})
                status = (
                    "imported" if imported
                    else "unmatched" if unmatched
                    else "duplicate" if duplicates
                    else "error"
                )
                if imported:
                    summary["imported"] += len(imported)
                    summary["imported_torrents"] += 1
                elif unmatched:
                    summary["unmatched"] += 1
                elif duplicates:
                    summary["duplicates"] += 1
                else:
                    summary["errors"] += 1
                self.store.record_media_qb_event(
                    "nas", qb_hash, name, status,
                    {
                        "state": state,
                        "imported": len(imported),
                        "duplicates": duplicates[:50],
                        "unmatched": unmatched[:50],
                        "errors": errors[:20],
                    },
                )
                if imported:
                    self._log(
                        "info", "qb_import",
                        f"qBittorrent completion imported {len(imported)} file(s) from {name}",
                        target=qb_hash,
                        detail={
                            "imported": imported[:50],
                            "duplicates": duplicates[:50],
                            "unmatched": unmatched[:50],
                            "errors": errors[:20],
                        },
                    )
                    self.store.audit(
                        "media_qb_imported", name, f"hash={qb_hash} files={len(imported)}"
                    )
                    self.request_shoko_scan(
                        f"qBittorrent completion: {name}",
                        {"hash": qb_hash, "files": len(imported)},
                    )
                elif unmatched:
                    self._log(
                        "info", "qb_unmatched",
                        f"qBittorrent completion has no matching Shoko episode for {len(unmatched)} file(s): {name}",
                        target=qb_hash, detail={"unmatched": unmatched[:50], "errors": errors[:20]},
                    )
                elif errors:
                    self._log(
                        "error", "qb_import_error",
                        f"qBittorrent completion import failed for {name}: {'; '.join(errors[:2])}",
                        target=qb_hash, detail={"errors": errors[:20]},
                    )
        finally:
            if con is not None:
                con.close()
        return summary

    def search_missing_now(self, limit: int = 50) -> dict[str, Any]:
        """Immediately search Nyaa for all completed series that still have gaps."""
        settings = self.store.get_media_settings()
        try:
            missing = self.missing(include_specials=False)
        except Exception as e:
            return {
                "searched": 0, "added": 0, "candidates": 0, "series": [],
                "errors": [f"missing audit failed: {e}"],
            }
        active_statuses = {"pending_review", "downloading", "completed"}
        busy_series: set[int] = set()
        for rec in self.store.list_media_reviews(status=None, limit=500):
            if rec.get("status") in active_statuses:
                try:
                    busy_series.add(int(rec.get("series_id")))
                except (TypeError, ValueError):
                    continue
        searched = 0
        added = 0
        candidates = 0
        series_out: list[dict[str, Any]] = []
        errors: list[str] = []
        for s in missing.get("series") or []:
            missing_regular = [int(e) for e in (s.get("missing_regular") or [])]
            if not missing_regular:
                continue
            sid = int(s["series_id"])
            if sid in busy_series:
                continue
            if searched >= limit:
                break
            try:
                res = self.search_nyaa(
                    sid,
                    episodes=missing_regular,
                    include_batches=bool(settings.get("include_batches", True)),
                    min_seeders=int(settings.get("min_seeders", 0)),
                )
                searched += 1
                added_n = int(res.get("added") or 0)
                added += added_n
                candidates += len(res.get("results") or [])
                series_out.append({
                    "series_id": sid,
                    "title": s.get("title") or "",
                    "added": added_n,
                    "results": len(res.get("results") or []),
                })
            except Exception as e:
                errors.append(f"{s.get('title') or sid}: {e}")
                self._log(
                    "error",
                    "nyaa_search_failed",
                    f"Nyaa search failed for {s.get('title') or sid}: {e}",
                    target=str(sid),
                    detail={"error": str(e)},
                )
            time.sleep(0.8)
        self._log(
            "info",
            "search_now_done",
            f"Search now: searched {searched} series, added {added} candidate(s)",
            detail={"searched": searched, "added": added, "candidates": candidates, "errors": errors[:20]},
        )
        return {
            "searched": searched,
            "added": added,
            "candidates": candidates,
            "series": series_out,
            "errors": errors,
        }

    def search_now(self) -> dict[str, Any]:
        """Immediately process finished qBittorrent downloads and search Nyaa for gaps."""
        completions = self.poll_qb_completions(force=True)
        try:
            self.poll_downloads()
        except Exception as e:
            self._log("error", "search_now", f"Review download check failed: {e}", detail={"error": str(e)})
        try:
            desktop = self.import_desktop_completed(dry_run=False)
        except Exception as e:
            desktop = {
                "ok": False, "moved": [], "duplicates": [], "unmatched": [],
                "errors": [str(e)], "error": str(e),
            }
        try:
            self.poll_shoko_scan()
        except Exception:
            pass
        search = self.search_missing_now()
        self._log(
            "info",
            "search_now",
            f"Search now: qB checked {completions.get('checked', 0)}, imported {completions.get('imported', 0)} file(s); "
            f"desktop moved {len(desktop.get('moved') or [])}; searched {search.get('searched', 0)} series",
            detail={
                "completions": completions,
                "desktop": {
                    "moved": len(desktop.get("moved") or []),
                    "duplicates": len(desktop.get("duplicates") or []),
                    "unmatched": len(desktop.get("unmatched") or []),
                    "errors": desktop.get("errors") or [],
                    "error": desktop.get("error"),
                },
                "search": {k: v for k, v in search.items() if k != "series"},
            },
        )
        return {
            "ok": True,
            "completions": completions,
            "desktop": desktop,
            "search": search,
        }

    def poll_desktop_imports(self) -> None:
        settings = self.store.get_media_settings()
        if not settings.get("desktop_auto_import"):
            return
        now = time.time()
        if now - self._last_desktop_scan < 15:
            return
        self._last_desktop_scan = now
        try:
            self.import_desktop_completed(dry_run=False)
        except Exception as e:
            self._log("error", "desktop_import_error", f"Desktop import scan failed: {e}", detail={"error": str(e)})

    def poll_autolinks(self) -> None:
        pending = self.store.list_media_autolinks(status="pending")
        if not pending:
            return
        con = self._connect()
        token = None
        backup_path: Path | None = None
        try:
            for row in pending:
                attempts = int(row.get("attempts") or 0) + 1
                cur = con.execute(
                    """SELECT vl.VideoLocalID, vl.IsIgnored,
                              EXISTS(
                                SELECT 1 FROM CrossRef_File_Episode c
                                WHERE c.Hash = vl.Hash AND c.FileSize = vl.FileSize
                              ) AS linked
                       FROM VideoLocal_Place vlp
                       JOIN VideoLocal vl ON vl.VideoLocalID = vlp.VideoID
                       WHERE vlp.RelativePath = ?
                       LIMIT 1""",
                    (row["rel_path"],),
                ).fetchone()
                if cur is None:
                    if attempts >= 240:
                        self.store.update_media_autolink(
                            row["id"], status="failed", attempts=attempts,
                            error="file not seen by Shoko after retries",
                        )
                        self._log(
                            "error", "autolink_timeout",
                            f"Shoko never scanned imported file: {row['rel_path']}",
                            target=row["id"], detail={"rel_path": row["rel_path"], "episode_id": row["episode_id"]},
                        )
                    else:
                        self.store.update_media_autolink(row["id"], attempts=attempts)
                    continue
                file_id, is_ignored, linked = int(cur[0]), bool(cur[1]), bool(cur[2])
                if linked:
                    self.store.update_media_autolink(
                        row["id"], status="linked", attempts=attempts, file_id=file_id, error=None
                    )
                    self._log(
                        "info", "autolink_done",
                        f"Shoko already linked imported file: {row['rel_path']}",
                        target=row["id"],
                        detail={"method": "already_linked", "file_id": file_id, "episode_id": row["episode_id"], "rel_path": row["rel_path"]},
                    )
                    continue
                if is_ignored:
                    self.store.update_media_autolink(
                        row["id"], status="failed", attempts=attempts, file_id=file_id,
                        error="file is marked ignored in Shoko",
                    )
                    continue
                try:
                    if token is None:
                        token = self._shoko_token()
                    if backup_path is None:
                        backup_path = self.backup_shoko_db()
                    r = httpx.request(
                        "POST",
                        f"{self.shoko_api_url}/File/{file_id}/Link",
                        headers={"apikey": token, "Content-Type": "application/json"},
                        json={"EpisodeIDs": [int(row["episode_id"])]},
                        timeout=30,
                    )
                    if r.status_code >= 300:
                        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
                except Exception as e:
                    self.store.update_media_autolink(
                        row["id"], attempts=attempts, file_id=file_id, error=str(e)
                    )
                    if attempts == 1 or attempts % 10 == 0:
                        self._log(
                            "error", "autolink_failed",
                            f"Auto-link failed for {row['rel_path']}: {e}",
                            target=row["id"],
                            detail={"file_id": file_id, "episode_id": row["episode_id"], "attempts": attempts, "error": str(e)},
                        )
                    continue
                self.store.update_media_autolink(
                    row["id"], status="linked", attempts=attempts, file_id=file_id, error=None
                )
                self._log(
                    "info", "autolink_done",
                    f"Auto-linked in Shoko: {row['rel_path']}",
                    target=row["id"],
                    detail={
                        "method": "api",
                        "file_id": file_id,
                        "episode_id": row["episode_id"],
                        "series": row.get("series_title"),
                        "rel_path": row["rel_path"],
                        "backup": str(backup_path) if backup_path else None,
                    },
                )
        finally:
            con.close()

    def undo_last_desktop_import(self) -> dict[str, Any]:
        logs = self.store.list_media_logs(limit=500)
        moved: list[dict[str, Any]] = []
        source_log_id = None
        for log in logs:
            if log.get("action") != "desktop_import":
                continue
            try:
                detail = json.loads(log.get("detail") or "{}")
            except Exception:
                continue
            candidate_moves = detail.get("moved") or []
            if candidate_moves:
                moved = candidate_moves
                source_log_id = log.get("id")
                break
        if not moved:
            return {"ok": True, "undone": [], "skipped": [], "errors": [], "message": "No desktop import moves to undo."}
        undone: list[dict[str, str]] = []
        skipped: list[str] = []
        errors: list[str] = []
        for item in reversed(moved):
            src = Path(str(item.get("src") or ""))
            dest = Path(str(item.get("dest") or ""))
            if not dest.exists():
                skipped.append(f"missing destination: {dest}")
                continue
            if src.exists():
                skipped.append(f"source already exists: {src}")
                continue
            try:
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dest), str(src))
                undone.append({"src": str(src), "dest": str(dest)})
            except Exception as e:
                errors.append(f"{dest}: {e}")
        self._log(
            "info" if not errors else "error",
            "desktop_undo",
            f"Undid {len(undone)} desktop import move(s), skipped {len(skipped)}, {len(errors)} error(s)",
            detail={"source_log_id": source_log_id, "undone": undone, "skipped": skipped, "errors": errors},
        )
        return {"ok": not errors, "undone": undone, "skipped": skipped, "errors": errors}

    # ----- Duplicate actions -----
    def _shoko_token(self) -> str:
        con = self._connect()
        try:
            row = con.execute("SELECT Token FROM AuthTokens ORDER BY AuthID DESC LIMIT 1").fetchone()
            if not row:
                raise RuntimeError("Shoko API token not found in AuthTokens")
            return str(row[0])
        finally:
            con.close()

    def backup_shoko_db(self) -> Path:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self.shoko_db.with_name(f"{self.shoko_db.name}.bak-pre-media-{stamp}")
        src = sqlite3.connect(self.shoko_db)
        dst = sqlite3.connect(backup)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return backup

    def duplicate_action(self, file_id: int, action: str) -> dict[str, Any]:
        if action not in ("delete", "remove_shoko", "ignore", "variation"):
            raise RuntimeError(f"unsupported action: {action}")
        self._log("info", "duplicate_action", f"Applying {action} to file #{file_id}", target=str(file_id))
        token = self._shoko_token()
        backup = self.backup_shoko_db()
        base = self.shoko_api_url

        def call(method: str, path: str, *, query: str = "") -> None:
            r = httpx.request(
                method,
                f"{base}{path}{query}",
                headers={"apikey": token, "Content-Type": "application/json"},
                timeout=30,
            )
            if r.status_code >= 300:
                raise RuntimeError(f"Shoko API {method} {path} failed: HTTP {r.status_code} {r.text[:160]}")

        try:
            if action == "delete":
                call("DELETE", f"/File/{file_id}", query="?removeFiles=true&removeFolder=false")
            elif action == "remove_shoko":
                call("DELETE", f"/File/{file_id}", query="?removeFiles=false&removeFolder=false")
            elif action == "ignore":
                call("PUT", f"/File/{file_id}/Ignore", query="?value=true")
            elif action == "variation":
                call("PUT", f"/File/{file_id}/Variation", query="?value=true")
        except Exception as e:
            self._log(
                "error", "duplicate_action_failed", f"{action} failed for file #{file_id}: {e}",
                target=str(file_id), detail={"action": action, "backup": str(backup), "error": str(e)},
            )
            raise
        self._log(
            "info", "duplicate_action_done", f"Applied {action} to file #{file_id}",
            target=str(file_id), detail={"action": action, "backup": str(backup)},
        )
        self.store.audit("media_duplicate_action", str(file_id), f"action={action} backup={backup}")
        return {"ok": True, "file_id": file_id, "action": action, "backup": str(backup)}

    # ----- Release swap (replace a series release with a new library folder) -----
    def release_folders(self) -> dict[str, Any]:
        root = self.library_root
        if not root.is_dir():
            return {"folders": []}
        excluded = {"!ShokoRelayVFS", "_downloads", "movies", "#recycle", ".Trash-1000", "@eaDir"}
        db_counts: dict[str, int] = {}
        try:
            con = self._connect()
            try:
                for (rel_path,) in con.execute(
                    "SELECT RelativePath FROM VideoLocal_Place WHERE RelativePath IS NOT NULL"
                ):
                    top = str(rel_path).split("/", 1)[0]
                    if top:
                        db_counts[top] = db_counts.get(top, 0) + 1
            finally:
                con.close()
        except Exception:
            db_counts = {}
        folders: list[dict[str, Any]] = []
        try:
            entries = list(root.iterdir())
        except OSError:
            return {"folders": []}
        for d in entries:
            if not d.is_dir() or d.name in excluded or d.name.startswith(".") or d.name.startswith("#"):
                continue
            if d.name in db_counts:
                folders.append({"folder": d.name, "video_count": db_counts[d.name]})
                continue
            # New/unscanned folder: count videos on disk (usually only a few such folders).
            count = 0
            try:
                for p in d.rglob("*"):
                    if p.is_file() and p.suffix.lower() in VIDEO_EXTS:
                        count += 1
            except OSError:
                continue
            if count:
                folders.append({"folder": d.name, "video_count": count})
        folders.sort(key=lambda x: x["folder"].lower())
        return {"folders": folders}

    def release_series(self) -> dict[str, Any]:
        con = self._connect()
        try:
            rows = con.execute(
                """SELECT s.AnimeSeriesID, a.MainTitle,
                          (SELECT COUNT(DISTINCT c.Hash) FROM AnimeEpisode e
                           JOIN CrossRef_File_Episode c ON c.EpisodeID = e.AniDB_EpisodeID
                           WHERE e.AnimeSeriesID = s.AnimeSeriesID) AS linked_files
                   FROM AnimeSeries s JOIN AniDB_Anime a ON a.AnimeID = s.AniDB_ID
                   ORDER BY lower(a.MainTitle), s.AnimeSeriesID"""
            ).fetchall()
        finally:
            con.close()
        return {
            "series": [
                {"series_id": int(r[0]), "title": r[1] or "", "linked_files": int(r[2] or 0)}
                for r in rows
            ]
        }

    def _swap_preview(
        self, con: sqlite3.Connection, folder: str, series_id: int
    ) -> dict[str, Any]:
        root = self.library_root.resolve()
        new_dir = (self.library_root / folder).resolve()
        try:
            new_dir.relative_to(root)
        except ValueError as e:
            raise RuntimeError("release folder is outside the anime library") from e
        if not new_dir.is_dir():
            raise RuntimeError(f"release folder not found: {folder}")
        if folder in {"!ShokoRelayVFS", "_downloads", "movies"} or folder.startswith("_release_swap"):
            raise RuntimeError(f"invalid release folder: {folder}")
        catalog = self._series_catalog(con)
        target = self._series_target(con, int(series_id), catalog)
        episode_rows = con.execute(
            """SELECT e.AnimeEpisodeID, ae.EpisodeNumber
               FROM AnimeEpisode e JOIN AniDB_Episode ae ON ae.EpisodeID = e.AniDB_EpisodeID
               WHERE e.AnimeSeriesID = ? AND ae.EpisodeType = 1""",
            (int(series_id),),
        ).fetchall()
        ep_map: dict[int, int] = {}
        for eid, num in episode_rows:
            try:
                ep_map[int(str(num).split("-")[0])] = int(eid)
            except Exception:
                continue
        files = sorted(
            p for p in new_dir.rglob("*")
            if p.is_file()
            and p.suffix.lower() in VIDEO_EXTS
            and not any(part.startswith(".") for part in p.relative_to(new_dir).parts)
        )
        mapped: list[dict[str, Any]] = []
        unmatched: list[str] = []
        duplicate_numbers: dict[int, list[str]] = collections.defaultdict(list)
        for p in files:
            etype, _key, num = parse_episode(p.name)
            if etype != 1 or num is None or num not in ep_map:
                unmatched.append(p.relative_to(new_dir).as_posix())
                continue
            duplicate_numbers[num].append(p.relative_to(new_dir).as_posix())
            ext = p.suffix.lower()
            base = re.sub(r"\s*\(\d{4}\)\s*$", "", target["folder"]).strip() or target["folder"]
            base = base.replace("/", " - ")
            dest_name = f"{base} - S01E{num:02d}{ext}"
            mapped.append(
                {
                    "episode_number": num,
                    "episode_id": ep_map[num],
                    "src": str(p),
                    "src_rel": p.relative_to(new_dir).as_posix(),
                    "dest_name": dest_name,
                }
            )
        conflicts = {
            str(num): paths for num, paths in duplicate_numbers.items() if len(paths) > 1
        }
        old_rows = con.execute(
            """SELECT DISTINCT vlp.RelativePath, vl.VideoLocalID
               FROM AnimeEpisode e
               JOIN CrossRef_File_Episode c ON c.EpisodeID = e.AniDB_EpisodeID
               JOIN VideoLocal vl ON vl.Hash = c.Hash AND vl.FileSize = c.FileSize
               JOIN VideoLocal_Place vlp ON vlp.VideoID = vl.VideoLocalID
               WHERE e.AnimeSeriesID = ?""",
            (int(series_id),),
        ).fetchall()
        new_prefix = folder.rstrip("/") + "/"
        old_map: dict[str, set[int]] = collections.defaultdict(set)
        for rel, vid in old_rows:
            if not rel or rel.startswith(new_prefix):
                continue
            old_map[str(rel)].add(int(vid))
        target_prefix = f"{target['folder']}/{target['subdir']}/"
        existing_dest = []
        for item in mapped:
            rel_dest = f"{target['folder']}/{target['subdir']}/{item['dest_name']}"
            item["rel_dest"] = rel_dest
            if rel_dest not in old_map and (self.library_root / rel_dest).exists():
                existing_dest.append(rel_dest)
        return {
            "ok": True,
            "dry_run": True,
            "folder": folder,
            "series_id": int(series_id),
            "series_title": catalog["titles"].get(int(series_id), ""),
            "target": target,
            "new_file_count": len(files),
            "mapped_count": len(mapped),
            "unmatched": unmatched,
            "duplicate_episode_numbers": conflicts,
            "old_files": [{"path": p, "file_ids": sorted(ids)} for p, ids in sorted(old_map.items())],
            "old_file_count": len(old_map),
            "destination_conflicts": existing_dest,
            "mapped": mapped,
        }

    def swap_release(self, folder: str, series_id: int, dry_run: bool = False) -> dict[str, Any]:
        con = self._connect()
        try:
            preview = self._swap_preview(con, folder, int(series_id))
            if dry_run:
                return preview
            if not preview["mapped_count"]:
                raise RuntimeError("no new files could be mapped to episodes for this series")
            if preview["unmatched"]:
                raise RuntimeError(
                    f"{len(preview['unmatched'])} new file(s) could not be mapped to an episode; "
                    "rename them with SxxEyy episode numbers first"
                )
            if preview["duplicate_episode_numbers"]:
                raise RuntimeError("new release contains multiple files for the same episode")
            if preview["destination_conflicts"]:
                raise RuntimeError(
                    f"destination conflict(s): {', '.join(preview['destination_conflicts'][:5])}"
                )
            backup = self.backup_shoko_db()
            token = self._shoko_token()
            target = preview["target"]
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            holding = self.staging_dir / f"_release_swap_{int(series_id)}_{stamp}"
            moved_old: list[dict[str, str]] = []
            old_errors: list[str] = []
            # Move old files out of the managed library into the excluded staging folder.
            for entry in preview["old_files"]:
                rel = entry["path"]
                src = self.library_root / rel
                if not src.is_file():
                    continue
                dest = holding / rel
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dest))
                    moved_old.append({"src": str(src), "dest": str(dest)})
                except Exception as e:
                    old_errors.append(f"{rel}: {e}")
            if old_errors:
                raise RuntimeError(f"could not move old release files: {'; '.join(old_errors[:3])}")
            # Remove old Shoko file records (DB backup already taken; physical files are in holding).
            deleted_ids = 0
            delete_errors: list[str] = []
            for entry in preview["old_files"]:
                for vid in entry["file_ids"]:
                    try:
                        r = httpx.request(
                            "DELETE",
                            f"{self.shoko_api_url}/File/{vid}?removeFiles=false&removeFolder=false",
                            headers={"apikey": token},
                            timeout=30,
                        )
                        if r.status_code < 300:
                            deleted_ids += 1
                        elif r.status_code != 404:
                            delete_errors.append(f"File/{vid}: HTTP {r.status_code}")
                    except Exception as e:
                        delete_errors.append(f"File/{vid}: {e}")
            # Shoko's DELETE /File removes VideoLocal rows but can leave orphaned
            # CrossRef_File_Episode rows behind; purge orphaned refs for this series.
            orphan_refs_deleted = 0
            try:
                scon = sqlite3.connect(self.shoko_db, timeout=60)
                try:
                    with scon:
                        cur = scon.execute(
                            """DELETE FROM CrossRef_File_Episode
                               WHERE EpisodeID IN (
                                   SELECT AniDB_EpisodeID FROM AnimeEpisode WHERE AnimeSeriesID = ?
                               )
                               AND NOT EXISTS (
                                   SELECT 1 FROM VideoLocal vl
                                   WHERE vl.Hash = CrossRef_File_Episode.Hash
                                     AND vl.FileSize = CrossRef_File_Episode.FileSize
                               )""",
                            (int(series_id),),
                        )
                        orphan_refs_deleted = int(cur.rowcount or 0)
                finally:
                    scon.close()
            except Exception as e:
                delete_errors.append(f"orphan crossref cleanup: {e}")
            # Move new files into the canonical library layout.
            moved_new: list[dict[str, str]] = []
            new_errors: list[str] = []
            new_dir = self.library_root / folder
            for item in preview["mapped"]:
                src = Path(item["src"])
                dest = self.library_root / item["rel_dest"]
                try:
                    if dest.exists():
                        raise RuntimeError(f"destination exists: {dest}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(dest))
                    moved_new.append({"src": str(src), "dest": str(dest)})
                    self._queue_autolink(
                        item["rel_dest"],
                        int(item["episode_id"]),
                        preview["series_title"],
                    )
                except Exception as e:
                    new_errors.append(f"{item['src_rel']}: {e}")
            if new_errors:
                raise RuntimeError(f"could not move new release files: {'; '.join(new_errors[:3])}")
            # Clean up empty directories from the old release folder.
            for root, _dirs, _files in os.walk(new_dir, topdown=False):
                try:
                    Path(root).rmdir()
                except OSError:
                    pass
            self._log(
                "info",
                "release_swap",
                f"Replaced release for {preview['series_title']}: moved {len(moved_new)} new file(s), "
                f"archived {len(moved_old)} old file(s), removed {deleted_ids} old Shoko record(s)",
                target=str(series_id),
                detail={
                    "folder": folder,
                    "backup": str(backup),
                    "holding": str(holding),
                    "moved_new": len(moved_new),
                    "moved_old": len(moved_old),
                    "deleted_shoko_records": deleted_ids,
                    "orphan_crossrefs_deleted": orphan_refs_deleted,
                    "delete_errors": delete_errors,
                },
            )
            self.store.audit(
                "media_release_swap",
                preview["series_title"],
                f"series={series_id} folder={folder} new={len(moved_new)} old={len(moved_old)}",
            )
            self.request_shoko_scan(
                f"release swap: {preview['series_title']}",
                {"code": "series_id", "series_id": int(series_id), "folder": folder},
            )
            return {
                **preview,
                "dry_run": False,
                "backup": str(backup),
                "holding": str(holding),
                "moved_new": moved_new,
                "moved_old": len(moved_old),
                "deleted_shoko_records": deleted_ids,
                "orphan_crossrefs_deleted": orphan_refs_deleted,
                "delete_errors": delete_errors,
            }
        finally:
            con.close()

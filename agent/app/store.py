from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any

DEFAULT_SETTINGS: dict[str, str] = {
    "auto_enabled": "1",
    "window_start": "03:00",
    "window_end": "06:00",
    "major_soak_days": "7",
}

DEFAULT_MEDIA_SETTINGS: dict[str, str] = {
    "auto_search": "0",
    "min_seeders": "1",
    "include_batches": "1",
    "include_specials": "0",
    "qb_category": "shoko-dashboard",
    "desktop_auto_import": "1",
    "qb_auto_import": "1",
    "duplicate_alert_threshold": "5",
    "auto_approve": "0",
    "auto_approve_dry_run": "1",
    "auto_approve_min_seeders": "5",
    "auto_approve_trusted_only": "1",
    "auto_approve_batches": "0",
    "auto_approve_max_per_run": "5",
    "auto_approve_daily_cap": "20",
    "auto_approve_min_size_mb": "150",
    "auto_approve_max_size_mb": "3000",
    "auto_approve_min_free_gb": "50",
    "auto_fix_unrecognized": "1",
    "auto_fix_dry_run": "0",
    "auto_fix_keep_english_audio": "1",
    "auto_fix_delete_duplicates": "1",
    "auto_fix_ignore_extras": "1",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS policies (
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    mode TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (scope, key)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    output TEXT NOT NULL DEFAULT '',
    error TEXT,
    result TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS registry_cache (
    ref TEXT PRIMARY KEY,
    digest TEXT,
    error TEXT,
    checked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS media_reviews (
    id TEXT PRIMARY KEY,
    series_id INTEGER NOT NULL,
    series_title TEXT NOT NULL,
    episode_key TEXT NOT NULL,
    episode_numbers TEXT NOT NULL DEFAULT '[]',
    result_title TEXT NOT NULL,
    magnet TEXT NOT NULL DEFAULT '',
    torrent_url TEXT NOT NULL DEFAULT '',
    info_hash TEXT NOT NULL DEFAULT '',
    size_text TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER,
    seeders INTEGER NOT NULL DEFAULT 0,
    leechers INTEGER NOT NULL DEFAULT 0,
    trusted INTEGER NOT NULL DEFAULT 0,
    is_batch INTEGER NOT NULL DEFAULT 0,
    category TEXT NOT NULL DEFAULT '',
    published TEXT NOT NULL DEFAULT '',
    raw TEXT,
    status TEXT NOT NULL DEFAULT 'pending_review',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    approved_at REAL,
    qb_hash TEXT NOT NULL DEFAULT '',
    progress REAL NOT NULL DEFAULT 0,
    torrent_state TEXT NOT NULL DEFAULT '',
    error TEXT,
    imported_paths TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_media_reviews_status ON media_reviews(status);
CREATE INDEX IF NOT EXISTS idx_media_reviews_series ON media_reviews(series_id);
CREATE TABLE IF NOT EXISTS media_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_media_logs_ts ON media_logs(ts DESC);
CREATE TABLE IF NOT EXISTS media_autolinks (
    id TEXT PRIMARY KEY,
    rel_path TEXT NOT NULL,
    episode_id INTEGER NOT NULL,
    series_title TEXT NOT NULL DEFAULT '',
    file_id INTEGER,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_media_autolinks_status ON media_autolinks(status);
CREATE TABLE IF NOT EXISTS media_qb_events (
    source TEXT NOT NULL,
    info_hash TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'processed',
    detail TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (source, info_hash)
);
"""


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            for k, v in DEFAULT_SETTINGS.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v)
                )
            for k, v in DEFAULT_MEDIA_SETTINGS.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v)
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ----- settings -----
    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        raw = {r["key"]: r["value"] for r in rows}
        return {
            "auto_enabled": raw.get("auto_enabled", "1") == "1",
            "window_start": raw.get("window_start", "03:00"),
            "window_end": raw.get("window_end", "06:00"),
            "major_soak_days": int(raw.get("major_soak_days", "7") or 7),
        }

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.get_settings()
        merged = dict(current)
        if "auto_enabled" in patch:
            merged["auto_enabled"] = bool(patch["auto_enabled"])
        if "window_start" in patch:
            merged["window_start"] = str(patch["window_start"])
        if "window_end" in patch:
            merged["window_end"] = str(patch["window_end"])
        if "major_soak_days" in patch:
            merged["major_soak_days"] = max(0, int(patch["major_soak_days"]))
        with self._lock:
            for k, v in merged.items():
                value = "1" if isinstance(v, bool) and v else (
                    "0" if isinstance(v, bool) else str(v)
                )
                self._conn.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, value),
                )
            self._conn.commit()
        return merged

    # ----- media settings -----
    def get_media_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings WHERE key LIKE 'media.%'").fetchall()
        raw = {r["key"][6:]: r["value"] for r in rows}
        merged = {**DEFAULT_MEDIA_SETTINGS, **raw}
        return {
            "auto_search": merged.get("auto_search", "0") == "1",
            "min_seeders": int(merged.get("min_seeders", "1") or 0),
            "include_batches": merged.get("include_batches", "1") == "1",
            "include_specials": merged.get("include_specials", "0") == "1",
            "qb_category": merged.get("qb_category", "shoko-dashboard") or "shoko-dashboard",
            "desktop_auto_import": merged.get("desktop_auto_import", "1") == "1",
            "qb_auto_import": merged.get("qb_auto_import", "1") == "1",
            "duplicate_alert_threshold": max(0, int(merged.get("duplicate_alert_threshold", "5") or 0)),
            "auto_approve": merged.get("auto_approve", "0") == "1",
            "auto_approve_dry_run": merged.get("auto_approve_dry_run", "1") == "1",
            "auto_approve_min_seeders": max(0, int(merged.get("auto_approve_min_seeders", "5") or 0)),
            "auto_approve_trusted_only": merged.get("auto_approve_trusted_only", "1") == "1",
            "auto_approve_batches": merged.get("auto_approve_batches", "0") == "1",
            "auto_approve_max_per_run": max(1, int(merged.get("auto_approve_max_per_run", "5") or 1)),
            "auto_approve_daily_cap": max(0, int(merged.get("auto_approve_daily_cap", "20") or 0)),
            "auto_approve_min_size_mb": max(0, int(merged.get("auto_approve_min_size_mb", "150") or 0)),
            "auto_approve_max_size_mb": max(0, int(merged.get("auto_approve_max_size_mb", "3000") or 0)),
            "auto_approve_min_free_gb": max(0, int(merged.get("auto_approve_min_free_gb", "50") or 0)),
            "auto_fix_unrecognized": merged.get("auto_fix_unrecognized", "1") == "1",
            "auto_fix_dry_run": merged.get("auto_fix_dry_run", "0") == "1",
            "auto_fix_keep_english_audio": merged.get("auto_fix_keep_english_audio", "1") == "1",
            "auto_fix_delete_duplicates": merged.get("auto_fix_delete_duplicates", "1") == "1",
            "auto_fix_ignore_extras": merged.get("auto_fix_ignore_extras", "1") == "1",
        }

    def update_media_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.get_media_settings()
        merged = dict(current)
        if "auto_search" in patch:
            merged["auto_search"] = bool(patch["auto_search"])
        if "min_seeders" in patch:
            merged["min_seeders"] = max(0, int(patch["min_seeders"]))
        if "include_batches" in patch:
            merged["include_batches"] = bool(patch["include_batches"])
        if "include_specials" in patch:
            merged["include_specials"] = bool(patch["include_specials"])
        if "qb_category" in patch:
            merged["qb_category"] = str(patch["qb_category"] or "shoko-dashboard")
        if "desktop_auto_import" in patch:
            merged["desktop_auto_import"] = bool(patch["desktop_auto_import"])
        if "qb_auto_import" in patch:
            merged["qb_auto_import"] = bool(patch["qb_auto_import"])
        if "duplicate_alert_threshold" in patch:
            merged["duplicate_alert_threshold"] = max(0, int(patch["duplicate_alert_threshold"]))
        for key in (
            "auto_approve", "auto_approve_dry_run", "auto_approve_trusted_only", "auto_approve_batches",
            "auto_fix_unrecognized", "auto_fix_dry_run", "auto_fix_keep_english_audio",
            "auto_fix_delete_duplicates", "auto_fix_ignore_extras",
        ):
            if key in patch:
                merged[key] = bool(patch[key])
        for key in (
            "auto_approve_min_seeders", "auto_approve_max_per_run", "auto_approve_daily_cap",
            "auto_approve_min_size_mb", "auto_approve_max_size_mb", "auto_approve_min_free_gb",
        ):
            if key in patch:
                merged[key] = max(0, int(patch[key] or 0))
        merged["auto_approve_max_per_run"] = max(1, int(merged.get("auto_approve_max_per_run") or 1))
        with self._lock:
            for k, v in merged.items():
                value = "1" if isinstance(v, bool) and v else (
                    "0" if isinstance(v, bool) else str(v)
                )
                self._conn.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (f"media.{k}", value),
                )
            self._conn.commit()
        if merged.get("auto_approve") and not current.get("auto_approve"):
            # Only candidates discovered after enabling are eligible; keep the old backlog manual.
            state = self.get_auto_approve_state()
            state["watermark"] = time.time()
            state["paused"] = False
            state["failures"] = 0
            state["dry_run_seen"] = []
            self.set_auto_approve_state(state)
        return merged

    def get_auto_approve_state(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = 'media.auto_approve_state'"
            ).fetchone()
        if not row:
            return {}
        try:
            data = json.loads(row["value"])
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def set_auto_approve_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES ('media.auto_approve_state', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(state),),
            )
            self._conn.commit()

    def get_auto_fix_state(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = 'media.auto_fix_state'"
            ).fetchone()
        if not row:
            return {}
        try:
            data = json.loads(row["value"])
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def set_auto_fix_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES ('media.auto_fix_state', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(state),),
            )
            self._conn.commit()

    # ----- media reviews -----
    def _media_review_row(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key in ("episode_numbers", "imported_paths", "raw"):
            if d.get(key):
                try:
                    d[key] = json.loads(d[key])
                except Exception:
                    pass
            elif key in ("episode_numbers", "imported_paths"):
                d[key] = []
        d["trusted"] = bool(d.get("trusted"))
        d["is_batch"] = bool(d.get("is_batch"))
        return d

    def add_media_review(self, data: dict[str, Any]) -> dict[str, Any]:
        info_hash = str(data.get("info_hash") or "").lower()
        series_id = int(data["series_id"])
        episode_key = str(data["episode_key"])
        with self._lock:
            if info_hash:
                row = self._conn.execute(
                    "SELECT * FROM media_reviews WHERE info_hash = ? AND series_id = ? AND episode_key = ?",
                    (info_hash, series_id, episode_key),
                ).fetchone()
                if row:
                    d = self._media_review_row(row)
                    d["created"] = False
                    return d
            rid = uuid.uuid4().hex[:12]
            now = time.time()
            self._conn.execute(
                """INSERT INTO media_reviews(
                    id, series_id, series_title, episode_key, episode_numbers,
                    result_title, magnet, torrent_url, info_hash, size_text, size_bytes,
                    seeders, leechers, trusted, is_batch, category, published, raw,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?, ?)""",
                (
                    rid,
                    series_id,
                    str(data.get("series_title") or ""),
                    episode_key,
                    json.dumps(data.get("episode_numbers") or []),
                    str(data.get("result_title") or ""),
                    str(data.get("magnet") or ""),
                    str(data.get("torrent_url") or ""),
                    info_hash,
                    str(data.get("size_text") or ""),
                    data.get("size_bytes"),
                    int(data.get("seeders") or 0),
                    int(data.get("leechers") or 0),
                    1 if data.get("trusted") else 0,
                    1 if data.get("is_batch") else 0,
                    str(data.get("category") or ""),
                    str(data.get("published") or ""),
                    json.dumps(data.get("raw") or {}),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM media_reviews WHERE id = ?", (rid,)).fetchone()
        d = self._media_review_row(row)
        d["created"] = True
        return d

    def get_media_review(self, review_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM media_reviews WHERE id = ?", (review_id,)).fetchone()
        return self._media_review_row(row) if row else None

    def list_media_reviews(self, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM media_reviews WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM media_reviews ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
        return [self._media_review_row(r) for r in rows]

    def update_media_review(self, review_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "status", "approved_at", "qb_hash", "progress", "torrent_state",
            "error", "imported_paths",
        }
        updates: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "imported_paths":
                value = json.dumps(value or [])
            updates.append(f"{key} = ?")
            values.append(value)
        if not updates:
            return self.get_media_review(review_id)
        updates.append("updated_at = ?")
        values.append(time.time())
        values.append(review_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE media_reviews SET {', '.join(updates)} WHERE id = ?", values
            )
            self._conn.commit()
        return self.get_media_review(review_id)

    def count_media_reviews(self, status: str | None = None) -> int:
        with self._lock:
            if status:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM media_reviews WHERE status = ?", (status,)
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM media_reviews").fetchone()
        return int(row["n"] if row else 0)

    def count_media_reviews_for_series(self, series_id: int) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM media_reviews WHERE series_id = ?", (series_id,)
            ).fetchone()
        return int(row["n"] if row else 0)

    # ----- media logs -----
    def log_media(
        self,
        level: str,
        action: str,
        message: str,
        target: str = "",
        detail: Any = None,
    ) -> None:
        if detail is not None and not isinstance(detail, str):
            try:
                detail_text = json.dumps(detail, default=str, indent=2)
            except Exception:
                detail_text = str(detail)
        else:
            detail_text = detail
        with self._lock:
            self._conn.execute(
                "INSERT INTO media_logs(ts, level, action, target, message, detail) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), level, action, target, message[:2000], detail_text),
            )
            self._conn.execute(
                "DELETE FROM media_logs WHERE id NOT IN "
                "(SELECT id FROM media_logs ORDER BY id DESC LIMIT 2000)"
            )
            self._conn.commit()

    def list_media_logs(self, limit: int = 200, level: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if level:
                rows = self._conn.execute(
                    "SELECT * FROM media_logs WHERE level = ? ORDER BY id DESC LIMIT ?",
                    (level, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM media_logs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    # ----- media auto-links -----
    def add_media_autolink(self, rel_path: str, episode_id: int, series_title: str = "") -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM media_autolinks WHERE rel_path = ? AND episode_id = ?",
                (rel_path, int(episode_id)),
            ).fetchone()
            if row:
                return dict(row)
            aid = uuid.uuid4().hex[:12]
            now = time.time()
            self._conn.execute(
                "INSERT INTO media_autolinks(id, rel_path, episode_id, series_title, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?, ?)",
                (aid, rel_path, int(episode_id), series_title, now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM media_autolinks WHERE id = ?", (aid,)).fetchone()
        return dict(row)

    def list_media_autolinks(self, status: str | None = "pending") -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM media_autolinks WHERE status = ? ORDER BY created_at ASC", (status,)
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM media_autolinks ORDER BY created_at ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def update_media_autolink(self, autolink_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"status", "attempts", "error", "file_id"}
        updates: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            updates.append(f"{key} = ?")
            values.append(value)
        if not updates:
            return None
        updates.append("updated_at = ?")
        values.append(time.time())
        values.append(autolink_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE media_autolinks SET {', '.join(updates)} WHERE id = ?", values
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM media_autolinks WHERE id = ?", (autolink_id,)).fetchone()
        return dict(row) if row else None

    # ----- qBittorrent completion events -----
    def get_media_qb_event(self, source: str, info_hash: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM media_qb_events WHERE source = ? AND info_hash = ?",
                (source, info_hash.lower()),
            ).fetchone()
        return dict(row) if row else None

    def record_media_qb_event(
        self,
        source: str,
        info_hash: str,
        name: str = "",
        status: str = "processed",
        detail: Any = None,
    ) -> dict[str, Any]:
        info_hash = str(info_hash or "").lower()
        detail_json = json.dumps(detail) if detail is not None else None
        now = time.time()
        with self._lock:
            self._conn.execute(
                """INSERT INTO media_qb_events(source, info_hash, name, status, detail, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source, info_hash) DO UPDATE SET
                     name = excluded.name,
                     status = excluded.status,
                     detail = excluded.detail,
                     updated_at = excluded.updated_at""",
                (source, info_hash, name, status, detail_json, now, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM media_qb_events WHERE source = ? AND info_hash = ?",
                (source, info_hash),
            ).fetchone()
        return dict(row) if row else {}

    # ----- policies -----
    def set_policy(self, scope: str, key: str, mode: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO policies(scope, key, mode, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(scope, key) DO UPDATE SET mode=excluded.mode, updated_at=excluded.updated_at",
                (scope, key, mode, time.time()),
            )
            self._conn.commit()

    def delete_policy(self, scope: str, key: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM policies WHERE scope = ? AND key = ?", (scope, key)
            )
            self._conn.commit()

    def list_policies(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT scope, key, mode, updated_at FROM policies ORDER BY scope, key"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_policy_overrides(self) -> dict[tuple[str, str], str]:
        return {(p["scope"], p["key"]): p["mode"] for p in self.list_policies()}

    # ----- jobs -----
    def create_job(self, kind: str, target: str, title: str) -> str:
        job_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs(id, kind, target, title, status, created_at) "
                "VALUES (?, ?, ?, ?, 'queued', ?)",
                (job_id, kind, target, title, time.time()),
            )
            self._conn.commit()
        return job_id

    def start_job(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET status='running', started_at=? WHERE id=?",
                (time.time(), job_id),
            )
            self._conn.commit()

    def append_job_output(self, job_id: str, text: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET output = output || ? WHERE id = ?", (text, job_id)
            )
            self._conn.commit()

    def finish_job(
        self,
        job_id: str,
        status: str,
        error: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET status=?, finished_at=?, error=?, result=? WHERE id=?",
                (
                    status,
                    time.time(),
                    error,
                    json.dumps(result) if result is not None else None,
                    job_id,
                ),
            )
            self._conn.commit()

    def _job_row(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        if d.get("result"):
            try:
                d["result"] = json.loads(d["result"])
            except Exception:
                pass
        return d

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return self._job_row(row) if row else None

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = self._job_row(r)
            # keep list payload small
            out.append(d)
        return out

    def active_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE status IN ('queued', 'running') "
                "ORDER BY created_at ASC"
            ).fetchall()
        return [self._job_row(r) for r in rows]

    def mark_orphaned_jobs(self) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET status='failed', error='agent restarted while job was active', "
                "finished_at=? WHERE status IN ('queued', 'running')",
                (time.time(),),
            )
            self._conn.commit()

    # ----- audit -----
    def audit(self, action: str, target: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log(ts, action, target, detail) VALUES (?, ?, ?, ?)",
                (time.time(), action, target, detail[:2000]),
            )
            self._conn.commit()

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, action, target, detail FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ----- registry cache -----
    def get_registry_cache(self, ref: str, ttl: float) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT ref, digest, error, checked_at FROM registry_cache WHERE ref = ?",
                (ref,),
            ).fetchone()
        if not row:
            return None
        if time.time() - row["checked_at"] > ttl:
            return None
        return dict(row)

    def set_registry_cache(self, ref: str, digest: str | None, error: str | None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO registry_cache(ref, digest, error, checked_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(ref) DO UPDATE SET digest=excluded.digest, error=excluded.error, "
                "checked_at=excluded.checked_at",
                (ref, digest, error, time.time()),
            )
            self._conn.commit()

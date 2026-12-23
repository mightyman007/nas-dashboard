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

from __future__ import annotations

import os
from pathlib import Path

import httpx

from .config import Settings


def notify(settings: Settings, title: str, message: str, prio: str = "3") -> bool:
    url = os.environ.get("NTFY_URL", "").strip()
    if not url:
        try:
            url = (Path(settings.pipeline_dir) / "ntfy-url").read_text().strip()
        except OSError:
            url = ""
    if not url:
        return False
    tags = {"3": "information_source", "4": "warning", "5": "rotating_light"}.get(prio, "bell")
    try:
        r = httpx.post(
            url,
            content=message.encode(),
            headers={"Title": title, "Priority": prio, "Tags": tags},
            timeout=10,
        )
        return r.status_code < 400
    except Exception:
        return False

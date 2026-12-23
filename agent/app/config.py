from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    token: str = ""
    db_path: str = "/data/dashboard.db"
    immich_dir: str = "/volume1/appdata/immich"
    pipeline_dir: str = "/volume1/media/.pipeline"
    plex_url: str = "http://192.168.0.191:32400"
    immich_api_url: str = "http://192.168.0.191:2283"
    tz: str = "America/Los_Angeles"
    check_interval_seconds: int = 45
    registry_ttl_seconds: int = 1800
    github_ttl_seconds: int = 900
    health_timeout_seconds: int = 300
    compose_timeout_seconds: int = 1800

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            token=os.environ.get("DASHBOARD_TOKEN", ""),
            db_path=os.environ.get("DASHBOARD_DB", "/data/dashboard.db"),
            immich_dir=os.environ.get("IMMICH_DIR", "/volume1/appdata/immich"),
            pipeline_dir=os.environ.get("PIPELINE_DIR", "/volume1/media/.pipeline"),
            plex_url=os.environ.get("PLEX_URL", "http://192.168.0.191:32400"),
            immich_api_url=os.environ.get("IMMICH_API_URL", "http://192.168.0.191:2283"),
            tz=os.environ.get("TZ", "America/Los_Angeles"),
        )

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    token: str = ""
    db_path: str = "/data/dashboard.db"
    immich_dir: str = "/volume1/appdata/immich"
    pipeline_dir: str = "/volume1/media/.pipeline"
    plex_url: str = "http://192.168.0.49:32400"
    immich_api_url: str = "http://192.168.0.191:2283"
    tz: str = "America/Los_Angeles"
    resources_url: str = ""
    check_interval_seconds: int = 45
    registry_ttl_seconds: int = 1800
    github_ttl_seconds: int = 900
    health_timeout_seconds: int = 300
    compose_timeout_seconds: int = 1800
    shoko_db: str = "/home/jpeezy/homelab-media/config/shoko/Shoko.CLI/SQLite/Shoko.db3"
    shoko_api_url: str = "http://192.168.0.49:8111/api/v3"
    media_library_root: str = "/mnt/nas-nfs/hd backup/anime"
    media_staging_dir: str = "/mnt/nas-nfs/hd backup/anime/_downloads"
    media_ugreen_anime_root: str = "/mnt/ugreen/media/hd backup/anime"
    media_desktop_downloads_dir: str = "/mnt/ugreen/media/torrents/completed"
    qb_url: str = "http://192.168.0.191:8080"
    qb_username: str = ""
    qb_password: str = ""
    qb_save_path: str = "/data/hd backup/anime/_downloads"
    homelab_env_file: str = "/home/jpeezy/homelab-media/.env"
    skills_repo_dir: str = "/home/jpeezy/.claude/skills"
    skills_status_file: str = "/home/jpeezy/.local/share/skills-sync/status.json"
    opencode_dir: str = "/home/jpeezy/.config/opencode"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            token=os.environ.get("DASHBOARD_TOKEN", ""),
            db_path=os.environ.get("DASHBOARD_DB", "/data/dashboard.db"),
            immich_dir=os.environ.get("IMMICH_DIR", "/volume1/appdata/immich"),
            pipeline_dir=os.environ.get("PIPELINE_DIR", "/volume1/media/.pipeline"),
            plex_url=os.environ.get("PLEX_URL", "http://192.168.0.49:32400"),
            immich_api_url=os.environ.get("IMMICH_API_URL", "http://192.168.0.191:2283"),
            tz=os.environ.get("TZ", "America/Los_Angeles"),
            resources_url=os.environ.get("RESOURCES_URL", ""),
            shoko_db=os.environ.get(
                "SHOKO_DB",
                "/home/jpeezy/homelab-media/config/shoko/Shoko.CLI/SQLite/Shoko.db3",
            ),
            shoko_api_url=os.environ.get("SHOKO_API_URL", "http://192.168.0.49:8111/api/v3"),
            media_library_root=os.environ.get(
                "MEDIA_ANIME_ROOT", "/mnt/nas-nfs/hd backup/anime"
            ),
            media_staging_dir=os.environ.get(
                "MEDIA_STAGING_DIR", "/mnt/nas-nfs/hd backup/anime/_downloads"
            ),
            media_ugreen_anime_root=os.environ.get(
                "MEDIA_UGREEN_ANIME_ROOT", "/mnt/ugreen/media/hd backup/anime"
            ),
            media_desktop_downloads_dir=os.environ.get(
                "MEDIA_DESKTOP_DOWNLOADS_DIR", "/mnt/ugreen/media/torrents/completed"
            ),
            qb_url=os.environ.get("QB_URL", "http://192.168.0.191:8080"),
            qb_username=os.environ.get("QB_USERNAME", ""),
            qb_password=os.environ.get("QB_PASSWORD", ""),
            qb_save_path=os.environ.get("QB_SAVE_PATH", "/data/hd backup/anime/_downloads"),
            homelab_env_file=os.environ.get(
                "HOMELAB_ENV_FILE", "/home/jpeezy/homelab-media/.env"
            ),
            skills_repo_dir=os.environ.get(
                "SKILLS_REPO_DIR", "/home/jpeezy/.claude/skills"
            ),
            skills_status_file=os.environ.get(
                "SKILLS_SYNC_STATUS", "/home/jpeezy/.local/share/skills-sync/status.json"
            ),
            opencode_dir=os.environ.get("OPENCODE_DIR", "/home/jpeezy/.config/opencode"),
        )

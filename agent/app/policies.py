from __future__ import annotations

import re
from typing import Any

MODES = ("auto", "notify", "pinned", "ignored")

EXACT_VERSION_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:[-+].*)?$")

HELPER_CONTAINERS = {
    "anime-maintain",
    "qbt-port-watchdog",
    "vw-backup",
    "gitea-backup",
    "anime-fix",
}

IMMICH_WORKFLOW_CONTAINERS = {"immich_server", "immich_machine_learning"}
IMMICH_PINNED_CONTAINERS = {"immich_postgres", "immich_redis"}


def split_image_ref(image_ref: str) -> tuple[str | None, str | None, bool]:
    """Return (tag, digest, is_pinned_by_digest) for an image reference."""
    raw = (image_ref or "").strip()
    digest = None
    if "@" in raw:
        raw, digest = raw.split("@", 1)
    tag = "latest"
    last = raw.rsplit("/", 1)[-1]
    if ":" in last:
        raw, tag = raw.rsplit(":", 1)
    return tag, digest, digest is not None


def default_policy(name: str, project: str, service: str, image_ref: str) -> dict[str, Any]:
    tag, digest, pinned_by_digest = split_image_ref(image_ref)

    if name in IMMICH_WORKFLOW_CONTAINERS:
        return {
            "mode": "auto",
            "note": "Managed Immich workflow (DB backup + health verify)",
            "workflow": "immich",
        }
    if name in IMMICH_PINNED_CONTAINERS:
        return {
            "mode": "pinned",
            "note": "Managed by the Immich workflow",
            "workflow": "immich",
        }
    if name == "plex":
        return {
            "mode": "auto",
            "note": "Managed Plex workflow (defers during active playback)",
            "workflow": "plex",
        }
    if project == "nextcloud-aio":
        if name == "nextcloud-aio-mastercontainer":
            return {
                "mode": "notify",
                "note": "Nextcloud AIO mastercontainer — run the Nextcloud update from the AIO admin UI",
                "workflow": "generic",
            }
        return {
            "mode": "ignored",
            "note": "Managed by the Nextcloud AIO mastercontainer",
            "workflow": "generic",
        }
    if name in HELPER_CONTAINERS:
        return {
            "mode": "notify",
            "note": "Helper/one-shot container — update manually",
            "workflow": "generic",
        }
    if tag == "local" or not image_ref or ":" not in image_ref and "/" not in image_ref:
        return {
            "mode": "ignored",
            "note": "Local build — no registry update tracking",
            "workflow": "generic",
        }
    if pinned_by_digest:
        return {
            "mode": "pinned",
            "note": "Digest-pinned image",
            "workflow": "generic",
        }
    if EXACT_VERSION_RE.match(tag or ""):
        return {
            "mode": "pinned",
            "note": "Exact version pin",
            "workflow": "generic",
        }
    return {
        "mode": "auto",
        "note": "Floating tag — updates automatically in the maintenance window",
        "workflow": "generic",
    }


def resolve_policy(
    overrides: dict[tuple[str, str], str],
    name: str,
    project: str,
    default: dict[str, Any],
) -> dict[str, Any]:
    mode = default["mode"]
    source = "default"
    if ("container", name) in overrides:
        mode = overrides[("container", name)]
        source = "container"
    elif ("stack", project) in overrides:
        mode = overrides[("stack", project)]
        source = "stack"
    return {
        "mode": mode,
        "default_mode": default["mode"],
        "source": source,
        "note": default["note"],
        "workflow": default.get("workflow", "generic"),
        "overridden": source != "default",
    }


def is_within_window(start_hhmm: str, end_hhmm: str, now) -> bool:
    """Check if local time-of-day now falls within [start, end), handling overnight ranges."""

    def mins(s: str) -> int:
        h, m = s.split(":")
        return int(h) * 60 + int(m)

    try:
        start = mins(start_hhmm)
        end = mins(end_hhmm)
    except Exception:
        return False
    cur = now.hour * 60 + now.minute
    if start == end:
        return True
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end

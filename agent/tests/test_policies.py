from datetime import datetime, timezone

from app.policies import default_policy, is_within_window, resolve_policy
from app.versioning import parse_api_version, parse_version, soak_status


def test_should_assign_managed_workflows_when_immich_or_plex():
    # Precondition.
    cases = [
        ("immich_server", "immich", "immich-server", "ghcr.io/immich-app/immich-server:v4.0.1"),
        ("plex", "homelab-media", "plex", "plexinc/pms-docker:latest"),
    ]

    # Under test.
    policies = [default_policy(*c) for c in cases]

    # Postcondition.
    assert policies[0]["workflow"] == "immich"
    assert policies[0]["mode"] == "auto"
    assert policies[1]["workflow"] == "plex"
    assert policies[1]["mode"] == "auto"


def test_should_mark_nextcloud_children_ignored_and_mastercontainer_notify():
    # Precondition.
    child = ("nextcloud-aio-nextcloud", "nextcloud-aio", "nextcloud", "ghcr.io/nextcloud-releases/aio-nextcloud:latest")
    master = ("nextcloud-aio-mastercontainer", "nextcloud-aio", "mastercontainer", "nextcloud/all-in-one:latest")

    # Under test.
    child_policy = default_policy(*child)
    master_policy = default_policy(*master)

    # Postcondition.
    assert child_policy["mode"] == "ignored"
    assert master_policy["mode"] == "notify"


def test_should_mark_exact_tag_and_digest_images_pinned():
    # Precondition.
    exact = ("qbittorrent", "homelab-media", "qbittorrent", "lscr.io/linuxserver/qbittorrent:5.3.1")
    digest = ("immich_redis", "immich", "redis", "valkey/valkey:9@sha256:abc")
    floating = ("sonarr", "homelab-media", "sonarr", "lscr.io/linuxserver/sonarr:latest")

    # Under test.
    policies = [default_policy(*c) for c in (exact, digest, floating)]

    # Postcondition.
    assert policies[0]["mode"] == "pinned"
    assert policies[1]["mode"] == "pinned"
    assert policies[2]["mode"] == "auto"


def test_should_resolve_container_override_before_stack_override():
    # Precondition.
    default = {"mode": "auto", "note": "n", "workflow": "generic"}
    overrides = {("stack", "homelab-media"): "notify", ("container", "sonarr"): "pinned"}

    # Under test.
    resolved = resolve_policy(overrides, "sonarr", "homelab-media", default)

    # Postcondition.
    assert resolved["mode"] == "pinned"
    assert resolved["source"] == "container"
    assert resolved["default_mode"] == "auto"


def test_should_detect_time_in_overnight_window():
    # Precondition.
    now = datetime(2026, 12, 22, 23, 30)

    # Under test.
    inside = is_within_window("22:00", "06:00", now)
    outside = is_within_window("10:00", "12:00", now)

    # Postcondition.
    assert inside is True
    assert outside is False


def test_should_allow_major_when_patch_exists_or_soak_elapsed():
    # Precondition.
    now = datetime(2026, 12, 22, tzinfo=timezone.utc)

    # Under test.
    patch_ready, _ = soak_status("v4.0.1", "v5.0.1", "2026-12-21T00:00:00Z", 7, now)
    young, _ = soak_status("v4.0.1", "v5.0.0", "2026-12-20T00:00:00Z", 7, now)
    old, _ = soak_status("v4.0.1", "v5.0.0", "2026-12-01T00:00:00Z", 7, now)
    minor, _ = soak_status("v4.0.1", "v4.2.0", "2026-12-20T00:00:00Z", 7, now)

    # Postcondition.
    assert patch_ready is True
    assert young is False
    assert old is True
    assert minor is True


def test_should_parse_semver_and_api_version():
    # Precondition.
    api_json = '{"major":4,"minor":0,"patch":1,"prerelease":null}'

    # Under test.
    tuple_v = parse_version("v4.0.1")
    api_v = parse_api_version(api_json)

    # Postcondition.
    assert tuple_v == (4, 0, 1)
    assert api_v == "v4.0.1"
    assert parse_version("release") is None

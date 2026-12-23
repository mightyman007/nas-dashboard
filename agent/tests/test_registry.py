import pytest

from app import registry


def test_should_parse_dockerhub_ref_when_short_name_given():
    # Precondition.
    ref = "alpine:3.20"

    # Under test.
    parsed = registry.parse_image_ref(ref)

    # Postcondition.
    assert parsed.registry == "docker.io"
    assert parsed.endpoint == "registry-1.docker.io"
    assert parsed.repository == "library/alpine"
    assert parsed.tag == "3.20"
    assert parsed.digest is None


def test_should_parse_ghcr_and_lscr_refs_when_registry_host_present():
    # Precondition.
    refs = ["ghcr.io/immich-app/immich-server:v4.0.1", "lscr.io/linuxserver/sonarr:latest"]

    # Under test.
    parsed = [registry.parse_image_ref(r) for r in refs]

    # Postcondition.
    assert parsed[0].endpoint == "ghcr.io"
    assert parsed[0].repository == "immich-app/immich-server"
    assert parsed[0].tag == "v4.0.1"
    assert parsed[1].endpoint == "lscr.io"
    assert parsed[1].repository == "linuxserver/sonarr"


def test_should_treat_digest_ref_as_pinned_when_digest_present():
    # Precondition.
    ref = "ghcr.io/immich-app/postgres:14-vectorchord0.4.3@sha256:abc123"

    # Under test.
    parsed = registry.parse_image_ref(ref)

    # Postcondition.
    assert parsed.pinned is True
    assert parsed.digest == "sha256:abc123"
    assert parsed.tag == "14-vectorchord0.4.3"


def test_should_parse_bearer_challenge_fields_when_bearer_header_given():
    # Precondition.
    header = 'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",scope="repository:library/alpine:pull"'

    # Under test.
    parsed = registry.parse_bearer_challenge(header)

    # Postcondition.
    assert parsed["realm"] == "https://auth.docker.io/token"
    assert parsed["service"] == "registry.docker.io"
    assert parsed["scope"] == "repository:library/alpine:pull"


def test_should_extract_digests_from_repo_digests_when_image_inspect_given():
    # Precondition.
    attrs = {"RepoDigests": ["ghcr.io/a/b@sha256:111", "ghcr.io/a/b@sha256:222"]}

    # Under test.
    digests = registry.extract_repo_digests(attrs)

    # Postcondition.
    assert digests == {"sha256:111", "sha256:222"}


def test_should_fetch_bearer_token_and_return_manifest_digest_when_registry_challenges(monkeypatch):
    # Precondition.
    calls = []

    class Resp:
        def __init__(self, status, headers=None, payload=None):
            self.status_code = status
            self.headers = headers or {}
            self._payload = payload
            self.content = b"{}"

        def json(self):
            return self._payload

    def fake_get(url, **kwargs):
        calls.append(url)
        if "auth.example" in url:
            return Resp(200, payload={"token": "tok"})
        if len([c for c in calls if "registry.example" in c]) == 1:
            return Resp(401, headers={"www-authenticate": 'Bearer realm="https://auth.example/token",service="reg",scope="repository:library/x:pull"'})
        return Resp(200, headers={"docker-content-digest": "sha256:remote"})

    monkeypatch.setattr(registry.httpx, "get", fake_get)

    # Under test.
    digest = registry.remote_digest("registry.example/library/x:latest", timeout=1)

    # Postcondition.
    assert digest == "sha256:remote"
    assert any("auth.example" in c for c in calls)

from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .store import Store

ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)

CHALLENGE_RE = re.compile(r'(\w+)="([^"]*)"')


class RegistryError(Exception):
    pass


@dataclass(frozen=True)
class ImageRef:
    raw: str
    registry: str
    endpoint: str
    repository: str
    tag: str
    digest: str | None

    @property
    def pinned(self) -> bool:
        return self.digest is not None


def parse_image_ref(ref: str) -> ImageRef:
    raw = (ref or "").strip()
    if not raw:
        raise RegistryError("empty image reference")
    digest = None
    name = raw
    if "@" in name:
        name, digest = name.split("@", 1)
    tag = "latest"
    last = name.rsplit("/", 1)[-1]
    if ":" in last:
        name, tag = name.rsplit(":", 1)
    parts = name.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        registry = parts[0]
        repo = "/".join(parts[1:])
    else:
        registry = "docker.io"
        repo = name
        if "/" not in repo:
            repo = f"library/{repo}"
    endpoint = "registry-1.docker.io" if registry == "docker.io" else registry
    return ImageRef(raw=raw, registry=registry, endpoint=endpoint,
                    repository=repo, tag=tag, digest=digest)


def parse_bearer_challenge(header_value: str) -> dict[str, str]:
    if not header_value or not header_value.lower().startswith("bearer "):
        return {}
    return {k: v for k, v in CHALLENGE_RE.findall(header_value[7:])}


def _manifest_url(ref: ImageRef) -> str:
    return f"https://{ref.endpoint}/v2/{ref.repository}/manifests/{ref.tag}"


def remote_digest(ref: str, timeout: float = 12.0) -> str:
    parsed = parse_image_ref(ref)
    if parsed.digest:
        return parsed.digest
    url = _manifest_url(parsed)
    headers = {"Accept": ACCEPT, "User-Agent": "nas-dashboard-agent/0.1"}
    token: str | None = None
    last_status = 0
    for attempt in range(3):
        h = dict(headers)
        if token:
            h["Authorization"] = f"Bearer {token}"
        try:
            r = httpx.get(url, headers=h, timeout=timeout, follow_redirects=True)
        except httpx.HTTPError as e:
            if attempt < 2:
                time.sleep(0.8 * (attempt + 1))
                continue
            raise RegistryError(f"registry request failed: {e}") from e
        last_status = r.status_code
        if r.status_code == 401 and token is None:
            challenge = parse_bearer_challenge(r.headers.get("www-authenticate", ""))
            realm = challenge.get("realm")
            if not realm:
                raise RegistryError("registry requested auth without a bearer challenge")
            params = {k: v for k, v in challenge.items() if k in ("service", "scope")}
            if "scope" not in params:
                params["scope"] = f"repository:{parsed.repository}:pull"
            try:
                tr = httpx.get(realm, params=params, timeout=timeout, follow_redirects=True)
            except httpx.HTTPError as e:
                raise RegistryError(f"registry token request failed: {e}") from e
            if tr.status_code != 200:
                raise RegistryError(f"registry token HTTP {tr.status_code}")
            data = tr.json()
            token = data.get("token") or data.get("access_token")
            if not token:
                raise RegistryError("registry token response missing token")
            continue
        if r.status_code == 429 or r.status_code >= 500:
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
        if r.status_code != 200:
            raise RegistryError(f"registry HTTP {r.status_code} for {parsed.repository}:{parsed.tag}")
        digest = r.headers.get("docker-content-digest")
        if not digest:
            digest = "sha256:" + hashlib.sha256(r.content).hexdigest()
        return digest
    raise RegistryError(f"registry HTTP {last_status} for {parsed.repository}:{parsed.tag} after retries")


def extract_repo_digests(image_attrs: dict[str, Any] | None) -> set[str]:
    if not image_attrs:
        return set()
    out: set[str] = set()
    for entry in image_attrs.get("RepoDigests") or []:
        if "@" in entry:
            out.add(entry.rsplit("@", 1)[1])
    return out


class RegistryChecker:
    def __init__(self, store: Store, ttl_seconds: int = 1800, timeout: float = 12.0):
        self.store = store
        self.ttl = ttl_seconds
        self.timeout = timeout
        self._error_ttl = 180
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, ref: str) -> threading.Lock:
        with self._locks_guard:
            if ref not in self._locks:
                self._locks[ref] = threading.Lock()
            return self._locks[ref]

    def check(self, ref: str, force: bool = False) -> dict[str, Any]:
        parsed = parse_image_ref(ref)
        if parsed.digest:
            return {"ref": ref, "digest": parsed.digest, "error": None,
                    "checked_at": time.time(), "pinned": True}
        with self._lock_for(ref):
            if not force:
                cached = self.store.get_registry_cache(ref, self.ttl)
                if cached:
                    ttl = self.ttl if cached.get("digest") else self._error_ttl
                    if time.time() - cached["checked_at"] <= ttl:
                        return {
                            "ref": ref,
                            "digest": cached.get("digest"),
                            "error": cached.get("error"),
                            "checked_at": cached["checked_at"],
                            "pinned": False,
                        }
            try:
                digest = remote_digest(ref, timeout=self.timeout)
                self.store.set_registry_cache(ref, digest, None)
                return {"ref": ref, "digest": digest, "error": None,
                        "checked_at": time.time(), "pinned": False}
            except Exception as e:
                err = str(e)[:300]
                self.store.set_registry_cache(ref, None, err)
                return {"ref": ref, "digest": None, "error": err,
                        "checked_at": time.time(), "pinned": False}

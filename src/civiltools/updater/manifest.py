"""Signed update manifest: fetch and verify.

The update server publishes ``/updates/manifest.json`` signed with the same
Ed25519 key that signs license tokens (see
:mod:`civiltools.licensing.token`). The app verifies the signature before
trusting any URL, version or checksum in it, so a compromised mirror or
network cannot push code.

Manifest payload::

    {
      "v": 1,
      "app": "civiltools",
      "channel": "stable",
      "released_at": "2026-12-16T00:00:00+00:00",
      "min_runtime": "1.0.0",
      "notes": "What changed...",
      "packages": {
        "civiltools": {
          "version": "1.1.0",
          "url": "https://.../civiltools-1.1.0.zip",
          "sha256": "<64 hex>",
          "size": 123456
        },
        "etabs_api": {...}
      },
      "sig": "<base64 Ed25519 signature>"
    }
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from civiltools.licensing.token import TokenError, parse_datetime, verify_payload
from civiltools.updater.versions import is_newer

MANIFEST_PATH = "/updates/manifest.json"
DEFAULT_APP = "civiltools"
DEFAULT_CHANNEL = "stable"
MANIFEST_VERSION = 1

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_TOKEN_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]*$")


class UpdateError(RuntimeError):
    """Any failure while checking for or installing an update."""


class ManifestError(UpdateError):
    """The manifest is malformed or its signature did not verify."""


@dataclass(frozen=True)
class PackageRelease:
    """One downloadable package archive from the manifest."""

    name: str
    version: str
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Manifest:
    """Verified update manifest."""

    app: str
    channel: str
    released_at: datetime
    min_runtime: str
    notes: str
    packages: dict[str, PackageRelease]
    raw: dict[str, Any] = field(default_factory=dict)


def manifest_url(base_url: str) -> str:
    if not base_url or not str(base_url).strip():
        raise UpdateError(
            "UPDATE_BASE_URL is not configured; set it to the update server URL"
        )
    return str(base_url).strip().rstrip("/") + MANIFEST_PATH


def _parse_package(name: str, item: Any) -> PackageRelease:
    if not isinstance(item, Mapping):
        raise ManifestError(f"package {name!r} must be an object")
    version = item.get("version")
    url = item.get("url")
    sha256 = item.get("sha256")
    size = item.get("size")
    if not isinstance(version, str) or not _VERSION_TOKEN_RE.match(version):
        raise ManifestError(f"package {name!r} has an invalid version")
    if not isinstance(url, str) or not url:
        raise ManifestError(f"package {name!r} has no url")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ManifestError(f"package {name!r} url must be http(s)")
    if not isinstance(sha256, str) or not _SHA256_RE.match(sha256.lower()):
        raise ManifestError(f"package {name!r} has an invalid sha256")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise ManifestError(f"package {name!r} has an invalid size")
    return PackageRelease(
        name=name,
        version=version,
        url=url,
        sha256=sha256.lower(),
        size=size,
    )


def parse_manifest(
    signed: Any,
    public_key: Any = None,
    *,
    expected_app: str | None = DEFAULT_APP,
    expected_channel: str | None = None,
) -> Manifest:
    """Verify *signed* with the embedded public key and parse it."""
    try:
        payload = verify_payload(signed, public_key)
    except TokenError as exc:
        raise ManifestError(f"update manifest failed verification: {exc}") from exc
    if payload.get("v", MANIFEST_VERSION) != MANIFEST_VERSION:
        raise ManifestError("unsupported update manifest version")
    app = payload.get("app")
    channel = payload.get("channel", DEFAULT_CHANNEL)
    if not isinstance(app, str) or not app:
        raise ManifestError("update manifest has no app")
    if not isinstance(channel, str) or not channel:
        raise ManifestError("update manifest has an invalid channel")
    if expected_app is not None and app != expected_app:
        raise ManifestError(
            f"update manifest is for {app!r}, expected {expected_app!r}"
        )
    if expected_channel is not None and channel != expected_channel:
        raise ManifestError(
            f"update manifest channel is {channel!r}, expected {expected_channel!r}"
        )
    released_at = parse_datetime(payload.get("released_at"))
    if released_at is None:
        raise ManifestError("update manifest has no valid released_at")
    min_runtime = payload.get("min_runtime", "") or ""
    if not isinstance(min_runtime, str):
        raise ManifestError("update manifest has an invalid min_runtime")
    notes = payload.get("notes", "") or ""
    if not isinstance(notes, str):
        raise ManifestError("update manifest has an invalid notes field")
    packages_raw = payload.get("packages")
    if not isinstance(packages_raw, Mapping) or not packages_raw:
        raise ManifestError("update manifest lists no packages")
    packages = {
        str(name): _parse_package(str(name), item)
        for name, item in packages_raw.items()
    }
    return Manifest(
        app=app,
        channel=channel,
        released_at=released_at,
        min_runtime=min_runtime,
        notes=notes,
        packages=packages,
        raw=dict(signed),
    )


def fetch_manifest(
    base_url: str,
    *,
    app: str = DEFAULT_APP,
    channel: str = DEFAULT_CHANNEL,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
    public_key: Any = None,
) -> Manifest:
    """Download and verify the manifest from *base_url*."""
    url = manifest_url(base_url)
    params = {"app": app, "channel": channel}
    try:
        if client is not None:
            response = client.get(url, params=params)
        else:
            with httpx.Client(timeout=timeout, follow_redirects=True) as own:
                response = own.get(url, params=params)
        if response.status_code >= 400:
            raise UpdateError(
                f"update server returned HTTP {response.status_code}"
            )
        data = response.json()
    except UpdateError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise UpdateError(f"could not fetch update manifest: {exc}") from exc
    return parse_manifest(
        data,
        public_key,
        expected_app=app,
        expected_channel=channel,
    )


def available_updates(
    manifest: Manifest,
    current: Mapping[str, str],
) -> dict[str, PackageRelease]:
    """Packages in *manifest* whose version is newer than *current*."""
    updates: dict[str, PackageRelease] = {}
    for name, release in manifest.packages.items():
        if is_newer(release.version, current.get(name, "")):
            updates[name] = release
    return updates


def manifest_released_at(manifest: Manifest) -> datetime:
    return manifest.released_at.astimezone(UTC)

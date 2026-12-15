"""High-level update check: versions, entitlement, and the 24-hour cache.

``UPDATE_BASE_URL`` points at the update server root; the manifest lives at
``{UPDATE_BASE_URL}/updates/manifest.json``. A missing ``UPDATE_BASE_URL`` is
an error, never a silent default.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

import httpx

from civiltools.updater.installer import InstallError, read_current
from civiltools.updater.manifest import (
    DEFAULT_APP,
    DEFAULT_CHANNEL,
    Manifest,
    PackageRelease,
    UpdateError,
    available_updates,
    fetch_manifest,
    parse_manifest,
)
from civiltools.updater.versions import is_newer

UPDATE_BASE_URL_ENV = "UPDATE_BASE_URL"
CHECK_CACHE_FILENAME = "update_check.json"
DISMISSED_FILENAME = "update_dismissed.json"
CHECK_CACHE_TTL = timedelta(hours=24)


class UpdateCheck(NamedTuple):
    """Result of comparing the manifest with the installed versions."""

    manifest: Manifest
    updates: dict[str, PackageRelease]
    current: dict[str, str]
    allowed: bool
    runtime_ok: bool


def updates_base_url() -> str:
    """The configured update server root, or ``""`` when unset."""
    return os.environ.get(UPDATE_BASE_URL_ENV, "").strip()


def _base_dir(data_dir: Path | str | None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    from civiltools.config import data_dir as default_data_dir

    return default_data_dir()


def installed_versions() -> dict[str, str]:
    """Versions of the packages currently importable in this process."""
    versions: dict[str, str] = {}
    try:
        import civiltools

        versions["civiltools"] = str(getattr(civiltools, "__version__", ""))
    except Exception:
        pass
    try:
        import etabs_api

        versions["etabs_api"] = str(getattr(etabs_api, "__version__", ""))
    except Exception:
        pass
    return versions


def current_versions(data_dir: Path | str | None = None) -> dict[str, str]:
    """Installed versions, with ``current.json`` overriding module versions."""
    versions = installed_versions()
    versions.update(read_current(data_dir))
    return versions


def _build_check(
    manifest: Manifest,
    manager: Any = None,
    data_dir: Path | str | None = None,
) -> UpdateCheck:
    current = current_versions(data_dir)
    updates = available_updates(manifest, current)
    allowed = True
    if updates and manager is not None:
        try:
            allowed = bool(manager.updates_allowed(released_at=manifest.released_at))
        except Exception:
            allowed = False
    runtime = read_current(data_dir).get("runtime", "")
    runtime_ok = not (
        manifest.min_runtime
        and runtime
        and is_newer(manifest.min_runtime, runtime)
    )
    return UpdateCheck(
        manifest=manifest,
        updates=updates,
        current=current,
        allowed=allowed,
        runtime_ok=runtime_ok,
    )


def check_updates(
    manager: Any = None,
    *,
    data_dir: Path | str | None = None,
    base_url: str | None = None,
    app: str = DEFAULT_APP,
    channel: str = DEFAULT_CHANNEL,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
    public_key: Any = None,
) -> UpdateCheck:
    """Fetch the manifest and compare it with the installed versions."""
    url = updates_base_url() if base_url is None else base_url
    manifest = fetch_manifest(
        url,
        app=app,
        channel=channel,
        client=client,
        timeout=timeout,
        public_key=public_key,
    )
    return _build_check(manifest, manager, data_dir)


def _cache_path(data_dir: Path | str | None) -> Path:
    return _base_dir(data_dir) / CHECK_CACHE_FILENAME


def save_cached_manifest(
    raw_signed: dict[str, Any],
    data_dir: Path | str | None = None,
    now: datetime | None = None,
) -> None:
    path = _cache_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    moment = now or datetime.now(UTC)
    data = {"checked_at": moment.astimezone(UTC).isoformat(), "manifest": raw_signed}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    os.replace(tmp, path)


def load_cached_manifest(
    data_dir: Path | str | None = None,
    *,
    now: datetime | None = None,
    max_age: timedelta = CHECK_CACHE_TTL,
    public_key: Any = None,
    app: str = DEFAULT_APP,
    channel: str = DEFAULT_CHANNEL,
) -> Manifest | None:
    """The cached verified manifest if it is still fresh, else ``None``."""
    path = _cache_path(data_dir)
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    checked_at = data.get("checked_at")
    if not isinstance(checked_at, str):
        return None
    try:
        checked = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=UTC)
    moment = now or datetime.now(UTC)
    if moment.astimezone(UTC) - checked.astimezone(UTC) > max_age:
        return None
    try:
        return parse_manifest(
            data.get("manifest"),
            public_key,
            expected_app=app,
            expected_channel=channel,
        )
    except UpdateError:
        return None


def startup_check(
    manager: Any = None,
    *,
    data_dir: Path | str | None = None,
    base_url: str | None = None,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    public_key: Any = None,
) -> UpdateCheck:
    """Check for updates using the fresh cache, fetching and caching otherwise."""
    cached = load_cached_manifest(
        data_dir, now=now, public_key=public_key
    )
    if cached is not None:
        return _build_check(cached, manager, data_dir)
    result = check_updates(
        manager,
        data_dir=data_dir,
        base_url=base_url,
        client=client,
        public_key=public_key,
    )
    save_cached_manifest(result.manifest.raw, data_dir, now=now)
    return result


# ── "Later" dismissal ────────────────────────────────────────────────
def check_key(result: UpdateCheck) -> str:
    """A stable key for the set of versions offered by *result*."""
    parts = sorted(
        f"{name}={release.version}" for name, release in result.updates.items()
    )
    return f"{result.manifest.app}:{','.join(parts)}"


def load_dismissed(data_dir: Path | str | None = None) -> str:
    path = _base_dir(data_dir) / DISMISSED_FILENAME
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    value = data.get("key")
    return value if isinstance(value, str) else ""


def save_dismissed(key: str, data_dir: Path | str | None = None) -> None:
    path = _base_dir(data_dir) / DISMISSED_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"key": key}, ensure_ascii=False), "utf-8")


def should_notify(result: UpdateCheck, data_dir: Path | str | None = None) -> bool:
    """Whether a startup prompt should be shown for *result*."""
    if not result.updates:
        return False
    return load_dismissed(data_dir) != check_key(result)


__all__ = [
    "CHECK_CACHE_FILENAME",
    "CHECK_CACHE_TTL",
    "DISMISSED_FILENAME",
    "InstallError",
    "UPDATE_BASE_URL_ENV",
    "UpdateCheck",
    "UpdateError",
    "check_key",
    "check_updates",
    "current_versions",
    "installed_versions",
    "load_cached_manifest",
    "load_dismissed",
    "save_cached_manifest",
    "save_dismissed",
    "should_notify",
    "startup_check",
    "updates_base_url",
]

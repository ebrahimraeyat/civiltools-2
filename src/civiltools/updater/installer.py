"""Install downloaded update packages atomically.

Layout under the app data directory::

    pkgs/
      current.json             {"runtime": "1.0.0", "civiltools": "1.1.0", "etabs_api": "1.2.1"}
      current.json.prev        previous pointer, for :func:`rollback`
      civiltools/1.1.0/civiltools/...
      etabs_api/1.2.1/etabs_api/...

Every archive is downloaded to a temporary directory, checked against the
manifest's size and sha256, extracted into a staging directory (zip-slip and
symlink entries are rejected) and only then renamed into its final version
directory. ``current.json`` is rewritten last and atomically, so a failed
download or bad checksum leaves the running version untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import httpx

from civiltools.updater.manifest import PackageRelease, UpdateError

PACKAGES_DIR_NAME = "pkgs"
CURRENT_FILE = "current.json"
CURRENT_BACKUP = "current.json.prev"
UPDATABLE_PACKAGES = ("civiltools", "etabs_api")
_SAFE_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]*$")
_CHUNK = 1024 * 256


class InstallError(UpdateError):
    """The update could not be downloaded, verified, or installed."""


def packages_root(data_dir: Path | str | None = None) -> Path:
    """``<data_dir>/pkgs`` (defaults to the app data directory)."""
    if data_dir is None:
        from civiltools.config import data_dir as default_data_dir

        base = default_data_dir()
    else:
        base = Path(data_dir)
    return base / PACKAGES_DIR_NAME


def read_current(data_dir: Path | str | None = None) -> dict[str, str]:
    """Read ``pkgs/current.json``; empty when it does not exist yet."""
    path = packages_root(data_dir) / CURRENT_FILE
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(key): str(value)
        for key, value in data.items()
        if isinstance(value, (str, int, float)) and not isinstance(value, bool)
    }


def write_current(
    data_dir: Path | str | None,
    versions: Mapping[str, str],
) -> None:
    """Atomically write ``current.json``, keeping the previous file as backup."""
    root = packages_root(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    target = root / CURRENT_FILE
    if target.exists():
        backup_tmp = root / f"{CURRENT_BACKUP}.{uuid.uuid4().hex[:8]}.tmp"
        shutil.copyfile(target, backup_tmp)
        os.replace(backup_tmp, root / CURRENT_BACKUP)
    tmp = root / f"{CURRENT_FILE}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    payload = json.dumps(dict(versions), indent=2, sort_keys=True)
    try:
        tmp.write_text(payload, "utf-8")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def rollback(data_dir: Path | str | None = None) -> dict[str, str]:
    """Restore ``current.json`` from the previous pointer."""
    root = packages_root(data_dir)
    backup = root / CURRENT_BACKUP
    target = root / CURRENT_FILE
    if not backup.exists():
        raise InstallError("no previous version is available to roll back to")
    tmp = root / f"{CURRENT_FILE}.rollback.{uuid.uuid4().hex[:8]}.tmp"
    try:
        shutil.copyfile(backup, tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return read_current(data_dir)


def sha256_file(path: Path | str) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            hasher.update(chunk)
    return hasher.hexdigest()


def verify_sha256(path: Path | str, expected: str) -> None:
    actual = sha256_file(path)
    if actual != expected.lower():
        raise InstallError(
            f"checksum mismatch for {Path(path).name}: "
            f"expected {expected.lower()}, got {actual}"
        )


def _archive_name(release: PackageRelease) -> str:
    name = Path(urlparse(release.url).path).name
    if not name or not name.lower().endswith(".zip"):
        name = f"{release.name}-{release.version}.zip"
    return name


def download_release(
    release: PackageRelease,
    dest_dir: Path | str,
    *,
    client: httpx.Client | None = None,
    timeout: float = 60.0,
) -> Path:
    """Download *release* to *dest_dir*, verify size and sha256, return path."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / _archive_name(release)
    if target.exists():
        try:
            verify_sha256(target, release.sha256)
        except InstallError:
            pass
        else:
            if release.size == 0 or target.stat().st_size == release.size:
                return target
            target.unlink(missing_ok=True)
    part = target.with_name(target.name + ".part")
    hasher = hashlib.sha256()
    total = 0
    try:
        if client is not None:
            with client.stream("GET", release.url) as response:
                if response.status_code >= 400:
                    raise InstallError(
                        f"update server returned HTTP {response.status_code}"
                    )
                with part.open("wb") as handle:
                    for chunk in response.iter_bytes():
                        if chunk:
                            handle.write(chunk)
                            hasher.update(chunk)
                            total += len(chunk)
        else:
            with httpx.Client(timeout=timeout, follow_redirects=True) as own:
                with own.stream("GET", release.url) as response:
                    if response.status_code >= 400:
                        raise InstallError(
                            f"update server returned HTTP {response.status_code}"
                        )
                    with part.open("wb") as handle:
                        for chunk in response.iter_bytes():
                            if chunk:
                                handle.write(chunk)
                                hasher.update(chunk)
                                total += len(chunk)
    except InstallError:
        part.unlink(missing_ok=True)
        raise
    except (httpx.HTTPError, OSError) as exc:
        part.unlink(missing_ok=True)
        raise InstallError(
            f"could not download {release.name} {release.version}: {exc}"
        ) from exc
    if release.size and total != release.size:
        part.unlink(missing_ok=True)
        raise InstallError(
            f"size mismatch for {release.name} {release.version}: "
            f"expected {release.size}, got {total}"
        )
    digest = hasher.hexdigest()
    if digest != release.sha256.lower():
        part.unlink(missing_ok=True)
        raise InstallError(
            f"checksum mismatch for {release.name} {release.version}: "
            f"expected {release.sha256.lower()}, got {digest}"
        )
    os.replace(part, target)
    return target


def _validate_member(info: zipfile.ZipInfo, package_name: str) -> PurePosixPath:
    raw = info.filename
    name = raw.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise InstallError(f"unsafe absolute path in update archive: {raw!r}")
    mode = (info.external_attr >> 16) & 0o170000
    if mode == stat.S_IFLNK:
        raise InstallError(f"symlink in update archive is not allowed: {raw!r}")
    path = PurePosixPath(name)
    if any(part == ".." for part in path.parts):
        raise InstallError(f"'..' in update archive is not allowed: {raw!r}")
    if not path.parts or path.parts[0] != package_name:
        raise InstallError(
            f"update archive entry {raw!r} is outside the {package_name}/ package root"
        )
    return path


def safe_extract_zip(
    archive: Path | str,
    target_dir: Path | str,
    package_name: str,
) -> None:
    """Extract *archive* into *target_dir* after validating every entry."""
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as zf:
            members = zf.infolist()
            for info in members:
                _validate_member(info, package_name)
            for info in members:
                path = _validate_member(info, package_name)
                destination = target.joinpath(*path.parts)
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, destination.open("wb") as out:
                    shutil.copyfileobj(source, out)
    except zipfile.BadZipFile as exc:
        raise InstallError(f"update archive is corrupt: {exc}") from exc
    init_file = target / package_name / "__init__.py"
    if not init_file.is_file():
        raise InstallError(
            f"update archive has no {package_name}/__init__.py at its root"
        )


def install_updates(
    updates: Mapping[str, PackageRelease],
    data_dir: Path | str | None = None,
    *,
    client: httpx.Client | None = None,
    timeout: float = 60.0,
) -> list[str]:
    """Download, verify and install *updates*; switch ``current.json`` atomically.

    Returns the installed package names. Raises :class:`InstallError` (or a
    subclass) without touching ``current.json`` when anything fails.
    """
    if not updates:
        return []
    root = packages_root(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".download-", dir=root))
    current = read_current(data_dir)
    new_versions = dict(current)
    created_dirs: list[Path] = []
    try:
        for name, release in updates.items():
            if name not in UPDATABLE_PACKAGES:
                raise InstallError(f"unknown update package: {name!r}")
            if not _SAFE_VERSION_RE.match(release.version):
                raise InstallError(f"invalid version for {name}: {release.version!r}")
            archive = download_release(release, work, client=client, timeout=timeout)
            package_root = root / name
            final_dir = package_root / release.version
            if final_dir.exists():
                if not (final_dir / name / "__init__.py").is_file():
                    raise InstallError(
                        f"existing directory {final_dir} is not a valid {name} package"
                    )
                new_versions[name] = release.version
                continue
            staging = package_root / f".{release.version}.staging-{uuid.uuid4().hex[:8]}"
            staging.mkdir(parents=True)
            try:
                safe_extract_zip(archive, staging, name)
                os.replace(staging, final_dir)
            except Exception:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            created_dirs.append(final_dir)
            new_versions[name] = release.version
        write_current(data_dir, new_versions)
        return list(updates)
    except Exception:
        for directory in created_dirs:
            shutil.rmtree(directory, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)

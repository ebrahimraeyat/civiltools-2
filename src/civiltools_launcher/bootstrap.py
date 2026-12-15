"""Bootstrap: put the active package versions on ``sys.path`` and start civilTools.

``pkgs/current.json`` records which version directory of each updatable
package is active::

    {
      "runtime": "1.0.0",
      "civiltools": "1.1.0",
      "etabs_api": "1.2.0"
    }

Layout::

    pkgs/
      current.json
      current.json.prev      # kept by the updater for rollback
      civiltools/1.1.0/civiltools/...
      etabs_api/1.2.0/etabs_api/...
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import uuid
from pathlib import Path

ENV_DATA_DIR = "CIVILTOOLS_DATA_DIR"
ENV_SEED_DIR = "CIVILTOOLS_SEED_DIR"
SEED_DIR_NAME = "seed_pkgs"
CURRENT_FILE = "current.json"
#: Packages that live outside the frozen runtime and can be updated alone.
UPDATABLE_PACKAGES = ("civiltools", "etabs_api")


class LauncherError(RuntimeError):
    """The package layout is missing or broken."""


def default_data_dir() -> Path:
    override = os.environ.get(ENV_DATA_DIR)
    if override:
        return Path(override)
    try:
        from platformdirs import user_data_dir

        return Path(user_data_dir("civilTools", "civilTools"))
    except Exception:
        local = os.environ.get("LOCALAPPDATA") or str(
            Path.home() / "AppData" / "Local"
        )
        return Path(local) / "civilTools" / "civilTools"


def packages_root(data_dir: Path | str | None = None) -> Path:
    base = Path(data_dir) if data_dir is not None else default_data_dir()
    return base / "pkgs"


def read_current(data_dir: Path | str | None = None) -> dict[str, str]:
    """Read ``pkgs/current.json``; an empty dict when it does not exist."""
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
        if key != "runtime" and isinstance(value, (str, int, float))
    }


def resolve_package_paths(
    data_dir: Path | str | None = None,
    current: dict[str, str] | None = None,
) -> dict[str, Path]:
    """Return the existing version directory of each active package."""
    versions = current if current is not None else read_current(data_dir)
    root = packages_root(data_dir)
    paths: dict[str, Path] = {}
    for name in UPDATABLE_PACKAGES:
        version = str(versions.get(name, "")).strip()
        if not version:
            continue
        candidate = root / name / version
        if candidate.is_dir():
            paths[name] = candidate
    return paths


def seed_dir() -> Path | None:
    """Directory with the packages shipped next to the runtime, if any."""
    override = os.environ.get(ENV_SEED_DIR)
    if override:
        return Path(override)
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / SEED_DIR_NAME)
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / SEED_DIR_NAME)
    for candidate in candidates:
        if (candidate / CURRENT_FILE).is_file():
            return candidate
    return None


def ensure_seeded(
    data_dir: Path | str | None = None,
    seed_root: Path | str | None = None,
) -> bool:
    """Copy the runtime's bundled packages into the data directory once.

    A fresh install has no ``pkgs/current.json`` yet; the build places the
    packages it shipped with under ``seed_pkgs/``. Copying them here lets the
    launcher boot and the in-app updater replace them later. Returns True
    when packages were seeded, False when the pointer already existed or no
    seed is available.
    """
    root = packages_root(data_dir)
    target = root / CURRENT_FILE
    if target.is_file():
        return False
    source = Path(seed_root) if seed_root is not None else seed_dir()
    if source is None or not (source / CURRENT_FILE).is_file():
        return False
    try:
        data = json.loads((source / CURRENT_FILE).read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LauncherError(f"bundled packages are unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise LauncherError("bundled package pointer is invalid")
    versions = {
        str(key): str(value)
        for key, value in data.items()
        if key != "runtime" and isinstance(value, (str, int, float))
    }
    try:
        for name in UPDATABLE_PACKAGES:
            version = versions.get(name, "").strip()
            if not version:
                continue
            source_pkg = source / name / version
            package_dir = source_pkg / name
            if not (package_dir / "__init__.py").is_file():
                raise LauncherError(
                    f"bundled package {name} {version} is incomplete"
                )
            destination = root / name / version
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source_pkg, destination)
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f"{CURRENT_FILE}.{uuid.uuid4().hex[:8]}.tmp"
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), "utf-8")
        os.replace(tmp, target)
    except LauncherError:
        raise
    except OSError as exc:
        raise LauncherError(f"could not install the bundled packages: {exc}") from exc
    return True


def configure_sys_path(
    data_dir: Path | str | None = None,
) -> dict[str, Path]:
    """Add the active package roots to ``sys.path`` (civiltools first)."""
    ensure_seeded(data_dir)
    paths = resolve_package_paths(data_dir)
    missing = [name for name in UPDATABLE_PACKAGES if name not in paths]
    if missing:
        raise LauncherError(
            "civilTools packages are not installed: "
            + ", ".join(missing)
            + f". Expected them under {packages_root(data_dir)}."
        )
    for name in reversed(UPDATABLE_PACKAGES):
        entry = str(paths[name])
        while entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
    return paths


def main(argv: list[str] | None = None) -> int:
    """Launcher entry point: configure paths, then run the app."""
    data_dir = os.environ.get(ENV_DATA_DIR)
    try:
        configure_sys_path(data_dir)
    except LauncherError as exc:
        print(f"civilTools launcher: {exc}", file=sys.stderr)
        return 2
    from civiltools.__main__ import main as app_main

    app_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())

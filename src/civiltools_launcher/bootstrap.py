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
import sys
from pathlib import Path

ENV_DATA_DIR = "CIVILTOOLS_DATA_DIR"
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


def configure_sys_path(
    data_dir: Path | str | None = None,
) -> dict[str, Path]:
    """Add the active package roots to ``sys.path`` (civiltools first)."""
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

"""Build the fixed launcher/runtime distribution.

Usage::

    conda activate civiltools
    python build/build_runtime.py

Produces ``dist/runtime/civiltools/`` containing ``civiltools.exe`` (the
launcher from ``src/civiltools_launcher``) and the heavy runtime dependencies
(Python, PySide6, numpy/scipy/pandas, pythonocc, comtypes, ...).

``civiltools`` and ``etabs_api`` are excluded from the bundle. The packages
they ship with are staged under ``seed_pkgs/`` and copied by the launcher
into ``%LOCALAPPDATA%\\civilTools\\civilTools\\pkgs`` on first launch;
later releases are installed there by the in-app updater
(see ``build/build_packages.py``). ``build/build_installer.py`` wraps this
folder in a per-user installer.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

BUILD_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BUILD_DIR.parent
SRC_DIR = PROJECT_ROOT / "src"
if str(BUILD_DIR) not in sys.path:
    sys.path.insert(0, str(BUILD_DIR))

import build_packages  # noqa: E402

ENTRY_POINT = SRC_DIR / "civiltools_launcher" / "__main__.py"
RESOURCES_DIR = PROJECT_ROOT / "resources"
ICON = RESOURCES_DIR / "icons" / "civiltools.ico"
DIST_DIR = PROJECT_ROOT / "dist" / "runtime"
WORK_DIR = PROJECT_ROOT / "build" / ".runtime_work"
SEED_DIR = WORK_DIR / "seed_pkgs"
RUNTIME_VERSION = build_packages.read_version(
    SRC_DIR / "civiltools_launcher" / "__init__.py"
)
EXCLUDED_PACKAGES = ("civiltools", "etabs_api")
_IGNORE_PATTERNS = ("__pycache__", "*.pyc", "*.pyo", "*.pyd", ".git", ".pytest_cache")

# The launcher only imports stdlib + platformdirs; these are imported later by
# the packages, so PyInstaller's static analysis cannot see them.
RUNTIME_HIDDEN_IMPORTS: tuple[str, ...] = (
    "PySide6.QtWidgets",
    "PySide6.QtGui",
    "PySide6.QtCore",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtUiTools",
    "PySide6.QtPrintSupport",
    "PySide6.QtSvg",
    "PySide6.QtNetwork",
    "OCC",
    "OCC.Display",
    "OCC.Display.backend",
    "OCC.Display.qtDisplay",
    "OCC.Core",
    "comtypes",
    "comtypes.client",
    "fpdf",
    "docx",
    "markdown_it",
    "pygments",
    "matplotlib",
    "ezdxf",
    "ifcopenshell",
    "pypdf",
    "numpy",
    "pandas",
    "scipy",
    "yaml",
    "PIL",
    "platformdirs",
    # Dependencies of the seeded pure-Python packages (civiltools / etabs_api)
    # are invisible to PyInstaller because only the launcher is analysed.
    "httpx",
    "cryptography",
    "pydantic",
    "openpyxl",
    "psutil",
    "math2docx",
    "shapely",
    "lightgbm",
    "pyqtgraph",
    "pythoncom",
    "pywintypes",
    "win32com",
    "win32com.client",
    "win32con",
    "win32gui",
    "win32process",
    "comtypes.automation",
    "comtypes.safearray",
    "matplotlib.backends.backend_qtagg",
    "mpl_toolkits",
)

EXCLUDES: tuple[str, ...] = (
    "tests",
    "pytest",
    "IPython",
    "jupyter",
    "notebook",
    "tkinter",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.Qt3DCore",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    *EXCLUDED_PACKAGES,
)


def stage_seed_packages(
    seed_dir: Path | str,
    *,
    package_names: tuple[str, ...] = ("civiltools", "etabs_api"),
    etabs_api_src: Path | str | None = None,
    runtime_version: str = RUNTIME_VERSION,
) -> dict[str, str]:
    """Copy the package sources under ``seed_dir/<name>/<version>/<name>``.

    Writes ``seed_dir/current.json`` with the runtime and package versions
    and returns the versions dict.
    """
    seed = Path(seed_dir)
    if seed.exists():
        shutil.rmtree(seed)
    seed.mkdir(parents=True)
    versions: dict[str, str] = {}
    for name in package_names:
        source = build_packages.package_source_dir(name, etabs_api_src)
        if not (source / "__init__.py").is_file():
            raise ValueError(f"{source} is not a Python package (no __init__.py)")
        version = build_packages.read_version(source / "__init__.py")
        destination = seed / name / version / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination, ignore=shutil.ignore_patterns(*_IGNORE_PATTERNS))
        versions[name] = version
    pointer = {"runtime": runtime_version, **versions}
    (seed / "current.json").write_text(
        json.dumps(pointer, indent=2, sort_keys=True), "utf-8"
    )
    return versions


def build_command(seed_dir: Path | str = SEED_DIR) -> list[str]:
    """The PyInstaller command for the launcher runtime."""
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        "civiltools",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(WORK_DIR / "pyinstaller"),
        "--specpath",
        str(WORK_DIR),
        *(["--icon", str(ICON)] if ICON.exists() else []),
        "--paths",
        str(SRC_DIR),
        "--add-data",
        f"{seed_dir}{os.pathsep}seed_pkgs",
        *(
            ["--add-data", f"{RESOURCES_DIR}{os.pathsep}resources"]
            if RESOURCES_DIR.exists()
            else []
        ),
    ]
    for name in RUNTIME_HIDDEN_IMPORTS:
        cmd += ["--hidden-import", name]
    for name in EXCLUDES:
        cmd += ["--exclude-module", name]
    cmd.append(str(ENTRY_POINT))
    return cmd


def build(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--etabs-api-src", default=None, help="etabs_api package directory")
    args = parser.parse_args(argv)
    try:
        versions = stage_seed_packages(
            SEED_DIR, etabs_api_src=args.etabs_api_src
        )
    except (OSError, ValueError) as exc:
        print(f"Could not stage seed packages: {exc}", file=sys.stderr)
        return 1
    cmd = build_command(SEED_DIR)
    print("Building civilTools runtime with PyInstaller...")
    print(f"  Entry: {ENTRY_POINT}")
    print(f"  Seed packages: {versions}")
    print(f"  Output: {DIST_DIR / 'civiltools'}")
    print()
    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if result.returncode != 0:
        print()
        print("RUNTIME BUILD FAILED")
        return result.returncode
    print()
    print("=" * 60)
    print("RUNTIME BUILD SUCCESSFUL")
    print(f"Output: {DIST_DIR / 'civiltools'}")
    print("Next: python build/build_packages.py --base-url <url> --key-file <key>")
    print("      python build/build_installer.py")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(build())

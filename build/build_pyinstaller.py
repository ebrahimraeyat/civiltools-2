"""
PyInstaller build script for civilTools — portable folder build.

Usage::

    conda activate civiltools
    python build/build_pyinstaller.py

Produces ``dist/civiltools/`` containing ``civiltools.exe`` and everything it
needs at runtime. That folder is the portable distribution: copy it anywhere
and run the exe. ``build/installer.iss`` turns it into a Setup.exe.

The data files matter. The dialogs load their ``.ui`` layout with ``QUiLoader``
from disk and the icons are read with ``QIcon(path)``, so neither is found by
PyInstaller's import analysis. They are listed explicitly in ``DATA_DIRS`` and
``DATA_FILES`` below; a missing entry shows up as a dialog that cannot open.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
PACKAGE_DIR = SRC_DIR / "civiltools"
ENTRY_POINT = PACKAGE_DIR / "__main__.py"
RESOURCES_DIR = PROJECT_ROOT / "resources"
ICON = RESOURCES_DIR / "icons" / "civiltools.ico"

# (source directory, destination inside the bundle)
DATA_DIRS: tuple[tuple[Path, str], ...] = (
    (PACKAGE_DIR / "gui" / "ui", "civiltools/gui/ui"),
    (PACKAGE_DIR / "gui" / "icons", "civiltools/gui/icons"),
    (PACKAGE_DIR / "help" / "content", "civiltools/help/content"),
    (PACKAGE_DIR / "db", "civiltools/db"),
    (PACKAGE_DIR / "dxf" / "templates", "civiltools/dxf/templates"),
)

# (source file, destination directory inside the bundle)
DATA_FILES: tuple[tuple[Path, str], ...] = (
    (PACKAGE_DIR / "building" / "live_load_data.json", "civiltools/building"),
)

# Imported lazily or through COM, so PyInstaller's static analysis can miss them.
HIDDEN_IMPORTS: tuple[str, ...] = (
    "PySide6.QtWidgets",
    "PySide6.QtGui",
    "PySide6.QtCore",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtUiTools",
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
    "matplotlib.backends.backend_qtagg",
    "mpl_toolkits",
    "ezdxf",
    "ifcopenshell",
    "pypdf",
    "numpy",
    "pandas",
    "scipy",
    "platformdirs",
    "PIL",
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
)

# Big or irrelevant trees that would otherwise be dragged in.
EXCLUDES: tuple[str, ...] = (
    "civiltools.licensing.keygen",   # never ship the key generator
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
)


def _add_data_arg(source: Path, destination: str) -> list[str]:
    return ["--add-data", f"{source}{os.pathsep}{destination}"]


def _runtime_imported_packages() -> list[str]:
    """Submodules reached only through a string, e.g. ``dialog_class``.

    ``BaseCommand.dialog_class`` and the menu model name are strings that
    ``importlib`` resolves at click time, so PyInstaller's static analysis
    cannot see them. Collecting the packages whole keeps every dialog and
    command in the bundle instead of a hand-kept list that goes stale.
    """
    from PyInstaller.utils.hooks import collect_submodules

    packages = ("civiltools.commands", "civiltools.gui.dialogs")
    names: list[str] = []
    for package in packages:
        names.extend(collect_submodules(package, on_error="ignore"))
    return names


def build() -> int:
    """Run PyInstaller with the civilTools configuration."""
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--name", "civiltools",
        "--noconfirm",
        "--clean",
        # One folder next to the exe: the portable distribution.
        "--onedir",
        # GUI application, no console window.
        "--windowed",
        *(["--icon", str(ICON)] if ICON.exists() else []),
        # etabs_api is a declared dependency and is imported lazily inside
        # EtabsConnection.connect(); collect it whole so every submodule ships.
        "--collect-all", "etabs_api",
    ]

    hidden = list(HIDDEN_IMPORTS) + _runtime_imported_packages()
    for name in hidden:
        cmd += ["--hidden-import", name]
    for name in EXCLUDES:
        cmd += ["--exclude-module", name]

    missing: list[Path] = []
    for source, destination in DATA_DIRS:
        if source.is_dir():
            cmd += _add_data_arg(source, destination)
        else:
            missing.append(source)
    for source, destination in DATA_FILES:
        if source.is_file():
            cmd += _add_data_arg(source, destination)
        else:
            missing.append(source)

    cmd += ["--paths", str(SRC_DIR)]
    cmd += [str(ENTRY_POINT)]

    print("Building civilTools with PyInstaller...")
    print(f"  Entry: {ENTRY_POINT}")
    print(f"  Output: {PROJECT_ROOT / 'dist' / 'civiltools'}")
    for source in missing:
        print(f"  WARNING: expected data not found, skipped: {source}")
    print()

    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if result.returncode != 0:
        print()
        print("BUILD FAILED")
        return result.returncode

    print()
    print("=" * 60)
    print("BUILD SUCCESSFUL")
    print(f"Output: {PROJECT_ROOT / 'dist' / 'civiltools'}")
    print("Run it: dist\\civiltools\\civiltools.exe")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(build())

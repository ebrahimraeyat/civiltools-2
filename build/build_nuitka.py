"""
Nuitka build script for civilTools — release builds with source protection.

Usage::

    conda activate civiltools
    python build/build_nuitka.py

Features over PyInstaller:
  - Compiles Python to C → native binary (harder to reverse-engineer)
  - Excludes keygen module entirely from the build
  - Better startup performance
  - Smaller binary size (usually)

Requirements::

    pip install nuitka ordered-set
    # Also needs a C compiler (MSVC on Windows, gcc on Linux)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
ENTRY_POINT = SRC_DIR / "civiltools" / "__main__.py"
RESOURCES_DIR = PROJECT_ROOT / "resources"
HELP_CONTENT = SRC_DIR / "civiltools" / "help" / "content"
ICON = RESOURCES_DIR / "icons" / "civiltools.ico"
OUTPUT_DIR = PROJECT_ROOT / "dist" / "nuitka"


def build():
    """Run Nuitka with the civilTools configuration."""
    cmd = [
        sys.executable, "-m", "nuitka",
        # Basic settings
        "--standalone",
        "--output-dir=" + str(OUTPUT_DIR),
        "--output-filename=civiltools.exe",
        # GUI mode (no console)
        "--windows-disable-console",
        # Icon
        *(["--windows-icon-from-ico=" + str(ICON)] if ICON.exists() else []),
        # Company info (embedded in .exe metadata)
        "--windows-company-name=civilTools",
        "--windows-product-name=civilTools",
        "--windows-product-version=1.0.0",
        "--windows-file-description=Structural Engineering Application",
        # ── Plugin support ────────────────────────────────────────────
        "--enable-plugin=pyside6",
        "--enable-plugin=matplotlib",
        # ── Security: exclude keygen from build ───────────────────────
        "--nofollow-import-to=civiltools.licensing.keygen",
        # ── Include packages that Nuitka may miss ─────────────────────
        "--include-package=OCC",
        "--include-package=OCC.Core",
        "--include-package=OCC.Display",
        "--include-package=comtypes",
        "--include-package=fpdf",
        "--include-package=docx",
        "--include-package=markdown_it",
        "--include-package=pygments",
        # ── Data files ────────────────────────────────────────────────
        f"--include-data-dir={HELP_CONTENT}=civiltools/help/content",
        *([ f"--include-data-dir={RESOURCES_DIR}=resources"]
          if RESOURCES_DIR.exists() else []),
        # ── Source path ───────────────────────────────────────────────
        f"--include-package-data=civiltools",
        # Entry point
        str(ENTRY_POINT),
    ]

    print("Building civilTools with Nuitka (release build)...")
    print(f"  Entry: {ENTRY_POINT}")
    print(f"  Output: {OUTPUT_DIR}")
    print()

    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if result.returncode == 0:
        print()
        print("=" * 60)
        print("NUITKA BUILD SUCCESSFUL")
        print(f"Output: {OUTPUT_DIR}")
        print("=" * 60)
    else:
        print()
        print("NUITKA BUILD FAILED")
        sys.exit(1)


if __name__ == "__main__":
    build()

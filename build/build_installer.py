"""
Build the Windows installer from the portable folder.

Usage::

    conda activate civiltools
    python build/build_runtime.py         # produces dist/runtime/civiltools/
    python build/build_installer.py       # produces dist/installer/*.exe

Requires Inno Setup 6 (``ISCC.exe``). Set ``INNO_SETUP_DIR`` if it is
installed somewhere other than the default location.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT_ROOT / "build" / "installer.iss"
PORTABLE_DIR = PROJECT_ROOT / "dist" / "runtime" / "civiltools"
PORTABLE_EXE = PORTABLE_DIR / "civiltools.exe"
OUTPUT_DIR = PROJECT_ROOT / "dist" / "installer"

_ISCC_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
)


def find_iscc() -> Path | None:
    """Locate the Inno Setup compiler."""
    configured = os.environ.get("INNO_SETUP_DIR")
    if configured:
        candidate = Path(configured) / "ISCC.exe"
        if candidate.is_file():
            return candidate
    for candidate in _ISCC_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None


def build() -> int:
    if not PORTABLE_EXE.is_file():
        print(f"Runtime build missing: {PORTABLE_EXE}")
        print("Run build/build_runtime.py first.")
        return 1

    iscc = find_iscc()
    if iscc is None:
        print("Inno Setup 6 not found (ISCC.exe).")
        print("Install it from https://jrsoftware.org/isdl.php, or set INNO_SETUP_DIR.")
        return 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Building installer with {iscc}")
    result = subprocess.run([str(iscc), str(SCRIPT)], cwd=str(PROJECT_ROOT))
    if result.returncode != 0:
        print()
        print("INSTALLER BUILD FAILED")
        return result.returncode

    produced = sorted(OUTPUT_DIR.glob("*.exe"))
    print()
    print("=" * 60)
    print("INSTALLER BUILD SUCCESSFUL")
    for path in produced:
        print(f"  {path}  ({path.stat().st_size / (1024 * 1024):.1f} MB)")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(build())

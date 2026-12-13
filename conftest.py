"""Pytest bootstrap: always test the working tree, not an installed copy.

The ``civiltools`` package is also installed into site-packages (as a plain
copy, not editable). Without this, ``import civiltools`` resolves to that
possibly-stale copy and the tests validate code that is not in this checkout.
Put ``src`` first on ``sys.path`` so the checkout always wins.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

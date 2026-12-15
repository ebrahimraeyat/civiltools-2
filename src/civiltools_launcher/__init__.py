"""Stable launcher for the runtime + updatable-packages layout.

The full installer only ships this launcher and the heavy runtime
dependencies (Python, Qt, numpy/OCC/...). ``civiltools`` and ``etabs_api``
are pure-Python packages extracted under ``%LOCALAPPDATA%/civilTools/civilTools/pkgs``
and swapped by the in-app updater without reinstalling the application.
"""

from __future__ import annotations

__version__ = "1.0.0"

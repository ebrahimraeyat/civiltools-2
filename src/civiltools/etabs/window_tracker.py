"""Publishes the main-window handle of the connected ETABS-family instance.

The GUI's live preview (:mod:`civiltools.gui.etabs_preview`) needs the
top-level window handle of the model the user is attached to, but most
dialogs only receive the ``EtabsModel`` COM object, not the
:class:`~civiltools.etabs.connection.EtabsConnection`.  The connection
publishes the handle here whenever it attaches, refreshes, or detaches; the
preview reads it back with :func:`current_hwnd`.

Kept free of Qt and COM imports so ``etabs`` stays importable headless.
"""

from __future__ import annotations

_hwnd: int = 0
_software: str = "ETABS"


def set_window(hwnd: int, software: str = "ETABS") -> None:
    """Record the handle of the attached software's main window (0 = none)."""
    global _hwnd, _software
    _hwnd = int(hwnd or 0)
    _software = software


def clear() -> None:
    """Forget the tracked window (disconnected or instance lost)."""
    global _hwnd
    _hwnd = 0


def current_hwnd() -> int:
    """Handle of the attached software's main window, or 0 when none."""
    return _hwnd


def current_software() -> str:
    """``"ETABS"``, ``"SAFE"``, or ``"SAP2000"`` — owner of the handle."""
    return _software

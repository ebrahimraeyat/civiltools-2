"""Save and restore the main window's geometry, docks and toolbars.

``QWidget.restoreGeometry`` trusts the stored screen position; when a
monitor that used to hold the window is unplugged the window can end up
off every current screen (or Qt spends time looking for the missing
screen). Here the saved rectangle is checked against the screens that
exist now and moved/clamped onto the current screen when it would not be
reachable. ``QMainWindow.saveState``/``restoreState`` keeps the dock and
toolbar layout (object names are required for it to match).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QByteArray, QRect, Qt
from PySide6.QtWidgets import QApplication

#: Settings key holding the persisted window state.
WINDOW_STATE_KEY = "window_state"
#: Version passed to QMainWindow.restoreState/saveState.
STATE_VERSION = 1
#: How much of the window must be visible on a screen to keep its position.
MIN_VISIBLE = 80


def _rect_from_data(data: Any) -> QRect | None:
    if not isinstance(data, dict):
        return None
    try:
        x = int(data["x"])
        y = int(data["y"])
        width = int(data["width"])
        height = int(data["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return QRect(x, y, width, height)


def fit_rect_to_screen(rect: QRect, available: QRect) -> QRect:
    """Clamp *rect* so it fits inside *available* screen geometry.

    A window completely outside the screen on an axis is centred on that
    axis instead of being pushed against a corner; an oversized window is
    shrunk to the available area.
    """
    width = max(1, min(rect.width(), available.width()))
    height = max(1, min(rect.height(), available.height()))
    x = rect.x()
    y = rect.y()
    if x + width <= available.left() or x >= available.right() + 1:
        x = available.left() + (available.width() - width) // 2
    if y + height <= available.top() or y >= available.bottom() + 1:
        y = available.top() + (available.height() - height) // 2
    x = max(available.left(), min(x, available.right() - width + 1))
    y = max(available.top(), min(y, available.bottom() - height + 1))
    return QRect(x, y, width, height)


def resolve_window_rect(
    saved: QRect,
    available_screens: list[QRect],
    primary_available: QRect,
    min_visible: int = MIN_VISIBLE,
) -> QRect:
    """Where the window should be placed given the screens that exist now.

    If the saved rectangle is still visible enough on one of the current
    screens it stays there (clamped to that screen). When the monitor it
    was on is gone, it moves onto the primary screen, centred and sized to
    fit.
    """
    best_screen: QRect | None = None
    best_area = 0
    need_width = min(min_visible, saved.width())
    need_height = min(min_visible, saved.height())
    for area in available_screens:
        intersection = saved.intersected(area)
        if intersection.isEmpty():
            continue
        if (
            intersection.width() >= need_width
            and intersection.height() >= need_height
        ):
            overlap = intersection.width() * intersection.height()
            if overlap > best_area:
                best_area = overlap
                best_screen = area
    target = best_screen if best_screen is not None else primary_available
    return fit_rect_to_screen(saved, target)


def capture_window_state(window: Any) -> dict[str, Any]:
    """Snapshot the window's normal geometry, maximized flag and dock state."""
    maximized = bool(window.isMaximized())
    full_screen = bool(window.isFullScreen())
    rect = (
        window.normalGeometry() if (maximized or full_screen) else window.geometry()
    )
    if not rect.isValid() or rect.width() <= 0 or rect.height() <= 0:
        rect = window.geometry()
    state = window.saveState(STATE_VERSION)
    encoded = bytes(state.toBase64()).decode("ascii") if not state.isEmpty() else ""
    return {
        "x": int(rect.x()),
        "y": int(rect.y()),
        "width": int(rect.width()),
        "height": int(rect.height()),
        "maximized": maximized,
        "full_screen": full_screen,
        "state": encoded,
        "state_version": STATE_VERSION,
    }


def apply_window_state(window: Any, data: Any) -> bool:
    """Restore geometry/dock state, keeping the window on an existing screen."""
    if not isinstance(data, dict):
        return False
    applied = False
    state_text = data.get("state")
    if isinstance(state_text, str) and state_text:
        try:
            raw = QByteArray.fromBase64(state_text.encode("ascii"))
            version = int(data.get("state_version", STATE_VERSION) or STATE_VERSION)
            if not raw.isEmpty() and window.restoreState(raw, version):
                applied = True
        except (ValueError, TypeError, UnicodeError):
            pass
    rect = _rect_from_data(data)
    if rect is not None:
        app = QApplication.instance()
        if app is not None:
            screen_areas = [screen.availableGeometry() for screen in app.screens()]
            primary = app.primaryScreen()
            primary_area = (
                primary.availableGeometry() if primary is not None else None
            )
            if screen_areas:
                if primary_area is None:
                    primary_area = screen_areas[0]
                rect = resolve_window_rect(rect, screen_areas, primary_area)
        window.setGeometry(rect)
        applied = True
    if bool(data.get("maximized")):
        window.setWindowState(
            (window.windowState() & ~Qt.WindowState.WindowFullScreen)
            | Qt.WindowState.WindowMaximized
        )
    elif bool(data.get("full_screen")):
        window.setWindowState(
            window.windowState() | Qt.WindowState.WindowFullScreen
        )
    return applied

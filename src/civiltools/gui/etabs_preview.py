"""
Live preview of the connected ETABS window using DWM thumbnails.

Windows' Desktop Window Manager can composite a live copy of any top-level
window into a rectangle of another window — the same mechanism behind the
taskbar's hover preview.  It costs the application almost nothing: the
thumbnail is rendered by the DWM on the GPU; there are no screenshots, no
timers, and no extra COM calls into ETABS.

Public pieces:
  - :class:`DwmThumbnail` — ctypes wrapper around ``DwmRegisterThumbnail`` /
    ``DwmUpdateThumbnailProperties`` / ``DwmUnregisterThumbnail``.
  - :class:`EtabsPreviewWidget` — a QWidget that mirrors the window published
    in :mod:`civiltools.etabs.window_tracker`.  It registers the thumbnail on
    show, follows its own geometry, and unregisters on hide/close.

On non-Windows platforms the wrapper is inert and the widget shows a muted
fallback background, so importing this module is always safe.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from civiltools.etabs import window_tracker

# DWM_TNP_* flags for DWM_THUMBNAIL_PROPERTIES.dwFlags
_TNP_RECTDESTINATION = 0x00000001
_TNP_VISIBLE = 0x00000008
_TNP_SOURCECLIENTAREAONLY = 0x00000010


class _DwmThumbnailProperties(ctypes.Structure):
    _fields_ = [
        ("dwFlags", wintypes.DWORD),
        ("rcDestination", wintypes.RECT),
        ("rcSource", wintypes.RECT),
        ("opacity", wintypes.BYTE),
        ("fVisible", wintypes.BOOL),
        ("fSourceClientAreaOnly", wintypes.BOOL),
    ]


def _succeeded(hr: int) -> bool:
    """HRESULT >= 0 means success (S_OK, S_FALSE, ...)."""
    return int(hr) >= 0


class _DwmApi:
    """Thin, mockable wrapper over the ``dwmapi.dll`` thumbnail calls."""

    def __init__(self):
        dll = ctypes.WinDLL("dwmapi")  # Windows only; raises on other OSes
        self._dll = dll
        dll.DwmRegisterThumbnail.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        dll.DwmRegisterThumbnail.restype = ctypes.c_long
        dll.DwmUpdateThumbnailProperties.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_DwmThumbnailProperties),
        ]
        dll.DwmUpdateThumbnailProperties.restype = ctypes.c_long
        dll.DwmUnregisterThumbnail.argtypes = [wintypes.HANDLE]
        dll.DwmUnregisterThumbnail.restype = ctypes.c_long

    def register(self, dest_hwnd: int, source_hwnd: int) -> tuple[bool, int]:
        handle = wintypes.HANDLE()
        hr = self._dll.DwmRegisterThumbnail(
            dest_hwnd, source_hwnd, ctypes.byref(handle)
        )
        return _succeeded(hr), int(handle.value or 0)

    def update(
        self,
        handle: int,
        rect: tuple[int, int, int, int],
        *,
        visible: bool = True,
        client_area_only: bool = True,
    ) -> bool:
        left, top, right, bottom = rect
        props = _DwmThumbnailProperties()
        props.dwFlags = (
            _TNP_RECTDESTINATION | _TNP_VISIBLE | _TNP_SOURCECLIENTAREAONLY
        )
        props.rcDestination = wintypes.RECT(left, top, right, bottom)
        props.fVisible = bool(visible)
        props.fSourceClientAreaOnly = bool(client_area_only)
        hr = self._dll.DwmUpdateThumbnailProperties(
            wintypes.HANDLE(handle), ctypes.byref(props)
        )
        return _succeeded(hr)

    def unregister(self, handle: int) -> bool:
        hr = self._dll.DwmUnregisterThumbnail(wintypes.HANDLE(handle))
        return _succeeded(hr)


_api_cache: _DwmApi | None = None
_api_loaded = False


def _get_api() -> _DwmApi | None:
    """Return the cached DWM API wrapper, or *None* when unavailable."""
    global _api_cache, _api_loaded
    if not _api_loaded:
        _api_loaded = True
        if sys.platform == "win32":
            try:
                _api_cache = _DwmApi()
            except Exception:  # noqa: BLE001
                _api_cache = None
    return _api_cache


def _window_exists(hwnd: int) -> bool:
    """True when *hwnd* still refers to a live window."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        return bool(ctypes.windll.user32.IsWindow(wintypes.HWND(hwnd)))
    except Exception:  # noqa: BLE001
        return False


def has_preview_target() -> bool:
    """True when a tracked window exists and DWM thumbnails are available."""
    hwnd = window_tracker.current_hwnd()
    return bool(hwnd) and _window_exists(hwnd) and _get_api() is not None


class DwmThumbnail:
    """Registers a DWM live thumbnail from *source_hwnd* into *dest_hwnd*.

    *rect* values are given in the destination window's client coordinates
    in physical pixels: ``(left, top, right, bottom)``.
    """

    def __init__(
        self,
        dest_hwnd: int,
        source_hwnd: int,
        *,
        client_area_only: bool = True,
        api: _DwmApi | None = None,
    ):
        self._dest = int(dest_hwnd)
        self._source = int(source_hwnd)
        self._client_area_only = client_area_only
        self._api = api if api is not None else _get_api()
        self._handle = 0

    @property
    def is_active(self) -> bool:
        return self._handle != 0

    @property
    def source_hwnd(self) -> int:
        return self._source

    def register(self, rect: tuple[int, int, int, int] | None = None) -> bool:
        """Create the thumbnail link and optionally place it at *rect*."""
        if self._api is None or not self._dest or not self._source:
            return False
        self.close()
        ok, handle = self._api.register(self._dest, self._source)
        if not ok or not handle:
            return False
        self._handle = handle
        if rect is not None:
            return self.update(rect)
        return True

    def update(
        self, rect: tuple[int, int, int, int], *, visible: bool = True
    ) -> bool:
        """Move/resize (or show/hide) the thumbnail inside the destination."""
        if not self._handle or self._api is None:
            return False
        ok = self._api.update(
            self._handle,
            rect,
            visible=visible,
            client_area_only=self._client_area_only,
        )
        if not ok:
            self.close()
        return ok

    def close(self) -> None:
        """Unregister the thumbnail from the DWM (idempotent)."""
        if self._handle and self._api is not None:
            try:
                self._api.unregister(self._handle)
            except Exception:  # noqa: BLE001
                pass
        self._handle = 0

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


class EtabsPreviewWidget(QWidget):
    """Live mirror of the connected ETABS window via a DWM thumbnail.

    Display-only: the widget is transparent to mouse events.  When no window
    is tracked (or the platform lacks DWM thumbnails), it paints a muted
    dark background instead of the preview.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        client_area_only: bool = True,
        api: _DwmApi | None = None,
    ):
        super().__init__(parent)
        self._client_area_only = client_area_only
        self._api_override = api
        self._thumb: DwmThumbnail | None = None
        self._source_hwnd = 0
        self._dest_hwnd = 0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setMinimumSize(240, 150)

    # ── Public API ──────────────────────────────────────────────────────────

    @property
    def is_active(self) -> bool:
        """True while a DWM thumbnail is registered for the preview."""
        return self._thumb is not None and self._thumb.is_active

    def start(self) -> bool:
        """Attach (or refresh) the thumbnail.  Safe to call repeatedly."""
        return self._sync()

    def stop(self) -> None:
        """Detach the thumbnail and unregister it from the DWM."""
        self._release()

    def refresh(self) -> bool:
        """Re-read the tracked window and reattach if it changed."""
        self._release()
        return self._sync()

    # ── Internal ────────────────────────────────────────────────────────────

    def _sync(self) -> bool:
        source = window_tracker.current_hwnd()
        if not source or not _window_exists(source):
            self._release()
            self.update()
            return False

        top = self.window()
        dest = int(top.winId())
        if (
            self._thumb is not None
            and self._thumb.is_active
            and self._source_hwnd == source
            and self._dest_hwnd == dest
        ):
            self._thumb.update(self._dest_rect())
            return True

        self._release()
        thumb = DwmThumbnail(
            dest,
            source,
            client_area_only=self._client_area_only,
            api=self._api_override,
        )
        if not thumb.register(self._dest_rect()):
            self.update()
            return False
        self._thumb = thumb
        self._source_hwnd = source
        self._dest_hwnd = dest
        self.update()
        return True

    def _release(self) -> None:
        if self._thumb is not None:
            self._thumb.close()
            self._thumb = None
        self._source_hwnd = 0
        self._dest_hwnd = 0

    def _dest_rect(self) -> tuple[int, int, int, int]:
        """Widget rectangle in the top-level window's physical client pixels."""
        top = self.window()
        dpr = top.devicePixelRatioF()
        if top is self:
            left = top_px = 0
        else:
            origin = self.mapTo(top, QPoint(0, 0))
            left = round(origin.x() * dpr)
            top_px = round(origin.y() * dpr)
        right = left + round(self.width() * dpr)
        bottom = top_px + round(self.height() * dpr)
        return (left, top_px, right, bottom)

    def _update_rect(self) -> None:
        if self._thumb is not None and self._thumb.is_active:
            self._thumb.update(self._dest_rect())

    # ── Qt events ───────────────────────────────────────────────────────────

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)
        self._release()

    def closeEvent(self, event):  # noqa: N802
        self._release()
        super().closeEvent(event)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._update_rect()

    def moveEvent(self, event):  # noqa: N802
        super().moveEvent(event)
        self._update_rect()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0d1b2e"))
        painter.end()

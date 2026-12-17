"""
Docked live preview of the connected ETABS window.

Integrated right-side panel shown in MainWindow above the Log dock: it
mirrors the connected ETABS window through the same DWM thumbnail used by
BusyDialog historically (see :mod:`civiltools.gui.etabs_preview`).  When no
ETABS window is tracked it shows a short placeholder instead.

The dock chrome (title bar, close button, undock) is owned by MainWindow;
this module only builds the panel content.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from civiltools.etabs import window_tracker
from civiltools.gui import etabs_preview
from civiltools.gui.etabs_preview import EtabsPreviewWidget


class EtabsPreviewPanel(QWidget):
    """Header (software + model) over a live ETABS thumbnail or placeholder."""

    def __init__(self, parent: QWidget | None = None, *, api=None):
        super().__init__(parent)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 2, 0)
        header.setSpacing(6)

        self._lbl_title = QLabel("ETABS Live Preview")
        self._lbl_title.setObjectName("previewTitle")
        self._lbl_title.setStyleSheet(
            "QLabel#previewTitle { font-size: 12px; font-weight: 700; }"
        )
        header.addWidget(self._lbl_title)

        self._lbl_model = QLabel("")
        self._lbl_model.setObjectName("previewModel")
        self._lbl_model.setStyleSheet(
            "QLabel#previewModel { font-size: 11px; }"
        )
        self._lbl_model.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._lbl_model.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        header.addWidget(self._lbl_model, 1)
        lay.addLayout(header)

        self._stack = QStackedWidget(self)
        self._stack.setMinimumHeight(180)

        self._placeholder = QLabel(
            "No ETABS window connected.\nConnect to ETABS to see the live model."
        )
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setWordWrap(True)
        self._placeholder.setStyleSheet(
            "QLabel { color: #93a4bf; font-size: 12px; background: #0d1b2e;"
            " border: 1px solid #2a4a7a; border-radius: 8px; padding: 12px; }"
        )
        self._stack.addWidget(self._placeholder)

        self._preview = EtabsPreviewWidget(self, api=api)
        self._stack.addWidget(self._preview)
        self._stack.setCurrentWidget(self._placeholder)
        lay.addWidget(self._stack, 1)

        # Check the tracked window while visible so a closed/disconnected
        # ETABS immediately falls back to the placeholder.
        self._target_timer = QTimer(self)
        self._target_timer.setInterval(1_000)
        self._target_timer.timeout.connect(self._on_tick)

        self.setMinimumWidth(300)

    # ── Public API ──────────────────────────────────────────────────────────

    @property
    def is_preview_active(self) -> bool:
        """True while a DWM thumbnail is registered for the preview."""
        return self._preview.is_active

    def set_context(self, software: str = "ETABS", model_name: str = "") -> None:
        """Update the header text for the current connection."""
        software = (software or "ETABS").strip()
        self._lbl_title.setText(f"{software} Live Preview")
        self._lbl_model.setText(model_name or "")
        self._lbl_model.setToolTip(model_name or "")

    def sync_target(self) -> bool:
        """Show the thumbnail when a tracked window exists; else placeholder."""
        return self._sync_target()

    # ── Internals ───────────────────────────────────────────────────────────

    def _sync_target(self) -> bool:
        hwnd = window_tracker.current_hwnd()
        has_target = bool(hwnd) and etabs_preview._window_exists(hwnd)
        if has_target:
            self._stack.setCurrentWidget(self._preview)
            self._preview.start()
            return True
        self._preview.stop()
        self._stack.setCurrentWidget(self._placeholder)
        return False

    def _on_tick(self):
        if self.isVisible():
            self._sync_target()

    # ── Qt events ───────────────────────────────────────────────────────────

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._sync_target()
        self._target_timer.start()

    def hideEvent(self, event):  # noqa: N802
        self._target_timer.stop()
        self._preview.stop()
        super().hideEvent(event)

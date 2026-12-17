"""
Floating always-available live preview of the connected ETABS window.

A small frameless card (same DWM thumbnail as :class:`EtabsPreviewWidget`
inside :class:`~civiltools.gui.busy_dialog.BusyDialog`) that shows the
model while commands run or while the user works elsewhere.  It is opened
automatically by ``MainWindow`` as soon as an ETABS connection is detected
and hides itself if the connection goes away.

UX details:
  - Drag the header to move; the size grip resizes the card.
  - The pin button toggles "always on top" (on by default).
  - The close button hides it until the next connection (or menu re-open).
  - Geometry and pin state persist in QSettings under CivilTools.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizeGrip,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from civiltools.etabs import window_tracker
from civiltools.gui import etabs_preview
from civiltools.gui.etabs_preview import EtabsPreviewWidget

_DEFAULT_SIZE = (480, 360)
_MIN_SIZE = (340, 260)


class EtabsPreviewWindow(QWidget):
    """Frameless floating card mirroring the connected ETABS window."""

    visibility_changed = Signal(bool)
    closed_by_user = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        qsettings: QSettings | None = None,
        api=None,
    ):
        super().__init__(parent)
        self._qsettings = qsettings
        self._drag_offset: QPoint | None = None

        self.setWindowTitle("ETABS Live Preview")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(*_MIN_SIZE)
        self.resize(*_DEFAULT_SIZE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)

        card = QFrame()
        card.setObjectName("previewCard")
        card.setStyleSheet(
            """
            QFrame#previewCard {
                background: qlineargradient(
                    x1:0, y1:0, x2:1, y2:1,
                    stop:0 #ffffff,
                    stop:1 #f4f8ff
                );
                border: 1px solid #d7e3ff;
                border-radius: 14px;
            }
            QLabel#previewTitle {
                color: #15315b;
                font-size: 13px;
                font-weight: 700;
                background: transparent;
            }
            QLabel#previewModel {
                color: #4e6485;
                font-size: 11px;
                background: transparent;
            }
            QToolButton#previewPin, QToolButton#previewClose {
                border: none;
                border-radius: 6px;
                padding: 3px 6px;
                background: transparent;
                color: #15315b;
                font-size: 14px;
            }
            QToolButton#previewPin:hover, QToolButton#previewClose:hover {
                background: #e6eeff;
            }
            QToolButton#previewPin:checked {
                background: #dbe8ff;
            }
            QLabel#previewPlaceholder {
                color: #93a4bf;
                font-size: 12px;
                background: #0d1b2e;
                border-radius: 8px;
            }
            """
        )
        outer.addWidget(card)

        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(12, 8, 12, 10)
        card_lay.setSpacing(8)

        # ── header (drag handle) ───────────────────────────────────────
        self._header = QWidget(card)
        self._header.setObjectName("previewHeader")
        self._header.setFixedHeight(28)
        self._header.installEventFilter(self)
        head_lay = QHBoxLayout(self._header)
        head_lay.setContentsMargins(2, 0, 0, 0)
        head_lay.setSpacing(6)

        self._lbl_title = QLabel("ETABS Live Preview")
        self._lbl_title.setObjectName("previewTitle")
        self._lbl_title.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        head_lay.addWidget(self._lbl_title)

        self._lbl_model = QLabel("")
        self._lbl_model.setObjectName("previewModel")
        self._lbl_model.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._lbl_model.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        head_lay.addWidget(self._lbl_model, 1)

        self._pin_btn = QToolButton(card)
        self._pin_btn.setObjectName("previewPin")
        self._pin_btn.setText("\U0001f4cc")
        self._pin_btn.setCheckable(True)
        self._pin_btn.setChecked(True)
        self._pin_btn.setToolTip("Keep preview on top of other windows")
        self._pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pin_btn.toggled.connect(self._set_stays_on_top)
        head_lay.addWidget(self._pin_btn)

        self._close_btn = QToolButton(card)
        self._close_btn.setObjectName("previewClose")
        self._close_btn.setText("×")
        self._close_btn.setToolTip("Close preview (reopen from Tools menu)")
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self._on_close_clicked)
        head_lay.addWidget(self._close_btn)

        card_lay.addWidget(self._header)

        # ── preview / placeholder stack ────────────────────────────────
        self._stack = QStackedWidget(card)
        self._stack.setMinimumHeight(180)

        self._placeholder = QLabel(
            "No ETABS window connected.\nConnect to ETABS to see the live model."
        )
        self._placeholder.setObjectName("previewPlaceholder")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder.setWordWrap(True)
        self._stack.addWidget(self._placeholder)

        self._preview = EtabsPreviewWidget(api=api)
        self._stack.addWidget(self._preview)
        self._stack.setCurrentWidget(self._placeholder)
        card_lay.addWidget(self._stack, 1)

        # ── size grip ──────────────────────────────────────────────────
        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 0, 0)
        grip_row.addStretch(1)
        grip = QSizeGrip(card)
        grip.setFixedSize(14, 14)
        grip_row.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
        card_lay.addLayout(grip_row)

        # Check the tracked ETABS window while the card is visible so a
        # closed/disconnected ETABS hides the preview on its own.
        self._target_timer = QTimer(self)
        self._target_timer.setInterval(1_000)
        self._target_timer.timeout.connect(self._on_target_tick)

        self._restore_state()

    # ── Public API ──────────────────────────────────────────────────────────

    @property
    def is_preview_active(self) -> bool:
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

    # ── State persistence ───────────────────────────────────────────────────

    def _settings(self) -> QSettings | None:
        if self._qsettings is None:
            self._qsettings = QSettings("CivilTools", "EtabsPreviewWindow")
        return self._qsettings

    def _restore_state(self) -> None:
        store = self._settings()
        if store is None:
            self._center_on_parent()
            return
        try:
            always_on_top = store.value("always_on_top", True, type=bool)
        except TypeError:
            always_on_top = True
        if not always_on_top:
            self._pin_btn.setChecked(False)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)

        geom = store.value("geometry")
        restored = False
        if geom is not None:
            try:
                restored = bool(self.restoreGeometry(geom))
            except TypeError:
                restored = False
        if restored:
            center = self.frameGeometry().center()
            if QApplication.screenAt(center) is None:
                self._center_on_parent()
        else:
            self._center_on_parent()

    def _save_state(self) -> None:
        store = self._settings()
        if store is None:
            return
        store.setValue("geometry", self.saveGeometry())
        store.setValue("always_on_top", self._pin_btn.isChecked())

    def _center_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is not None and parent.isVisible():
            pg = parent.frameGeometry()
            x = pg.center().x() - self.width() // 2
            y = pg.center().y() - self.height() // 2
            self.move(x, y)
            return
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(
                geo.center().x() - self.width() // 2,
                geo.center().y() - self.height() // 2,
            )

    # ── Target sync ─────────────────────────────────────────────────────────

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

    def _on_target_tick(self):
        if not self.isVisible():
            return
        if not self._sync_target():
            self._preview.stop()
            self.hide()

    # ── Window behaviour ────────────────────────────────────────────────────

    def _set_stays_on_top(self, enabled: bool):
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if was_visible:
            self.show()

    def _on_close_clicked(self):
        self.hide()
        self._save_state()
        self.closed_by_user.emit()

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self._header:
            et = event.type()
            if (
                et == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._drag_offset = (
                    event.globalPosition().toPoint()
                    - self.frameGeometry().topLeft()
                )
                return True
            if (
                et == QEvent.Type.MouseMove
                and self._drag_offset is not None
                and event.buttons() & Qt.MouseButton.LeftButton
            ):
                self.move(event.globalPosition().toPoint() - self._drag_offset)
                return True
            if et == QEvent.Type.MouseButtonRelease:
                self._drag_offset = None
                return True
        return super().eventFilter(obj, event)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._sync_target()
        self._target_timer.start()
        self.visibility_changed.emit(True)

    def hideEvent(self, event):  # noqa: N802
        self._preview.stop()
        self._target_timer.stop()
        self._save_state()
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def closeEvent(self, event):  # noqa: N802
        self._preview.stop()
        self._target_timer.stop()
        self._save_state()
        super().closeEvent(event)

"""Tests for the DWM live preview of the connected ETABS window."""

from __future__ import annotations

import pytest

from civiltools.etabs import window_tracker


@pytest.fixture(autouse=True)
def _clear_tracker():
    window_tracker.clear()
    yield
    window_tracker.clear()


class FakeDwmApi:
    """Records DWM thumbnail calls instead of touching the desktop."""

    def __init__(self, *, register_ok: bool = True, update_ok: bool = True):
        self.register_ok = register_ok
        self.update_ok = update_ok
        self.registered: list[tuple[int, int, int]] = []
        self.updated: list[tuple[int, tuple[int, int, int, int], bool, bool]] = []
        self.unregistered: list[int] = []
        self._next_handle = 10

    def register(self, dest_hwnd: int, source_hwnd: int) -> tuple[bool, int]:
        if not self.register_ok:
            return False, 0
        handle = self._next_handle
        self._next_handle += 1
        self.registered.append((dest_hwnd, source_hwnd, handle))
        return True, handle

    def update(
        self,
        handle: int,
        rect: tuple[int, int, int, int],
        *,
        visible: bool = True,
        client_area_only: bool = True,
    ) -> bool:
        self.updated.append((handle, rect, visible, client_area_only))
        return self.update_ok

    def unregister(self, handle: int) -> bool:
        self.unregistered.append(handle)
        return True


def test_window_tracker_roundtrip():
    assert window_tracker.current_hwnd() == 0
    window_tracker.set_window(0x1234, "SAFE")
    assert window_tracker.current_hwnd() == 0x1234
    assert window_tracker.current_software() == "SAFE"
    window_tracker.set_window(0)
    assert window_tracker.current_hwnd() == 0
    window_tracker.set_window(0x5678)
    window_tracker.clear()
    assert window_tracker.current_hwnd() == 0


def test_connection_publishes_window_to_tracker():
    from civiltools.etabs.connection import EtabsConnection

    conn = EtabsConnection()
    conn._connected = True
    conn._software = "ETABS"
    conn._hwnd = 0xABCD
    conn._publish_window()
    assert window_tracker.current_hwnd() == 0xABCD
    assert window_tracker.current_software() == "ETABS"

    conn.disconnect()
    assert window_tracker.current_hwnd() == 0


def test_dwm_thumbnail_registers_updates_and_unregisters():
    from civiltools.gui.etabs_preview import DwmThumbnail

    api = FakeDwmApi()
    thumb = DwmThumbnail(100, 200, api=api)
    assert thumb.register((0, 0, 320, 200))
    assert thumb.is_active
    assert api.registered == [(100, 200, 10)]
    assert api.updated == [(10, (0, 0, 320, 200), True, True)]

    assert thumb.update((5, 5, 325, 205))
    assert api.updated[-1][1] == (5, 5, 325, 205)

    thumb.close()
    thumb.close()  # idempotent
    assert api.unregistered == [10]
    assert not thumb.is_active


def test_dwm_thumbnail_reports_failures():
    from civiltools.gui.etabs_preview import DwmThumbnail

    failing_register = FakeDwmApi(register_ok=False)
    thumb = DwmThumbnail(100, 200, api=failing_register)
    assert not thumb.register((0, 0, 10, 10))
    assert not thumb.is_active

    failing_update = FakeDwmApi(update_ok=False)
    thumb = DwmThumbnail(100, 200, api=failing_update)
    assert not thumb.register((0, 0, 10, 10))
    assert not thumb.is_active
    assert failing_update.unregistered == [10]


def test_preview_widget_attaches_tracked_window(qtbot, monkeypatch):
    from civiltools.gui import etabs_preview

    monkeypatch.setattr(
        etabs_preview, "_window_exists", lambda hwnd: hwnd == 0x1234
    )
    window_tracker.set_window(0x1234)
    api = FakeDwmApi()
    widget = etabs_preview.EtabsPreviewWidget(api=api)
    qtbot.addWidget(widget)
    widget.resize(320, 200)
    widget.show()
    qtbot.waitUntil(lambda: widget.is_active, timeout=2000)

    assert len(api.registered) == 1
    dest_hwnd, source_hwnd, handle = api.registered[0]
    assert dest_hwnd == int(widget.winId())
    assert source_hwnd == 0x1234

    _, rect, visible, client_only = api.updated[-1]
    dpr = widget.devicePixelRatioF()
    assert rect == (0, 0, round(320 * dpr), round(200 * dpr))
    assert visible is True
    assert client_only is True

    widget.hide()
    qtbot.waitUntil(lambda: not widget.is_active, timeout=2000)
    assert api.unregistered == [handle]


def test_preview_widget_stays_inert_without_target(qtbot, monkeypatch):
    from civiltools.gui import etabs_preview

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: True)
    api = FakeDwmApi()
    widget = etabs_preview.EtabsPreviewWidget(api=api)
    qtbot.addWidget(widget)
    widget.resize(320, 200)
    widget.show()
    qtbot.wait(50)
    assert not api.registered
    assert not widget.is_active


def test_busy_dialog_hides_preview_without_etabs(qtbot):
    from civiltools.gui.busy_dialog import BusyDialog

    dlg = BusyDialog("Test")
    qtbot.addWidget(dlg)
    dlg.__enter__()
    assert not dlg._preview_frame.isVisible()
    dlg.__exit__(None, None, None)


def test_busy_dialog_shows_preview_when_etabs_connected(qtbot, monkeypatch):
    from civiltools.gui import busy_dialog as bd

    monkeypatch.setattr(bd, "has_preview_target", lambda: True)
    dlg = bd.BusyDialog("Test")
    qtbot.addWidget(dlg)
    dlg.__enter__()
    assert dlg._preview_frame.isVisible()
    dlg.__exit__(None, None, None)


# ── Floating permanent preview window ────────────────────────────────────


def _ini_settings(tmp_path):
    from PySide6.QtCore import QSettings

    return QSettings(str(tmp_path / "preview.ini"), QSettings.Format.IniFormat)


def _make_preview_window(qtbot, tmp_path, api):
    from civiltools.gui.etabs_preview_window import EtabsPreviewWindow

    win = EtabsPreviewWindow(qsettings=_ini_settings(tmp_path), api=api)
    qtbot.addWidget(win)
    return win


def test_preview_window_shows_thumbnail_and_hides_on_target_loss(
    qtbot, tmp_path, monkeypatch
):
    from civiltools.gui import etabs_preview

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    window_tracker.set_window(0x1234, "ETABS")
    api = FakeDwmApi()
    win = _make_preview_window(qtbot, tmp_path, api)
    win.set_context("ETABS", "tower.edb")

    win.show()
    qtbot.waitUntil(lambda: win.is_preview_active, timeout=2000)
    assert win._stack.currentWidget() is win._preview
    assert "ETABS" in win._lbl_title.text()
    assert win._lbl_model.text() == "tower.edb"
    assert len(api.registered) == 1
    assert api.registered[0][1] == 0x1234

    # Target disappears: the 1 s tick hides the card and unregisters.
    window_tracker.clear()
    win._on_target_tick()
    qtbot.waitUntil(lambda: not win.isVisible(), timeout=2000)
    assert api.unregistered == [api.registered[0][2]]
    assert not win.is_preview_active


def test_preview_window_shows_placeholder_without_target(
    qtbot, tmp_path, monkeypatch
):
    from civiltools.gui import etabs_preview

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    api = FakeDwmApi()
    win = _make_preview_window(qtbot, tmp_path, api)
    win.show()
    qtbot.wait(50)
    assert win._stack.currentWidget() is win._placeholder
    assert not api.registered
    assert not win.is_preview_active


def test_preview_window_close_button_hides_and_signals(
    qtbot, tmp_path, monkeypatch
):
    from civiltools.gui import etabs_preview

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    win = _make_preview_window(qtbot, tmp_path, FakeDwmApi())
    closed: list[bool] = []
    win.closed_by_user.connect(lambda: closed.append(True))
    win.show()
    qtbot.wait(30)
    win._close_btn.click()
    assert not win.isVisible()
    assert closed == [True]


def test_preview_window_pin_toggles_stay_on_top(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt

    from civiltools.gui import etabs_preview

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    win = _make_preview_window(qtbot, tmp_path, FakeDwmApi())
    assert win._pin_btn.isChecked()
    assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)

    win._pin_btn.setChecked(False)
    assert not bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)


def test_mainwindow_shows_preview_when_connected_and_resets_on_disconnect(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtCore import QSettings as RealQSettings

    from civiltools.config import Settings
    from civiltools.gui import etabs_preview
    from civiltools.gui import etabs_preview_window as epw
    from civiltools.gui.main_window import MainWindow

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    monkeypatch.setattr(etabs_preview, "_get_api", lambda: FakeDwmApi())
    monkeypatch.setattr(
        epw,
        "QSettings",
        lambda *a, **k: RealQSettings(
            str(tmp_path / "preview.ini"), RealQSettings.Format.IniFormat
        ),
    )
    monkeypatch.setattr(
        "civiltools.commands.optimization_settings.config_dir", lambda: tmp_path
    )

    window = MainWindow(settings=Settings(path=tmp_path / "settings.json"))
    qtbot.addWidget(window)

    conn = window._conn
    conn._connected = True
    conn._software = "ETABS"
    conn._model_path = str(tmp_path / "tower.edb")
    conn._hwnd = 0x2222
    window_tracker.set_window(0x2222, "ETABS")

    # Detection of a connected ETABS opens the floating preview at once.
    window._update_conn_status()
    qtbot.waitUntil(
        lambda: window._preview_window is not None
        and window._preview_window.isVisible(),
        timeout=2000,
    )
    assert window._act_preview.isChecked()
    assert window._preview_window._lbl_model.text() == "tower.edb"

    # User closes it: it stays closed while the same connection persists.
    window._preview_window._close_btn.click()
    assert not window._preview_window.isVisible()
    assert not window._act_preview.isChecked()
    window._update_conn_status()
    assert not window._preview_window.isVisible()

    # Losing the connection resets suppression; reconnecting shows it again.
    conn._connected = False
    conn._hwnd = 0
    window_tracker.clear()
    window._update_conn_status()
    assert not window._preview_window.isVisible()

    conn._connected = True
    conn._hwnd = 0x2222
    window_tracker.set_window(0x2222, "ETABS")
    window._update_conn_status()
    qtbot.waitUntil(lambda: window._preview_window.isVisible(), timeout=2000)
    assert window._act_preview.isChecked()


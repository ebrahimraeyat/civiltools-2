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


# ── Docked preview panel ──────────────────────────────────────────────────


def test_preview_panel_shows_thumbnail_and_falls_back_to_placeholder(
    qtbot, monkeypatch
):
    from civiltools.gui import etabs_preview
    from civiltools.gui.etabs_preview_panel import EtabsPreviewPanel

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    window_tracker.set_window(0x1234, "ETABS")
    api = FakeDwmApi()
    panel = EtabsPreviewPanel(api=api)
    qtbot.addWidget(panel)
    panel.set_context("ETABS", "tower.edb")

    panel.show()
    qtbot.waitUntil(lambda: panel.is_preview_active, timeout=2000)
    assert panel._stack.currentWidget() is panel._preview
    assert not hasattr(panel, "_lbl_title")
    assert panel._lbl_model.text() == "tower.edb"
    assert api.registered == [(int(panel.window().winId()), 0x1234, 10)]

    # Target disappears: the next tick falls back to the placeholder.
    window_tracker.clear()
    panel._on_tick()
    qtbot.waitUntil(lambda: not panel.is_preview_active, timeout=2000)
    assert panel._stack.currentWidget() is panel._placeholder
    assert api.unregistered == [10]


def test_preview_panel_shows_placeholder_without_target(qtbot, monkeypatch):
    from civiltools.gui import etabs_preview
    from civiltools.gui.etabs_preview_panel import EtabsPreviewPanel

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    api = FakeDwmApi()
    panel = EtabsPreviewPanel(api=api)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.wait(50)
    assert panel._stack.currentWidget() is panel._placeholder
    assert not api.registered
    assert not panel.is_preview_active


def test_busy_dialog_window_is_not_shown_by_default(qtbot):
    from civiltools.gui import busy_dialog as bd

    dlg = bd.BusyDialog("Test", show_window=False)
    qtbot.addWidget(dlg)
    with dlg as entered:
        assert entered is dlg
        assert not dlg.isVisible()
    assert not dlg.isVisible()


def test_mainwindow_docks_preview_above_log_and_updates_on_connection(
    qtbot, tmp_path, monkeypatch
):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDockWidget

    from civiltools.config import Settings
    from civiltools.gui import etabs_preview
    from civiltools.gui.main_window import MainWindow

    monkeypatch.setattr(etabs_preview, "_window_exists", lambda hwnd: bool(hwnd))
    monkeypatch.setattr(etabs_preview, "_get_api", lambda: FakeDwmApi())
    monkeypatch.setattr(
        "civiltools.commands.optimization_settings.config_dir", lambda: tmp_path
    )

    window = MainWindow(settings=Settings(path=tmp_path / "settings.json"))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)

    preview_dock = window._preview_dock
    log_dock = window.findChild(QDockWidget, "LogDock")
    assert log_dock is not None
    assert preview_dock.objectName() == "EtabsPreviewDock"
    right = Qt.DockWidgetArea.RightDockWidgetArea
    assert window.dockWidgetArea(preview_dock) == right
    assert window.dockWidgetArea(log_dock) == right
    # Preview sits above the Log dock in the right column.
    assert preview_dock.geometry().top() < log_dock.geometry().top()
    assert window._act_preview.isChecked()
    panel = window._preview_panel
    assert panel._stack.currentWidget() is panel._placeholder

    conn = window._conn
    conn._connected = True
    conn._software = "ETABS"
    conn._model_path = str(tmp_path / "tower.edb")
    conn._hwnd = 0x2222
    window_tracker.set_window(0x2222, "ETABS")

    window._update_conn_status()
    qtbot.waitUntil(lambda: panel.is_preview_active, timeout=2000)
    assert panel._lbl_model.text() == "tower.edb"

    # Menu toggles the dock and dock visibility keeps the check in sync.
    window._act_preview.setChecked(False)
    assert preview_dock.isHidden()
    window._act_preview.setChecked(True)
    assert not preview_dock.isHidden()

    # Disconnect returns the panel to the placeholder.
    conn._connected = False
    conn._hwnd = 0
    window_tracker.clear()
    window._update_conn_status()
    qtbot.waitUntil(
        lambda: panel._stack.currentWidget() is panel._placeholder,
        timeout=2000,
    )


def test_busy_dialog_run_returns_result_without_showing(qtbot):
    from civiltools.gui import busy_dialog as bd

    dlg = bd.BusyDialog("Test", show_window=False)
    qtbot.addWidget(dlg)
    with dlg as entered:
        assert not entered.isVisible()
        assert entered.run(lambda: 42) == 42
    assert not dlg.isVisible()


def test_busy_dialog_disables_modal_parent_in_silent_mode(qtbot):
    from PySide6.QtWidgets import QDialog

    from civiltools.gui import busy_dialog as bd

    parent = QDialog()
    parent.setModal(True)
    qtbot.addWidget(parent)
    with bd.BusyDialog("Test", parent=parent, show_window=False):
        assert not parent.isEnabled()
    assert parent.isEnabled()


def test_busy_dialog_window_shown_when_enabled(qtbot):
    from civiltools.gui import busy_dialog as bd

    dlg = bd.BusyDialog("Test", show_window=True)
    qtbot.addWidget(dlg)
    with dlg as entered:
        assert entered.isVisible()
        assert entered.run(lambda: 7) == 7
    assert not dlg.isVisible()


def test_busy_dialog_reads_show_setting(qtbot, monkeypatch):
    import civiltools.config as config
    from civiltools.gui import busy_dialog as bd

    class FakeSettings:
        values: dict = {}

        def __init__(self, *args, **kwargs):
            pass

        def get(self, key, default=None):
            return self.values.get(key, default)

    monkeypatch.setattr(config, "Settings", FakeSettings)

    FakeSettings.values = {}
    hidden = bd.BusyDialog("Test")
    qtbot.addWidget(hidden)
    with hidden:
        assert not hidden.isVisible()

    FakeSettings.values = {"show_busy_dialog": True}
    shown = bd.BusyDialog("Test")
    qtbot.addWidget(shown)
    with shown:
        assert shown.isVisible()


def test_connect_uses_model_target_pid_with_multiple_instances(monkeypatch):
    """Generic attach must track the chosen ETABS window even with 2+ instances."""
    import sys
    import types

    from civiltools.etabs.connection import EtabsConnection

    class FakeSapModel:
        def GetModelFilename(self):  # noqa: N802
            return "tower.edb"

    class FakeModel:
        success = True
        SapModel = FakeSapModel()
        _target_pid = 4321

    fake_pkg = types.ModuleType("etabs_api")
    fake_pkg.etabs_obj = types.SimpleNamespace(
        EtabsModel=lambda **kwargs: FakeModel()
    )
    monkeypatch.setitem(sys.modules, "etabs_api", fake_pkg)

    conn = EtabsConnection()
    monkeypatch.setattr(
        conn,
        "list_instances",
        lambda software="ETABS": [
            {"pid": 4321, "hwnd": 0x7777, "title": "ETABS A"},
            {"pid": 9999, "hwnd": 0x8888, "title": "ETABS B"},
        ],
    )
    assert conn.connect("ETABS") is True
    assert conn._pid == 4321
    assert conn._hwnd == 0x7777
    assert window_tracker.current_hwnd() == 0x7777

    conn.disconnect()
    assert window_tracker.current_hwnd() == 0

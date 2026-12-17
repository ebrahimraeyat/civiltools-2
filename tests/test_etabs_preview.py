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

"""Tests for BusyDialog's status line."""

from __future__ import annotations

import threading


def test_status_can_be_set_from_a_worker_thread(qtbot):
    """BusyDialog.run runs its work on a new thread; that thread calls set_status.

    Qt widgets belong to the GUI thread, so the text travels as a signal and
    is applied there while run() pumps events.
    """
    from civiltools.gui.busy_dialog import BusyDialog

    dlg = BusyDialog("DWG to PDF", "starting")
    qtbot.addWidget(dlg)

    dlg.set_status("Plotting sheet 1 of 3…")
    assert dlg._lbl_status.text() == "Plotting sheet 1 of 3…"

    t = threading.Thread(target=lambda: dlg.set_status("Plotting sheet 2 of 3…"))
    t.start()
    t.join(5)

    qtbot.waitUntil(
        lambda: dlg._lbl_status.text() == "Plotting sheet 2 of 3…", timeout=2000
    )

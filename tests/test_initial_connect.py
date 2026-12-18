"""Tests for the initial ETABS detection scheduled at application startup."""

from __future__ import annotations


def test_schedule_initial_connect_runs_on_the_event_loop(
    qtbot, tmp_path, monkeypatch
):
    from civiltools.config import Settings
    from civiltools.gui.main_window import MainWindow

    monkeypatch.setattr(
        "civiltools.commands.optimization_settings.config_dir", lambda: tmp_path
    )
    window = MainWindow(settings=Settings(path=tmp_path / "settings.json"))
    qtbot.addWidget(window)
    calls: list[bool] = []
    monkeypatch.setattr(window, "_poll_etabs_status", lambda: calls.append(True))

    # No 10-second wait: the poll is scheduled as soon as the loop starts.
    window.schedule_initial_connect()
    qtbot.waitUntil(lambda: bool(calls), timeout=1000)
    assert calls == [True]

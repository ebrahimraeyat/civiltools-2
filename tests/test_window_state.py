"""Tests for persisting the main window geometry and dock layout."""

from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QDockWidget, QMainWindow

from civiltools.gui.window_state import (
    WINDOW_STATE_KEY,
    apply_window_state,
    capture_window_state,
    fit_rect_to_screen,
    resolve_window_rect,
)

PRIMARY = QRect(0, 0, 1920, 1040)
SECOND = QRect(1920, 0, 1920, 1040)


class TestScreenGeometry:
    def test_saved_geometry_on_an_existing_second_screen_is_kept(self):
        saved = QRect(2100, 100, 1000, 700)
        result = resolve_window_rect(saved, [PRIMARY, SECOND], PRIMARY)
        assert result == saved

    def test_geometry_on_a_removed_second_screen_moves_to_primary(self):
        saved = QRect(2400, 300, 1000, 700)
        result = resolve_window_rect(saved, [PRIMARY], PRIMARY)
        assert result.intersected(PRIMARY) == result
        assert result.size() == saved.size()

    def test_geometry_on_a_removed_left_screen_with_negative_coordinates(self):
        saved = QRect(-1500, 200, 900, 600)
        result = resolve_window_rect(saved, [PRIMARY], PRIMARY)
        assert result.intersected(PRIMARY) == result

    def test_oversized_geometry_is_clamped_to_the_screen(self):
        saved = QRect(10, 10, 4000, 3000)
        result = resolve_window_rect(saved, [PRIMARY], PRIMARY)
        assert result.x() == PRIMARY.x()
        assert result.y() == PRIMARY.y()
        assert result.width() == PRIMARY.width()
        assert result.height() == PRIMARY.height()

    def test_window_mostly_offscreen_is_pulled_fully_inside(self):
        saved = QRect(1900, 100, 800, 600)
        result = resolve_window_rect(saved, [PRIMARY], PRIMARY)
        assert result.intersected(PRIMARY) == result
        assert result.x() == PRIMARY.right() - result.width() + 1

    def test_fit_centres_an_outside_rect_on_the_screen(self):
        result = fit_rect_to_screen(QRect(5000, 5000, 400, 300), PRIMARY)
        assert result.x() == (PRIMARY.width() - 400) // 2
        assert result.y() == (PRIMARY.height() - 300) // 2


class TestWindowStateSerialization:
    def test_capture_and_apply_roundtrip_on_a_plain_window(self, qtbot):
        original = QMainWindow()
        original.setObjectName("Main")
        qtbot.addWidget(original)
        original.setGeometry(120, 140, 700, 500)
        original.show()
        qtbot.waitExposed(original)

        data = capture_window_state(original)
        assert data["width"] == 700
        assert data["height"] == 500
        assert data["maximized"] is False
        assert data["state"]

        restored = QMainWindow()
        restored.setObjectName("Main")
        qtbot.addWidget(restored)
        assert apply_window_state(restored, data) is True
        assert restored.geometry() == original.geometry()

    def test_maximized_flag_is_saved_and_restored(self, qtbot):
        window = QMainWindow()
        qtbot.addWidget(window)
        window.setGeometry(100, 100, 800, 600)
        window.show()
        window.showMaximized()
        qtbot.waitUntil(window.isMaximized, timeout=1000)

        data = capture_window_state(window)
        assert data["maximized"] is True
        assert data["width"] > 0 and data["height"] > 0

        restored = QMainWindow()
        qtbot.addWidget(restored)
        assert apply_window_state(restored, data) is True
        assert restored.windowState() & restored.windowState().WindowMaximized

    def test_invalid_state_is_ignored_without_raising(self, qtbot):
        window = QMainWindow()
        qtbot.addWidget(window)
        window.setGeometry(50, 60, 640, 480)
        assert apply_window_state(window, {"x": "bad", "state": "%%%"}) is False
        assert apply_window_state(window, None) is False
        assert window.geometry() == QRect(50, 60, 640, 480)


class TestMainWindowPersistence:
    def _window(self, qtbot, monkeypatch, settings_path):
        from civiltools.config import Settings
        from civiltools.gui.main_window import MainWindow

        monkeypatch.setattr(
            "civiltools.commands.optimization_settings.config_dir",
            lambda: settings_path.parent,
        )
        window = MainWindow(settings=Settings(path=settings_path))
        qtbot.addWidget(window)
        return window

    def test_size_position_and_docks_are_saved_on_close_and_restored(
        self, qtbot, tmp_path, monkeypatch
    ):
        from PySide6.QtCore import Qt

        from civiltools.config import Settings

        settings_path = tmp_path / "settings.json"
        window = self._window(qtbot, monkeypatch, settings_path)
        window.show()
        qtbot.waitExposed(window)
        window.setGeometry(80, 90, 960, 680)
        window.removeDockWidget(window._preview_dock)
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, window._preview_dock)
        window._preview_dock.show()
        qtbot.waitUntil(lambda: window.geometry().width() == 960, timeout=1000)
        expected_rect = window.geometry().getRect()

        window.close()

        saved = Settings(path=settings_path).get(WINDOW_STATE_KEY)
        assert saved is not None
        assert saved["width"] == 960
        assert saved["height"] == 680
        assert saved["state"]

        restored = self._window(qtbot, monkeypatch, settings_path)
        restored.show()
        qtbot.waitExposed(restored)
        assert restored.dockWidgetArea(restored._preview_dock) == (
            Qt.DockWidgetArea.LeftDockWidgetArea
        )
        # Geometry restored in __init__, before show().
        assert restored.geometry().getRect() == expected_rect

    def test_window_off_every_current_screen_is_moved_onto_primary(
        self, qtbot, tmp_path, monkeypatch
    ):
        from civiltools.config import Settings

        settings_path = tmp_path / "settings.json"
        settings = Settings(path=settings_path)
        settings.set(
            WINDOW_STATE_KEY,
            {
                "x": 8000,
                "y": 6000,
                "width": 900,
                "height": 650,
                "maximized": False,
                "full_screen": False,
                "state": "",
                "state_version": 1,
            },
        )

        window = self._window(qtbot, monkeypatch, settings_path)
        screen = QApplication.primaryScreen().availableGeometry()
        geometry = window.geometry()
        assert screen.intersected(geometry) == geometry
        assert geometry.width() <= screen.width()
        assert geometry.height() <= screen.height()
        window.show()
        qtbot.waitUntil(window.isVisible, timeout=1000)

    def test_oversized_saved_window_is_clamped_to_current_screen(
        self, qtbot, tmp_path, monkeypatch
    ):
        from civiltools.config import Settings

        settings_path = tmp_path / "settings.json"
        settings = Settings(path=settings_path)
        settings.set(
            WINDOW_STATE_KEY,
            {
                "x": -400,
                "y": -300,
                "width": 9000,
                "height": 7000,
                "maximized": False,
                "full_screen": False,
                "state": "",
            },
        )

        window = self._window(qtbot, monkeypatch, settings_path)
        screen = QApplication.primaryScreen().availableGeometry()
        geometry = window.geometry()
        assert geometry.width() == screen.width()
        assert geometry.height() == screen.height()
        assert geometry.x() == screen.x()
        assert geometry.y() == screen.y()

    def test_corrupt_saved_state_does_not_break_startup(
        self, qtbot, tmp_path, monkeypatch
    ):
        from civiltools.config import Settings

        settings_path = tmp_path / "settings.json"
        settings = Settings(path=settings_path)
        settings.set(
            WINDOW_STATE_KEY,
            {"state": "not-base64!!!", "width": "oops", "maximized": "yes"},
        )

        window = self._window(qtbot, monkeypatch, settings_path)
        assert window.windowTitle()
        assert isinstance(window.findChild(QDockWidget, "LogDock"), QDockWidget)

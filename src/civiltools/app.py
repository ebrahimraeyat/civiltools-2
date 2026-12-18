"""
Application entry point — creates QApplication and launches MainWindow.

Called from __main__.py after license check passes.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication

from civiltools import __app_name__
from civiltools.config import Settings

if TYPE_CHECKING:
    from civiltools.licensing.license_manager import LicenseInfo


def run_app(license_info: LicenseInfo | None = None, manager=None):
    """Create the Qt application and show the main window.

    Parameters
    ----------
    license_info : LicenseInfo, optional
        License status passed from __main__.py.
    manager : LicenseManager, optional
        The manager that read the license, so the Help menu can re-check or
        activate without rebuilding the state.
    """
    app = QApplication.instance() or QApplication(sys.argv)

    settings = Settings()
    app.setApplicationName(__app_name__)
    app.setStyle(settings.get("theme", "fusion"))

    from civiltools.gui.main_window import MainWindow

    win = MainWindow(license_info=license_info, settings=settings, manager=manager)
    win.show()
    # Detect an already-running ETABS during startup instead of waiting up
    # to 10 s for the first poll tick.
    win.schedule_initial_connect()

    sys.exit(app.exec())

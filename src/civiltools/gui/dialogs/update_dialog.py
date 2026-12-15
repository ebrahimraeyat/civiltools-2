"""Check-for-updates dialog and its background worker.

The network work (manifest fetch, package download) runs on daemon threads
and reports back through Qt signals, so the GUI never freezes. Installing
switches the package pointer atomically (see
:mod:`civiltools.updater.installer`) and then restarts the application.
"""

from __future__ import annotations

import sys
import threading
from typing import Any

from PySide6.QtCore import QObject, QProcess, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from civiltools.updater.installer import install_updates
from civiltools.updater.manifest import PackageRelease, UpdateError
from civiltools.updater.service import (
    UpdateCheck,
    check_key,
    check_updates,
    save_dismissed,
    startup_check,
)


def restart_application() -> None:
    """Launch a new copy of the app and quit the current process."""
    QProcess.startDetached(sys.executable, sys.argv[1:])
    app = QApplication.instance()
    if app is not None:
        app.quit()


class UpdateController(QObject):
    """Runs update checks and installs on background threads."""

    check_finished = Signal(object)  # UpdateCheck
    check_failed = Signal(str)
    install_progress = Signal(str)
    install_finished = Signal(list)  # package names
    install_failed = Signal(str)

    def __init__(
        self,
        manager: Any = None,
        data_dir: Any = None,
        base_url: str | None = None,
        client: Any = None,
        public_key: Any = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._manager = manager
        self._data_dir = data_dir
        self._base_url = base_url
        self._client = client
        self._public_key = public_key
        self._checking = False
        self._installing = False

    @property
    def checking(self) -> bool:
        return self._checking

    @property
    def installing(self) -> bool:
        return self._installing

    def check(self, *, use_cache: bool = False) -> None:
        """Start a check in the background (no-op while one is running)."""
        if self._checking:
            return
        self._checking = True
        threading.Thread(
            target=self._run_check, args=(use_cache,), daemon=True
        ).start()

    def _run_check(self, use_cache: bool) -> None:
        try:
            if use_cache:
                result = startup_check(
                    self._manager,
                    data_dir=self._data_dir,
                    base_url=self._base_url,
                    client=self._client,
                    public_key=self._public_key,
                )
            else:
                result = check_updates(
                    self._manager,
                    data_dir=self._data_dir,
                    base_url=self._base_url,
                    client=self._client,
                    public_key=self._public_key,
                )
        except UpdateError as exc:
            self._checking = False
            self.check_failed.emit(str(exc))
            return
        except Exception as exc:  # pragma: no cover - defensive
            self._checking = False
            self.check_failed.emit(f"update check failed: {exc}")
            return
        self._checking = False
        self.check_finished.emit(result)

    def install(self, updates: dict[str, PackageRelease]) -> None:
        """Download and install *updates* in the background."""
        if self._installing:
            return
        self._installing = True
        threading.Thread(
            target=self._run_install, args=(dict(updates),), daemon=True
        ).start()

    def _run_install(self, updates: dict[str, PackageRelease]) -> None:
        try:
            names = install_updates(
                updates, data_dir=self._data_dir, client=self._client
            )
        except UpdateError as exc:
            self._installing = False
            self.install_failed.emit(str(exc))
            return
        except Exception as exc:  # pragma: no cover - defensive
            self._installing = False
            self.install_failed.emit(f"update failed: {exc}")
            return
        self._installing = False
        self.install_finished.emit(names)


class UpdateDialog(QDialog):
    """Shows available updates and installs them."""

    def __init__(
        self,
        controller: UpdateController,
        parent: QObject | None = None,
        result: UpdateCheck | None = None,
    ):
        super().__init__(parent)
        if controller.parent() is None:
            controller.setParent(self)
        self._controller = controller
        self._result: UpdateCheck | None = None
        self.setWindowTitle("Check for Updates")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        self._status_label = QLabel("Checking for updates…")
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        self._details_label = QLabel("")
        self._details_label.setWordWrap(True)
        self._details_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._details_label)

        self._notes_label = QLabel("")
        self._notes_label.setWordWrap(True)
        self._notes_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._notes_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self._install_btn = QPushButton("Install and Restart")
        self._install_btn.setEnabled(False)
        self._install_btn.clicked.connect(self._on_install)
        buttons.addWidget(self._install_btn)
        self._later_btn = QPushButton("Later")
        self._later_btn.clicked.connect(self._on_later)
        buttons.addWidget(self._later_btn)
        layout.addLayout(buttons)

        controller.check_finished.connect(self._on_check_finished)
        controller.check_failed.connect(self._on_check_failed)
        controller.install_finished.connect(self._on_install_finished)
        controller.install_failed.connect(self._on_install_failed)

        if result is not None:
            self._on_check_finished(result)

    @property
    def result(self) -> UpdateCheck | None:
        return self._result

    def start_check(self) -> None:
        """Begin an interactive (non-cached) check."""
        self._status_label.setText("Checking for updates…")
        self._details_label.setText("")
        self._install_btn.setEnabled(False)
        self._controller.check(use_cache=False)

    def _on_check_finished(self, result: UpdateCheck) -> None:
        self._result = result
        if not result.updates:
            self._status_label.setText("You are running the latest version.")
            self._details_label.setText("")
            self._notes_label.setText("")
            self._install_btn.setEnabled(False)
            self._later_btn.setText("Close")
            return
        lines = []
        for name, release in sorted(result.updates.items()):
            current = result.current.get(name, "?") or "?"
            lines.append(f"{name}: {current} → {release.version}")
        self._details_label.setText("\n".join(lines))
        self._notes_label.setText(result.manifest.notes or "")
        if not result.runtime_ok:
            self._status_label.setText(
                "This update needs a newer version of the civilTools runtime. "
                f"Please run the full installer ({result.manifest.min_runtime} or later)."
            )
            self._install_btn.setEnabled(False)
        elif not result.allowed:
            self._status_label.setText(
                "A new version is available, but your updates period has ended. "
                "Renew your updates to install it; your current version keeps working."
            )
            self._install_btn.setEnabled(False)
        else:
            self._status_label.setText(
                "An update is available. The download is small (only the "
                "civilTools packages are replaced) and the app restarts automatically."
            )
            self._install_btn.setEnabled(True)
        self._later_btn.setText("Later")

    def _on_check_failed(self, message: str) -> None:
        self._status_label.setText(f"Could not check for updates: {message}")
        self._install_btn.setEnabled(False)
        self._later_btn.setText("Close")

    def _on_install(self) -> None:
        if self._result is None or not self._result.updates:
            return
        self._install_btn.setEnabled(False)
        self._later_btn.setEnabled(False)
        self._status_label.setText("Downloading and installing the update…")
        self._controller.install(self._result.updates)

    def _on_install_finished(self, names: list) -> None:
        label = ", ".join(str(name) for name in names) or "update"
        QMessageBox.information(
            self,
            "Update Installed",
            f"Installed {label}. The application will restart now.",
        )
        restart_application()
        self.accept()

    def _on_install_failed(self, message: str) -> None:
        self._status_label.setText(
            f"The update could not be installed: {message}\n"
            "Your current version is unchanged."
        )
        self._install_btn.setEnabled(True)
        self._later_btn.setEnabled(True)

    def _on_later(self) -> None:
        result = self._result
        if result is not None and result.updates:
            save_dismissed(check_key(result), getattr(self._controller, "_data_dir", None))
        self.reject()

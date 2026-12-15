"""Tests for the update controller, dialog and Help-menu wiring."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import httpx
from PySide6.QtCore import QObject, Signal

from civiltools.licensing.token import generate_keypair, sign_payload
from civiltools.updater import service
from civiltools.updater.installer import write_current
from civiltools.updater.manifest import PackageRelease

PRIVATE, PUBLIC = generate_keypair()
BASE_URL = "https://updates.example.com"
RELEASED = "2026-12-16T00:00:00+00:00"


def _zip_bytes(files: dict[str, bytes | str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buffer.getvalue()


def _release(
    name: str = "civiltools",
    version: str = "1.1.0",
    files: dict[str, bytes | str] | None = None,
) -> tuple[PackageRelease, bytes]:
    if files is None:
        files = {f"{name}/__init__.py": f'__version__ = "{version}"\n'.encode()}
    data = _zip_bytes(files)
    release = PackageRelease(
        name=name,
        version=version,
        url=f"{BASE_URL}/{name}-{version}.zip",
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )
    return release, data


def _manifest_payload(
    packages: dict[str, dict],
    *,
    released_at: str = RELEASED,
    min_runtime: str = "",
    notes: str = "Changes",
    app: str = "civiltools",
    channel: str = "stable",
) -> dict:
    payload: dict = {
        "v": 1,
        "app": app,
        "channel": channel,
        "released_at": released_at,
        "notes": notes,
        "packages": packages,
    }
    if min_runtime:
        payload["min_runtime"] = min_runtime
    return sign_payload(payload, PRIVATE)


def _signed(payload: dict) -> dict:
    return sign_payload(payload, PRIVATE)


def _package_entry(release: PackageRelease) -> dict:
    return {
        "version": release.version,
        "url": release.url,
        "sha256": release.sha256,
        "size": release.size,
    }


def _client(routes: dict[str, bytes]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        route = routes.get(request.url.path)
        if route is None:
            return httpx.Response(404)
        return httpx.Response(200, content=route)

    return httpx.Client(transport=httpx.MockTransport(handler))


class _Manager:
    def __init__(self, allowed: bool = True):
        self.allowed = allowed

    def updates_allowed(self, released_at=None):
        return self.allowed


class TestUpdateController:
    def test_check_emits_result_or_error(self, qtbot, tmp_path):
        from civiltools.gui.dialogs.update_dialog import UpdateController

        release, _ = _release("civiltools", "1.1.0")
        signed = _signed(_manifest_payload({"civiltools": _package_entry(release)}))
        write_current(tmp_path, {"civiltools": "1.0.0"})
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        controller = UpdateController(
            _Manager(True),
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            public_key=PUBLIC,
        )
        results: list = []
        errors: list[str] = []
        controller.check_finished.connect(results.append)
        controller.check_failed.connect(errors.append)
        controller._run_check(False)
        assert not errors
        assert results and "civiltools" in results[0].updates
        assert controller.checking is False

        failing = UpdateController(None, data_dir=tmp_path, base_url="")
        failing.check_failed.connect(errors.append)
        failing._run_check(False)
        assert "UPDATE_BASE_URL" in errors[-1]

    def _result(self, tmp_path, manager=None, *, min_runtime="", version="1.1.0"):
        release, _ = _release("civiltools", version)
        payload = _manifest_payload(
            {"civiltools": _package_entry(release)}, min_runtime=min_runtime
        )
        signed = _signed(payload)
        write_current(tmp_path, {"civiltools": "1.0.0", "runtime": "1.0.0"})
        client = _client({"/updates/manifest.json": json.dumps(signed).encode()})
        return service.check_updates(
            manager,
            data_dir=tmp_path,
            base_url=BASE_URL,
            client=client,
            public_key=PUBLIC,
        )

    def test_dialog_offers_install_when_allowed(self, qtbot, tmp_path):
        from civiltools.gui.dialogs.update_dialog import (
            UpdateController,
            UpdateDialog,
        )

        result = self._result(tmp_path, _Manager(True))
        controller = UpdateController(None, data_dir=tmp_path)
        dialog = UpdateDialog(controller, result=result)
        qtbot.addWidget(dialog)
        assert dialog._install_btn.isEnabled()
        assert "1.0.0" in dialog._details_label.text()
        assert "1.1.0" in dialog._details_label.text()

    def test_dialog_disables_install_after_updates_window(self, qtbot, tmp_path):
        from civiltools.gui.dialogs.update_dialog import (
            UpdateController,
            UpdateDialog,
        )

        result = self._result(tmp_path, _Manager(False))
        dialog = UpdateDialog(UpdateController(None, data_dir=tmp_path), result=result)
        qtbot.addWidget(dialog)
        assert not dialog._install_btn.isEnabled()
        assert "updates period has ended" in dialog._status_label.text()

    def test_dialog_requires_new_runtime_when_min_runtime_unmet(self, qtbot, tmp_path):
        from civiltools.gui.dialogs.update_dialog import (
            UpdateController,
            UpdateDialog,
        )

        result = self._result(tmp_path, _Manager(True), min_runtime="2.0.0")
        assert result.runtime_ok is False
        dialog = UpdateDialog(UpdateController(None, data_dir=tmp_path), result=result)
        qtbot.addWidget(dialog)
        assert not dialog._install_btn.isEnabled()
        assert "full installer" in dialog._status_label.text()

    def test_dialog_reports_up_to_date(self, qtbot, tmp_path):
        from civiltools.gui.dialogs.update_dialog import (
            UpdateController,
            UpdateDialog,
        )

        result = self._result(tmp_path, _Manager(True), version="1.0.0")
        dialog = UpdateDialog(UpdateController(None, data_dir=tmp_path), result=result)
        qtbot.addWidget(dialog)
        assert not dialog._install_btn.isEnabled()
        assert "latest version" in dialog._status_label.text()

    def test_dialog_installs_and_restarts(self, qtbot, tmp_path, monkeypatch):
        import civiltools.gui.dialogs.update_dialog as update_dialog

        result = self._result(tmp_path, _Manager(True))

        class FakeController(QObject):
            check_finished = Signal(object)
            check_failed = Signal(str)
            install_finished = Signal(list)
            install_failed = Signal(str)

            def __init__(self):
                super().__init__()
                self.installed = None
                self._data_dir = tmp_path

            def install(self, updates):
                self.installed = updates

        controller = FakeController()
        dialog = update_dialog.UpdateDialog(controller, result=result)
        qtbot.addWidget(dialog)
        restarted: list[bool] = []
        monkeypatch.setattr(
            update_dialog.QMessageBox,
            "information",
            lambda *args, **kwargs: None,
        )
        monkeypatch.setattr(update_dialog, "restart_application", lambda: restarted.append(True))
        dialog._on_install()
        assert controller.installed == result.updates
        assert dialog._status_label.text().startswith("Downloading")
        dialog._on_install_finished(["civiltools"])
        assert restarted == [True]

    def test_dialog_later_saves_dismissal(self, qtbot, tmp_path):
        from civiltools.gui.dialogs.update_dialog import (
            UpdateController,
            UpdateDialog,
        )

        result = self._result(tmp_path, _Manager(True))
        dialog = UpdateDialog(UpdateController(None, data_dir=tmp_path), result=result)
        qtbot.addWidget(dialog)
        dialog.show()
        dialog._on_later()
        assert service.load_dismissed(tmp_path) == service.check_key(result)

    def test_help_menu_has_check_for_updates(self, qtbot, tmp_path):
        from civiltools.config import Settings
        from civiltools.gui.main_window import MainWindow

        window = MainWindow(settings=Settings(path=tmp_path / "settings.json"))
        qtbot.addWidget(window)
        help_menu = None
        for action in window.menuBar().actions():
            if action.text().replace("&", "") == "Help":
                help_menu = action.menu()
        assert help_menu is not None
        texts = [
            action.text().replace("&", "").replace("…", "...")
            for action in help_menu.actions()
        ]
        assert any("Check for Updates" in text for text in texts)
        assert hasattr(window, "_check_updates_interactive")

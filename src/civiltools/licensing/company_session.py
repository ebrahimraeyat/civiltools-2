"""Company (concurrent-seat) session handling on the desktop side.

A company license is identified by ``company_serial`` + ``activate_code``.
Opening a session takes one concurrent seat and returns a signed license
token for this machine; the token is saved by :class:`LicenseManager` like
a personal license. The credentials are stored in a local file so the app
can reopen and refresh its seat with a heartbeat every minute while it runs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QObject, QTimer

from civiltools.licensing.purchase import LicenseServerClient, PurchaseError

COMPANY_FILENAME = "company_session.json"


class CompanyCredentials(NamedTuple):
    company_serial: str
    activate_code: str


def save_credentials(data_dir: Path, company_serial: str, activate_code: str) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / COMPANY_FILENAME).write_text(
        json.dumps(
            {
                "company_serial": company_serial,
                "activate_code": activate_code,
            },
            indent=2,
        ),
        "utf-8",
    )


def load_credentials(data_dir: Path) -> CompanyCredentials | None:
    path = data_dir / COMPANY_FILENAME
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text("utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    serial = str(data.get("company_serial", "")).strip()
    code = str(data.get("activate_code", "")).strip()
    if not serial or not code:
        return None
    return CompanyCredentials(serial, code)


def clear_credentials(data_dir: Path) -> None:
    path = data_dir / COMPANY_FILENAME
    try:
        path.unlink()
    except FileNotFoundError:
        pass


class CompanySessionKeeper(QObject):
    """Keeps a concurrent seat alive with a periodic heartbeat."""

    def __init__(
        self,
        manager,
        client: LicenseServerClient | None = None,
        interval_ms: int = 60_000,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._manager = manager
        self._client = client or LicenseServerClient()
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.heartbeat)
        self._active = False

    def start(self) -> bool:
        creds = load_credentials(self._manager.data_dir)
        if creds is None:
            return False
        self._active = self._open_or_heartbeat(creds, opening=True)
        self._timer.start()
        return self._active

    def _open_or_heartbeat(
        self, creds: CompanyCredentials, *, opening: bool
    ) -> bool:
        method = (
            self._client.open_company_session
            if opening
            else self._client.heartbeat_company_session
        )
        try:
            response = method(
                creds.company_serial,
                creds.activate_code,
                self._manager.machine_id,
                "",
            )
        except PurchaseError:
            return False
        if not response.get("authorized"):
            return False
        token = response.get("license_token")
        if opening and token:
            self._manager.activate(token)
        return True

    def heartbeat(self) -> bool:
        creds = load_credentials(self._manager.data_dir)
        if creds is None:
            self.stop(close_remote=False)
            return False
        ok = self._open_or_heartbeat(creds, opening=False)
        if not ok:
            # Do not give up the seat layout: keep the timer so a temporary
            # network outage does not end the session.
            return False
        return True

    def stop(self, close_remote: bool = True) -> None:
        self._timer.stop()
        self._active = False
        if not close_remote:
            return
        creds = load_credentials(self._manager.data_dir)
        if creds is None:
            return
        try:
            self._client.close_company_session(
                creds.company_serial, creds.activate_code, self._manager.machine_id
            )
        except PurchaseError:
            pass

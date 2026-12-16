"""License manager — trial period + server-signed Ed25519 licenses.

Workflow:
    1. First launch → write the install time → start a 14-day trial
    2. During trial → title bar shows the remaining days
    3. After trial expires → registration dialog (buy / activate / quit)
    4. User buys on the website or receives a signed license token from
       admin → the token is verified offline with the embedded public key
    5. A valid token for this machine unlocks the app permanently
       (``expires_at`` may still bound a company/subscription license;
       ``updates_until`` bounds which releases may be installed)

The license token is a signed JSON object (see
:mod:`civiltools.licensing.token`). It is stored in ``license.json`` in the
user data directory (AppData). No secret is shipped in the client: the
server holds the private key, the app only verifies.

Personal licenses are bound to the machine id (``device_id``) and work
offline. Company licenses use the same token for the license details and
the server's seat endpoints for concurrent usage control.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from civiltools.config import data_dir
from civiltools.licensing.machine_id import get_machine_id
from civiltools.licensing.token import (
    TokenError,
    load_public_key,
    parse_datetime,
    updates_allowed,
    verify_payload,
)

TRIAL_DAYS = 14
LICENSE_FILENAME = "license.json"
TRIAL_FILENAME = "trial.json"
# TEMPORARY: skip the startup license gate while developing. Set to False
# (or remove the early return in check_or_prompt) before releasing.
DEV_BYPASS_LICENSE_CHECK = True


class LicenseInfo(NamedTuple):
    """Parsed license state."""

    is_licensed: bool
    is_trial: bool
    days_remaining: int
    machine_id: str
    serial: str = ""  # license id (empty during trial)
    kind: str = "personal"  # personal | company
    licensee: str = ""
    plan: str = ""
    updates_until: datetime | None = None
    seats: int = 1
    reason: str = ""  # "" | trial_expired | expired | invalid


def _read_json(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            data = json.loads(path.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        if isinstance(data, dict):
            return data
    return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")


class LicenseManager:
    """Manages trial and signed-token licensing."""

    def __init__(
        self,
        data_dir: Path | None = None,
        public_key: Any = None,
        machine_id: str | None = None,
        now: Callable[[], datetime] | None = None,
    ):
        self._data_dir = data_dir
        self._public_key = load_public_key(public_key)
        self._machine_id = machine_id or get_machine_id()
        self._now = now or (lambda: datetime.now(UTC))
        self._data: dict[str, Any] = {}

    @property
    def machine_id(self) -> str:
        return self._machine_id

    @property
    def data_dir(self) -> Path:
        return self._base_dir()

    # ── paths ─────────────────────────────────────────────────────────
    def _base_dir(self) -> Path:
        d = self._data_dir or data_dir()
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _license_path(self) -> Path:
        return self._base_dir() / LICENSE_FILENAME

    def _trial_path(self) -> Path:
        return self._base_dir() / TRIAL_FILENAME

    # ── token verification ────────────────────────────────────────────
    def _read_license(self) -> dict[str, Any]:
        self._data = _read_json(self._license_path())
        return self._data

    def _verified_payload(self) -> dict[str, Any] | None:
        """The stored token's payload, or ``None`` when missing/invalid."""
        if not self._data:
            self._data = _read_json(self._license_path())
        if not self._data:
            return None
        try:
            payload = verify_payload(self._data, self._public_key)
        except TokenError:
            return None
        if str(payload.get("device_id", "")) != self._machine_id:
            return None
        return payload

    # ── state queries ─────────────────────────────────────────────────
    def get_info(self) -> LicenseInfo:
        """Return the current license state."""
        now = self._now()
        payload = self._verified_payload()
        if payload is not None:
            expires = parse_datetime(payload.get("expires_at"))
            updates_until = parse_datetime(payload.get("updates_until"))
            common = {
                "machine_id": self._machine_id,
                "serial": str(payload.get("license_id", "")),
                "kind": str(payload.get("kind", "personal")),
                "licensee": str(payload.get("licensee", "")),
                "plan": str(payload.get("plan", "")),
                "updates_until": updates_until,
                "seats": int(payload.get("seats") or 1),
            }
            if expires is not None and expires <= now:
                return LicenseInfo(
                    is_licensed=False,
                    is_trial=False,
                    days_remaining=0,
                    reason="expired",
                    **common,
                )
            remaining = 999 if expires is None else max((expires - now).days, 0)
            return LicenseInfo(
                is_licensed=True,
                is_trial=False,
                days_remaining=remaining,
                **common,
            )
        if self._data:
            # A license file exists but is damaged, tampered with, or was
            # issued for another machine. Do not fall back to a fresh trial:
            # that would reward corrupting the file. The dialog offers
            # re-activation.
            return LicenseInfo(
                is_licensed=False,
                is_trial=False,
                days_remaining=0,
                machine_id=self._machine_id,
                reason="invalid",
            )
        return self._trial_info(now)

    def _trial_info(self, now: datetime) -> LicenseInfo:
        path = self._trial_path()
        state = _read_json(path)
        install_ts = state.get("install_ts")
        stored_machine = state.get("machine_id")
        if not isinstance(install_ts, (int, float)) or (
            stored_machine and stored_machine != self._machine_id
        ):
            if stored_machine and stored_machine != self._machine_id:
                # Trial belonged to another machine: treat as expired instead
                # of granting a fresh trial by copying the profile.
                install_ts = 0.0
            else:
                install_ts = time.time()
                _write_json(
                    path,
                    {"install_ts": install_ts, "machine_id": self._machine_id},
                )
        install_date = datetime.fromtimestamp(float(install_ts), tz=UTC)
        expiry = install_date + timedelta(days=TRIAL_DAYS)
        remaining = (expiry - now).total_seconds() / 86400
        active = remaining > 0
        return LicenseInfo(
            is_licensed=active,
            is_trial=True,
            days_remaining=int(remaining) if active else 0,
            machine_id=self._machine_id,
            reason="" if active else "trial_expired",
        )

    def updates_allowed(
        self,
        released_at: datetime | str | None = None,
        info: LicenseInfo | None = None,
    ) -> bool:
        """Whether this license may install a release published at *released_at*."""
        info = info or self.get_info()
        if not info.is_licensed:
            return False
        if info.is_trial:
            return True
        payload = self._verified_payload()
        if payload is None:
            return False
        return updates_allowed(payload, released_at, now=self._now())

    # ── actions ───────────────────────────────────────────────────────
    def activate(self, token: str | dict[str, Any]) -> bool:
        """Verify a signed license token for this machine and save it."""
        if isinstance(token, str):
            try:
                token = json.loads(token)
            except json.JSONDecodeError:
                return False
        if not isinstance(token, dict):
            return False
        try:
            payload = verify_payload(token, self._public_key)
        except TokenError:
            return False
        if str(payload.get("device_id", "")) != self._machine_id:
            return False
        expires = parse_datetime(payload.get("expires_at"))
        if expires is not None and expires <= self._now():
            return False
        _write_json(self._license_path(), token)
        self._data = dict(token)
        return True

    def check_or_prompt(self) -> bool:
        """Check the license and show the activation dialog if needed.

        Returns True if the app should start, False to exit.
        """
        if DEV_BYPASS_LICENSE_CHECK:
            return True
        info = self.get_info()
        if info.is_licensed:
            return True
        from civiltools.licensing.dialogs import show_activation_dialog

        return show_activation_dialog(self)

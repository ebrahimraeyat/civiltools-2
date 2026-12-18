"""Tests for the token-based licensing system."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from civiltools.licensing import machine_id as machine_id_module
from civiltools.licensing.license_manager import (
    TRIAL_DAYS,
    LicenseInfo,
    LicenseManager,
)
from civiltools.licensing.machine_id import get_machine_id
from civiltools.licensing.token import (
    TokenError,
    generate_keypair,
    parse_datetime,
    sign_payload,
    updates_allowed,
    verify_payload,
)

T0 = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
DEVICE = "ABCDEF1234567890"


def _payload(device_id: str = DEVICE, **overrides) -> dict:
    payload = {
        "v": 1,
        "kind": "personal",
        "license_id": "LIC-1",
        "licensee": "Test User",
        "device_id": device_id,
        "seats": 1,
        "plan": "personal-1y",
        "issued_at": T0.isoformat(),
        "expires_at": None,
        "updates_until": (T0 + timedelta(days=365)).isoformat(),
        "features": ["all"],
    }
    payload.update(overrides)
    return payload


def _manager(tmp_path: Path, private_key: str, public_key: str, now=T0):
    return LicenseManager(
        data_dir=tmp_path,
        public_key=public_key,
        machine_id=DEVICE,
        now=lambda: now,
    )


def _seed_trial(tmp_path: Path, installed_at: datetime = T0) -> None:
    """Record a trial start time independent of the real clock."""
    (tmp_path / "trial.json").write_text(
        json.dumps(
            {"install_ts": installed_at.timestamp(), "machine_id": DEVICE}
        ),
        encoding="utf-8",
    )


class TestMachineId:
    def test_returns_hex_string(self):
        mid = get_machine_id()
        assert isinstance(mid, str)
        assert len(mid) == 16
        int(mid, 16)

    def test_deterministic(self):
        assert get_machine_id() == get_machine_id()

    def test_powershell_fallback_when_wmic_is_missing(self, monkeypatch):
        calls = []

        def fake_run(cmd):
            calls.append(cmd[0])
            if cmd[0] == "wmic":
                return ""
            return "CPU-SERIAL\n"

        monkeypatch.setattr(machine_id_module.platform, "system", lambda: "Windows")
        monkeypatch.setattr(machine_id_module, "_safe_run", fake_run)
        assert machine_id_module._get_cpu_id() == "CPU-SERIAL"
        assert calls == ["wmic", "powershell"]


class TestToken:
    def test_sign_and_verify_roundtrip(self):
        private_key, public_key = generate_keypair()
        signed = sign_payload(_payload(), private_key)
        assert "sig" in signed
        verified = verify_payload(signed, public_key)
        assert verified["license_id"] == "LIC-1"
        assert "sig" not in verified

    def test_tampered_payload_is_rejected(self):
        private_key, public_key = generate_keypair()
        signed = sign_payload(_payload(), private_key)
        signed["device_id"] = "OTHERMACHINE0000"
        with pytest.raises(TokenError):
            verify_payload(signed, public_key)

    def test_wrong_key_is_rejected(self):
        private_key, _public_key = generate_keypair()
        _other_private, other_public = generate_keypair()
        signed = sign_payload(_payload(), private_key)
        with pytest.raises(TokenError):
            verify_payload(signed, other_public)

    def test_unsigned_payload_is_rejected(self):
        _private_key, public_key = generate_keypair()
        with pytest.raises(TokenError):
            verify_payload(_payload(), public_key)

    def test_parse_datetime(self):
        assert parse_datetime("2026-12-16T12:00:00Z") == T0
        assert parse_datetime(None) is None
        assert parse_datetime("not a date") is None

    def test_updates_window(self):
        private_key, _public_key = generate_keypair()
        payload = _payload(updates_until="2027-12-16T00:00:00+00:00")
        assert updates_allowed(payload, released_at="2027-12-15T00:00:00+00:00")
        assert not updates_allowed(payload, released_at="2027-12-17T00:00:00+00:00")
        assert updates_allowed(_payload(updates_until=None))


class TestLicenseManager:
    def test_trial_on_fresh_install(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        info = mgr.get_info()
        assert info.is_trial
        assert info.is_licensed
        assert info.days_remaining > 0
        assert info.machine_id == DEVICE

    def test_expired_trial_after_trial_days(self, tmp_path):
        private_key, public_key = generate_keypair()
        _seed_trial(tmp_path)
        later = T0 + timedelta(days=TRIAL_DAYS + 1)
        mgr = _manager(tmp_path, private_key, public_key, now=later)
        info = mgr.get_info()
        assert info.is_trial
        assert not info.is_licensed
        assert info.reason == "trial_expired"

    def test_trial_does_not_reset_on_copy_from_another_machine(self, tmp_path):
        private_key, public_key = generate_keypair()
        _seed_trial(tmp_path)
        mgr = LicenseManager(
            data_dir=tmp_path,
            public_key=public_key,
            machine_id="DIFFERENTMACHINE",
            now=lambda: T0,
        )
        info = mgr.get_info()
        assert not info.is_licensed
        assert info.reason == "trial_expired"

    def test_activation_with_valid_token(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        token = sign_payload(_payload(), private_key)
        assert mgr.activate(token)
        info = mgr.get_info()
        assert info.is_licensed
        assert not info.is_trial
        assert info.kind == "personal"
        assert info.serial == "LIC-1"
        assert info.licensee == "Test User"
        assert info.plan == "personal-1y"
        assert info.updates_until == T0 + timedelta(days=365)
        assert info.days_remaining == 999

    def test_activation_accepts_json_string(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        token_json = json.dumps(sign_payload(_payload(), private_key))
        assert mgr.activate(token_json)
        assert mgr.get_info().is_licensed

    def test_tampered_license_file_is_not_accepted(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        assert mgr.activate(sign_payload(_payload(), private_key))
        license_file = tmp_path / "license.json"
        data = json.loads(license_file.read_text("utf-8"))
        data["licensee"] = "Someone Else"
        license_file.write_text(json.dumps(data), "utf-8")
        info = _manager(tmp_path, private_key, public_key).get_info()
        assert not info.is_licensed

    def test_token_for_another_machine_is_rejected(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        token = sign_payload(_payload(device_id="OTHERMACHINE0000"), private_key)
        assert not mgr.activate(token)

    def test_unsigned_or_unknown_token_is_rejected(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        assert not mgr.activate(_payload())
        assert not mgr.activate("CT-XXXXX-XXXXX-XXXXX-XXXXX")

    def test_expired_license_token_is_rejected(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        token = sign_payload(
            _payload(expires_at=(T0 - timedelta(days=1)).isoformat()),
            private_key,
        )
        assert not mgr.activate(token)

    def test_expired_installed_license_stops_working(self, tmp_path):
        private_key, public_key = generate_keypair()
        token = sign_payload(
            _payload(expires_at=(T0 + timedelta(days=30)).isoformat()),
            private_key,
        )
        assert _manager(tmp_path, private_key, public_key).activate(token)
        later = _manager(
            tmp_path, private_key, public_key, now=T0 + timedelta(days=31)
        )
        info = later.get_info()
        assert not info.is_licensed
        assert not info.is_trial
        assert info.reason == "expired"

    def test_updates_allowed_until_date_even_after_window(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        token = sign_payload(
            _payload(updates_until=(T0 + timedelta(days=365)).isoformat()),
            private_key,
        )
        assert mgr.activate(token)
        assert mgr.updates_allowed(T0 + timedelta(days=100))
        assert not mgr.updates_allowed(T0 + timedelta(days=400))
        # The app itself keeps working after the update window.
        later = _manager(
            tmp_path, private_key, public_key, now=T0 + timedelta(days=400)
        )
        assert later.get_info().is_licensed
        assert not later.updates_allowed()

    def test_check_or_prompt_passes_when_licensed(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        assert mgr.activate(sign_payload(_payload(), private_key))
        assert mgr.check_or_prompt() is True

    def test_check_or_prompt_asks_the_dialog_when_trial_expired(
        self, tmp_path, monkeypatch
    ):
        private_key, public_key = generate_keypair()
        _seed_trial(tmp_path)
        later = _manager(
            tmp_path,
            private_key,
            public_key,
            now=T0 + timedelta(days=TRIAL_DAYS + 1),
        )
        calls = []
        import civiltools.licensing.dialogs as dialogs
        import civiltools.licensing.license_manager as license_manager_module

        monkeypatch.setattr(
            license_manager_module, "DEV_BYPASS_LICENSE_CHECK", False
        )
        monkeypatch.setattr(
            dialogs, "show_activation_dialog", lambda mgr: calls.append(mgr) or True
        )
        assert later.check_or_prompt() is True
        assert calls and calls[0] is later

    def test_dev_bypass_skips_the_license_dialog(self, tmp_path, monkeypatch):
        private_key, public_key = generate_keypair()
        _seed_trial(tmp_path)
        later = _manager(
            tmp_path,
            private_key,
            public_key,
            now=T0 + timedelta(days=TRIAL_DAYS + 1),
        )
        calls = []
        import civiltools.licensing.dialogs as dialogs

        monkeypatch.setattr(
            dialogs, "show_activation_dialog", lambda mgr: calls.append(mgr) or False
        )
        assert later.check_or_prompt() is True
        assert calls == []

    def test_company_token_keeps_seats_and_expiry(self, tmp_path):
        private_key, public_key = generate_keypair()
        mgr = _manager(tmp_path, private_key, public_key)
        expires = T0 + timedelta(days=90)
        token = sign_payload(
            _payload(
                kind="company",
                seats=5,
                expires_at=expires.isoformat(),
                updates_until=expires.isoformat(),
            ),
            private_key,
        )
        assert mgr.activate(token)
        info = mgr.get_info()
        assert info.kind == "company"
        assert info.seats == 5
        assert info.days_remaining == 90

    def test_public_key_default_is_valid(self):
        from civiltools.licensing.token import DEFAULT_PUBLIC_KEY, load_public_key

        assert load_public_key(DEFAULT_PUBLIC_KEY) is not None



def test_window_title_marks_a_trial_as_trial(qtbot, tmp_path):
    from civiltools.config import Settings
    from civiltools.gui.main_window import MainWindow

    window = MainWindow(
        license_info=LicenseInfo(True, True, 5, DEVICE),
        settings=Settings(path=tmp_path / "settings.json"),
    )
    qtbot.addWidget(window)
    assert "Trial (5d remaining)" in window.windowTitle()
    assert "Licensed" not in window.windowTitle()


def test_window_title_marks_a_personal_license_as_licensed(qtbot, tmp_path):
    from civiltools.config import Settings
    from civiltools.gui.main_window import MainWindow

    window = MainWindow(
        license_info=LicenseInfo(True, False, 999, DEVICE, "LIC-1"),
        settings=Settings(path=tmp_path / "settings.json"),
    )
    qtbot.addWidget(window)
    assert "Licensed" in window.windowTitle()
    assert "Trial" not in window.windowTitle()


def test_main_passes_the_license_info_to_the_app(monkeypatch):
    from civiltools import __main__ as entry

    fake_info = LicenseInfo(True, False, 999, DEVICE, "LIC-1")

    class FakeManager:
        def get_info(self):
            return fake_info

        def check_or_prompt(self):
            raise AssertionError("a licensed app must not prompt")

    monkeypatch.setattr(
        "civiltools.licensing.license_manager.LicenseManager", FakeManager
    )
    calls = {}

    def fake_run_app(**kwargs):
        calls.update(kwargs)
        return 0

    monkeypatch.setattr("civiltools.app.run_app", fake_run_app)
    monkeypatch.setattr(entry.sys, "exit", lambda code=0: None)
    entry.main()
    assert calls["license_info"] is fake_info
    assert isinstance(calls["manager"], FakeManager)


def test_activation_dialog_accepts_a_signed_token(qtbot, tmp_path, monkeypatch):
    from civiltools.licensing import dialogs
    from civiltools.licensing.dialogs import ActivationDialog

    monkeypatch.setattr(dialogs.QMessageBox, "information", lambda *a, **k: None)

    private_key, public_key = generate_keypair()
    mgr = _manager(tmp_path, private_key, public_key)
    dialog = ActivationDialog(mgr)
    qtbot.addWidget(dialog)
    dialog._token_edit.setText(json.dumps(sign_payload(_payload(), private_key)))
    dialog._on_activate()
    assert mgr.get_info().is_licensed

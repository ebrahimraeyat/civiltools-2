"""Tests for the license-server client, company seats and purchase dialog."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from civiltools.licensing.company_session import (
    CompanySessionKeeper,
    clear_credentials,
    load_credentials,
    save_credentials,
)
from civiltools.licensing.license_manager import LicenseManager
from civiltools.licensing.purchase import LicenseServerClient, PurchaseError
from civiltools.licensing.token import generate_keypair, sign_payload

T0 = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
DEVICE = "ABCDEF1234567890"


def _plan_payload(**overrides):
    data = {
        "id": 5,
        "name": "civilTools Personal",
        "max_activations": 1,
        "price_nzd": 0.0,
        "kind": "personal",
        "currency": "IRT",
        "price_irt": 2_000_000.0,
        "updates_days": 365,
        "duration_days": 365,
    }
    data.update(overrides)
    return data


def _token(public_private="private", **overrides):
    private_key, public_key = generate_keypair()
    payload = {
        "v": 1,
        "kind": "personal",
        "license_id": "LIC-9",
        "licensee": "Buyer",
        "device_id": DEVICE,
        "seats": 1,
        "plan": "civilTools Personal",
        "issued_at": T0.isoformat(),
        "expires_at": None,
        "updates_until": (T0 + timedelta(days=365)).isoformat(),
        "features": ["all"],
    }
    payload.update(overrides)
    return sign_payload(payload, private_key), public_key


class _FakeClient:
    def __init__(self, *, plans=None, statuses=None, company_response=None):
        self.plans = plans if plans is not None else [_plan_payload()]
        self.statuses = list(statuses or [])
        self.company_response = company_response
        self.orders = []
        self.calls = []

    def fetch_plans(self, app="civiltools"):
        self.calls.append(("fetch_plans", app))
        return list(self.plans)

    def create_order(self, plan_id, device_id, **kwargs):
        self.calls.append(("create_order", plan_id, device_id, kwargs))
        self.orders.append(
            {
                "order_id": 7,
                "order_token": "tok" + "0" * 29,
                "payment_url": "https://pay.example/order/7",
                "status": "pending",
            }
        )
        return self.orders[-1]

    def order_status(self, order_id, order_token):
        self.calls.append(("order_status", order_id, order_token))
        if not self.statuses:
            return {"order_id": order_id, "status": "pending"}
        return self.statuses.pop(0)

    def open_company_session(self, serial, code, device_id, device_name=""):
        self.calls.append(("open_company_session", serial, code, device_id))
        return self.company_response or {}

    def heartbeat_company_session(self, serial, code, device_id, device_name=""):
        self.calls.append(("heartbeat_company_session", serial, code, device_id))
        return self.company_response or {"authorized": True}

    def close_company_session(self, serial, code, device_id):
        self.calls.append(("close_company_session", serial, code, device_id))
        return {"authorized": False, "reason": "logged_out"}


class TestLicenseServerClient:
    def test_fetch_plans_and_create_order(self):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.method, request.url.path, request.url.params.get("app")))
            if request.url.path == "/api/plans":
                return httpx.Response(200, json=[_plan_payload()])
            if request.url.path == "/api/orders":
                body = json.loads(request.content)
                assert body["plan_id"] == 5
                assert body["device_id"] == DEVICE
                return httpx.Response(
                    200,
                    json={
                        "order_id": 7,
                        "order_token": "tok" + "0" * 29,
                        "payment_url": "https://pay.example/order/7",
                        "status": "pending",
                        "expires_at": T0.isoformat(),
                    },
                )
            return httpx.Response(404, json={"detail": "not found"})

        client = LicenseServerClient(
            "http://server", transport=httpx.MockTransport(handler)
        )
        plans = client.fetch_plans()
        assert plans[0]["name"] == "civilTools Personal"
        order = client.create_order(5, DEVICE, customer_email="a@b.com")
        assert order["order_id"] == 7
        assert seen[0] == ("GET", "/api/plans", "civiltools")
        assert seen[1][:2] == ("POST", "/api/orders")

    def test_purchase_opens_browser_and_polls_until_paid(self):
        token, _public = _token()
        statuses = [
            {"order_id": 7, "status": "pending"},
            {"order_id": 7, "status": "paid", "license_token": token},
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/orders":
                return httpx.Response(
                    200,
                    json={
                        "order_id": 7,
                        "order_token": "tok" + "0" * 29,
                        "payment_url": "https://pay.example/order/7",
                        "status": "pending",
                        "expires_at": T0.isoformat(),
                    },
                )
            if request.url.path == "/api/orders/7/status":
                return httpx.Response(200, json=statuses.pop(0))
            return httpx.Response(404)

        client = LicenseServerClient(
            "http://server", transport=httpx.MockTransport(handler)
        )
        opened = []
        result = client.purchase(
            5,
            DEVICE,
            open_browser=opened.append,
            poll_interval=0,
            sleep=lambda _seconds: None,
        )
        assert opened == ["https://pay.example/order/7"]
        assert result["status"] == "paid"
        assert result["license_token"] == token

    def test_purchase_reports_failed_and_timeout(self):
        def failing(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/orders":
                return httpx.Response(
                    200,
                    json={
                        "order_id": 7,
                        "order_token": "tok" + "0" * 29,
                        "payment_url": "https://pay.example/7",
                        "status": "pending",
                        "expires_at": T0.isoformat(),
                    },
                )
            return httpx.Response(200, json={"order_id": 7, "status": "failed"})

        client = LicenseServerClient(
            "http://server", transport=httpx.MockTransport(failing)
        )
        with pytest.raises(PurchaseError, match="failed"):
            client.purchase(
                5, DEVICE, open_browser=lambda url: None, sleep=lambda _s: None
            )

        def pending(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/orders":
                return httpx.Response(
                    200,
                    json={
                        "order_id": 7,
                        "order_token": "tok" + "0" * 29,
                        "payment_url": "https://pay.example/7",
                        "status": "pending",
                        "expires_at": T0.isoformat(),
                    },
                )
            return httpx.Response(200, json={"order_id": 7, "status": "pending"})

        client = LicenseServerClient(
            "http://server", transport=httpx.MockTransport(pending)
        )
        with pytest.raises(PurchaseError, match="Timed out"):
            client.purchase(
                5,
                DEVICE,
                open_browser=lambda url: None,
                timeout=0,
                sleep=lambda _s: None,
            )

    def test_cancelled_purchase_stops_polling(self):
        token, _public = _token()

        def pending(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/orders":
                return httpx.Response(
                    200,
                    json={
                        "order_id": 7,
                        "order_token": "tok" + "0" * 29,
                        "payment_url": "https://pay.example/7",
                        "status": "pending",
                        "expires_at": T0.isoformat(),
                    },
                )
            return httpx.Response(200, json={"order_id": 7, "status": "pending"})

        client = LicenseServerClient(
            "http://server", transport=httpx.MockTransport(pending)
        )
        with pytest.raises(PurchaseError, match="cancelled"):
            client.purchase(
                5,
                DEVICE,
                open_browser=lambda url: None,
                cancelled=lambda: True,
                sleep=lambda _s: None,
            )

    def test_server_error_message_and_missing_url(self):
        def error(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"detail": "PAYMENT_GATEWAY is not configured"})

        client = LicenseServerClient(
            "http://server", transport=httpx.MockTransport(error)
        )
        with pytest.raises(PurchaseError, match="PAYMENT_GATEWAY"):
            client.fetch_plans()
        with pytest.raises(PurchaseError, match="not configured"):
            LicenseServerClient("").fetch_plans()

    def test_company_session_endpoints(self):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.url.path, json.loads(request.content)))
            return httpx.Response(
                200,
                json={"authorized": True, "reason": "ok", "license_token": {"sig": "x"}},
            )

        client = LicenseServerClient(
            "http://server", transport=httpx.MockTransport(handler)
        )
        result = client.open_company_session("12345678", "KSF-CODE", DEVICE, "PC")
        assert result["authorized"] is True
        client.heartbeat_company_session("12345678", "KSF-CODE", DEVICE, "PC")
        client.close_company_session("12345678", "KSF-CODE", DEVICE)
        client.company_info("12345678", "KSF-CODE", DEVICE)
        paths = [path for path, _ in seen]
        assert paths == [
            "/api/session/open",
            "/api/session/heartbeat",
            "/api/session/close",
            "/api/session/info",
        ]
        assert seen[0][1]["device_id"] == DEVICE


class TestCompanySessionStorage:
    def test_credentials_roundtrip_and_clear(self, tmp_path):
        assert load_credentials(tmp_path) is None
        save_credentials(tmp_path, "12345678", "KSF-CODE")
        creds = load_credentials(tmp_path)
        assert creds is not None
        assert (creds.company_serial, creds.activate_code) == ("12345678", "KSF-CODE")
        clear_credentials(tmp_path)
        assert load_credentials(tmp_path) is None

    def test_keeper_opens_heartbeats_and_closes(self, qtbot, tmp_path):
        token, public = _token(kind="company", seats=3)
        mgr = LicenseManager(
            data_dir=tmp_path,
            public_key=public,
            machine_id=DEVICE,
            now=lambda: T0,
        )
        save_credentials(tmp_path, "12345678", "KSF-CODE")
        fake = _FakeClient(
            company_response={"authorized": True, "license_token": token}
        )
        keeper = CompanySessionKeeper(mgr, client=fake)
        assert keeper.start() is True
        info = mgr.get_info()
        assert info.is_licensed
        assert info.kind == "company"
        assert info.seats == 3
        assert keeper.heartbeat() is True
        keeper.stop()
        calls = [call[0] for call in fake.calls]
        assert calls[0] == "open_company_session"
        assert "heartbeat_company_session" in calls
        assert calls[-1] == "close_company_session"


class TestActivationDialogPurchase:
    def _manager(self, tmp_path, public_key, now=T0):
        return LicenseManager(
            data_dir=tmp_path,
            public_key=public_key,
            machine_id=DEVICE,
            now=lambda: now,
        )

    def test_buy_polls_and_activates_automatically(self, qtbot, tmp_path, monkeypatch):
        from civiltools.licensing import dialogs
        from civiltools.licensing.dialogs import ActivationDialog

        token, public = _token()
        fake = _FakeClient(
            statuses=[
                {"order_id": 7, "status": "pending"},
                {"order_id": 7, "status": "paid", "license_token": token},
            ]
        )
        manager = self._manager(tmp_path, public)
        dlg = ActivationDialog(manager, client=fake)
        qtbot.addWidget(dlg)
        opened = []
        dlg._open_browser = opened.append
        monkeypatch.setattr(dialogs.QMessageBox, "information", lambda *a, **k: None)

        dlg._start_purchase()
        assert opened == ["https://pay.example/order/7"]
        assert not manager.get_info().is_licensed or manager.get_info().is_trial

        dlg._poll_order()  # still pending
        assert dlg._pending_order is not None
        dlg._poll_order()  # paid
        info = manager.get_info()
        assert info.is_licensed and not info.is_trial
        assert info.serial == "LIC-9"
        assert dlg.result() == dlg.DialogCode.Accepted

    def test_buy_reports_failed_payment(self, qtbot, tmp_path):
        from civiltools.licensing.dialogs import ActivationDialog

        _token_value, public = _token()
        fake = _FakeClient(statuses=[{"order_id": 7, "status": "failed"}])
        manager = self._manager(tmp_path, public)
        dlg = ActivationDialog(manager, client=fake)
        qtbot.addWidget(dlg)
        dlg._open_browser = lambda url: None
        dlg._start_purchase()
        dlg._poll_order()
        assert "failed" in dlg._status.text()
        assert dlg._pending_order is None

    def test_company_activation_saves_credentials(self, qtbot, tmp_path, monkeypatch):
        from civiltools.licensing import dialogs
        from civiltools.licensing.dialogs import ActivationDialog

        token, public = _token(kind="company", seats=3)
        fake = _FakeClient(
            company_response={"authorized": True, "license_token": token}
        )
        manager = self._manager(tmp_path, public)
        dlg = ActivationDialog(manager, client=fake)
        qtbot.addWidget(dlg)
        monkeypatch.setattr(dialogs.QMessageBox, "information", lambda *a, **k: None)
        dlg._company_serial_edit.setText("12345678")
        dlg._company_code_edit.setText("KSF-CODE")
        dlg._activate_company()
        info = manager.get_info()
        assert info.is_licensed and info.kind == "company"
        assert load_credentials(tmp_path).company_serial == "12345678"

    def test_company_activation_reports_full_seats(self, qtbot, tmp_path):
        from civiltools.licensing.dialogs import ActivationDialog

        _token_value, public = _token()
        fake = _FakeClient(company_response={"authorized": False, "reason": "concurrent_limit"})
        manager = self._manager(tmp_path, public)
        dlg = ActivationDialog(manager, client=fake)
        qtbot.addWidget(dlg)
        dlg._company_serial_edit.setText("12345678")
        dlg._company_code_edit.setText("KSF-CODE")
        dlg._activate_company()
        assert "seats are in use" in dlg._status.text()

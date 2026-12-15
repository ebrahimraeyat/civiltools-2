"""HTTP client for the license server: plans, orders and company seats.

The purchase flow is gateway-agnostic from the app's side: the server
returns a ``payment_url`` for whichever provider is configured; the app
opens it in the browser and polls the order status until the server reports
``paid`` with a signed license token.
"""

from __future__ import annotations

import os
import time
import webbrowser
from collections.abc import Callable
from typing import Any

import httpx

SERVER_URL_ENV = "CIVILTOOLS_LICENSE_SERVER_URL"


class PurchaseError(RuntimeError):
    """The license server could not be reached or rejected the request."""


def default_server_url() -> str:
    return os.environ.get(SERVER_URL_ENV, "").strip().rstrip("/")


class LicenseServerClient:
    """Thin synchronous client; GUI code polls through a QTimer."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = (
            base_url if base_url is not None else default_server_url()
        ).rstrip("/")
        self.timeout = timeout
        self._transport = transport

    def _request(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        if not self.base_url:
            raise PurchaseError(
                "License server URL is not configured "
                f"(set {SERVER_URL_ENV})."
            )
        kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        try:
            with httpx.Client(base_url=self.base_url, **kwargs) as client:
                response = client.request(method, path, json=json, params=params)
        except httpx.HTTPError as exc:
            raise PurchaseError(f"Cannot reach the license server: {exc}") from exc
        if response.status_code >= 400:
            detail = ""
            try:
                payload = response.json()
                detail = str(payload.get("detail", ""))
            except Exception:
                detail = response.text[:200]
            raise PurchaseError(
                f"License server error ({response.status_code}): {detail}"
            )
        return response.json()

    # ── plans / orders ────────────────────────────────────────────────
    def fetch_plans(self, app: str = "civiltools") -> list[dict[str, Any]]:
        data = self._request("GET", "/api/plans", params={"app": app})
        return list(data)

    def create_order(
        self,
        plan_id: int,
        device_id: str,
        *,
        device_name: str = "",
        customer_email: str = "",
        customer_contact: str = "",
        app_id: str = "civiltools",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "plan_id": plan_id,
            "device_id": device_id,
            "device_name": device_name,
            "customer_contact": customer_contact,
            "app_id": app_id,
        }
        if customer_email:
            payload["customer_email"] = customer_email
        return self._request("POST", "/api/orders", json=payload)

    def order_status(self, order_id: int, order_token: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/api/orders/{order_id}/status",
            json={"order_token": order_token},
        )

    def wait_for_payment(
        self,
        order_id: int,
        order_token: str,
        *,
        poll_interval: float = 2.5,
        timeout: float = 600.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        deadline = clock() + timeout
        while True:
            status = self.order_status(order_id, order_token)
            state = status.get("status")
            if state == "paid":
                if not status.get("license_token"):
                    raise PurchaseError("Paid order has no license token")
                return status
            if state in ("failed", "canceled", "expired"):
                raise PurchaseError(f"Payment {state}.")
            if cancelled is not None and cancelled():
                raise PurchaseError("Purchase cancelled.")
            if clock() >= deadline:
                raise PurchaseError("Timed out waiting for the payment.")
            sleep(poll_interval)

    def purchase(
        self,
        plan_id: int,
        device_id: str,
        *,
        device_name: str = "",
        customer_email: str = "",
        customer_contact: str = "",
        open_browser: Callable[[str], Any] = webbrowser.open,
        poll_interval: float = 2.5,
        timeout: float = 600.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        order = self.create_order(
            plan_id,
            device_id,
            device_name=device_name,
            customer_email=customer_email,
            customer_contact=customer_contact,
        )
        open_browser(order["payment_url"])
        return self.wait_for_payment(
            order["order_id"],
            order["order_token"],
            poll_interval=poll_interval,
            timeout=timeout,
            sleep=sleep,
            clock=clock,
            cancelled=cancelled,
        )

    # ── company concurrent seats ──────────────────────────────────────
    def open_company_session(
        self,
        company_serial: str,
        activate_code: str,
        device_id: str,
        device_name: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/session/open",
            json={
                "company_serial": company_serial,
                "activate_code": activate_code,
                "device_id": device_id,
                "device_name": device_name,
            },
        )

    def heartbeat_company_session(
        self,
        company_serial: str,
        activate_code: str,
        device_id: str,
        device_name: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/session/heartbeat",
            json={
                "company_serial": company_serial,
                "activate_code": activate_code,
                "device_id": device_id,
                "device_name": device_name,
            },
        )

    def close_company_session(
        self,
        company_serial: str,
        activate_code: str,
        device_id: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/session/close",
            json={
                "company_serial": company_serial,
                "activate_code": activate_code,
                "device_id": device_id,
            },
        )

    def company_info(
        self,
        company_serial: str,
        activate_code: str,
        device_id: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/session/info",
            json={
                "company_serial": company_serial,
                "activate_code": activate_code,
                "device_id": device_id,
            },
        )

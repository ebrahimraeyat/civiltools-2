"""
License activation / registration dialog.

Shown when:
- Trial has expired or the license file is invalid
- User clicks Help → License / Activation

It offers three ways to activate:
1. Buy automatically: pick a plan, pay in the browser, the dialog polls the
   license server and activates as soon as payment is confirmed.
2. Paste a signed license token received from support/admin.
3. Company license: enter the company serial + activation code to take a
   concurrent seat.
"""

from __future__ import annotations

import platform
import webbrowser
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from civiltools.licensing.company_session import save_credentials
from civiltools.licensing.purchase import LicenseServerClient, PurchaseError

if TYPE_CHECKING:
    from civiltools.licensing.license_manager import LicenseManager

_SEAT_ERRORS = {
    "invalid_credentials": "Invalid company serial or activation code.",
    "concurrent_limit": (
        "All concurrent user seats are in use. Close civilTools on another "
        "machine or try again later."
    ),
    "expired": "This company license has expired.",
    "inactive": "This company license is inactive.",
}


def _status_message(info) -> str:
    if info.is_licensed and not info.is_trial:
        licensee = f" to {info.licensee}" if info.licensee else ""
        text = f"Licensed{licensee}"
        if info.plan:
            text += f" — plan: {info.plan}"
        if info.kind == "company":
            text += f" ({info.seats} concurrent seats)"
        if info.updates_until:
            text += f"\nUpdates available until {info.updates_until:%Y-%m-%d}"
        return text
    if info.is_trial and info.days_remaining > 0:
        return f"Trial: {info.days_remaining} days remaining"
    if info.reason == "expired":
        return "Your license has expired. Please renew or enter a new license token."
    if info.reason == "invalid":
        return (
            "The license file is not valid for this machine. "
            "Please enter a valid license token or activate again."
        )
    return (
        "Your trial period has expired. Buy civilTools or enter a license token "
        "to continue."
    )


def _format_price(plan: dict) -> str:
    currency = str(plan.get("currency") or "NZD").upper()
    if currency in ("IRT", "IRR"):
        amount = plan.get("price_irt") or 0
        return f"{amount:,.0f} {currency}"
    return f"{plan.get('price_nzd', 0):,.2f} {currency}"


class ActivationDialog(QDialog):
    """License status, automatic purchase and manual activation dialog."""

    def __init__(
        self,
        manager: LicenseManager,
        parent=None,
        client: LicenseServerClient | None = None,
    ):
        super().__init__(parent)
        self.manager = manager
        self.client = client or LicenseServerClient()
        self._info = manager.get_info()
        self._plans: list[dict] = []
        self._pending_order: tuple[int, str] | None = None
        self._open_browser = webbrowser.open
        self.setWindowTitle("civilTools — License")
        self.setMinimumWidth(560)
        self.setWindowFlags(
            self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2500)
        self._poll_timer.timeout.connect(self._poll_order)
        self._build_ui()
        self._load_plans()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        header = QLabel("civilTools License")
        header.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(header)

        msg_label = QLabel(_status_message(self._info))
        msg_label.setWordWrap(True)
        msg_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(msg_label)
        layout.addSpacing(6)

        form = QFormLayout()
        self._machine_id_edit = QLineEdit(self._info.machine_id)
        self._machine_id_edit.setReadOnly(True)
        self._machine_id_edit.setStyleSheet("background: #f0f0f0;")
        form.addRow("Machine ID:", self._machine_id_edit)
        layout.addLayout(form)

        # ── Buy automatically ────────────────────────────────────────
        buy_box = QGroupBox("Buy and activate automatically")
        buy_layout = QVBoxLayout(buy_box)
        buy_form = QFormLayout()
        self._plans_combo = QComboBox()
        buy_form.addRow("Plan:", self._plans_combo)
        self._email_edit = QLineEdit()
        self._email_edit.setPlaceholderText("Email (optional)")
        buy_form.addRow("Email:", self._email_edit)
        self._contact_edit = QLineEdit()
        self._contact_edit.setPlaceholderText("Name / company (optional)")
        buy_form.addRow("Name:", self._contact_edit)
        buy_layout.addLayout(buy_form)
        buy_row = QDialogButtonBox()
        self._buy_btn = QPushButton("Buy && Activate")
        self._buy_btn.clicked.connect(self._start_purchase)
        buy_row.addButton(self._buy_btn, QDialogButtonBox.ButtonRole.ActionRole)
        buy_layout.addWidget(buy_row)
        layout.addWidget(buy_box)

        # ── Manual token ─────────────────────────────────────────────
        token_box = QGroupBox("License token")
        token_layout = QVBoxLayout(token_box)
        self._token_edit = QLineEdit()
        self._token_edit.setPlaceholderText("Paste the license token (signed JSON)")
        self._token_edit.setFont(QFont("Consolas", 9))
        token_layout.addWidget(self._token_edit)
        token_row = QDialogButtonBox()
        self._activate_btn = token_row.addButton(
            "Activate", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self._activate_btn.clicked.connect(self._on_activate)
        token_layout.addWidget(token_row)
        layout.addWidget(token_box)

        # ── Company concurrent seat ─────────────────────────────────
        company_box = QGroupBox("Company license (concurrent seat)")
        company_layout = QVBoxLayout(company_box)
        company_form = QFormLayout()
        self._company_serial_edit = QLineEdit()
        company_form.addRow("Company serial:", self._company_serial_edit)
        self._company_code_edit = QLineEdit()
        company_form.addRow("Activation code:", self._company_code_edit)
        company_layout.addLayout(company_form)
        company_row = QDialogButtonBox()
        self._company_btn = company_row.addButton(
            "Activate Company", QDialogButtonBox.ButtonRole.ActionRole
        )
        self._company_btn.clicked.connect(self._activate_company)
        company_layout.addWidget(company_row)
        layout.addWidget(company_box)

        hint = QLabel(
            "<small>Send your <b>Machine ID</b> to the civilTools developer or "
            "buy a license to receive your signed license token.</small>"
        )
        hint.setWordWrap(True)
        hint.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(hint)

        buttons = QDialogButtonBox()
        if self._info.is_trial and self._info.days_remaining > 0:
            self._trial_btn = buttons.addButton(
                f"Continue Trial ({self._info.days_remaining}d)",
                QDialogButtonBox.ButtonRole.RejectRole,
            )
            self._trial_btn.clicked.connect(self.accept)
        self._quit_btn = buttons.addButton(
            "Close" if self._info.is_licensed else "Quit",
            QDialogButtonBox.ButtonRole.DestructiveRole,
        )
        self._quit_btn.clicked.connect(self.reject)
        layout.addWidget(buttons)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet("color: #b3261e;")
        layout.addWidget(self._status)

    # ── plans ────────────────────────────────────────────────────────
    def _load_plans(self) -> None:
        try:
            self._plans = self.client.fetch_plans("civiltools")
        except PurchaseError as exc:
            self._plans = []
            self._plans_combo.addItem("(plans unavailable)")
            self._buy_btn.setEnabled(False)
            self._status.setText(str(exc))
            return
        if not self._plans:
            self._plans_combo.addItem("(no plans available)")
            self._buy_btn.setEnabled(False)
            return
        for plan in self._plans:
            self._plans_combo.addItem(
                f"{plan.get('name', 'Plan')} — {_format_price(plan)}", plan
            )

    # ── automatic purchase ───────────────────────────────────────────
    def _selected_plan(self) -> dict | None:
        data = self._plans_combo.currentData()
        return data if isinstance(data, dict) else None

    def _start_purchase(self) -> None:
        plan = self._selected_plan()
        if plan is None:
            self._status.setText("Select a plan first.")
            return
        try:
            order = self.client.create_order(
                int(plan["id"]),
                self.manager.machine_id,
                device_name=platform.node(),
                customer_email=self._email_edit.text().strip(),
                customer_contact=self._contact_edit.text().strip(),
            )
        except (PurchaseError, KeyError, ValueError) as exc:
            self._status.setText(str(exc))
            return
        self._pending_order = (int(order["order_id"]), str(order["order_token"]))
        self._buy_btn.setEnabled(False)
        self._open_browser(order["payment_url"])
        self._status.setText(
            "Waiting for the payment to be confirmed in the browser…"
        )
        self._poll_timer.start()

    def _poll_order(self) -> None:
        if self._pending_order is None:
            self._poll_timer.stop()
            return
        order_id, order_token = self._pending_order
        try:
            status = self.client.order_status(order_id, order_token)
        except PurchaseError:
            return  # transient network error: keep polling
        state = status.get("status")
        if state == "paid":
            self._finish_pending()
            self._complete_purchase(status)
        elif state in ("failed", "canceled", "expired"):
            self._finish_pending()
            self._status.setText(f"Payment {state}. You can try again.")

    def _finish_pending(self) -> None:
        self._poll_timer.stop()
        self._pending_order = None
        self._buy_btn.setEnabled(True)

    def _complete_purchase(self, status: dict) -> None:
        token = status.get("license_token")
        if not token or not self.manager.activate(token):
            self._status.setText(
                "The received license token is not valid for this machine."
            )
            return
        if status.get("company_serial") and status.get("license_key"):
            save_credentials(
                self.manager.data_dir,
                str(status["company_serial"]),
                str(status["license_key"]),
            )
        QMessageBox.information(
            self,
            "Activated",
            "civilTools has been activated successfully!\n"
            "Thank you for your purchase.",
        )
        self.accept()

    # ── manual / company activation ─────────────────────────────────
    def _on_activate(self):
        token = self._token_edit.text().strip()
        if not token:
            self._status.setText("Please paste a license token.")
            return
        if self.manager.activate(token):
            QMessageBox.information(
                self,
                "Activated",
                "civilTools has been activated successfully!\n"
                "Thank you for your purchase.",
            )
            self.accept()
        else:
            self._status.setText(
                "This license token is not valid for this machine."
            )

    def _activate_company(self) -> None:
        serial = self._company_serial_edit.text().strip()
        code = self._company_code_edit.text().strip()
        if not serial or not code:
            self._status.setText("Enter the company serial and activation code.")
            return
        try:
            response = self.client.open_company_session(
                serial, code, self.manager.machine_id, platform.node()
            )
        except PurchaseError as exc:
            self._status.setText(str(exc))
            return
        if not response.get("authorized"):
            reason = str(response.get("reason", ""))
            self._status.setText(
                _SEAT_ERRORS.get(reason, f"Activation failed ({reason}).")
            )
            return
        token = response.get("license_token")
        if not token or not self.manager.activate(token):
            self._status.setText(
                "The server did not return a valid license token for this machine."
            )
            return
        save_credentials(self.manager.data_dir, serial, code)
        QMessageBox.information(
            self,
            "Activated",
            "The company license is active on this machine.",
        )
        self.accept()

    @property
    def activated(self) -> bool:
        return self.result() == QDialog.DialogCode.Accepted

    def closeEvent(self, event):  # noqa: N802
        self._poll_timer.stop()
        super().closeEvent(event)


def show_activation_dialog(manager: LicenseManager, parent=None) -> bool:
    """Show the activation dialog (creating QApplication if needed).

    Returns True if the app may continue (activated or trial still active).
    """
    app = QApplication.instance()
    if app is None:
        import sys

        QApplication(sys.argv)
    dlg = ActivationDialog(manager, parent=parent)
    result = dlg.exec()
    if result == QDialog.DialogCode.Accepted:
        info = manager.get_info()
        return bool(info.is_licensed)
    return False

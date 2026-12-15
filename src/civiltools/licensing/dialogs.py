"""
License activation / registration dialog.

Shown when:
- Trial has expired or the license file is invalid
- User clicks Help → License / Activation
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

if TYPE_CHECKING:
    from civiltools.licensing.license_manager import LicenseManager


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


class ActivationDialog(QDialog):
    """License status and activation dialog."""

    def __init__(self, manager: LicenseManager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle("civilTools — License")
        self.setMinimumWidth(520)
        self.setWindowFlags(
            self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        self._info = manager.get_info()
        self._build_ui()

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
        layout.addSpacing(10)

        form = QFormLayout()
        self._machine_id_edit = QLineEdit(self._info.machine_id)
        self._machine_id_edit.setReadOnly(True)
        self._machine_id_edit.setStyleSheet("background: #f0f0f0;")
        form.addRow("Machine ID:", self._machine_id_edit)

        self._token_edit = QLineEdit()
        self._token_edit.setPlaceholderText("Paste the license token (signed JSON)")
        self._token_edit.setFont(QFont("Consolas", 9))
        form.addRow("License token:", self._token_edit)
        layout.addLayout(form)

        hint = QLabel(
            "<small>Send your <b>Machine ID</b> to the civilTools developer or "
            "buy a license to receive your signed license token.</small>"
        )
        hint.setWordWrap(True)
        hint.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(hint)
        layout.addSpacing(10)

        buttons = QDialogButtonBox()
        self._activate_btn = buttons.addButton(
            "Activate", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self._activate_btn.clicked.connect(self._on_activate)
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
        self._status.setStyleSheet("color: red;")
        layout.addWidget(self._status)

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

    @property
    def activated(self) -> bool:
        return self.result() == QDialog.DialogCode.Accepted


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

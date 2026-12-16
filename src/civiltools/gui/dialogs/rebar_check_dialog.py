"""Dialogs for the two rebar checking commands in Tools -> Listofer.

Both dialogs run against the drawing that is currently open in AutoCAD,
show the warnings/errors they find in the result table tab and (for the
general drawing check) mark the offending blocks in the drawing itself.
"""

from __future__ import annotations

import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from civiltools.commands.base import CommandResult

SEVERITY_ERROR = "error"
ISSUE_HEADERS = ["Severity", "Column", "POS", "DES1", "Message"]


class _CheckDialogBase(QDialog):
    """Shared scale/unit/option widgets and the hide-run-restore flow."""

    title = "Rebar Check"
    default_scale = 100

    def __init__(self, etabs=None, parent=None) -> None:
        super().__init__(parent)
        self._etabs = etabs
        self.result: CommandResult | None = None
        self.setWindowTitle(self.title)
        self.setMinimumWidth(420)
        self._build()
        self.btn_run.clicked.connect(self._on_run)
        self.btn_cancel.clicked.connect(self.reject)

    def _build(self) -> None:
        root = QVBoxLayout(self)
        form = QFormLayout()

        self.sp_scale = QSpinBox()
        self.sp_scale.setRange(1, 5000)
        self.sp_scale.setValue(self.default_scale)
        form.addRow(QLabel("Drawing scale 1 :"), self.sp_scale)

        self.cmb_unit = QComboBox()
        self.cmb_unit.addItems(["cm", "mm"])
        form.addRow(QLabel("Drawing unit"), self.cmb_unit)

        self._add_options(form)
        root.addLayout(form)

        self.lb_note = QLabel(
            "The check runs on the drawing that is open in AutoCAD."
        )
        self.lb_note.setWordWrap(True)
        root.addWidget(self.lb_note)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.btn_run = QPushButton("Run")
        self.btn_run.setDefault(True)
        self.btn_cancel = QPushButton("Cancel")
        buttons.addWidget(self.btn_run)
        buttons.addWidget(self.btn_cancel)
        root.addLayout(buttons)

    def _add_options(self, form: QFormLayout) -> None:
        """Subclasses add their own option checkboxes here."""

    def _options(self) -> dict:
        return {
            "drawing_scale": float(self.sp_scale.value()),
            "unit": self.cmb_unit.currentText(),
        }

    def _run_check(self) -> dict:
        raise NotImplementedError

    def _result_of(self, data: dict) -> CommandResult:
        raise NotImplementedError

    def _show_again(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_run(self) -> None:
        self.hide()
        QApplication.processEvents()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self._result_of(self._run_check())
        except Exception:
            QApplication.restoreOverrideCursor()
            self._show_again()
            QMessageBox.critical(self, self.title, traceback.format_exc())
            return
        QApplication.restoreOverrideCursor()
        self.result = result
        self.accept()


class CheckRebarDrawingDialog(_CheckDialogBase):
    """General rebar drawing check (U-bars and closed stirrups)."""

    title = "Check Rebar Drawing"
    default_scale = 100

    def _add_options(self, form: QFormLayout) -> None:
        self.cb_mark = QCheckBox("Mark offending blocks in the drawing")
        self.cb_mark.setChecked(True)
        form.addRow(QLabel(""), self.cb_mark)
        self.cb_pos = QCheckBox(
            "Ask for POS summary block selection in AutoCAD"
        )
        self.cb_pos.setChecked(False)
        form.addRow(QLabel(""), self.cb_pos)

    def _options(self) -> dict:
        opts = super()._options()
        opts.update(
            {
                "verbose": False,
                "mark": self.cb_mark.isChecked(),
                "pos_listofer": self.cb_pos.isChecked(),
                "draw_in_file": False,
            }
        )
        return opts

    def _run_check(self) -> dict:
        from civiltools.building import rebar_drawing_checker

        return rebar_drawing_checker.run(**self._options())

    def _result_of(self, data: dict) -> CommandResult:
        from civiltools.building import listofer_checks

        issues = list(data.get("issues") or [])
        table = listofer_checks.issues_table(issues, with_xy=True)
        headers = (
            table[0]
            if table
            else ["POS", "Kind", "Check", "Severity", "Message", "XY"]
        )
        rows = table[1:] if table else []
        errors = sum(1 for issue in issues if issue.severity == SEVERITY_ERROR)
        notes = len(issues) - errors
        if not issues:
            summary = "No drawing mistake found."
            rows = [["-", "-", "-", "-", summary, ""]]
        else:
            summary = f"{len(issues)} issue(s): {errors} error(s), {notes} note(s)."
        return CommandResult(
            title=self.title,
            headers=headers,
            rows=rows,
            summary=summary,
            ok=errors == 0,
        )


class ColumnListoferCheckDialog(_CheckDialogBase):
    """Column rebar listofer with its drawing checks."""

    title = "Column Listofer (Check)"
    default_scale = 50

    def _add_options(self, form: QFormLayout) -> None:
        self.cb_pos = QCheckBox(
            "Ask for POS summary block selection in AutoCAD"
        )
        self.cb_pos.setChecked(False)
        form.addRow(QLabel(""), self.cb_pos)
        self.cb_open_dxf = QCheckBox("Open exported DXF file")
        self.cb_open_dxf.setChecked(False)
        form.addRow(QLabel(""), self.cb_open_dxf)

    def _options(self) -> dict:
        opts = super()._options()
        opts.update(
            {
                "verbose": False,
                "pos_listofer": self.cb_pos.isChecked(),
                "open_dxf": self.cb_open_dxf.isChecked(),
                "draw_in_file": False,
            }
        )
        return opts

    def _run_check(self) -> dict:
        from civiltools.building import column_rebar_listofer

        return column_rebar_listofer.run(**self._options())

    def _result_of(self, data: dict) -> CommandResult:
        from civiltools.building.longitudinal_rebar_sheet_listofer import RED

        extractor = data.get("extractor")
        rows: list[list[object]] = []
        if extractor is not None:
            for rd, message, colour in extractor.warning_rows():
                severity = "Error" if colour == RED else "Info"
                rows.append(
                    [
                        severity,
                        getattr(rd, "column", "") or "-",
                        rd.pos or "-",
                        rd.des1,
                        message,
                    ]
                )
        errors = int(data.get("errors", 0) or 0)
        infos = int(data.get("infos", 0) or 0)
        if errors or infos:
            summary = f"{errors} error(s), {infos} info(s)."
        else:
            summary = "No drawing mistake found."
            rows = [["-", "-", "-", "-", summary]]
        if data.get("excel") or data.get("dxf"):
            summary += f" Excel: {data.get('excel', '')} DXF: {data.get('dxf', '')}"
        return CommandResult(
            title=self.title,
            headers=list(ISSUE_HEADERS),
            rows=rows,
            summary=summary,
            ok=errors == 0,
        )

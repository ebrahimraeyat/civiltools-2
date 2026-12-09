"""PySide6 front-end for the longitudinal-rebar listofer.

Usage (from your PySide6 / Python environment)::

    from civiltools.building.longitudinal_listofer_dialog import run_longitudinal_listofer
    run_longitudinal_listofer()

Flow (same idea as the VBA tool):
1. The dialog opens and reads the AutoCAD pick-first selection.  If blocks are
   selected, only those are used; otherwise all blocks of the checked names.
   You can change the selection in AutoCAD while the dialog is open and press
   "Re-read selection".
2. "End" hides the dialog and asks for the insertion point in AutoCAD.
3. The table (+ warnings) is drawn and/or the Excel file is written.
"""

from __future__ import annotations

import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QRadioButton, QSpinBox,
    QVBoxLayout,
)

from civiltools.building.longitudinal_rebar_v2 import LongitudinalRebarExtractor

CHECKED = Qt.CheckState.Checked
UNCHECKED = Qt.CheckState.Unchecked
USER_FLAG = Qt.ItemFlag.ItemIsUserCheckable
ROLE = Qt.ItemDataRole.UserRole


class LongitudinalListoferDialog(QDialog):
    def __init__(self, extractor: LongitudinalRebarExtractor, parent=None) -> None:
        super().__init__(parent)
        self.ex = extractor
        self.sel_ids: set[int] = set()
        self.result_info: dict | None = None
        self.setWindowTitle("Longitudinal rebar listofer")
        self.setMinimumWidth(560)
        self._build()
        self.refresh_scan()

    # ---------------------------------------------------------------- UI
    def _build(self) -> None:
        root = QVBoxLayout(self)

        # units / scale
        g = QGroupBox("Drawing units and scale")
        h = QHBoxLayout(g)
        self.rb_cm = QRadioButton("cm")
        self.rb_mm = QRadioButton("mm")
        self.rb_cm.setChecked(True)
        self.sp_scale = QSpinBox()
        self.sp_scale.setRange(1, 5000)
        self.sp_scale.setValue(100)
        h.addWidget(self.rb_cm)
        h.addWidget(self.rb_mm)
        h.addSpacing(20)
        h.addWidget(QLabel("Scale 1 :"))
        h.addWidget(self.sp_scale)
        h.addStretch()
        root.addWidget(g)

        # blocks
        g = QGroupBox("Blocks")
        v = QVBoxLayout(g)
        self.lb_found = QLabel()
        v.addWidget(self.lb_found)
        row = QHBoxLayout()
        self.rb_sel = QRadioButton("Current AutoCAD selection")
        self.btn_reread = QPushButton("Re-read selection")
        self.btn_reread.clicked.connect(self.reload_selection)
        row.addWidget(self.rb_sel)
        row.addWidget(self.btn_reread)
        row.addStretch()
        v.addLayout(row)
        self.rb_names = QRadioButton("All blocks of the checked names:")
        v.addWidget(self.rb_names)
        self.lst_names = QListWidget()
        self.lst_names.setMaximumHeight(130)
        v.addWidget(self.lst_names)
        root.addWidget(g)

        # geometry check
        g = QGroupBox("Compare L= with the drawn rebar")
        gl = QGridLayout(g)
        self.cb_geom = QCheckBox("Enable (warning only)")
        self.cb_geom.setChecked(True)
        self.sp_snap = QDoubleSpinBox()
        self.sp_snap.setDecimals(2)
        self.sp_snap.setRange(0.01, 50.0)
        self.sp_snap.setValue(0.5)
        gl.addWidget(self.cb_geom, 0, 0)
        gl.addWidget(QLabel("Block-to-rebar tolerance (drawing units):"), 0, 1)
        gl.addWidget(self.sp_snap, 0, 2)
        gl.addWidget(QLabel("Rebar layers (none checked = all layers; "
                            "layers of selected lines/polylines are pre-checked):"), 1, 0, 1, 3)
        self.lst_layers = QListWidget()
        self.lst_layers.setMaximumHeight(110)
        gl.addWidget(self.lst_layers, 2, 0, 1, 3)
        root.addWidget(g)

        # output
        g = QGroupBox("Output")
        gl = QGridLayout(g)
        self.cb_draw = QCheckBox("Draw table in AutoCAD")
        self.cb_draw.setChecked(True)
        self.cb_warn = QCheckBox("Show warnings next to the table")
        self.cb_warn.setChecked(True)
        self.sp_tscale = QDoubleSpinBox()
        self.sp_tscale.setDecimals(3)
        self.sp_tscale.setRange(0.001, 1000.0)
        self.sp_tscale.setValue(1.0)
        self.cmb_view = QComboBox()
        self.cmb_view.addItems(["both", "detailed", "grouped"])
        self.cb_xl = QCheckBox("Export Excel")
        self.cb_xl.setChecked(True)
        self.ed_xl = QLineEdit()
        btn = QPushButton("...")
        btn.setMaximumWidth(32)
        btn.clicked.connect(self._browse)
        gl.addWidget(self.cb_draw, 0, 0)
        gl.addWidget(self.cb_warn, 0, 1, 1, 2)
        gl.addWidget(QLabel("Table scale:"), 1, 0)
        gl.addWidget(self.sp_tscale, 1, 1)
        gl.addWidget(QLabel("View:"), 1, 2)
        gl.addWidget(self.cmb_view, 1, 3)
        gl.addWidget(self.cb_xl, 2, 0)
        gl.addWidget(self.ed_xl, 2, 1, 1, 2)
        gl.addWidget(btn, 2, 3)
        root.addWidget(g)

        # buttons
        row = QHBoxLayout()
        row.addStretch()
        b_end = QPushButton("End")
        b_end.setDefault(True)
        b_end.clicked.connect(self.on_end)
        b_cancel = QPushButton("Cancel")
        b_cancel.clicked.connect(self.reject)
        row.addWidget(b_end)
        row.addWidget(b_cancel)
        root.addLayout(row)

    def _browse(self) -> None:
        p, _ = QFileDialog.getSaveFileName(self, "Excel file", self.ed_xl.text(), "Excel (*.xlsx)")
        if p:
            self.ed_xl.setText(p if p.lower().endswith(".xlsx") else p + ".xlsx")

    # ------------------------------------------------------------- scanning
    def refresh_scan(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.ex.scan_document()
        finally:
            QApplication.restoreOverrideCursor()

        total = sum(len(v) for v in self.ex.block_index.values())
        self.lb_found.setText(
            f"Found {total} rebar block(s) (tags DES1 + DES2) in "
            f"{len(self.ex.block_index)} block name(s).")

        self.lst_names.clear()
        for name, lst in sorted(self.ex.block_index.items()):
            it = QListWidgetItem(f"{name}   ({len(lst)})")
            it.setFlags(it.flags() | USER_FLAG)
            it.setCheckState(CHECKED)
            it.setData(ROLE, name)
            self.lst_names.addItem(it)

        self.lst_layers.clear()
        for name in self.ex.all_layers:
            it = QListWidgetItem(name)
            it.setFlags(it.flags() | USER_FLAG)
            it.setCheckState(UNCHECKED)
            it.setData(ROLE, name)
            self.lst_layers.addItem(it)

        self.ed_xl.setText(str(self.ex.default_excel_path()))
        self.reload_selection()

    def reload_selection(self) -> None:
        ids, layers = self.ex.read_pickfirst()
        known = {e["id"] for lst in self.ex.block_index.values() for e in lst}
        self.sel_ids = ids & known
        self.rb_sel.setText(f"Current AutoCAD selection ({len(self.sel_ids)} rebar block(s))")
        self.rb_sel.setEnabled(bool(self.sel_ids))
        (self.rb_sel if self.sel_ids else self.rb_names).setChecked(True)
        if layers:
            for i in range(self.lst_layers.count()):
                it = self.lst_layers.item(i)
                it.setCheckState(CHECKED if it.data(ROLE) in layers else UNCHECKED)

    # -------------------------------------------------------------- running
    def _entries(self) -> list[dict]:
        allv = [e for lst in self.ex.block_index.values() for e in lst]
        if self.rb_sel.isChecked():
            return [e for e in allv if e["id"] in self.sel_ids]
        names = {self.lst_names.item(i).data(ROLE) for i in range(self.lst_names.count())
                 if self.lst_names.item(i).checkState() == CHECKED}
        return [e for e in allv if e["name"] in names]

    def _checked_layers(self) -> set[str]:
        return {self.lst_layers.item(i).data(ROLE) for i in range(self.lst_layers.count())
                if self.lst_layers.item(i).checkState() == CHECKED}

    def on_end(self) -> None:
        entries = self._entries()
        if not entries:
            QMessageBox.warning(self, "Listofer", "No block selected.")
            return
        if not (self.cb_draw.isChecked() or self.cb_xl.isChecked()):
            QMessageBox.warning(self, "Listofer", "Choose at least one output.")
            return

        ex = self.ex
        ex.unit = "cm" if self.rb_cm.isChecked() else "mm"
        ex.drawing_scale = float(self.sp_scale.value())
        ex.snap_tol = float(self.sp_snap.value())
        view_mode = self.cmb_view.currentText()

        point = None
        if self.cb_draw.isChecked():
            self.hide()
            point = ex.pick_point()
            if point is None:
                self.show()
                return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ex.parse_blocks(entries)
            if self.cb_geom.isChecked():
                ex.match_geometry(self._checked_layers() or None)
            n_rows = 0
            if point is not None:
                n_rows = ex.draw_listofer(point, self.sp_tscale.value(), view_mode,
                                          self.cb_warn.isChecked())
            xl_path = None
            if self.cb_xl.isChecked():
                xl_path = ex.export_excel(self.ed_xl.text().strip(), view_mode)
        except Exception:
            QApplication.restoreOverrideCursor()
            self.show()
            QMessageBox.critical(self, "Listofer", traceback.format_exc())
            return
        QApplication.restoreOverrideCursor()

        n_warn = len(ex.warning_rows())
        self.result_info = {"rebars": ex.rebars, "excel": xl_path, "warnings": n_warn}
        msg = f"{len(ex.rebars)} block(s) processed, {n_warn} with warnings."
        if xl_path:
            msg += f"\nExcel: {xl_path}"
        QMessageBox.information(self, "Listofer", msg)
        self.accept()


def run_longitudinal_listofer(doc=None, parent=None) -> dict | None:
    """Open the dialog.  Returns ``{'rebars', 'excel', 'warnings'}`` or None."""
    app = QApplication.instance() or QApplication([])
    ex = LongitudinalRebarExtractor(doc=doc)
    dlg = LongitudinalListoferDialog(ex, parent)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    _ = app
    return dlg.result_info

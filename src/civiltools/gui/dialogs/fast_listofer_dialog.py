"""Fast listofer dialog: draw the listofer without checking the drawing.

Modelled on the old VBA "After 2003" listofer dialog: pick the block types,
units, text height, optional POS renumbering and whether the steel schedule
summary rows are drawn.  Every row comes from the block attributes only; no
leader/geometry/count checks are run, so the scan and the drawing stay fast.

Pressing End lets the user select rebar blocks in AutoCAD (Enter = all of the
chosen block types) and then writes ``<dwg stem>.xlsx`` (POS summary sheet
only) and ``<dwg stem>.dxf`` next to the open drawing, opening the DXF
afterwards.  Drawing the table inside the open AutoCAD drawing is currently
disabled by ``DRAW_IN_AUTOCAD``.
"""

from __future__ import annotations

import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
)

from civiltools.building.fast_listofer import FastListoferExtractor

#: Temporarily disabled: skip inserting the POS SUMMARY table into the open
#: AutoCAD drawing; only the DXF and Excel files are produced (and the DXF is
#: opened afterwards).  Set back to ``True`` to draw in AutoCAD again.
DRAW_IN_AUTOCAD = False


class FastListoferDialog(QDialog):
    """Listofer-only dialog over :class:`FastListoferExtractor`."""

    def __init__(self, etabs=None, parent=None, extractor: FastListoferExtractor | None = None):
        super().__init__(parent)
        self._etabs = etabs
        self.result = None
        self.extractor = extractor
        self._scan_error = ""
        self._scan_pending = False
        self._summary: list[tuple[str, int]] = []
        self.setWindowTitle("Fast listofer (no check)")
        self.setMinimumWidth(620)
        self._build()
        if self.extractor is None:
            # Connecting to AutoCAD and reading every block over COM can take
            # a while; show the dialog first and scan once the event loop runs.
            self._scan_pending = True
            self.btn_end.setEnabled(False)
            QTimer.singleShot(0, self._connect_and_scan)
        else:
            self._scan()

    def _connect_and_scan(self) -> None:
        self._scan_pending = False
        if self.extractor is None:
            try:
                self.extractor = FastListoferExtractor()
            except Exception as exc:  # AutoCAD not running / COM error
                self._scan_error = str(exc)
        self._scan()
        self.btn_end.setEnabled(True)
        self.btn_refresh.setEnabled(True)

    # ---------------------------------------------------------------- UI
    def _build(self) -> None:
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        root.addLayout(top)

        # Units
        g_units = QGroupBox("Primary Units")
        hu = QHBoxLayout(g_units)
        self.rb_mm = QRadioButton("mm")
        self.rb_cm = QRadioButton("cm")
        self.rb_cm.setChecked(True)
        hu.addWidget(self.rb_mm)
        hu.addWidget(self.rb_cm)
        top.addWidget(g_units)

        # Options (single sheet / new sequence / continue)
        g_opts = QGroupBox("Options")
        vo = QVBoxLayout(g_opts)
        self.rb_single = QRadioButton("Single Sheet")
        self.rb_new = QRadioButton("Start new sequence")
        self.rb_continue = QRadioButton("Continue existing sequence")
        self.rb_continue.setEnabled(False)
        self.rb_single.setChecked(True)
        vo.addWidget(self.rb_single)
        vo.addWidget(self.rb_new)
        vo.addWidget(self.rb_continue)
        top.addWidget(g_opts)

        found_row = QHBoxLayout()
        self.lb_found = QLabel("Scanning the drawing ...")
        self.lb_found.setWordWrap(True)
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setToolTip("Scan the drawing again for valid rebar blocks")
        found_row.addWidget(self.lb_found, 1)
        found_row.addWidget(self.btn_refresh)
        root.addLayout(found_row)

        # Block type lists + add/remove buttons
        lists = QHBoxLayout()
        root.addLayout(lists)
        left = QVBoxLayout()
        left.addWidget(QLabel("Valid Blocks (Name & Number)"))
        self.lst_valid = QListWidget()
        left.addWidget(self.lst_valid)
        lists.addLayout(left, 1)

        btns = QVBoxLayout()
        self.btn_add = QPushButton("Add >>")
        self.btn_add_all = QPushButton("Add All >>")
        self.btn_remove = QPushButton("<< Remove")
        self.btn_remove_all = QPushButton("<< Remove All")
        for b in (self.btn_add, self.btn_add_all, self.btn_remove, self.btn_remove_all):
            btns.addWidget(b)
        btns.addStretch()
        lists.addLayout(btns)

        right = QVBoxLayout()
        right.addWidget(QLabel("Selected Blocks (Name & Number)"))
        self.lst_selected = QListWidget()
        right.addWidget(self.lst_selected)
        lists.addLayout(right, 1)

        self.btn_add.clicked.connect(self._add_selected)
        self.btn_add_all.clicked.connect(self._add_all)
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_remove_all.clicked.connect(self._remove_all)
        self.btn_refresh.clicked.connect(self._on_refresh)

        # Bottom options
        grid = QGridLayout()
        root.addLayout(grid)
        self.cb_renumber = QCheckBox("Renumbering the existing positions?")
        grid.addWidget(self.cb_renumber, 0, 0, 1, 2)

        grid.addWidget(QLabel("Start point for the numbering of new positions?"), 1, 0)
        self.sp_start = QSpinBox()
        self.sp_start.setRange(-99999, 999999)
        self.sp_start.setValue(1)
        grid.addWidget(self.sp_start, 1, 1)

        grid.addWidget(QLabel("Text height?"), 2, 0)
        self.sp_text_height = QDoubleSpinBox()
        self.sp_text_height.setDecimals(3)
        self.sp_text_height.setRange(0.001, 10000.0)
        self.sp_text_height.setSingleStep(0.1)
        self.sp_text_height.setValue(0.2)
        grid.addWidget(self.sp_text_height, 2, 1)

        self.cb_summary = QCheckBox("Drawing summary of steel schedule?")
        self.cb_summary.setChecked(True)
        grid.addWidget(self.cb_summary, 3, 0, 1, 2)

        note = QLabel(
            "Excel and DXF files are saved next to the drawing with the same name."
        )
        note.setWordWrap(True)
        root.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.btn_end = QPushButton("End")
        self.btn_end.setDefault(True)
        self.btn_cancel = QPushButton("Cancel")
        buttons.addWidget(self.btn_end)
        buttons.addWidget(self.btn_cancel)
        root.addLayout(buttons)
        self.btn_end.clicked.connect(self._on_end)
        self.btn_cancel.clicked.connect(self.reject)

    # ------------------------------------------------------------ scanning
    def _scan(self, keep_selected: bool = False) -> bool:
        """Scan the drawing and fill the two block lists.

        Every valid block type appears in exactly one list: selected types on
        the right, the rest on the left.
        """
        if self.extractor is None:
            self.lb_found.setText(
                "Cannot read the drawing: " + (self._scan_error or "AutoCAD is not running")
            )
            return False
        previous = self.selected_block_names() if keep_selected else []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            entries = self.extractor.scan_blocks()
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self._scan_error = str(exc)
            self.lb_found.setText(f"Cannot read the drawing: {exc}")
            return False
        QApplication.restoreOverrideCursor()
        self._scan_error = ""
        summary = self.extractor.block_summary()
        self._summary = list(summary)
        self.lb_found.setText(
            f"Found {len(entries)} valid position blocks in "
            f"{len(summary)} different types of block names."
        )
        valid_names = {name for name, _count in summary}
        chosen = [name for name in previous if name in valid_names]
        self._rebuild_lists(chosen)
        return True

    def _on_refresh(self) -> None:
        """Refresh the block detection (the scan runs in LISP and is fast)."""
        if self._scan_pending:
            return
        if self.extractor is None:
            self._scan_pending = True
            self.btn_end.setEnabled(False)
            self.btn_refresh.setEnabled(False)
            self.lb_found.setText("Scanning the drawing ...")
            QTimer.singleShot(0, self._connect_and_scan)
            return
        self.btn_refresh.setEnabled(False)
        self.btn_end.setEnabled(False)
        QApplication.processEvents()
        try:
            self._scan(keep_selected=True)
        finally:
            self.btn_refresh.setEnabled(True)
            if self.extractor is not None:
                self.btn_end.setEnabled(True)

    # -------------------------------------------------------- block lists
    def _rebuild_lists(self, selected_names: list[str]) -> None:
        """Show each block type in exactly one of the two lists."""
        chosen = set(selected_names)
        self.lst_valid.clear()
        self.lst_selected.clear()
        for name, count in self._summary:
            item = QListWidgetItem(f"{name}    {count}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            if name in chosen:
                self.lst_selected.addItem(item)
            else:
                self.lst_valid.addItem(item)

    def selected_block_names(self) -> list[str]:
        names: list[str] = []
        for i in range(self.lst_selected.count()):
            name = self.lst_selected.item(i).data(Qt.ItemDataRole.UserRole)
            if name and name not in names:
                names.append(str(name))
        return names

    def _add_selected(self) -> None:
        names = [
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self.lst_valid.selectedItems()
        ]
        if not names:
            return
        self._rebuild_lists(self.selected_block_names() + names)

    def _add_all(self) -> None:
        names = [
            str(self.lst_valid.item(i).data(Qt.ItemDataRole.UserRole))
            for i in range(self.lst_valid.count())
        ]
        self._rebuild_lists(self.selected_block_names() + names)

    def _remove_selected(self) -> None:
        removed = {
            str(item.data(Qt.ItemDataRole.UserRole))
            for item in self.lst_selected.selectedItems()
        }
        self._rebuild_lists(
            [name for name in self.selected_block_names() if name not in removed]
        )

    def _remove_all(self) -> None:
        self._rebuild_lists([])

    # ------------------------------------------------------------- End
    def _bring_to_front(self) -> None:
        """Show the dialog again after hiding it for an AutoCAD pick."""
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_end(self) -> None:
        if self.extractor is None:
            QMessageBox.warning(
                self, "Listofer",
                "Cannot read the drawing: " + (self._scan_error or "AutoCAD is not running"),
            )
            return
        names = self.selected_block_names()
        if not names:
            QMessageBox.warning(self, "Listofer", "Select at least one block type.")
            return
        entries = self.extractor.entries_for_blocks(names)
        if not entries:
            QMessageBox.warning(self, "Listofer", "No rebar block selected.")
            return

        self.hide()
        QApplication.processEvents()
        selected = self.extractor.select_blocks_lisp()
        if selected is None:
            self._bring_to_front()
            return
        if selected:
            filtered = [
                e for e in entries
                if str(e.get("handle", "") or "").upper() in selected
            ]
            if not filtered:
                self._bring_to_front()
                QMessageBox.warning(
                    self, "Listofer",
                    "None of the selected objects is a rebar block of the selected types.",
                )
                return
            entries = filtered
        point = None
        if DRAW_IN_AUTOCAD:
            point = self.extractor.pick_point()
            if point is None:
                self._bring_to_front()
                return

        renumber = self.cb_renumber.isChecked() or self.rb_new.isChecked()
        summary = self.cb_summary.isChecked()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.extractor.unit = "cm" if self.rb_cm.isChecked() else "mm"
            self.extractor.text_height = float(self.sp_text_height.value())
            if renumber:
                self.extractor.apply_renumber(
                    entries, start=int(self.sp_start.value())
                )
            self.extractor.parse_entries(entries)
            drawn = {"full_rows": 0, "pos_rows": 0}
            if DRAW_IN_AUTOCAD:
                # Only the POS SUMMARY table is drawn inside AutoCAD; the
                # full listofer still goes to the Excel and DXF files.
                drawn = self.extractor.draw_tables(
                    point, summary=summary, draw_full=False
                )
            else:
                pos_rows = getattr(self.extractor, "pos_summary", None)
                if callable(pos_rows):
                    drawn["pos_rows"] = len(pos_rows())
            excel_path = self.extractor.export_excel(summary=summary)
            dxf_path = self.extractor.export_dxf(summary=summary, open_file=True)
        except Exception:
            QApplication.restoreOverrideCursor()
            self._bring_to_front()
            QMessageBox.critical(self, "Listofer", traceback.format_exc())
            return
        QApplication.restoreOverrideCursor()

        from civiltools.commands.base import CommandResult

        self.result = CommandResult(
            title="Fast Listofer",
            headers=["Item", "Value"],
            rows=[
                ["Blocks", len(entries)],
                ["POS rows", drawn.get("pos_rows", 0)],
                ["Excel", str(excel_path)],
                ["DXF", str(dxf_path)],
            ],
            summary=(
                f"{len(entries)} block(s), {drawn.get('pos_rows', 0)} POS row(s)."
            ),
            ok=True,
        )
        QMessageBox.information(
            self,
            "Listofer",
            f"{len(entries)} block(s) processed.\n"
            f"Excel: {excel_path}\nDXF: {dxf_path}",
        )
        self.accept()

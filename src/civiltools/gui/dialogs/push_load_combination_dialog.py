"""
Create a pushover load combination (envelope) from the model's combinations.

Ported from civilTools/py_widget/define/create_load_combination.py.
The combination write is ``etabs_api.load_combinations.add_load_combination``;
the filtering is the same ``combinations_for`` helper the F2K dialog uses.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.dialogs.load_combinations_to_f2k_dialog import combinations_for
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

#: Combination name the original filled in for each load type.
DEFAULT_NAMES = {"SEISMIC": "PUSH_SEISMIC", "GRAVITY": "PUSH_GRAV"}

#: An envelope combination, as the original always passed.
ENVELOPE = 1


class PushLoadCombinationDialog(QDialog):
    """Build one envelope combination out of the selected combinations."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "define" / "create_load_combination.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Create Push Load Combination")
        self.resize(self.ui.size())
        set_dialog_icon(self, "load_combination.svg")

        self._fill_load_combinations()
        self._create_connections()

    # ── state from the radio buttons ────────────────────────────────────
    def _load_type(self) -> str:
        for widget, load_type in (
            (self.ui.all_load_type, "ALL"),
            (self.ui.seismic_load_type, "SEISMIC"),
            (self.ui.gravity_load_type, "GRAVITY"),
        ):
            if widget.isChecked():
                return load_type
        return "ALL"

    def _design_type(self) -> str | None:
        if not self.ui.design_type_group.isChecked():
            return None
        for widget, design_type in (
            (self.ui.concrete_design_type, "concrete"),
            (self.ui.steel_design_type, "steel"),
            (self.ui.shearwall_design_type, "shearwall"),
            (self.ui.slab_design_type, "slab"),
        ):
            if widget.isChecked():
                return design_type
        return "concrete"

    def _fill_load_combinations(self) -> None:
        try:
            names = combinations_for(self._etabs, self._load_type(), self._design_type())
        except Exception as exc:
            QMessageBox.critical(self, "Load Combinations", str(exc))
            names = []
        self.ui.load_combinations_list.clear()
        self.ui.load_combinations_list.addItems(names)

    def _set_default_name(self) -> None:
        name = DEFAULT_NAMES.get(self._load_type())
        if name:
            self.ui.combo_name.setText(name)

    def _create_connections(self) -> None:
        for widget in (
            self.ui.concrete_design_type,
            self.ui.steel_design_type,
            self.ui.shearwall_design_type,
            self.ui.slab_design_type,
            self.ui.design_type_group,
            self.ui.all_load_type,
            self.ui.seismic_load_type,
            self.ui.gravity_load_type,
        ):
            widget.clicked.connect(self._fill_load_combinations)
        self.ui.seismic_load_type.clicked.connect(self._set_default_name)
        self.ui.gravity_load_type.clicked.connect(self._set_default_name)
        self.ui.create_button.clicked.connect(self._create)

    # ── the run ─────────────────────────────────────────────────────────
    def _create(self) -> None:
        names = [
            item.text() for item in self.ui.load_combinations_list.selectedItems()
        ]
        if not names:
            return
        combo_name = self.ui.combo_name.text().strip()
        if not combo_name:
            QMessageBox.warning(self, "Combination Name", "Enter a name for the combination.")
            return
        scale_factor = self.ui.scale_factor.value()

        try:
            with BusyDialog(
                "Create Push Load Combination",
                status_text=f"Writing {combo_name} with {len(names)} case(s)…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                dlg.run(
                    lambda: self._etabs.load_combinations.add_load_combination(
                        combo_name=combo_name,
                        load_case_names=names,
                        scale_factor=scale_factor,
                        type_=ENVELOPE,
                    )
                )
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return

        self._result = CommandResult(
            title="Create Push Load Combination",
            summary=(
                f"{combo_name}: {len(names)} case(s), scale factor {scale_factor:g}"
            ),
            ok=True,
        )
        QMessageBox.information(
            self, "Successful", "Successfully written to ETABS file."
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result

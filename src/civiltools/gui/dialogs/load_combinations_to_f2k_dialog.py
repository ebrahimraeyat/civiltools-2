"""
Add the model's load combinations to an existing SAFE .F2K file.

Ported from civilTools/py_widget/define/load_combinations_to_f2k.py.
The file rewrite is ``etabs_api.create_f2k.CreateF2kFile``; this module only
picks which combinations to add and where.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

LOAD_TYPES = ("ALL", "SEISMIC", "GRAVITY")
DESIGN_TYPES = ("concrete", "steel", "shearwall", "slab")


def with_f2k_suffix(filename: str) -> str:
    """Append ``.f2k`` unless the name already ends with it (any case)."""
    filename = filename.strip()
    if not filename:
        return filename
    if Path(filename).suffix.lower() == ".f2k":
        return filename
    return filename + ".f2k"


def combinations_for(
    etabs: Any, load_type: str = "ALL", design_type: str | None = None
) -> list[str]:
    """Return the model's combination names for one load type / design type pair.

    *design_type* None means "do not filter by design type", which is the
    original's unchecked Design Type group box.
    """
    if load_type not in LOAD_TYPES:
        raise ValueError(f"Unknown load type {load_type!r}; expected one of {LOAD_TYPES}")
    if design_type is not None and design_type not in DESIGN_TYPES:
        raise ValueError(
            f"Unknown design type {design_type!r}; expected one of {DESIGN_TYPES}"
        )

    names = etabs.load_combinations.get_load_combinations_of_type(load_type) or []
    if design_type is not None:
        from_design = etabs.database.get_design_load_combinations(type_=design_type)
        names = set(names).intersection(from_design or [])
    return sorted(names)


class LoadCombinationsToF2kDialog(QDialog):
    """Choose combinations from the model and append them to a .F2K file."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "define" / "load_combinations_to_f2k.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Add Load Combinations to F2K File")
        self.resize(self.ui.size())
        set_dialog_icon(self, "load_combinations_to_f2k.svg")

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
        self.ui.add_to_f2k_button.clicked.connect(self._add_to_f2k)
        self.ui.browse.clicked.connect(self._browse)
        self.ui.cancel_pushbutton.clicked.connect(self.reject)

    def _selected_combinations(self) -> list[str]:
        list_widget = self.ui.load_combinations_list
        return [item.text() for item in list_widget.selectedItems()]

    def _browse(self) -> None:
        current = self.ui.filename.text().strip()
        start_dir = str(Path(current).parent) if current else ""
        filename, _ = QFileDialog.getOpenFileName(
            self, "Select file", start_dir, "f2k (*.f2k)"
        )
        if not filename:
            return
        self.ui.filename.setText(with_f2k_suffix(filename))

    def _add_to_f2k(self) -> None:
        load_combinations = self._selected_combinations()
        if not load_combinations:
            return

        filename = self.ui.filename.text().strip()
        if not filename:
            QMessageBox.warning(self, "Select File", "Please select input F2k file.")
            return
        filename = with_f2k_suffix(filename)
        if not Path(filename).exists():
            QMessageBox.warning(
                self, "Wrong File", f"Safe F2K file {filename} did not exist."
            )
            return

        try:
            with BusyDialog(
                "Add Load Combinations to F2K",
                status_text="Writing the selected load combinations to the F2K file…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                dlg.run(
                    lambda: add_combinations_to_f2k(
                        self._etabs, filename, load_combinations
                    )
                )
        except Exception as exc:
            QMessageBox.critical(self, "F2K Error", str(exc))
            return

        self._result = CommandResult(
            title="Load Combinations to F2K",
            summary=(
                f"{len(load_combinations)} combination(s) written to {filename}"
            ),
            ok=True,
        )
        QMessageBox.information(
            self, "Successful", f"Successfully written to {filename} file."
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result


def add_combinations_to_f2k(etabs: Any, filename: str, load_combinations: list[str]):
    """Append *load_combinations* to an existing .F2K file through the library."""
    from etabs_api.create_f2k import CreateF2kFile

    f2k = CreateF2kFile(input_f2k=Path(filename), etabs=etabs, append=True)
    f2k.add_load_combinations(load_combinations=load_combinations)
    return f2k.write()

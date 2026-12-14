"""
Create the deflection1 / deflection2 combinations used by the nonlinear
slab-deflection check, without running the analysis.

Ported from civilTools/py_widget/define/
create_load_combinations_for_nonlinear_deflection.py. The combination
building is ``etabs_api.area.create_deflection_combinations`` — the same
method ``get_deflection_of_slab`` uses, so the two cannot drift.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.dialogs.slab_deflection_dialog import (
    LIVE,
    REDUCIBLE_LIVE,
    ROOF_LIVE,
    collect_equivalent_loads,
)
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

_LIVE_COMBOS = (
    "live_combobox",
    "lred_combobox",
    "lroof_combobox",
    "live5_combobox",
    "live_parking_combobox",
)

_BY_TYPE = {
    1: "dead_combobox",
    2: "sdead_combobox",
    3: "live_combobox",
    4: "lred_combobox",
    7: "snow_combobox",
    11: "lroof_combobox",
}


def lives_list(groups: dict[str, list[str]]) -> list[str]:
    """Concatenate the live groups in the order the original used."""
    return (
        groups.get("lives", [])
        + groups.get("lives_5", [])
        + groups.get("RoofLive", [])
        + groups.get("Snow", [])
    )


class NonlinearDeflectionCombinationsDialog(QDialog):
    """Build the nonlinear load cases and the two deflection combinations."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(
            str(
                _UI_DIR
                / "define"
                / "create_load_combinations_for_nonlinear_deflection.ui"
            )
        )
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Load Combinations for Nonlinear Deflection")
        self.resize(self.ui.size())
        set_dialog_icon(self, "deflection.svg")

        self._fill_load_cases()
        self._create_connections()

    # ── load patterns ───────────────────────────────────────────────────
    def _fill_load_cases(self) -> None:
        try:
            patterns = self._etabs.load_patterns.get_load_patterns() or []
            types = {p: self._etabs.load_patterns.get_load_type(p) for p in patterns}
        except Exception as exc:
            QMessageBox.critical(self, "Load Patterns", str(exc))
            return

        live_names = [""] + [
            p for p in patterns if types.get(p) in (LIVE, REDUCIBLE_LIVE, ROOF_LIVE)
        ]
        for name in _LIVE_COMBOS:
            combo = getattr(self.ui, name)
            combo.clear()
            combo.addItems(live_names)

        for pattern in patterns:
            widget_name = _BY_TYPE.get(types.get(pattern))
            if widget_name is None:
                continue
            combo = getattr(self.ui, widget_name)
            if widget_name in _LIVE_COMBOS:
                combo.setCurrentIndex(live_names.index(pattern))
            else:
                combo.addItem(pattern)
            if types.get(pattern) == LIVE and "5" in pattern:
                self.ui.live5_combobox.setCurrentText(pattern)

    def _selection(self) -> dict[str, str]:
        return {
            "dead_combobox": self.ui.dead_combobox.currentText(),
            "sdead_combobox": self.ui.sdead_combobox.currentText(),
            "partition_combobox": self.ui.partition_combobox.currentText(),
            "live_combobox": self.ui.live_combobox.currentText(),
            "lred_combobox": self.ui.lred_combobox.currentText(),
            "live5_combobox": self.ui.live5_combobox.currentText(),
            "lroof_combobox": self.ui.lroof_combobox.currentText(),
            "snow_combobox": self.ui.snow_combobox.currentText(),
        }

    def _create_connections(self) -> None:
        self.ui.create_button.clicked.connect(self._create)
        self.ui.cancel_pushbutton.clicked.connect(self.reject)

    # ── the run ─────────────────────────────────────────────────────────
    def _create(self) -> None:
        patterns = set(self._etabs.load_patterns.get_load_patterns() or [])
        groups, to_add = collect_equivalent_loads(self._selection(), patterns)
        live_percentage = self.ui.live_percentage_spinbox.value()
        landa = self.ui.landa.value()

        def run():
            for name, type_num in to_add:
                self._etabs.load_patterns.add(name, type_num)
            return self._etabs.area.create_deflection_combinations(
                dead=groups.get("dead", []),
                supper_dead=groups.get("supper_dead", []),
                lives=lives_list(groups),
                lives_percentage=live_percentage,
                landa=landa,
            )

        try:
            with BusyDialog(
                "Load Combinations for Nonlinear Deflection",
                status_text="Creating the nonlinear load cases and combinations…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                lc1, lc2, lc3 = dlg.run(run)
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return

        self._result = CommandResult(
            title="Load Combinations for Nonlinear Deflection",
            summary=(
                f"Created {lc1}, {lc2}, {lc3} with deflection1 and deflection2 "
                f"(lambda={landa:g}, live={live_percentage:g})"
            ),
            ok=True,
        )
        QMessageBox.information(
            self,
            "Complete",
            "Created Load Combinations For Nonlinear Deflection.",
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result

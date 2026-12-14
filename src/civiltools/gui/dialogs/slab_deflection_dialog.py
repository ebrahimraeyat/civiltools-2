"""
Slab deflection control.

Ported from civilTools/py_widget/control/control_deflection_of_slab.py.
The whole nonlinear-deflection workflow — saving a copy of the model, applying
uncracked modifiers, building the nonlinear load cases and running the
analysis — is ``etabs_api.area.get_deflection_of_slab``. This module only
supplies the load patterns and section properties the user picks.

Difference from the original: the FreeCAD addon drew the deflected mesh with
``import_etabs_mesh_results``. The standalone viewer has no mesh-result layer,
so the port reports the nodal displacements as a table instead.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

#: ETABS load-pattern type numbers used by the original dialog.
LIVE, REDUCIBLE_LIVE, SNOW, ROOF_LIVE = 3, 4, 7, 11

#: combo widget name -> (equivalent-load group, pattern type to create)
_COMBO_SPEC = (
    ("live_combobox", "L", LIVE),
    ("lred_combobox", "L", REDUCIBLE_LIVE),
    ("live5_combobox", "L_5", LIVE),
    ("lroof_combobox", "RoofLive", ROOF_LIVE),
    ("snow_combobox", "Snow", SNOW),
)


def collect_equivalent_loads(
    selection: dict[str, str], existing_patterns: set[str]
) -> tuple[dict[str, list[str]], list[tuple[str, int]]]:
    """Split the dialog's combo selections into the library's load groups.

    *selection* maps combo name -> chosen pattern name ("" for none). Returns
    the ``dead`` / ``supper_dead`` / ``lives`` groups that
    ``get_deflection_of_slab`` takes, plus the patterns that must be created
    first because the model does not have them yet.

    Parking is deliberately absent: the original filled that combo but never
    read it back in ``get_equivalent_loads``.
    """
    groups: dict[str, list[str]] = {}
    dead = selection.get("dead_combobox", "").strip()
    if dead:
        groups["dead"] = [dead]

    supper_dead = [
        name
        for name in (
            selection.get("sdead_combobox", "").strip(),
            selection.get("partition_combobox", "").strip(),
        )
        if name
    ]
    if supper_dead:
        groups["supper_dead"] = supper_dead

    lives: list[str] = []
    to_add: list[tuple[str, int]] = []
    for combo, group, type_num in _COMBO_SPEC:
        name = selection.get(combo, "").strip()
        if not name:
            continue
        if group == "L":
            lives.append(name)
        elif group == "L_5":
            groups.setdefault("lives_5", []).append(name)
        else:
            groups.setdefault(group, []).append(name)
        if name not in existing_patterns:
            to_add.append((name, type_num))
    if lives:
        groups["lives"] = lives
    return groups, to_add


def summarise_mesh_results(mesh: dict[str, Any]) -> pd.DataFrame:
    """Turn ``get_mesh_results`` output into one row per node.

    The original handed this dict to FreeCAD to draw a deflected mesh; a table
    of displacements is the closest thing the standalone app can show.
    """
    nodes = mesh.get("Nodes") or {}
    results = mesh.get("Results") or []
    disp = results[0].get("disp", {}) if results else {}
    rows = []
    for name, coords in nodes.items():
        dx, dy, dz = disp.get(name, (None, None, None))
        rows.append({"Node": name, "X": coords[0], "Y": coords[1], "Z": coords[2],
                     "dx": dx, "dy": dy, "dz": dz})
    df = pd.DataFrame(rows, columns=["Node", "X", "Y", "Z", "dx", "dy", "dz"])
    if not df.empty:
        df["dz"] = pd.to_numeric(df["dz"], errors="coerce")
        df = df.reindex(
            df["dz"].abs().sort_values(ascending=False, na_position="last").index
        )
    return df.reset_index(drop=True)


class SlabDeflectionDialog(QDialog):
    """Check one floor's deflection with the nonlinear (cracked) workflow."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None
        self._main_file_path: Path | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "control" / "control_deflection_of_slab.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Slab Deflection")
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
        for combo in (
            self.ui.live_combobox,
            self.ui.lred_combobox,
            self.ui.lroof_combobox,
            self.ui.live5_combobox,
            self.ui.live_parking_combobox,
        ):
            combo.clear()
            combo.addItems(live_names)

        by_type = {
            1: self.ui.dead_combobox,
            2: self.ui.sdead_combobox,
            3: self.ui.live_combobox,
            4: self.ui.lred_combobox,
            7: self.ui.snow_combobox,
            11: self.ui.lroof_combobox,
        }
        for pattern in patterns:
            combo = by_type.get(types.get(pattern))
            if combo is None:
                continue
            if combo in (
                self.ui.live_combobox,
                self.ui.lred_combobox,
                self.ui.lroof_combobox,
                self.ui.live5_combobox,
                self.ui.live_parking_combobox,
            ):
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
        self.ui.check_button.clicked.connect(self._check)
        self.ui.cancel_button.clicked.connect(self.reject)
        self.ui.open_main_file_button.clicked.connect(self._open_main_file)

    # ── the run ─────────────────────────────────────────────────────────
    def _selected_slab(self) -> str | None:
        selected = self._etabs.select_obj.get_selected_floors()
        if not selected:
            QMessageBox.warning(
                self, "Select one Floor", "Select One Floor in ETABS Model."
            )
            return None
        if len(selected) > 1:
            QMessageBox.warning(
                self, "Select one Floor", "Select Only One Floor in ETABS Model."
            )
            return None
        return selected.pop()

    def _check(self) -> None:
        slab_name = self._selected_slab()
        if slab_name is None:
            return

        self._main_file_path = self._etabs.get_filename_path_with_suffix(".EDB")

        patterns = set(self._etabs.load_patterns.get_load_patterns() or [])
        groups, to_add = collect_equivalent_loads(self._selection(), patterns)

        # Spin boxes are in centimetres; the library works in millimetres.
        s1 = self.ui.s1_spinbox.value() * 10
        d = self.ui.d_spinbox.value() * 10
        tw = (self.ui.twtop_spinbox.value() + self.ui.twbot_spinbox.value()) / 2 * 10
        hc = self.ui.hc_spinbox.value() * 10
        as_top = self.ui.astop_spinbox.value() * 100
        as_bot = self.ui.asbot_spinbox.value() * 100

        def run():
            for name, type_num in to_add:
                self._etabs.load_patterns.add(name, type_num)
            text = self._etabs.area.get_deflection_of_slab(
                dead=groups.get("dead", []),
                supper_dead=groups.get("supper_dead", []),
                lives=groups.get("lives", [])
                + groups.get("lives_5", [])
                + groups.get("RoofLive", [])
                + groups.get("Snow", []),
                slab_name=slab_name,
                s=s1,
                d=d,
                tw=tw,
                hc=hc,
                as_top=as_top,
                as_bot=as_bot,
                two_way=True,
                lives_percentage=self.ui.live_percentage_spinbox.value(),
                filename="",
            )
            mesh = self._etabs.area.get_mesh_results([slab_name], case_name="deflection2")
            return text, mesh

        try:
            with BusyDialog(
                "Slab Deflection",
                status_text="Building the cracked model, running the nonlinear analysis…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                text, mesh = dlg.run(run)
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return

        df = summarise_mesh_results(mesh)
        summary = text
        if not df.empty:
            worst = df.iloc[0]
            summary = (
                f"{text} | nodes={len(df)}, max |dz| = {abs(worst['dz']):.3f} "
                f"at node {worst['Node']}"
            )
        self._result = CommandResult(
            title="Slab Deflection",
            dataframe=df,
            summary=summary,
            ok=True,
        )

        # The library saved and analysed a copy; put the user back on the model.
        self._open_main_file()
        self.accept()

    def _open_main_file(self) -> None:
        if self._main_file_path is None:
            return
        try:
            self._etabs.open_model(self._main_file_path)
        except Exception as exc:
            QMessageBox.critical(self, "Open Main File", str(exc))

    @property
    def result(self) -> CommandResult | None:
        return self._result

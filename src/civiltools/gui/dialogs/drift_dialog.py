"""
Drift check dialog — loads drift.ui from civilTools widgets.

Ported from civilTools/py_widget/drift.py.  The .ui has:
- Tab 0: Static Load Cases (x/y drift loadcase lists)
- Tab 1: Dynamic Load Cases (x/y dynamic drift lists, scale factors, angular)
- create_t_file_box, structure type, show_separate checkbox
- Run button

The allowable drift is ``0.025 / Cd`` for buildings of five stories or fewer
and ``0.02 / Cd`` above that.  The story count and Cd come from the project
settings; when a value is missing this dialog refuses to run rather than
picking a number, because a wrong limit silently passes an unsafe building.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from PySide6.QtCore import QFile, Qt
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.core.seismic import allowable_drift, drift_limit
from civiltools.etabs import config
from civiltools.etabs.config import get_settings_from_etabs
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"


class DriftInputError(RuntimeError):
    """A required drift input is missing from the project settings."""


def resolve_story_count(d: dict, etabs=None) -> int:
    """Return the number of stories above the base.

    Reads ``no_of_story_x`` from the project settings.  If that key is absent
    (the model was never configured), falls back to counting stories in the
    model itself.  Raises rather than defaulting: the story count decides
    whether the limit is 0.025 or 0.02.
    """
    value = d.get("no_of_story_x")
    if value:
        return int(value)
    if etabs is not None:
        try:
            nx, _ny = etabs.story.get_no_of_stories()
            if nx and int(nx) > 0:
                return int(nx)
        except Exception:  # noqa: BLE001 — any COM failure means "cannot tell"
            pass
    raise DriftInputError(
        "Number of stories is not set in the project settings, so the allowable "
        "story drift cannot be chosen (0.025 for five stories or fewer, 0.02 above).\n\n"
        "Run Project Settings and save, then run the drift check again."
    )


def resolve_cd(d: dict, key: str, label: str) -> float:
    """Return the deflection amplification factor *key* from the settings."""
    value = d.get(key)
    if value in (None, ""):
        raise DriftInputError(
            f"{label} is not set in the project settings.\n\n"
            "Run Project Settings and save, then run the drift check again."
        )
    try:
        cd = float(value)
    except (TypeError, ValueError) as exc:
        raise DriftInputError(f"{label} must be a number, got {value!r}.") from exc
    if cd <= 0:
        raise DriftInputError(f"{label} must be positive, got {cd}.")
    return cd



class DriftDialog(QDialog):
    """Dialog for story drift check — mirrors civilTools drift.ui."""

    def __init__(self, etabs, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        # Load .ui
        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "drift.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Automatic Drift")
        self.resize(self.ui.size())
        set_dialog_icon(self, "drift.svg")

        # Config
        self._d = get_settings_from_etabs(self._etabs)

        # Populate
        self._populate_static_lists()
        self._populate_dynamic_lists()

        # Connections
        self.ui.run.clicked.connect(self._run)
        self.ui.create_t_file_box.clicked.connect(
            lambda chk: self.ui.structuretype_groupbox.setEnabled(chk)
        )

    # ── populate ────────────────────────────────────────────────────

    def _populate_static_lists(self):
        """Fill x/y drift loadcase lists (Tab 0 - Static)."""
        d = self._d
        try:
            ex, exn, exp, ey, eyn, eyp = self._etabs.get_first_system_seismic_drift(d)
            x_names = [ex, exn, exp]
            y_names = [ey, eyn, eyp]
            if d.get("activate_second_system", False):
                try:
                    ex2, exn2, exp2, ey2, eyn2, eyp2 = (
                        self._etabs.get_second_system_seismic_drift(d)
                    )
                    x_names.extend([ex2, exn2, exp2])
                    y_names.extend([ey2, eyn2, eyp2])
                except Exception:
                    pass
        except Exception:
            x_names, y_names = ["EXDrift"], ["EYDrift"]

        self._fill_checked_list(self.ui.x_drift_loadcase_list, x_names)
        self._fill_checked_list(self.ui.y_drift_loadcase_list, y_names)

    def _populate_dynamic_lists(self):
        """Fill dynamic drift loadcase lists (Tab 1)."""
        d = self._d
        try:
            sx, sxe, sy, sye = self._etabs.get_dynamic_drift_loadcases(d)
            self._fill_checked_list(
                self.ui.x_dynamic_drift_loadcase_list, [sx, sxe]
            )
            self._fill_checked_list(
                self.ui.y_dynamic_drift_loadcase_list, [sy, sye]
            )
        except Exception:
            pass

        # Angular specs
        try:
            lw = self.ui.angular_specs
            angles_spectral = self._etabs.load_cases.get_spectral_with_angles()
            specs = list(angles_spectral.values())
            self._fill_checked_list(lw, specs)
        except Exception:
            pass

    @staticmethod
    def _fill_checked_list(lw, names: list[str]):
        """Add checkable items to a QListWidget."""
        lw.clear()
        lw.addItems([n for n in names if n])
        for i in range(lw.count()):
            item = lw.item(i)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)

    @staticmethod
    def _get_checked_items(lw) -> list[str]:
        """Return checked items from a QListWidget."""
        items = []
        for i in range(lw.count()):
            item = lw.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                items.append(item.text())
        return items

    # ── run ─────────────────────────────────────────────────────────

    def _run(self):
        d = get_settings_from_etabs(self._etabs)
        tab = self.ui.tab_widget.currentIndex()

        # ── Required inputs ─────────────────────────────────────────
        # No silent defaults here: the story count picks the 0.025/0.02 limit,
        # and Cd divides it. A guessed value can pass an unsafe building.
        try:
            no_of_stories = resolve_story_count(d, self._etabs)
            cdx = resolve_cd(d, "cdx", "Cd (X direction)")
            cdy = resolve_cd(d, "cdy", "Cd (Y direction)")
        except DriftInputError as exc:
            QMessageBox.warning(self, "Project Settings Required", str(exc))
            return

        two_system = d.get("activate_second_system", False)

        structure_type = "concrete"
        if hasattr(self.ui, 'steel_radiobutton') and self.ui.steel_radiobutton.isChecked():
            structure_type = "steel"

        create_t_file = self.ui.create_t_file_box.isChecked()

        # Building model for the Cd overrides — pure settings math, no analysis.
        building = None
        if two_system:
            try:
                building = config.current_building_from_etabs(self._etabs)
            except Exception:  # noqa: BLE001 — incomplete settings; overrides are skipped
                building = None

        cdx, cdy = self._apply_two_system_cd(d, cdx, cdy, two_system, building, create_t_file)

        # Collect loadcases
        x_loadcases, y_loadcases, loadcases = self._get_load_cases(tab)
        if not loadcases:
            loadcases = x_loadcases + y_loadcases

        if not loadcases:
            QMessageBox.warning(self, "No Load Cases",
                                "Please select at least one load case.")
            return

        try:
            with BusyDialog(
                "Automatic Drift Check",
                status_text=(
                    "ETABS is preparing the model, running the drift analysis, "
                    "and reading story drifts…"
                ),
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                def _do_analysis():
                    main_file = None
                    tx = ty = None
                    if create_t_file:
                        self._etabs.unlock_model()
                        tx, ty, main_file = self._etabs.get_drift_periods(
                            structure_type=structure_type
                        )
                        config.save_analytical_periods(self._etabs, tx, ty)
                        self._apply_cfactors(building, d)
                    if tab == 1 and create_t_file:
                        x_specs, y_specs, _ = self._get_load_cases(tab=1)
                        ex_name = d.get("ex_drift_combobox", "")
                        ey_name = d.get("ey_drift_combobox", "")
                        x_sf = float(self.ui.x_scalefactor_combobox.currentText())
                        y_sf = float(self.ui.y_scalefactor_combobox.currentText())
                        try:
                            self._etabs.scale_response_spectrums(
                                ex_name, ey_name, x_specs, y_specs, x_sf, y_sf,
                            )
                        except Exception:
                            pass
                    _ret = self._etabs.get_drifts(
                        no_of_stories, cdx, cdy,
                        loadcases, x_loadcases, y_loadcases,
                    )
                    if create_t_file and structure_type == "steel" and main_file:
                        try:
                            self._etabs.SapModel.File.OpenFile(str(main_file))
                            config.save_analytical_periods(self._etabs, tx, ty)
                            self._apply_cfactors(building, d)
                        except Exception:
                            pass
                    return _ret

                ret = dlg.run(_do_analysis)
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Drift check failed:\n{exc}")
            return

        if ret is None:
            QMessageBox.warning(
                self, "Diaphragm",
                "Please check that you assigned diaphragm to stories."
            )
            return

        df = pd.DataFrame(ret[0], columns=ret[1])
        df = self.recompute_allowable_drift(df, no_of_stories, cdx, cdy)

        analysis_type = "Dynamic" if tab == 1 else "Static"
        show_separate = self.ui.show_separate_checkbox.isChecked()
        summary = self.build_summary(df, no_of_stories, cdx, cdy)

        if show_separate:
            # Show X direction
            filt = df["OutputCase"].isin(x_loadcases)
            df_x = df.loc[filt]
            self._result = CommandResult(
                title=f"{analysis_type} Drift X-Dir",
                ok=True,
                dataframe=df_x,
                summary=summary,
            )
            # Store Y for a second tab (caller handles)
            self._result_y = CommandResult(
                title=f"{analysis_type} Drift Y-Dir",
                ok=True,
                dataframe=df.loc[df["OutputCase"].isin(y_loadcases)],
                summary=summary,
            )
        else:
            self._result = CommandResult(
                title=f"{analysis_type} Drift",
                ok=True,
                dataframe=df,
                summary=summary,
            )
            self._result_y = None

        self._report_params = {
            "no_story": no_of_stories,
            "cdx": cdx,
            "cdy": cdy,
        }
        self.accept()

    # ── helpers ─────────────────────────────────────────────────────

    @staticmethod
    def build_summary(df: pd.DataFrame, no_story: int, cdx: float, cdy: float) -> str:
        """One line naming the story count, Cd, and the resulting limits.

        Showing the basis makes a wrong project setting obvious instead of
        leaving it to look like a plausible number.
        """
        limit = drift_limit(no_story)
        over = 0
        if {"Max Drift", "Allowable Drift"} <= set(df.columns):
            max_drift = pd.to_numeric(df["Max Drift"], errors="coerce")
            allowable = pd.to_numeric(df["Allowable Drift"], errors="coerce")
            over = int((max_drift > allowable).sum())
        verdict = "ALL DRIFTS OK" if over == 0 else f"DRIFT EXCEEDS LIMIT in {over} row(s)"
        return (
            f"Stories={no_story} → limit {limit:.3f} | "
            f"Cdx={cdx:g} → {allowable_drift(no_story, cdx):.4f}, "
            f"Cdy={cdy:g} → {allowable_drift(no_story, cdy):.4f}  →  {verdict}"
        )

    @staticmethod
    def _apply_two_system_cd(d, cdx, cdy, two_system, building, create_t_file):
        """Pick the governing Cd for a two-system building.

        Mirrors py_widget/drift.py: with the T file rebuilt the Cd comes from the
        building (the larger Ru governs); without it the settings' Rux/Rux1 pair
        decides first, falling back to the building.
        """
        if not two_system:
            return cdx, cdy
        if create_t_file:
            if building is not None:
                if building.building2.x_system.Ru >= building.x_system.Ru:
                    cdx = building.building2.x_system.cd
                if building.building2.y_system.Ru >= building.y_system.Ru:
                    cdy = building.building2.y_system.cd
            return cdx, cdy

        rux = d.get("Rux")
        rux1 = d.get("Rux1")
        ruy = d.get("Ruy")
        ruy1 = d.get("Ruy1")
        if rux:
            if rux1 is not None and rux1 >= rux:
                cdx = resolve_cd(d, "cdx1", "Cd (X, second system)")
            if ruy1 is not None and ruy1 >= ruy:
                cdy = resolve_cd(d, "cdy1", "Cd (Y, second system)")
        elif building is not None:
            if building.building2.x_system.Ru >= building.x_system.Ru:
                cdx = building.building2.x_system.cd
            if building.building2.y_system.Ru >= building.y_system.Ru:
                cdy = building.building2.y_system.cd
        return cdx, cdy

    def _apply_cfactors(self, building, d):
        """Write the C/k factors computed from the analytical period into the model."""
        if building is None:
            return
        data = config.get_data_for_apply_earthquakes_drift(building, etabs=self._etabs, d=d)
        if not data:
            return
        self._etabs.apply_cfactors_to_edb(data, d=d)

    @staticmethod
    def recompute_allowable_drift(df: pd.DataFrame, no_story: int, cdx: float, cdy: float):
        """Rewrite the Allowable Drift column from the settings actually used.

        ``etabs_api.get_drifts`` computes the same column with the same rule, but
        it is installed from GitHub; a stale copy there would keep the old number
        without any sign. Recomputing here keeps this dialog authoritative.
        """
        if "Allowable Drift" not in df.columns:
            return df
        item_col = "Item" if "Item" in df.columns else None
        values = []
        for _, row in df.iterrows():
            direction = ""
            if item_col is not None:
                direction = str(row[item_col]).strip().upper()
            elif "OutputCase" in df.columns:
                direction = str(row["OutputCase"]).strip().upper()
            cd = cdy if direction.endswith("Y") else cdx
            values.append(f"{allowable_drift(no_story, cd):.4f}")
        df = df.copy()
        df["Allowable Drift"] = values
        return df

    def _get_load_cases(self, tab: int):
        """Get selected load cases from the active tab."""
        x_lc, y_lc, all_lc = [], [], []
        if tab == 0:
            x_lc = self._get_checked_items(self.ui.x_drift_loadcase_list)
            y_lc = self._get_checked_items(self.ui.y_drift_loadcase_list)
        elif tab == 1:
            if self.ui.xy.isChecked():
                x_lc = self._get_checked_items(
                    self.ui.x_dynamic_drift_loadcase_list
                )
                y_lc = self._get_checked_items(
                    self.ui.y_dynamic_drift_loadcase_list
                )
            elif self.ui.angular.isChecked():
                all_lc = self._get_checked_items(self.ui.angular_specs)
        return x_lc, y_lc, all_lc

    @property
    def result(self) -> CommandResult | None:
        return self._result

    @property
    def result_y(self) -> CommandResult | None:
        """Second result when Show Separate is checked."""
        return getattr(self, "_result_y", None)

    @property
    def report_params(self) -> dict:
        return getattr(self, "_report_params", {})

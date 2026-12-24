"""
Create load combinations dialog — generate seismic load combos per Iranian code.

Ported from civilTools/py_widget/define/create_load_combinations.py.
The combination generation stays in ``etabs_api``
(``LoadCombination.generate_concrete_load_combinations``); this dialog only
collects the equivalent loads, options and writes the preview/ETABS export.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.db import ostanha
from civiltools.etabs import config
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

_RISK_LEVELS = ("خیلی زیاد", "زیاد", "متوسط", "کم")
_ACC_BY_RISK = {
    "خیلی زیاد": 0.35,
    "زیاد": 0.30,
    "متوسط": 0.25,
    "کم": 0.20,
}

# Combo widget -> (equivalent_loads group, SAP2000 load pattern type, self weight)
# Dead/Live/Roof/Snow are added explicitly below because they respect the
# partition checkboxes.
_SEISMIC_GROUPS: tuple[tuple[str, str, int, float], ...] = (
    ("ex_combobox", "EX", 5, 0),
    ("exp_combobox", "EXP", 5, 0),
    ("exn_combobox", "EXN", 5, 0),
    ("ey_combobox", "EY", 5, 0),
    ("eyp_combobox", "EYP", 5, 0),
    ("eyn_combobox", "EYN", 5, 0),
)
_SECOND_SYSTEM_GROUPS: tuple[tuple[str, str, int, float], ...] = (
    ("ex1_combobox", "EX1", 5, 0),
    ("exp1_combobox", "EXP1", 5, 0),
    ("exn1_combobox", "EXN1", 5, 0),
    ("ey1_combobox", "EY1", 5, 0),
    ("eyp1_combobox", "EYP1", 5, 0),
    ("eyn1_combobox", "EYN1", 5, 0),
)
_RETAINING_WALL_GROUPS: tuple[tuple[str, str, int, float], ...] = (
    ("hxp_combobox", "HXP", 8, 0),
    ("hxn_combobox", "HXN", 8, 0),
    ("hyp_combobox", "HYP", 8, 0),
    ("hyn_combobox", "HYN", 8, 0),
)
_OPTIONAL_GROUP_KEYS = {"partition_dead_combobox", "partition_live_combobox"}

_COMBO_TYPE_BY_NAME = {
    "linear add": 0,
    "envelope": 1,
    "absolute add": 2,
    "srss": 3,
    "range add": 4,
}
_SAVED_LOAD_COMBO_KEYS = (
    "dead_combobox", "sdead_combobox", "partition_dead_combobox",
    "live_combobox", "lred_combobox", "live_parking_combobox", "lroof_combobox",
    "live5_combobox", "lred5_combobox", "partition_live_combobox",
    "mass_combobox", "ev_combobox",
    "hxp_combobox", "hxn_combobox", "hyp_combobox", "hyn_combobox",
    "rhox_combobox", "rhoy_combobox", "rhox1_combobox", "rhoy1_combobox",
    "ex_combobox", "exp_combobox", "exn_combobox",
    "ey_combobox", "eyp_combobox", "eyn_combobox",
    "ex1_combobox", "exp1_combobox", "exn1_combobox",
    "ey1_combobox", "eyp1_combobox", "eyn1_combobox",
)


def get_acc(risk_level: str) -> float:
    """Return the 2800 design acceleration A for the selected risk level."""
    try:
        return _ACC_BY_RISK[risk_level]
    except KeyError as exc:
        raise ValueError(f"Unknown risk level: {risk_level!r}") from exc


def combo_type_int(value: Any) -> int:
    """Convert the combination type string returned by the library to its OAPI int."""
    if isinstance(value, bool):
        raise ValueError(f"Unknown load combination type: {value!r}")
    if isinstance(value, int):
        return value
    key = str(value).strip().lower()
    try:
        return _COMBO_TYPE_BY_NAME[key]
    except KeyError as exc:
        raise ValueError(f"Unknown load combination type: {value!r}") from exc


def collect_equivalent_loads(
    selection: Mapping[str, str],
    existing_patterns: set[str],
    *,
    partition_dead: bool = False,
    partition_live: bool = False,
    second_system: bool = False,
    dynamic_loads: Mapping[str, Sequence[str]] | None = None,
    retaining_wall: bool = False,
) -> tuple[dict[str, list[str]], list[tuple[str, int, float]]]:
    """Split the dialog selections into the library's equivalent-load groups.

    Returns ``(equivalent_loads, to_add)`` where ``to_add`` lists the
    ``(name, load_type, self_wt_multiplier)`` load patterns missing from the
    model. The group order and pattern types follow the original FreeCAD
    ``get_equivalent_loads``.
    """
    groups: dict[str, list[str]] = {}
    to_add: list[tuple[str, int, float]] = []
    scheduled: set[str] = set()

    def pick(widget_name: str) -> str:
        return selection.get(widget_name, "").strip()

    def add(group: str, widget_name: str, type_num: int, self_wt: float = 0) -> None:
        name = pick(widget_name)
        if not name:
            return
        groups.setdefault(group, []).append(name)
        if name not in existing_patterns and name not in scheduled:
            scheduled.add(name)
            to_add.append((name, type_num, self_wt))

    add("Dead", "dead_combobox", 1, 1)
    add("Dead", "sdead_combobox", 2)
    if partition_dead:
        add("Dead", "partition_dead_combobox", 1)

    add("L", "live_combobox", 3)
    add("L", "live_parking_combobox", 3)
    add("L", "lred_combobox", 4)
    if partition_live:
        add("L", "partition_live_combobox", 3)

    add("L_5", "live5_combobox", 3)
    add("L_5", "lred5_combobox", 4)
    add("RoofLive", "lroof_combobox", 11)
    add("Snow", "snow_combobox", 7)

    for combo, group, type_num, self_wt in _SEISMIC_GROUPS:
        add(group, combo, type_num, self_wt)
    if second_system:
        for combo, group, type_num, self_wt in _SECOND_SYSTEM_GROUPS:
            add(group, combo, type_num, self_wt)

    for key, names in (dynamic_loads or {}).items():
        if names:
            groups[key] = list(names)

    add("EV", "ev_combobox", 8)
    if retaining_wall:
        for combo, group, type_num, self_wt in _RETAINING_WALL_GROUPS:
            add(group, combo, type_num, self_wt)
    return groups, to_add


def format_missing_loadcases_message(missing: set[str] | Sequence[str]) -> str:
    color = '<span style=" font-size:9pt; font-weight:600; color:#ff0000;">%s</span>'
    names = color % ", ".join(sorted(missing))
    return (
        "<html>Some loadcases did not exists in the ETABS model! "
        f"{names}</html>"
    )


def format_success_message(count: int, filename: str) -> str:
    color = '<span style=" font-size:9pt; font-weight:600; color:#0000ff;">%s</span>'
    number_of_combos = color % str(count)
    model_filename = color % filename
    return (
        f"<html>Successfully written  {number_of_combos} Load Combinations to "
        f"{model_filename} Model.</html>"
    )


class CreateLoadCombinationsDialog(QDialog):
    """Generate seismic load combinations and apply them to ETABS."""

    def __init__(self, etabs, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None
        self._data: list | None = None
        self._model: QStandardItemModel | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "define" / "create_load_combinations.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Create Load Combinations")
        self.resize(self.ui.size())
        set_dialog_icon(self, "load_combination.svg")

        self._d = config.get_settings_from_etabs(self._etabs)
        self._fill_load_cases()
        self._create_connections()
        self._load_config()

    # ── configuration ───────────────────────────────────────────────────
    def _load_config(self) -> None:
        if self._etabs is None:
            return
        try:
            self._etabs.get_filename()
        except Exception:
            return
        config.load(self._etabs, self.ui, self._d)
        # config.load selects the first real live/other pattern in every
        # combo, while the original leaves unused combos (lred5, parking,
        # retaining wall...) empty. Rebuild with the original defaults, then
        # restore the user's saved choices.
        self._fill_load_cases()
        self._apply_saved_load_combos()
        # config.load cannot restore this groupbox on dialogs without the
        # dynamic loadcase combos, so apply the saved value here.
        if "dynamic_analysis_groupbox" in self._d:
            self.ui.dynamic_analysis_groupbox.setChecked(
                bool(self._d["dynamic_analysis_groupbox"])
            )
        if self.ui.dynamic_analysis_groupbox.isChecked():
            if self.ui.angular_response_spectrum_checkbox.isChecked():
                self.ui.prefix.setText("Angular-")
            else:
                self.ui.prefix.setText("Dynamic-")

    def _fill_load_cases(self) -> None:
        """Populate the load-pattern combos like the original fill_load_cases."""
        if self._etabs is None:
            return
        try:
            load_patterns = list(self._etabs.load_patterns.get_load_patterns() or [])
        except Exception:
            return
        try:
            load_types = {
                lp: self._etabs.load_patterns.get_load_type(lp) for lp in load_patterns
            }
        except Exception:
            load_types = {}
        live_loads = [""] + [lp for lp in load_patterns if load_types.get(lp) in (3, 4, 11)]
        other_loads = [""] + [lp for lp in load_patterns if load_types.get(lp) == 8]
        live_combos = (
            self.ui.live_combobox, self.ui.lred_combobox, self.ui.lroof_combobox,
            self.ui.live5_combobox, self.ui.lred5_combobox,
            self.ui.live_parking_combobox,
        )
        other_combos = (
            self.ui.mass_combobox, self.ui.ev_combobox,
            self.ui.hxp_combobox, self.ui.hxn_combobox,
            self.ui.hyp_combobox, self.ui.hyn_combobox,
        )
        for combo in live_combos:
            combo.clear()
            combo.addItems(live_loads)
        for combo in other_combos:
            combo.clear()
            combo.addItems(other_loads)
        self.ui.dead_combobox.clear()
        self.ui.sdead_combobox.clear()
        self.ui.snow_combobox.clear()

        by_type = {
            1: self.ui.dead_combobox,
            2: self.ui.sdead_combobox,
            3: self.ui.live_combobox,
            4: self.ui.lred_combobox,
            7: self.ui.snow_combobox,
            11: self.ui.lroof_combobox,
        }
        for lp in load_patterns:
            type_num = load_types.get(lp)
            combo = by_type.get(type_num)
            i = live_loads.index(lp) if lp in live_loads else -1
            j = other_loads.index(lp) if lp in other_loads else -1
            if combo is not None:
                if combo in live_combos:
                    combo.setCurrentIndex(i)
                else:
                    combo.addItem(lp)
            if type_num == 3 and "5" in lp:
                self.ui.live5_combobox.setCurrentIndex(i)
            elif type_num == 4 and "5" in lp:
                self.ui.lred5_combobox.setCurrentIndex(i)
            elif type_num == 8:
                lower = lp.lower()
                if "mass" in lower or "wall" in lower:
                    self.ui.mass_combobox.setCurrentIndex(j)
                elif any(token in lower for token in ("ev", "ez", "qv", "qz")):
                    self.ui.ev_combobox.setCurrentIndex(j)
        self._fill_seismic_cases()

    def _fill_seismic_cases(self) -> None:
        try:
            seismic_loads = self._etabs.load_patterns.get_seismic_load_patterns()
        except Exception:
            return
        combos = (
            self.ui.ex_combobox, self.ui.exn_combobox, self.ui.exp_combobox,
            self.ui.ey_combobox, self.ui.eyn_combobox, self.ui.eyp_combobox,
        )
        for combo, label, names in zip(
            combos,
            ("EX", "EXN", "EXP", "EY", "EYN", "EYP"),
            seismic_loads,
        ):
            items = sorted(set(names) | {label})
            combo.clear()
            combo.addItems(items)

    def _apply_saved_load_combos(self) -> None:
        for key in _SAVED_LOAD_COMBO_KEYS:
            if key in self._d:
                config._safe_set_combo(self.ui, key, self._d[key])

    def _create_connections(self) -> None:
        self.ui.create_button.clicked.connect(self._create)
        self.ui.export_to_etabs_button.clicked.connect(self._export_to_etabs)
        self.ui.partition_dead_checkbox.stateChanged.connect(self._partition_dead_clicked)
        self.ui.partition_live_checkbox.stateChanged.connect(self._partition_live_clicked)
        self.ui.load_combinations_view.expanded.connect(self._tree_expanded)
        self.ui.ostan.currentIndexChanged.connect(self._set_citys_of_current_ostan)
        self.ui.city.currentIndexChanged.connect(self._set_a)
        self.ui.lrfd.clicked.connect(self._design_type_clicked)
        self.ui.asd.clicked.connect(self._design_type_clicked)
        self.ui.lrfd.clicked.connect(self._set_prefix_name)
        self.ui.asd.clicked.connect(self._set_prefix_name)
        self.ui.dynamic_analysis_groupbox.clicked.connect(self._set_prefix_name)
        self.ui.angular_response_spectrum_checkbox.clicked.connect(self._set_prefix_name)
        self.ui.combination_response_spectrum_checkbox.clicked.connect(self._set_prefix_name)

    # ── UI handlers ─────────────────────────────────────────────────────
    def _set_prefix_name(self) -> None:
        prefix = ""
        if self.ui.asd.isChecked():
            prefix += "Soil-"
        if self.ui.dynamic_analysis_groupbox.isChecked():
            if self.ui.angular_response_spectrum_checkbox.isChecked():
                prefix += "Angular-"
            else:
                prefix += "Dynamic-"
        else:
            prefix += "Static-"
        self.ui.prefix.setText(prefix)

    def _design_type_clicked(self) -> None:
        if self.ui.lrfd.isChecked():
            self.ui.ev_negative.setChecked(True)
            self.ui.add_notional.setEnabled(True)
        if self.ui.asd.isChecked():
            self.ui.ev_negative.setChecked(False)
            self.ui.add_notional.setChecked(False)
            self.ui.add_notional.setEnabled(False)
        if not self.ui.lrfd.isChecked() and not self.ui.asd.isChecked():
            self.ui.ev_negative.setChecked(False)
            self.ui.add_notional.setChecked(False)
            self.ui.add_notional.setEnabled(False)

    def _set_citys_of_current_ostan(self) -> None:
        self.ui.city.clear()
        ostan = self.ui.ostan.currentText()
        cities = ostanha.ostans.get(ostan)
        if not cities:
            return
        self.ui.city.addItems(cities.keys())

    def _set_a(self) -> None:
        ostan = self.ui.ostan.currentText()
        city = self.ui.city.currentText()
        try:
            a = int(ostanha.ostans[ostan][city][0])
            index = self.ui.risk_level.findText(_RISK_LEVELS[a - 1])
            self.ui.risk_level.setCurrentIndex(index)
        except (KeyError, IndexError):
            pass

    def _partition_dead_clicked(self) -> None:
        checked = self.ui.partition_dead_checkbox.isChecked()
        self.ui.partition_dead_combobox.setEnabled(checked)
        if checked:
            self.ui.partition_live_checkbox.setChecked(False)
            self.ui.partition_live_combobox.setEnabled(False)
        else:
            self.ui.partition_live_checkbox.setChecked(True)
            self.ui.partition_live_combobox.setEnabled(True)

    def _partition_live_clicked(self) -> None:
        checked = self.ui.partition_live_checkbox.isChecked()
        self.ui.partition_live_combobox.setEnabled(checked)
        if checked:
            self.ui.partition_dead_checkbox.setChecked(False)
            self.ui.partition_dead_combobox.setEnabled(False)
        else:
            self.ui.partition_dead_checkbox.setChecked(True)
            self.ui.partition_dead_combobox.setEnabled(True)

    def _tree_expanded(self, *_args) -> None:
        self._resize_tree_columns()

    def _resize_tree_columns(self) -> None:
        view = self.ui.load_combinations_view
        model = view.model()
        if model is None:
            return
        for column in range(model.columnCount()):
            view.resizeColumnToContents(column)

    # ── equivalent loads and options ────────────────────────────────────
    def _selection(self) -> dict[str, str]:
        names = (
            "dead_combobox", "sdead_combobox", "partition_dead_combobox",
            "live_combobox", "live_parking_combobox", "lred_combobox",
            "partition_live_combobox", "live5_combobox", "lred5_combobox",
            "lroof_combobox", "snow_combobox",
            "ex_combobox", "exp_combobox", "exn_combobox",
            "ey_combobox", "eyp_combobox", "eyn_combobox",
            "ex1_combobox", "exp1_combobox", "exn1_combobox",
            "ey1_combobox", "eyp1_combobox", "eyn1_combobox",
            "ev_combobox",
            "hxp_combobox", "hxn_combobox", "hyp_combobox", "hyn_combobox",
        )
        return {name: getattr(self.ui, name).currentText() for name in names}

    def _get_dynamic_mode(self) -> str:
        if not self.ui.dynamic_analysis_groupbox.isChecked():
            return ""
        if self.ui.combination_response_spectrum_checkbox.isChecked():
            return "100-30"
        if self.ui.angular_response_spectrum_checkbox.isChecked():
            return "angular"
        return ""

    def _get_dynamic_loads(self) -> dict[str, list[str]]:
        if not self.ui.dynamic_analysis_groupbox.isChecked():
            return {}
        loads: dict[str, list[str]] = {}
        if self.ui.combination_response_spectrum_checkbox.isChecked():
            specs = self._etabs.get_dynamic_loadcases(self._d)
            for key, spec in zip(("SX", "SXE", "SY", "SYE"), specs):
                if not spec:
                    raise ValueError(
                        f"Dynamic loadcase for {key} is not set; "
                        "run Project Settings first."
                    )
                loads[key] = [spec]
        if self.ui.angular_response_spectrum_checkbox.isChecked():
            angle_specs = self._etabs.get_angular_dynamic_loadcases(self._d)
            specs = [item[1] for item in angle_specs.values() if item and len(item) >= 2]
            if not specs:
                raise ValueError(
                    "Angular response spectrum loadcases are not set; "
                    "run Project Settings first."
                )
            loads["AngularDynamic"] = specs
        return loads

    def _get_equivalent_loads(self) -> dict[str, list[str]]:
        try:
            existing = set(self._etabs.load_patterns.get_load_patterns() or [])
        except Exception:
            existing = set()
        equivalent_loads, to_add = collect_equivalent_loads(
            self._selection(),
            existing,
            partition_dead=self.ui.partition_dead_checkbox.isChecked(),
            partition_live=self.ui.partition_live_checkbox.isChecked(),
            second_system=self.ui.activate_second_system.isChecked(),
            dynamic_loads=self._get_dynamic_loads(),
            retaining_wall=self.ui.retaining_wall_groupbox.isChecked(),
        )
        for name, type_num, self_wt in to_add:
            self._etabs.load_patterns.add(name, type_num, self_wt)
        return equivalent_loads

    def _design_type(self) -> str:
        if self.ui.lrfd.isChecked():
            return "LRFD"
        if self.ui.asd.isChecked():
            return "ASD"
        raise ValueError("Select LRFD or ASD before creating load combinations.")

    def _options(self) -> dict[str, Any]:
        omega_x = omega_y = omega_x1 = omega_y1 = 0.0
        if self.ui.omega_groupbox.isChecked():
            omega_x = float(self.ui.omega_x.currentText())
            omega_y = float(self.ui.omega_y.currentText())
            omega_x1 = float(self.ui.omega_x1.currentText())
            omega_y1 = float(self.ui.omega_y1.currentText())
        return {
            "prefix": self.ui.prefix.text(),
            "suffix": self.ui.suffix.text(),
            "rho_x": float(self.ui.rhox_combobox.currentText()),
            "rho_y": float(self.ui.rhoy_combobox.currentText()),
            "design_type": self._design_type(),
            "separate_direction": not self.ui.separate_direction.isChecked(),
            "ev_negative": self.ui.ev_negative.isChecked(),
            "A": get_acc(self.ui.risk_level.currentText()),
            "I": float(self.ui.importance_factor.currentText()),
            "sequence_numbering": self.ui.sequence_numbering.isChecked(),
            "add_notional_loads": self.ui.add_notional.isChecked(),
            "retaining_wall": self.ui.retaining_wall_groupbox.isChecked(),
            "omega_x": omega_x,
            "omega_y": omega_y,
            "rho_x1": float(self.ui.rhox1_combobox.currentText()),
            "rho_y1": float(self.ui.rhoy1_combobox.currentText()),
            "omega_x1": omega_x1,
            "omega_y1": omega_y1,
            "code": self.ui.code_combobox.currentText(),
            "dynamic": self._get_dynamic_mode(),
        }

    # ── generate / preview / export ─────────────────────────────────────
    def _generate(self) -> list | None:
        try:
            self._etabs.unlock_model()
            equivalent_loads = self._get_equivalent_loads()
            options = self._options()
            data = self._etabs.load_combinations.generate_concrete_load_combinations(
                equivalent_loads=equivalent_loads,
                **options,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return None
        return list(data or [])

    def _show_combinations(self) -> None:
        model = QStandardItemModel(0, 2, self)
        model.setHorizontalHeaderLabels(("Combo/Case", "SF"))
        roots: dict[str, QStandardItem] = {}
        data = self._data or []
        for i in range(0, len(data), 4):
            chunk = data[i:i + 4]
            if len(chunk) < 4:
                break
            name, _type, case_name, sf = chunk
            root = roots.get(name)
            if root is None:
                root = QStandardItem(str(name))
                roots[name] = root
                model.appendRow(root)
            root.appendRow([QStandardItem(str(case_name)), QStandardItem(str(sf))])
        self._model = model
        view = self.ui.load_combinations_view
        view.setModel(model)
        view.expandAll()
        self._resize_tree_columns()

    def _get_not_exists_loadcases(self) -> set[str]:
        if not self._data:
            return set()
        all_load_cases = set(self._etabs.load_cases.get_load_cases() or [])
        missing: set[str] = set()
        for i in range(0, len(self._data), 4):
            chunk = self._data[i:i + 4]
            if len(chunk) >= 4 and chunk[2] not in all_load_cases:
                missing.add(chunk[2])
        return missing

    def _show_not_exists_loadcases_message(self, missing: set[str]) -> None:
        QMessageBox.warning(
            self,
            "Load Case Error",
            format_missing_loadcases_message(missing),
        )

    def _create(self) -> None:
        data = self._generate()
        if data is None:
            return
        self._data = data
        self._show_combinations()
        missing = self._get_not_exists_loadcases()
        if missing:
            self._show_not_exists_loadcases_message(missing)

    def _export_to_etabs(self) -> None:
        if self._data is None:
            data = self._generate()
            if data is None:
                return
            self._data = data
            self._show_combinations()
        missing = self._get_not_exists_loadcases()
        if missing:
            self._show_not_exists_loadcases_message(missing)
            return

        try:
            normalized = list(self._data)
            for i in range(1, len(normalized), 4):
                normalized[i] = combo_type_int(normalized[i])
            added = self._etabs.load_combinations.apply_load_combinations(normalized)
            count = len(added) if added is not None else len(set(normalized[0::4]))
            filename = self._etabs.get_filename_with_suffix()
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return

        QMessageBox.information(
            self,
            "Successful",
            format_success_message(count, str(filename)),
        )
        self._result = CommandResult(
            title="Load Combinations",
            ok=True,
            summary=f"Wrote {count} load combinations to {filename}",
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result

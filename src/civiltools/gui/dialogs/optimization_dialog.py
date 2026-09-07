# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Concrete Optimization dialog — configure, run, and review a genetic search
over beam/column sections, rebar, and cost against live ETABS design results.

Two-tier configuration: global defaults (``optimization_settings.py``, one
JSON shared by every model) seed a per-model ``OptimizationRunConfig`` that is
edited here and saved next to the ETABS model, so re-running the command on
the same model restores every previous choice.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
    from matplotlib.figure import Figure
except Exception:  # pragma: no cover - optional visual dependency
    FigureCanvas = None
    Figure = None

from civiltools.building.optimization_builder import (
    build_optimization_objects,
    dgbm_available,
    generate_catalog_for_run_config,
)
from civiltools.building.optimization_config import OptimizationRunConfig
from civiltools.commands.base import CommandResult
from civiltools.commands.optimization_settings import (
    load_optimization_settings,
    save_optimization_settings,
)
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.dialogs.optimization_worker import OptimizationWorker, save_as_working_model

# Selectable stacked-column checks (``rebar_slop`` has its own opt-in checkbox,
# ``local_axes`` is always enforced by the library and not user-selectable).
STACKED_COLUMN_CHECK_CHOICES = (
    "section_area",
    "corner_rebar_size",
    "longitudinal_rebar_size",
    "total_rebar_area",
    "section_dimension",
    "rebar_number",
    "material",
)


def _format_dimension_step_cm(value_mm: float) -> int:
    """Display a section step in whole centimeters without decimals."""
    if value_mm <= 0:
        return 0
    return max(1, int(round(value_mm / 10.0)))


def _fill_checked_list(
    list_widget: QListWidget, names: list[str], checked_names: set[str] | None = None
):
    """Populate a QListWidget with checkable items (checked by default)."""
    list_widget.clear()
    for name in names:
        if not name:
            continue
        list_widget.addItem(name)
    for i in range(list_widget.count()):
        item = list_widget.item(i)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        is_checked = checked_names is None or item.text() in checked_names
        item.setCheckState(Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked)


def _checked_items(list_widget: QListWidget) -> list[str]:
    items = []
    for i in range(list_widget.count()):
        item = list_widget.item(i)
        if item.checkState() == Qt.CheckState.Checked:
            items.append(item.text())
    return items


class OptimizationDialog(QDialog):
    """Interactive dialog for configuring, running, and reviewing a concrete
    section/rebar optimization run against a live ETABS model."""

    def __init__(self, etabs, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self.result: CommandResult | None = None
        self._model_path = self._get_model_path()
        self.run_config = self._load_run_config()
        self.worker: OptimizationWorker | None = None
        self._history_rows: list[dict[str, Any]] = []
        self._control_columns: list[str] = []
        self._best_feasible_record: dict[str, Any] | None = None
        self._optimization_result: Any = None
        self._selected_history_index: int | None = None

        self.setWindowTitle("Concrete Optimization")
        self.setMinimumSize(950, 700)

        self._build_ui()
        self._populate_from_run_config()

    # ── model / config discovery ────────────────────────────────────

    def _get_model_path(self) -> Path | None:
        try:
            model_file = self._etabs.SapModel.GetModelFilename()
        except Exception:
            return None
        return Path(model_file) if model_file else None

    def _load_run_config(self) -> OptimizationRunConfig:
        if self._model_path is not None:
            return OptimizationRunConfig.for_model(self._model_path)
        return OptimizationRunConfig.from_global_defaults()

    # ── UI construction ──────────────────────────────────────────────

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        restored = self._model_path is not None and OptimizationRunConfig.default_config_path(
            self._model_path
        ).exists()
        info = (
            "Restored previous configuration for this model."
            if restored
            else "No saved configuration for this model yet — using global defaults."
        )
        header.addWidget(QLabel(info), 1)
        load_defaults_btn = QPushButton("Load Defaults")
        load_defaults_btn.setToolTip("Reload the shared (all-models) default settings")
        load_defaults_btn.clicked.connect(self._on_load_defaults)
        save_defaults_btn = QPushButton("Save as Defaults")
        save_defaults_btn.setToolTip("Save the current settings as the shared default for all models")  # noqa: E501
        save_defaults_btn.clicked.connect(self._on_save_defaults)
        header.addWidget(load_defaults_btn)
        header.addWidget(save_defaults_btn)
        layout.addLayout(header)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self.tabs.addTab(self._build_members_tab(), "Members")
        self.tabs.addTab(self._build_catalog_tab(), "Catalog")
        self.tabs.addTab(self._build_detailing_cost_tab(), "Detailing && Cost")
        self.tabs.addTab(self._build_controls_tab(), "Controls && Constraints")
        self.tabs.addTab(self._build_algorithm_tab(), "Algorithm")
        self.run_tab = self._build_run_tab()
        self.tabs.addTab(self.run_tab, "Run")
        self.results_tab = self._build_results_tab()
        self.tabs.addTab(self.results_tab, "Results")

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.run_button = QPushButton("Run")
        self.run_button.clicked.connect(self._on_run_clicked)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self._on_close_clicked)
        footer.addWidget(self.run_button)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)

    # ── Members tab ───────────────────────────────────────────────────

    def _build_members_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        self.use_all_members_cb = QCheckBox("Include every concrete beam/column in the model")
        self.use_all_members_cb.stateChanged.connect(self._on_use_all_members_changed)
        layout.addWidget(self.use_all_members_cb)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        beams_box = QGroupBox("Beams")
        beams_layout = QVBoxLayout(beams_box)
        self.beams_list = QListWidget()
        beams_layout.addWidget(self.beams_list)
        columns_box = QGroupBox("Columns")
        columns_layout = QVBoxLayout(columns_box)
        self.columns_list = QListWidget()
        columns_layout.addWidget(self.columns_list)
        splitter.addWidget(beams_box)
        splitter.addWidget(columns_box)
        layout.addWidget(splitter, 1)

        buttons = QHBoxLayout()
        refresh_btn = QPushButton("Refresh from ETABS")
        refresh_btn.clicked.connect(self._populate_member_lists)
        select_all_btn = QPushButton("Select All")
        select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        select_none_btn = QPushButton("Select None")
        select_none_btn.clicked.connect(lambda: self._set_all_checked(False))
        buttons.addWidget(refresh_btn)
        buttons.addWidget(select_all_btn)
        buttons.addWidget(select_none_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return widget

    def _populate_member_lists(self) -> None:
        try:
            beams, columns = self._etabs.frame_obj.get_beams_columns()
        except Exception as exc:
            QMessageBox.warning(self, "ETABS", f"Could not read beams/columns: {exc}")
            beams, columns = [], []
        checked_beams = set(self.run_config.beam_names) or None
        checked_columns = set(self.run_config.column_names) or None
        _fill_checked_list(self.beams_list, list(beams), checked_beams)
        _fill_checked_list(self.columns_list, list(columns), checked_columns)

    def _set_all_checked(self, checked: bool) -> None:
        for list_widget in (self.beams_list, self.columns_list):
            for i in range(list_widget.count()):
                list_widget.item(i).setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )

    def _on_use_all_members_changed(self) -> None:
        enabled = not self.use_all_members_cb.isChecked()
        self.beams_list.setEnabled(enabled)
        self.columns_list.setEnabled(enabled)

    # ── Catalog tab ───────────────────────────────────────────────────

    def _build_catalog_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        tolerance_form = QFormLayout()
        self.step_tolerance_widgets: dict[str, dict[str, QWidget]] = {}
        for key, label in (
            ("column_width", "Column width"),
            ("column_height", "Column height"),
            ("beam_width", "Beam width"),
            ("beam_height", "Beam height"),
        ):
            row = QHBoxLayout()
            enabled_cb = QCheckBox("Vary")
            step_box = QSpinBox()
            step_box.setRange(1, 1000)
            step_box.setSuffix(" cm")
            levels_box = QSpinBox()
            levels_box.setRange(1, 10)
            levels_box.setPrefix("levels: ")
            row.addWidget(enabled_cb)
            row.addWidget(step_box)
            row.addWidget(levels_box)
            row_widget = QWidget()
            row_widget.setLayout(row)
            tolerance_form.addRow(label, row_widget)
            self.step_tolerance_widgets[key] = {
                "enabled": enabled_cb, "step": step_box, "levels": levels_box,
            }

        self.catalog_tolerance_widgets: dict[str, dict[str, QWidget]] = {}
        for key, label in (
            ("longitudinal_bar_size", "Longitudinal bar sizes (mm)"),
            ("concrete_fc", "Concrete f'c catalog"),
            ("rebar_fy", "Rebar fy catalog"),
        ):
            row = QHBoxLayout()
            enabled_cb = QCheckBox("Vary")
            catalog_edit = QLineEdit()
            catalog_edit.setPlaceholderText("comma-separated, ascending")
            levels_box = QSpinBox()
            levels_box.setRange(1, 10)
            levels_box.setPrefix("levels: ")
            row.addWidget(enabled_cb)
            row.addWidget(catalog_edit, 1)
            row.addWidget(levels_box)
            row_widget = QWidget()
            row_widget.setLayout(row)
            tolerance_form.addRow(label, row_widget)
            self.catalog_tolerance_widgets[key] = {
                "enabled": enabled_cb, "catalog": catalog_edit, "levels": levels_box,
            }
        layout.addLayout(tolerance_form)

        buttons = QHBoxLayout()
        generate_btn = QPushButton("Generate Catalog")
        generate_btn.setToolTip(
            "Read current member properties and expand them by the tolerances above"
        )
        generate_btn.clicked.connect(self._on_generate_catalog)
        reload_btn = QPushButton("Reload Catalog")
        reload_btn.clicked.connect(self._on_reload_catalog)
        save_btn = QPushButton("Save Catalog Edits")
        save_btn.clicked.connect(self._on_save_catalog_edits)
        buttons.addWidget(generate_btn)
        buttons.addWidget(reload_btn)
        buttons.addWidget(save_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.catalog_table = QTableWidget(0, 4)
        self.catalog_table.setHorizontalHeaderLabels(["Member", "Property", "Enabled", "Choices"])
        layout.addWidget(self.catalog_table, 1)

        self.catalog_path_label = QLabel("No catalog generated yet.")
        layout.addWidget(self.catalog_path_label)
        return widget

    def _on_generate_catalog(self) -> None:
        beam_names = self._selected_beam_names()
        column_names = self._selected_column_names()
        if not self.use_all_members_cb.isChecked() and not beam_names and not column_names:
            QMessageBox.warning(self, "Optimization", "Select at least one beam or column first.")
            return
        run_config = self._collect_run_config()
        try:
            with BusyDialog("Generating Catalog…", parent=self):
                path = generate_catalog_for_run_config(run_config, self._etabs)
        except Exception as exc:
            QMessageBox.critical(self, "Optimization", f"Could not generate catalog: {exc}")
            return
        self.run_config.catalog_json_path = str(path)
        self._load_catalog_table(path)

    def _on_reload_catalog(self) -> None:
        if not self.run_config.catalog_json_path:
            QMessageBox.information(self, "Optimization", "No catalog file to reload yet.")
            return
        self._load_catalog_table(Path(self.run_config.catalog_json_path))

    def _load_catalog_table(self, path: Path) -> None:
        import json

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "Optimization", f"Could not read catalog JSON: {exc}")
            return
        rows = []
        for section_key, member_type in (("beams", "beam"), ("columns", "column")):
            for member_name, properties in data.get(section_key, {}).items():
                for property_name, spec in properties.items():
                    rows.append((
                        member_name,
                        property_name,
                        spec.get("enabled", False),
                        spec.get("choices", []),
                    ))
        self.catalog_table.setRowCount(len(rows))
        for row_index, (member_name, property_name, enabled, choices) in enumerate(rows):
            self.catalog_table.setItem(row_index, 0, QTableWidgetItem(member_name))
            self.catalog_table.setItem(row_index, 1, QTableWidgetItem(property_name))
            enabled_item = QTableWidgetItem()
            enabled_item.setFlags(enabled_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            enabled_item.setCheckState(
                Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked
            )
            self.catalog_table.setItem(row_index, 2, enabled_item)
            choices_text = ", ".join(str(c) for c in choices)
            self.catalog_table.setItem(row_index, 3, QTableWidgetItem(choices_text))
        self.catalog_table.resizeColumnsToContents()
        self.catalog_path_label.setText(f"Catalog: {path}")

    def _on_save_catalog_edits(self) -> None:
        if not self.run_config.catalog_json_path:
            QMessageBox.information(self, "Optimization", "Generate a catalog first.")
            return
        import json

        path = Path(self.run_config.catalog_json_path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "Optimization", f"Could not read catalog JSON: {exc}")
            return
        for row_index in range(self.catalog_table.rowCount()):
            member_name = self.catalog_table.item(row_index, 0).text()
            property_name = self.catalog_table.item(row_index, 1).text()
            enabled = self.catalog_table.item(row_index, 2).checkState() == Qt.CheckState.Checked
            choices_text = self.catalog_table.item(row_index, 3).text()
            choices = [self._parse_choice(v) for v in choices_text.split(",") if v.strip()]
            for section_key in ("beams", "columns"):
                member = data.get(section_key, {}).get(member_name)
                if member is not None and property_name in member:
                    member[property_name] = {"enabled": enabled, "choices": choices}
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        QMessageBox.information(self, "Optimization", "Catalog updated.")

    @staticmethod
    def _parse_choice(text: str) -> Any:
        text = text.strip()
        try:
            if "." in text:
                return float(text)
            return int(text)
        except ValueError:
            return text

    # ── Detailing & Cost tab ────────────────────────────────────────

    def _build_detailing_cost_tab(self) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)

        detailing_box = QGroupBox("Detailing")
        detailing_form = QFormLayout(detailing_box)
        self.tie_material_combo = QComboBox()
        self.tie_material_combo.setEditable(True)
        detailing_form.addRow("Tie material", self.tie_material_combo)
        self.tie_size_box = QSpinBox()
        self.tie_size_box.setRange(6, 40)
        detailing_form.addRow("Tie size (mm)", self.tie_size_box)
        self.tie_spacing_box = QDoubleSpinBox()
        self.tie_spacing_box.setRange(10.0, 1000.0)
        detailing_form.addRow("Tie spacing (mm)", self.tie_spacing_box)
        self.cover_box = QDoubleSpinBox()
        self.cover_box.setRange(0.0, 200.0)
        detailing_form.addRow("Cover (mm)", self.cover_box)
        self.default_fu_factor_box = QDoubleSpinBox()
        self.default_fu_factor_box.setRange(1.01, 5.0)
        self.default_fu_factor_box.setSingleStep(0.05)
        detailing_form.addRow("Default fu / fy factor", self.default_fu_factor_box)
        self.corner_bar_catalog_edit = QLineEdit()
        self.corner_bar_catalog_edit.setPlaceholderText("comma-separated bar sizes, ascending")
        detailing_form.addRow("Corner bar size catalog", self.corner_bar_catalog_edit)

        self.rebar_fu_table = QTableWidget(0, 2)
        self.rebar_fu_table.setHorizontalHeaderLabels(["fy (MPa)", "fu (MPa)"])
        detailing_form.addRow("Rebar fy -> fu", self.rebar_fu_table)
        fu_buttons = QHBoxLayout()
        add_fu_btn = QPushButton("Add")
        add_fu_btn.clicked.connect(
            lambda: self.rebar_fu_table.setRowCount(self.rebar_fu_table.rowCount() + 1)
        )
        remove_fu_btn = QPushButton("Remove Selected")
        remove_fu_btn.clicked.connect(self._remove_selected_rows_rebar_fu)
        fu_buttons.addWidget(add_fu_btn)
        fu_buttons.addWidget(remove_fu_btn)
        fu_buttons_widget = QWidget()
        fu_buttons_widget.setLayout(fu_buttons)
        detailing_form.addRow("", fu_buttons_widget)

        cost_box = QGroupBox("Material Cost")
        cost_form = QFormLayout(cost_box)
        self.concrete_price_table = QTableWidget(0, 2)
        self.concrete_price_table.setHorizontalHeaderLabels(["f'c (MPa)", "Price / m3"])
        cost_form.addRow("Concrete prices", self.concrete_price_table)
        self.default_rebar_price_box = QDoubleSpinBox()
        self.default_rebar_price_box.setRange(0.0, 1e9)
        self.default_rebar_price_box.setDecimals(3)
        cost_form.addRow("Default rebar price / kg", self.default_rebar_price_box)
        self.rebar_price_table = QTableWidget(0, 2)
        self.rebar_price_table.setHorizontalHeaderLabels(["Bar size (mm)", "Price / kg"])
        cost_form.addRow("Rebar price overrides", self.rebar_price_table)
        self.concrete_density_box = QDoubleSpinBox()
        self.concrete_density_box.setRange(1.0, 10000.0)
        cost_form.addRow("Concrete density (kg/m3)", self.concrete_density_box)
        self.steel_density_box = QDoubleSpinBox()
        self.steel_density_box.setRange(1.0, 20000.0)
        cost_form.addRow("Steel density (kg/m3)", self.steel_density_box)

        layout.addWidget(detailing_box, 1)
        layout.addWidget(cost_box, 1)
        return widget

    def _remove_selected_rows_rebar_fu(self) -> None:
        rows = {index.row() for index in self.rebar_fu_table.selectedIndexes()}
        for row in sorted(rows, reverse=True):
            self.rebar_fu_table.removeRow(row)

    # ── Controls & Constraints tab ───────────────────────────────────

    def _build_controls_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        controls_box = QGroupBox("Engineering Controls")
        controls_layout = QVBoxLayout(controls_box)
        controls_table = QTableWidget(5, 4)
        controls_table.setHorizontalHeaderLabels(["Control", "Enabled", "Policy", "Penalty weight"])
        controls_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        control_rows = (
            ("design_results", "Design Results"),
            ("column_pmm", "Column PMM"),
            ("joint_shear", "Joint Shear"),
            ("drift", "Drift"),
            ("torsion", "Torsion"),
        )
        self.control_settings_widgets: dict[str, dict[str, Any]] = {}
        for row, (name, label) in enumerate(control_rows):
            controls_table.setItem(row, 0, QTableWidgetItem(label))
            enabled_cb = QCheckBox()
            enabled_cb.setToolTip(f"Evaluate the {label} control")
            policy_combo = QComboBox()
            policy_combo.addItem("Hard", "hard")
            policy_combo.addItem("Soft", "soft")
            penalty_box = QDoubleSpinBox()
            penalty_box.setRange(0.01, 1000.0)
            penalty_box.setDecimals(2)
            penalty_box.setSingleStep(0.5)
            penalty_box.setToolTip("Weight applied to this control violation")
            controls_table.setCellWidget(row, 1, enabled_cb)
            controls_table.setCellWidget(row, 2, policy_combo)
            controls_table.setCellWidget(row, 3, penalty_box)
            self.control_settings_widgets[name] = {
                "enabled": enabled_cb,
                "policy": policy_combo,
                "penalty_weight": penalty_box,
            }
        controls_table.resizeColumnsToContents()
        controls_layout.addWidget(controls_table)
        self.fail_fast_hard_controls_cb = QCheckBox(
            "Stop after the first failed hard control"
        )
        self.fail_fast_hard_controls_cb.setToolTip(
            "Skip later controls during the search after a hard constraint fails; "
            "the final verification can still run all controls."
        )
        controls_layout.addWidget(self.fail_fast_hard_controls_cb)
        controls_row = QHBoxLayout()
        controls_row.addWidget(controls_box, 1)

        self.design_results_enabled_cb = self.control_settings_widgets["design_results"]["enabled"]
        self.pmm_enabled_cb = self.control_settings_widgets["column_pmm"]["enabled"]
        self.pmm_limit_box = QDoubleSpinBox()
        self.pmm_limit_box.setRange(0.1, 5.0)
        self.torsion_enabled_cb = self.control_settings_widgets["torsion"]["enabled"]
        self.drift_enabled_cb = self.control_settings_widgets["drift"]["enabled"]
        self.joint_shear_enabled_cb = self.control_settings_widgets["joint_shear"]["enabled"]

        limits_box = QGroupBox("Control Limits and Parameters")
        controls_form = QFormLayout(limits_box)
        controls_form.addRow("Column PMM limit", self.pmm_limit_box)
        # Torsion is evaluated before drift (shares the drift/torsion dataset);
        # keep its row above the drift row to mirror that evaluation order.
        self.torsion_severe_limit_box = QDoubleSpinBox()
        self.torsion_severe_limit_box.setRange(0.1, 5.0)
        self.torsion_severe_limit_box.setToolTip(
            "Ratio above which the torsion penalty grows even faster (severe irregularity)"
        )
        controls_form.addRow(self.torsion_enabled_cb, self.torsion_severe_limit_box)
        self.torsion_penalty_factor_box = QDoubleSpinBox()
        self.torsion_penalty_factor_box.setRange(1.0, 50.0)
        self.torsion_penalty_factor_box.setToolTip(
            "How much faster the penalty grows once torsionally irregular"
        )
        controls_form.addRow("Torsion penalty factor", self.torsion_penalty_factor_box)
        self.torsion_severe_penalty_factor_box = QDoubleSpinBox()
        self.torsion_severe_penalty_factor_box.setRange(1.0, 100.0)
        self.torsion_severe_penalty_factor_box.setToolTip(
            "How much faster the penalty grows once severely irregular"
        )
        controls_form.addRow(
            "Torsion severe penalty factor", self.torsion_severe_penalty_factor_box
        )
        self.torsion_penalty_weight_box = self.control_settings_widgets["torsion"][
            "penalty_weight"
        ]
        self.drift_torsion_limit_box = QDoubleSpinBox()
        self.drift_torsion_limit_box.setRange(0.1, 5.0)
        self.drift_torsion_limit_box.setToolTip(
            "Torsion ratio above which 'Max Drift' is used instead of 'Avg Drift' "
            "(also the torsional-irregularity threshold)"
        )
        controls_form.addRow("Drift / torsion limit", self.drift_torsion_limit_box)
        self.drift_analysis_mode_combo = QComboBox()
        self.drift_analysis_mode_combo.addItem("Use model setting", "model")
        self.drift_analysis_mode_combo.addItem("Static analysis", "static")
        self.drift_analysis_mode_combo.addItem("Dynamic analysis", "dynamic")
        controls_form.addRow("Drift analysis mode", self.drift_analysis_mode_combo)
        self.joint_shear_limit_box = QDoubleSpinBox()
        self.joint_shear_limit_box.setRange(0.1, 5.0)
        controls_form.addRow("Joint shear limit", self.joint_shear_limit_box)
        controls_row.addWidget(limits_box, 1)
        layout.addLayout(controls_row)

        geometry_box = QGroupBox("Geometric Constraints")
        geometry_layout = QVBoxLayout(geometry_box)
        self.beam_within_column_cb = QCheckBox("Beam must fit within connected column faces")
        geometry_layout.addWidget(self.beam_within_column_cb)

        self.stacked_column_cb = QCheckBox("Column must not be weaker than the column below it")
        geometry_layout.addWidget(self.stacked_column_cb)
        checks_row = QHBoxLayout()
        self.stacked_checks_list = QListWidget()
        self.stacked_checks_list.setMaximumHeight(140)
        _fill_checked_list(self.stacked_checks_list, list(STACKED_COLUMN_CHECK_CHOICES))
        checks_row.addWidget(self.stacked_checks_list)
        options_col = QVBoxLayout()
        self.rebar_slop_cb = QCheckBox("Allow 10mm rebar-slop tolerance")
        self.use_next_corner_bar_cb = QCheckBox("Corner bar one size larger than longitudinal bar")
        options_col.addWidget(self.rebar_slop_cb)
        options_col.addWidget(self.use_next_corner_bar_cb)
        options_col.addWidget(QLabel("Roof columns excluded from longitudinal-bar-size check:"))
        self.roof_exclusions_list = QListWidget()
        self.roof_exclusions_list.setMaximumHeight(140)
        options_col.addWidget(self.roof_exclusions_list)
        checks_row.addLayout(options_col)
        geometry_layout.addLayout(checks_row)
        layout.addWidget(geometry_box)
        layout.addStretch(1)
        return widget

    # ── Algorithm tab ─────────────────────────────────────────────────

    def _build_algorithm_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        form = QFormLayout()
        self.algorithm_combo = QComboBox()
        self.algorithm_combo.addItem("SOS (Symbiotic Organisms Search)", "SOS")
        dgbm_item_enabled = dgbm_available()
        self.algorithm_combo.addItem("DGBM (ML-assisted screening)", "DGBM")
        if not dgbm_item_enabled:
            self.algorithm_combo.model().item(1).setEnabled(False)
            self.algorithm_combo.setItemData(
                1, "Install lightgbm to enable DGBM", Qt.ItemDataRole.ToolTipRole
            )
        self.algorithm_combo.currentIndexChanged.connect(self._on_algorithm_changed)
        form.addRow("Algorithm", self.algorithm_combo)

        self.population_box = QSpinBox()
        self.population_box.setRange(2, 500)
        form.addRow("Population size", self.population_box)
        self.max_iterations_box = QSpinBox()
        self.max_iterations_box.setRange(1, 2000)
        form.addRow("Max iterations", self.max_iterations_box)

        self.seed_enabled_cb = QCheckBox("Fixed seed")
        self.seed_box = QSpinBox()
        self.seed_box.setRange(0, 2**31 - 1)
        seed_row = QHBoxLayout()
        seed_row.addWidget(self.seed_enabled_cb)
        seed_row.addWidget(self.seed_box)
        seed_row_widget = QWidget()
        seed_row_widget.setLayout(seed_row)
        form.addRow("Seed", seed_row_widget)

        self.patience_enabled_cb = QCheckBox("Stop early after N iterations without improvement")
        self.patience_box = QSpinBox()
        self.patience_box.setRange(1, 2000)
        patience_row = QHBoxLayout()
        patience_row.addWidget(self.patience_enabled_cb)
        patience_row.addWidget(self.patience_box)
        patience_row_widget = QWidget()
        patience_row_widget.setLayout(patience_row)
        form.addRow("Patience", patience_row_widget)
        layout.addLayout(form)

        self.dgbm_box = QGroupBox("DGBM Settings")
        dgbm_form = QFormLayout(self.dgbm_box)
        self.dgbm_warmup_box = QSpinBox()
        self.dgbm_warmup_box.setRange(0, 100)
        dgbm_form.addRow("Warmup iterations", self.dgbm_warmup_box)
        self.dgbm_min_samples_box = QSpinBox()
        self.dgbm_min_samples_box.setRange(2, 1000)
        dgbm_form.addRow("Minimum samples", self.dgbm_min_samples_box)
        self.dgbm_retrain_interval_box = QSpinBox()
        self.dgbm_retrain_interval_box.setRange(1, 1000)
        dgbm_form.addRow("Retrain interval", self.dgbm_retrain_interval_box)
        self.dgbm_exploration_rate_box = QDoubleSpinBox()
        self.dgbm_exploration_rate_box.setRange(0.0, 1.0)
        self.dgbm_exploration_rate_box.setSingleStep(0.05)
        dgbm_form.addRow("Exploration rate", self.dgbm_exploration_rate_box)
        self.dgbm_promising_margin_box = QDoubleSpinBox()
        self.dgbm_promising_margin_box.setRange(0.0, 10.0)
        self.dgbm_promising_margin_box.setSingleStep(0.05)
        dgbm_form.addRow("Promising margin", self.dgbm_promising_margin_box)
        self.dgbm_min_real_evals_box = QSpinBox()
        self.dgbm_min_real_evals_box.setRange(1, 100)
        dgbm_form.addRow("Min. real evaluations / iteration", self.dgbm_min_real_evals_box)
        self.dgbm_n_estimators_box = QSpinBox()
        self.dgbm_n_estimators_box.setRange(1, 5000)
        dgbm_form.addRow("LightGBM estimators", self.dgbm_n_estimators_box)
        self.evaluate_current_model_cb = QCheckBox("Evaluate current model as baseline")
        self.evaluate_current_model_cb.setToolTip(
            "Score the open model before candidate sections are assigned."
        )
        dgbm_form.addRow(self.evaluate_current_model_cb)
        layout.addWidget(self.dgbm_box)
        layout.addStretch(1)
        return widget

    def _on_algorithm_changed(self) -> None:
        self.dgbm_box.setVisible(self.algorithm_combo.currentData() == "DGBM")

    # ── Run tab (live progress dashboard) ─────────────────────────────

    def _build_run_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        top = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setFormat("%v / %m")
        self.run_status_label = QLabel("Not started.")
        top.addWidget(self.progress_bar, 1)
        top.addWidget(self.run_status_label)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.run_history_table = QTableWidget(0, 0)
        self.run_history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.run_history_table.setSortingEnabled(True)
        self.run_history_table.itemSelectionChanged.connect(self._on_live_row_selected)
        splitter.addWidget(self.run_history_table)

        self.run_chart_widget = QWidget()
        self.run_chart_layout = QVBoxLayout(self.run_chart_widget)
        self.run_chart_figure = None
        self.run_chart_canvas = None
        self.run_chart_placeholder = QLabel("No evaluations yet — Cost trend will appear here.")
        self.run_chart_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.run_chart_placeholder.setWordWrap(True)
        self.run_chart_layout.addWidget(self.run_chart_placeholder)
        splitter.addWidget(self.run_chart_widget)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        best_box = QGroupBox("Best Feasible Design So Far")
        self.best_so_far_layout = QFormLayout(best_box)
        layout.addWidget(best_box)
        self._clear_best_so_far()

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.cancel_run_button = QPushButton("Cancel")
        self.cancel_run_button.setEnabled(False)
        self.cancel_run_button.clicked.connect(self._on_cancel_run)
        self.cancel_run_button.setToolTip("Gracefully stop after current evaluation")
        self.force_cancel_button = QPushButton("Force Stop")
        self.force_cancel_button.setEnabled(False)
        self.force_cancel_button.setToolTip("Immediately terminate the optimization (use if stuck)")
        self.force_cancel_button.clicked.connect(self._on_force_cancel)
        bottom.addWidget(self.cancel_run_button)
        bottom.addWidget(self.force_cancel_button)
        layout.addLayout(bottom)
        return widget

    @staticmethod
    def _control_label(name: str) -> str:
        return name.replace("_", " ").title()

    @staticmethod
    def _cost_million_toman(record: dict[str, Any]) -> int:
        cost = record.get("material_cost")
        if cost is None:
            cost = record.get("Price", 0.0)
        return int(round(float(cost) / 1_000_000))

    @staticmethod
    def _steel_tons(record: dict[str, Any]) -> int:
        return int(round(float(record.get("rebar_quantity", 0.0)) / 1_000))

    @staticmethod
    def _concrete_quantity(record: dict[str, Any]) -> int:
        return int(round(float(record.get("concrete_quantity", 0.0))))

    @staticmethod
    def _numeric_item(value: int) -> QTableWidgetItem:
        item = QTableWidgetItem()
        item.setData(Qt.ItemDataRole.DisplayRole, value)
        return item

    def _refresh_run_chart(self) -> None:
        while self.run_chart_layout.count():
            item = self.run_chart_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if not self._history_rows:
            self.run_chart_layout.addWidget(self.run_chart_placeholder)
            return

        if FigureCanvas is None or Figure is None:
            self.run_chart_layout.addWidget(self.run_chart_placeholder)
            return

        self.run_chart_figure = Figure(figsize=(4.2, 3.2), dpi=100)
        ax = self.run_chart_figure.add_subplot(111)
        prices = [self._cost_million_toman(record) for record in self._history_rows]
        xs = list(range(1, len(prices) + 1))
        colors = [
            "#6a1b9a"
            if record.get("is_baseline")
            else "#2e7d32"
            if record["feasible"]
            else "#d32f2f"
            for record in self._history_rows
        ]
        ax.scatter(xs, prices, c=colors, s=50, alpha=0.8)
        selected = self._selected_history_index
        if selected is not None and 0 <= selected < len(prices):
            ax.scatter(
                [xs[selected]],
                [prices[selected]],
                s=140,
                facecolors="none",
                edgecolors="#ff9800",
                linewidths=2.0,
                zorder=4,
            )
        if len(prices) > 1:
            ax.plot(xs, prices, color="#1e88e5", linewidth=1.2, alpha=0.7)
        ax.set_title("Cost trend")
        ax.set_xlabel("Evaluation")
        ax.set_ylabel("Cost (million Toman)")
        ax.grid(True, alpha=0.25)
        self.run_chart_figure.tight_layout()
        self.run_chart_canvas = FigureCanvas(self.run_chart_figure)
        self.run_chart_layout.addWidget(self.run_chart_canvas)

    def _on_live_row_selected(self) -> None:
        selected_items = self.run_history_table.selectedItems()
        if not selected_items:
            self._selected_history_index = None
        else:
            item = self.run_history_table.item(selected_items[0].row(), 0)
            value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
            self._selected_history_index = int(value) if value is not None else None
        self._refresh_run_chart()
        self.open_selected_model_button.setEnabled(
            self._selected_history_index is not None and self._optimization_result is not None
        )

    def _clear_best_so_far(self) -> None:
        while self.best_so_far_layout.rowCount() > 0:
            self.best_so_far_layout.removeRow(0)
        self.best_so_far_layout.addRow(QLabel("No feasible design found yet."))

    def _update_best_so_far(self, record: dict[str, Any]) -> None:
        while self.best_so_far_layout.rowCount() > 0:
            self.best_so_far_layout.removeRow(0)
        summary = (
            f"Cost {self._cost_million_toman(record)} million Toman — "
            f"steel {self._steel_tons(record)} ton, "
            f"concrete {self._concrete_quantity(record)} m3"
        )
        self.best_so_far_layout.addRow(QLabel(summary))
        for name, control in record.get("controls", {}).items():
            ratio = control.get("ratio")
            passed = control.get("passed", False)
            text = f"{ratio * 100:.0f}%" if ratio is not None else "-"
            label = QLabel(text)
            color = "#2e7d32" if passed else "#c62828"
            label.setStyleSheet(f"color: {color}; font-weight: bold;")
            self.best_so_far_layout.addRow(self._control_label(name), label)

    def _on_evaluation(self, record: dict[str, Any]) -> None:
        if not self._control_columns:
            self._control_columns = list(record.get("controls", {}).keys())
            headers = [
                "Feasible",
                "Cost (million Toman)",
                "Steel (ton)",
                "Concrete (m3)",
            ]
            headers += [self._control_label(name) for name in self._control_columns]
            self.run_history_table.setColumnCount(len(headers))
            self.run_history_table.setHorizontalHeaderLabels(headers)

        self._history_rows.append(record)
        self.run_history_table.setSortingEnabled(False)
        row = self.run_history_table.rowCount()
        self.run_history_table.insertRow(row)
        feasible_item = QTableWidgetItem("Yes" if record["feasible"] else "No")
        feasible_item.setData(Qt.ItemDataRole.UserRole, len(self._history_rows) - 1)
        feasible_item.setBackground(QColor("#c8e6c9" if record["feasible"] else "#ffcdd2"))
        self.run_history_table.setItem(row, 0, feasible_item)
        self.run_history_table.setItem(
            row, 1, self._numeric_item(self._cost_million_toman(record))
        )
        self.run_history_table.setItem(row, 2, self._numeric_item(self._steel_tons(record)))
        self.run_history_table.setItem(
            row, 3, self._numeric_item(self._concrete_quantity(record))
        )
        for offset, name in enumerate(self._control_columns):
            control = record.get("controls", {}).get(name, {})
            ratio = control.get("ratio")
            passed = control.get("passed", False)
            text = f"{ratio * 100:.0f}%" if ratio is not None else "-"
            item = QTableWidgetItem(text)
            item.setBackground(QColor("#c8e6c9" if passed else "#ffcdd2"))
            self.run_history_table.setItem(row, 4 + offset, item)
        self.run_history_table.setSortingEnabled(True)
        self.run_history_table.resizeColumnsToContents()
        self.run_history_table.scrollToBottom()
        self._refresh_run_chart()

        current_eval = row + 1
        total_eval = int(getattr(self, "run_total_evaluations", max(1, current_eval)))
        self.progress_bar.setValue(min(self.progress_bar.maximum(), current_eval))
        self.run_status_label.setText(
            f"Evaluation {current_eval} / {total_eval} — "
            f"Cost {self._cost_million_toman(record)} million Toman"
        )

        is_new_best = self._best_feasible_record is None or (
            record["Price"] < self._best_feasible_record["Price"]
        )
        if record["feasible"] and is_new_best:
            self._best_feasible_record = record
            self._update_best_so_far(record)

    def _on_cancel_run(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.run_status_label.setText("Cancelling (will stop after current evaluation)…")
            self.cancel_run_button.setEnabled(False)

    def _on_force_cancel(self) -> None:
        if self.worker is not None:
            reply = QMessageBox.warning(
                self,
                "Force Stop",
                "Force stop will terminate immediately but may leave the ETABS model "
                "in an inconsistent state.\n\nProceed?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.worker.terminate()
                self.worker.wait()
                self.run_status_label.setText("Forcefully stopped.")
                self.run_button.setEnabled(True)
                self.cancel_run_button.setEnabled(False)
                self.force_cancel_button.setEnabled(False)

    def _on_run_failed(self, message: str) -> None:
        self.run_status_label.setText("Failed.")
        self.run_button.setEnabled(True)
        self.cancel_run_button.setEnabled(False)
        self.force_cancel_button.setEnabled(False)
        QMessageBox.critical(self, "Optimization", f"Optimization run failed:\n{message}")

    def _on_run_cancelled(self) -> None:
        self.run_status_label.setText("Cancelled.")
        self.run_button.setEnabled(True)
        self.cancel_run_button.setEnabled(False)
        self.force_cancel_button.setEnabled(False)

        if self._best_feasible_record is not None:
            reply = QMessageBox.question(
                self,
                "Optimization Cancelled",
                f"Optimization was cancelled.\n\n"
                f"Best feasible design found so far:\n"
                f"Cost {self._cost_million_toman(self._best_feasible_record)} million Toman — "
                f"steel {self._steel_tons(self._best_feasible_record)} ton, "
                f"concrete {self._concrete_quantity(self._best_feasible_record)} m3\n\n"
                f"Do you want to open/preview the current best design?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._on_apply_best()

    def _on_run_finished(self, result: Any) -> None:
        self._optimization_result = result
        self.run_status_label.setText("Finished.")
        self.run_button.setEnabled(True)
        self.cancel_run_button.setEnabled(False)
        self.force_cancel_button.setEnabled(False)
        self._populate_results_tab(result)
        self.tabs.setCurrentWidget(self.results_tab)

    # ── Results tab ───────────────────────────────────────────

    def _build_results_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        self.results_summary_label = QLabel("No results yet — run the optimization first.")
        layout.addWidget(self.results_summary_label)
        self.results_table_layout = QVBoxLayout()
        layout.addLayout(self.results_table_layout, 1)

        buttons = QHBoxLayout()
        self.apply_best_button = QPushButton("Apply Best && Verify")
        self.apply_best_button.setEnabled(False)
        self.apply_best_button.clicked.connect(self._on_apply_best)
        self.open_selected_model_button = QPushButton("Open Selected Model in ETABS")
        self.open_selected_model_button.setEnabled(False)
        self.open_selected_model_button.clicked.connect(self._on_open_selected_model)
        self.save_as_button = QPushButton("Save As New Model")
        self.save_as_button.setEnabled(False)
        self.save_as_button.clicked.connect(self._on_save_as_new_model)
        buttons.addWidget(self.apply_best_button)
        buttons.addWidget(self.open_selected_model_button)
        buttons.addWidget(self.save_as_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return widget

    def _populate_results_tab(self, result: Any) -> None:
        import pandas as pd

        from civiltools.gui.result_widget import ResultWidget

        best_record = getattr(result, "best_overall_record", result.best_record).as_dict()
        summary = (
            f"Best Cost {self._cost_million_toman(best_record)} million Toman — "
            f"{'FEASIBLE' if best_record['feasible'] else 'NOT FEASIBLE'} — "
            f"steel {self._steel_tons(best_record)} ton, "
            f"concrete {self._concrete_quantity(best_record)} m3"
        )
        self.results_summary_label.setText(summary)

        rows = []
        for record in self._history_rows:
            row: dict[str, Any] = {
                "Feasible": record["feasible"],
                "Cost (million Toman)": self._cost_million_toman(record),
                "Steel (ton)": self._steel_tons(record),
                "Concrete (m3)": self._concrete_quantity(record),
            }
            for name, control in record.get("controls", {}).items():
                row[f"{self._control_label(name)} ratio"] = control.get("ratio")
            rows.append(row)
        self._history_df = pd.DataFrame(rows)

        while self.results_table_layout.count():
            item = self.results_table_layout.takeAt(0)
            table_widget = item.widget()
            if table_widget is not None:
                table_widget.deleteLater()
        self.results_table_layout.addWidget(
            ResultWidget(
                self._history_df,
                title="Evaluation History",
                summary=summary,
                ok=bool(best_record["feasible"]),
                parent=self.results_tab,
            )
        )

        self.apply_best_button.setEnabled(True)
        self.save_as_button.setEnabled(True)
        self.open_selected_model_button.setEnabled(self._selected_history_index is not None)

    def _on_open_selected_model(self) -> None:
        if self._optimization_result is None or self._selected_history_index is None:
            return
        records = getattr(self._optimization_result, "evaluation_records", ())
        index = self._selected_history_index
        if index >= len(records):
            QMessageBox.warning(
                self,
                "Optimization",
                "The selected evaluation is no longer available.",
            )
            return
        record = records[index]
        try:
            with BusyDialog("Opening Selected Model…", parent=self):
                _, evaluator, _, _, _ = build_optimization_objects(self.run_config, self._etabs)
                selected_path = save_as_working_model(
                    self._etabs,
                    folder_name="optimization_selected",
                )
                if not selected_path or not selected_path.exists():
                    raise RuntimeError("Could not create a copied ETABS model.")
                self._etabs.SapModel.File.OpenFile(str(selected_path))
                evaluator.apply_design(self._etabs, record.design)
                self._etabs.SapModel.File.Save(str(selected_path))
        except Exception as exc:
            QMessageBox.critical(self, "Optimization", f"Could not open selected model: {exc}")
            return
        QMessageBox.information(self, "Optimization", f"Opened selected model: {selected_path}")

    def _on_apply_best(self) -> None:
        if self._optimization_result is None:
            return
        try:
            with BusyDialog("Applying Best Design…", parent=self):
                _, evaluator, _, _, _ = build_optimization_objects(self.run_config, self._etabs)
                best_design = getattr(
                    self._optimization_result,
                    "best_overall_record",
                    self._optimization_result.best_record,
                ).design
                evaluation = evaluator(best_design)
        except Exception as exc:
            QMessageBox.critical(self, "Optimization", f"Could not verify best design: {exc}")
            return
        passed = all(control.result.passed for control in evaluation.controls.values())
        if passed:
            QMessageBox.information(
                self, "Optimization", "Best design applied and verified — all controls passed."
            )
        else:
            QMessageBox.warning(
                self,
                "Optimization",
                "Best design applied, but one or more controls failed. Check the model.",
            )

    def _on_save_as_new_model(self) -> None:
        name, ok = QInputDialog.getText(
            self, "Save As New Model", "New model name:", text="optimized"
        )
        if not ok or not name.strip():
            return
        try:
            with BusyDialog("Saving Model…", parent=self):
                _, new_path = self._etabs.save_in_folder_and_add_name(
                    folder_name="optimization_results", name=name.strip(),
                )
        except Exception as exc:
            QMessageBox.critical(self, "Optimization", f"Could not save model: {exc}")
            return
        QMessageBox.information(self, "Optimization", f"Saved: {new_path}")

    def _on_close_clicked(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.warning(
                self, "Optimization", "Cancel the running optimization before closing."
            )
            return
        if self._optimization_result is not None and getattr(self, "_history_df", None) is not None:
            best_record = getattr(
                self._optimization_result,
                "best_overall_record",
                self._optimization_result.best_record,
            ).as_dict()
            self.result = CommandResult(
                title="Concrete Optimization",
                dataframe=self._history_df,
                summary=self.results_summary_label.text(),
                ok=bool(best_record["feasible"]),
            )
            self.accept()
        else:
            self.reject()

    # ── populate from run_config ──────────────────────────────────────

    def _populate_from_run_config(self) -> None:
        rc = self.run_config
        self.use_all_members_cb.setChecked(rc.use_all_members)
        self._populate_member_lists()
        self._on_use_all_members_changed()

        for key, widgets in self.step_tolerance_widgets.items():
            entry = rc.catalog.get(key, {})
            widgets["enabled"].setChecked(bool(entry.get("enabled", True)))
            widgets["step"].setValue(_format_dimension_step_cm(float(entry.get("step", 50.0))))
            widgets["levels"].setValue(int(entry.get("levels", 1)))
        for key, widgets in self.catalog_tolerance_widgets.items():
            entry = rc.catalog.get(key, {})
            widgets["enabled"].setChecked(bool(entry.get("enabled", key != "rebar_fy")))
            widgets["catalog"].setText(", ".join(str(v) for v in entry.get("catalog", [])))
            widgets["levels"].setValue(int(entry.get("levels", 1)))

        if rc.catalog_json_path and Path(rc.catalog_json_path).exists():
            self._load_catalog_table(Path(rc.catalog_json_path))

        detailing = rc.detailing
        self.tie_material_combo.setCurrentText(str(detailing.get("tie_material", "")))
        self.tie_size_box.setValue(int(detailing.get("tie_size", 10)))
        self.tie_spacing_box.setValue(float(detailing.get("tie_spacing", 100.0)))
        self.cover_box.setValue(float(detailing.get("cover", 40.0)))
        self.default_fu_factor_box.setValue(float(detailing.get("default_fu_factor", 1.25)))
        self.corner_bar_catalog_edit.setText(
            ", ".join(str(v) for v in detailing.get("corner_bar_size_catalog", []))
        )
        rebar_fu_rows = list(detailing.get("rebar_fu_by_fy", {}).items())
        self._set_table_rows(self.rebar_fu_table, rebar_fu_rows)
        try:
            names = [n for n in self._etabs.material.get_name_list(6)]
            self.tie_material_combo.clear()
            self.tie_material_combo.addItems(names)
            self.tie_material_combo.setCurrentText(str(detailing.get("tie_material", "")))
        except Exception:
            pass

        cost = rc.cost
        concrete_price_rows = list(cost.get("concrete_prices", {}).items())
        self._set_table_rows(self.concrete_price_table, concrete_price_rows)
        self.default_rebar_price_box.setValue(float(cost.get("default_rebar_price", 0.0)))
        rebar_price_rows = list(cost.get("rebar_prices", {}).items())
        self._set_table_rows(self.rebar_price_table, rebar_price_rows)
        self.concrete_density_box.setValue(float(cost.get("concrete_density", 2400.0)))
        self.steel_density_box.setValue(float(cost.get("steel_density", 7850.0)))

        controls = rc.controls
        control_defaults = {
            "design_results": (True, "hard", 1.0),
            "column_pmm": (True, "hard", 1.0),
            "joint_shear": (True, "hard", 1.0),
            "drift": (True, "hard", 1.0),
            "torsion": (True, "soft", 2.0),
        }
        for name, (default_enabled, default_policy, default_weight) in control_defaults.items():
            widgets = self.control_settings_widgets[name]
            enabled = widgets["enabled"]
            policy = widgets["policy"]
            penalty_weight = widgets["penalty_weight"]
            enabled.setChecked(bool(controls.get(f"{name}_enabled", default_enabled)))
            policy_index = policy.findData(
                str(controls.get(f"{name}_policy", default_policy))
            )
            policy.setCurrentIndex(max(policy_index, 0))
            penalty_weight.setValue(
                float(controls.get(f"{name}_penalty_weight", default_weight))
            )
        self.fail_fast_hard_controls_cb.setChecked(
            bool(controls.get("fail_fast_hard_controls", False))
        )
        self.pmm_enabled_cb.setChecked(bool(controls.get("column_pmm_enabled", True)))
        self.pmm_limit_box.setValue(float(controls.get("column_pmm_limit", 1.0)))
        self.torsion_enabled_cb.setChecked(bool(controls.get("torsion_enabled", True)))
        self.torsion_severe_limit_box.setValue(float(controls.get("torsion_severe_limit", 1.4)))
        self.torsion_penalty_factor_box.setValue(
            float(controls.get("torsion_penalty_factor", 3.0))
        )
        self.torsion_severe_penalty_factor_box.setValue(
            float(controls.get("torsion_severe_penalty_factor", 10.0))
        )
        self.torsion_penalty_weight_box.setValue(
            float(controls.get("torsion_penalty_weight", 2.0))
        )
        self.drift_enabled_cb.setChecked(bool(controls.get("drift_enabled", True)))
        self.drift_torsion_limit_box.setValue(float(controls.get("drift_torsion_limit", 1.2)))
        index = self.drift_analysis_mode_combo.findData(
            str(controls.get("drift_analysis_mode", "model"))
        )
        self.drift_analysis_mode_combo.setCurrentIndex(max(index, 0))
        self.joint_shear_enabled_cb.setChecked(bool(controls.get("joint_shear_enabled", True)))
        self.joint_shear_limit_box.setValue(float(controls.get("joint_shear_limit", 1.0)))

        geometric = rc.geometric
        self.beam_within_column_cb.setChecked(
            bool(geometric.get("beam_within_column_enabled", False))
        )
        self.stacked_column_cb.setChecked(bool(geometric.get("stacked_column_enabled", False)))
        _fill_checked_list(
            self.stacked_checks_list,
            list(STACKED_COLUMN_CHECK_CHOICES),
            set(geometric.get("stacked_column_checks", STACKED_COLUMN_CHECK_CHOICES)),
        )
        self.rebar_slop_cb.setChecked(bool(geometric.get("rebar_slop_enabled", False)))
        self.use_next_corner_bar_cb.setChecked(
            bool(geometric.get("use_next_corner_bar_size", False))
        )
        _fill_checked_list(
            self.roof_exclusions_list,
            self._selected_column_names(),
            set(rc.roof_column_exclusions),
        )

        algorithm = rc.algorithm
        index = self.algorithm_combo.findData(str(algorithm.get("algorithm", "SOS")))
        self.algorithm_combo.setCurrentIndex(max(index, 0))
        self.population_box.setValue(int(algorithm.get("population_size", 20)))
        self.max_iterations_box.setValue(int(algorithm.get("max_iterations", 50)))
        seed = algorithm.get("seed")
        self.seed_enabled_cb.setChecked(seed is not None)
        self.seed_box.setValue(int(seed) if seed is not None else 0)
        patience = algorithm.get("patience")
        self.patience_enabled_cb.setChecked(patience is not None)
        self.patience_box.setValue(int(patience) if patience is not None else 10)
        self.dgbm_warmup_box.setValue(int(algorithm.get("dgbm_warmup_iterations", 3)))
        self.dgbm_min_samples_box.setValue(int(algorithm.get("dgbm_minimum_samples", 20)))
        self.dgbm_retrain_interval_box.setValue(int(algorithm.get("dgbm_retrain_interval", 10)))
        self.dgbm_exploration_rate_box.setValue(float(algorithm.get("dgbm_exploration_rate", 0.15)))
        self.dgbm_promising_margin_box.setValue(
            float(algorithm.get("dgbm_promising_margin", 0.25))
        )
        self.dgbm_min_real_evals_box.setValue(
            int(algorithm.get("dgbm_minimum_real_evaluations_per_iteration", 1))
        )
        self.dgbm_n_estimators_box.setValue(int(algorithm.get("dgbm_n_estimators", 100)))
        self.evaluate_current_model_cb.setChecked(
            bool(algorithm.get("evaluate_current_model", True))
        )
        self._on_algorithm_changed()

    @staticmethod
    def _set_table_rows(table: QTableWidget, rows: list[tuple[Any, Any]]) -> None:
        table.setRowCount(len(rows))
        for row_index, (key, value) in enumerate(rows):
            table.setItem(row_index, 0, QTableWidgetItem(str(key)))
            table.setItem(row_index, 1, QTableWidgetItem(str(value)))

    @staticmethod
    def _table_rows_as_dict(table: QTableWidget) -> dict[str, str]:
        result = {}
        for row_index in range(table.rowCount()):
            key_item = table.item(row_index, 0)
            value_item = table.item(row_index, 1)
            if key_item is None or value_item is None or not key_item.text().strip():
                continue
            result[key_item.text().strip()] = value_item.text().strip()
        return result

    def _selected_beam_names(self) -> list[str]:
        if self.use_all_members_cb.isChecked():
            return []
        return _checked_items(self.beams_list)

    def _selected_column_names(self) -> list[str]:
        if self.use_all_members_cb.isChecked():
            return []
        return _checked_items(self.columns_list)

    # ── collect current UI state into a run config ───────────────────

    def _collect_run_config(self) -> OptimizationRunConfig:
        rc = self.run_config
        rc.use_all_members = self.use_all_members_cb.isChecked()
        rc.beam_names = _checked_items(self.beams_list)
        rc.column_names = _checked_items(self.columns_list)
        rc.roof_column_exclusions = _checked_items(self.roof_exclusions_list)

        catalog: dict[str, Any] = {}
        for key, widgets in self.step_tolerance_widgets.items():
            catalog[key] = {
                "enabled": widgets["enabled"].isChecked(),
                "step": float(widgets["step"].value()) * 10.0,
                "levels": widgets["levels"].value(),
            }
        for key, widgets in self.catalog_tolerance_widgets.items():
            raw_values = widgets["catalog"].text().split(",")
            values = [self._parse_choice(v) for v in raw_values if v.strip()]
            catalog[key] = {
                "enabled": widgets["enabled"].isChecked(),
                "catalog": values,
                "levels": widgets["levels"].value(),
            }
        rc.catalog = catalog

        rc.detailing = {
            "tie_material": self.tie_material_combo.currentText().strip(),
            "tie_size": self.tie_size_box.value(),
            "tie_spacing": self.tie_spacing_box.value(),
            "cover": self.cover_box.value(),
            "default_fu_factor": self.default_fu_factor_box.value(),
            "rebar_fu_by_fy": self._table_rows_as_dict(self.rebar_fu_table),
            "corner_bar_size_catalog": [
                self._parse_choice(v)
                for v in self.corner_bar_catalog_edit.text().split(",")
                if v.strip()
            ],
        }

        rc.cost = {
            "concrete_prices": self._table_rows_as_dict(self.concrete_price_table),
            "default_rebar_price": self.default_rebar_price_box.value(),
            "rebar_prices": self._table_rows_as_dict(self.rebar_price_table),
            "concrete_density": self.concrete_density_box.value(),
            "steel_density": self.steel_density_box.value(),
        }

        rc.controls = {
            "design_results_enabled": self.design_results_enabled_cb.isChecked(),
            "design_results_policy": self.control_settings_widgets["design_results"][
                "policy"
            ].currentData(),
            "design_results_penalty_weight": self.control_settings_widgets["design_results"][
                "penalty_weight"
            ].value(),
            "column_pmm_enabled": self.pmm_enabled_cb.isChecked(),
            "column_pmm_policy": self.control_settings_widgets["column_pmm"][
                "policy"
            ].currentData(),
            "column_pmm_penalty_weight": self.control_settings_widgets["column_pmm"][
                "penalty_weight"
            ].value(),
            "column_pmm_limit": self.pmm_limit_box.value(),
            "torsion_enabled": self.torsion_enabled_cb.isChecked(),
            "torsion_policy": self.control_settings_widgets["torsion"]["policy"].currentData(),
            "torsion_severe_limit": self.torsion_severe_limit_box.value(),
            "torsion_penalty_factor": self.torsion_penalty_factor_box.value(),
            "torsion_severe_penalty_factor": self.torsion_severe_penalty_factor_box.value(),
            "torsion_penalty_weight": self.torsion_penalty_weight_box.value(),
            "drift_enabled": self.drift_enabled_cb.isChecked(),
            "drift_policy": self.control_settings_widgets["drift"]["policy"].currentData(),
            "drift_penalty_weight": self.control_settings_widgets["drift"][
                "penalty_weight"
            ].value(),
            "drift_torsion_limit": self.drift_torsion_limit_box.value(),
            "drift_analysis_mode": self.drift_analysis_mode_combo.currentData(),
            "joint_shear_enabled": self.joint_shear_enabled_cb.isChecked(),
            "joint_shear_policy": self.control_settings_widgets["joint_shear"][
                "policy"
            ].currentData(),
            "joint_shear_penalty_weight": self.control_settings_widgets["joint_shear"][
                "penalty_weight"
            ].value(),
            "joint_shear_limit": self.joint_shear_limit_box.value(),
            "fail_fast_hard_controls": self.fail_fast_hard_controls_cb.isChecked(),
        }

        rc.geometric = {
            "beam_within_column_enabled": self.beam_within_column_cb.isChecked(),
            "stacked_column_enabled": self.stacked_column_cb.isChecked(),
            "stacked_column_checks": _checked_items(self.stacked_checks_list),
            "rebar_slop_enabled": self.rebar_slop_cb.isChecked(),
            "use_next_corner_bar_size": self.use_next_corner_bar_cb.isChecked(),
        }

        rc.algorithm = {
            "algorithm": self.algorithm_combo.currentData(),
            "population_size": self.population_box.value(),
            "max_iterations": self.max_iterations_box.value(),
            "seed": self.seed_box.value() if self.seed_enabled_cb.isChecked() else None,
            "patience": self.patience_box.value() if self.patience_enabled_cb.isChecked() else None,
            "dgbm_warmup_iterations": self.dgbm_warmup_box.value(),
            "dgbm_minimum_samples": self.dgbm_min_samples_box.value(),
            "dgbm_retrain_interval": self.dgbm_retrain_interval_box.value(),
            "dgbm_exploration_rate": self.dgbm_exploration_rate_box.value(),
            "dgbm_promising_margin": self.dgbm_promising_margin_box.value(),
            "dgbm_minimum_real_evaluations_per_iteration": self.dgbm_min_real_evals_box.value(),
            "dgbm_n_estimators": self.dgbm_n_estimators_box.value(),
            "evaluate_current_model": self.evaluate_current_model_cb.isChecked(),
        }
        self.run_config = rc
        return rc

    # ── global defaults ────────────────────────────────────────────────

    def _on_load_defaults(self) -> None:
        confirm = QMessageBox.question(
            self, "Optimization", "Replace the current settings with the shared defaults?"
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        defaults = load_optimization_settings()
        self.run_config.catalog = defaults["catalog"]
        self.run_config.detailing = defaults["detailing"]
        self.run_config.cost = defaults["cost"]
        self.run_config.controls = defaults["controls"]
        self.run_config.geometric = defaults["geometric"]
        self.run_config.algorithm = defaults["algorithm"]
        self._populate_from_run_config()

    def _on_save_defaults(self) -> None:
        rc = self._collect_run_config()
        save_optimization_settings({
            "catalog": rc.catalog,
            "detailing": rc.detailing,
            "cost": rc.cost,
            "controls": rc.controls,
            "geometric": rc.geometric,
            "algorithm": rc.algorithm,
        })
        QMessageBox.information(self, "Optimization", "Saved as the shared default for all models.")

    # ── Run (wired in a later phase) ──────────────────────────────────

    def _on_run_clicked(self) -> None:
        rc = self._collect_run_config()
        if not rc.use_all_members and not rc.beam_names and not rc.column_names:
            QMessageBox.warning(
                self, "Optimization", "Select at least one beam or column, or include all."
            )
            return
        if not rc.detailing.get("tie_material"):
            QMessageBox.warning(self, "Optimization", "Choose a tie material on the Detailing tab.")
            return
        if not rc.catalog_json_path:
            QMessageBox.warning(
                self, "Optimization", "Generate a catalog on the Catalog tab first."
            )
            return
        if self._model_path is not None:
            rc.save(OptimizationRunConfig.default_config_path(self._model_path))
        self._start_run(rc)

    def _start_run(self, run_config: OptimizationRunConfig) -> None:
        self._history_rows = []
        self._control_columns = []
        self._best_feasible_record = None
        self._optimization_result = None
        self._selected_history_index = None
        self.run_history_table.setRowCount(0)
        self.run_history_table.setColumnCount(0)
        self._clear_best_so_far()

        population = int(run_config.algorithm.get("population_size", 20))
        iterations = int(run_config.algorithm.get("max_iterations", 50))
        self.run_total_evaluations = max(1, population * iterations)
        self.progress_bar.setRange(0, self.run_total_evaluations)
        self.progress_bar.setValue(0)
        self.run_status_label.setText(f"Running… 0 / {self.run_total_evaluations}")
        self.run_button.setEnabled(False)
        self.cancel_run_button.setEnabled(True)
        self.force_cancel_button.setEnabled(True)
        self.tabs.setCurrentWidget(self.run_tab)

        self.worker = OptimizationWorker(
            run_config,
            self._etabs,
            parent=self,
        )
        self.worker.evaluation.connect(self._on_evaluation)
        self.worker.finished_ok.connect(self._on_run_finished)
        self.worker.failed.connect(self._on_run_failed)
        self.worker.cancelled.connect(self._on_run_cancelled)
        self.worker.start()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.warning(
                self,
                "Optimization",
                "Cancel or force-stop the running optimization before closing.",
            )
            event.ignore()
            return
        super().closeEvent(event)

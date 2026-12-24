"""Application-wide General and Report settings dialog."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from civiltools.building.optimization_builder import dgbm_available
from civiltools.commands.optimization_settings import (
    load_optimization_settings,
    save_optimization_settings,
)
from civiltools.config import Settings, default_drawing_preferences, default_report_preferences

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
    if value_mm <= 0:
        return 0
    return max(1, int(round(value_mm / 10.0)))


def _set_table_rows(table: QTableWidget, rows) -> None:
    table.setRowCount(len(rows))
    for row_index, (key, value) in enumerate(rows):
        table.setItem(row_index, 0, QTableWidgetItem(str(key)))
        table.setItem(row_index, 1, QTableWidgetItem(str(value)))


def _table_rows_as_dict(table: QTableWidget) -> dict[str, str]:
    values = {}
    for row_index in range(table.rowCount()):
        key_item = table.item(row_index, 0)
        value_item = table.item(row_index, 1)
        if key_item is not None and value_item is not None and key_item.text().strip():
            values[key_item.text().strip()] = value_item.text().strip()
    return values


def _remove_selected_rows(table: QTableWidget) -> None:
    rows = {index.row() for index in table.selectedIndexes()}
    for row in sorted(rows, reverse=True):
        table.removeRow(row)


def _parse_catalog(text: str) -> list[int | float]:
    values = []
    for raw_value in text.split(","):
        value = raw_value.strip()
        if not value:
            continue
        number = float(value)
        values.append(int(number) if number.is_integer() else number)
    return values


def _fill_checked_list(
    list_widget: QListWidget, names: list[str], checked_names: set[str] | None = None
) -> None:
    list_widget.clear()
    for name in names:
        list_widget.addItem(name)
    for index in range(list_widget.count()):
        item = list_widget.item(index)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        checked = checked_names is None or item.text() in checked_names
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)


def _checked_items(list_widget: QListWidget) -> list[str]:
    return [
        list_widget.item(index).text()
        for index in range(list_widget.count())
        if list_widget.item(index).checkState() == Qt.CheckState.Checked
    ]


def _normalize_custom_field_entry(raw_field, index: int) -> dict[str, str] | None:
    if isinstance(raw_field, str):
        text = raw_field.strip()
        if not text:
            return None
        return {"key": text, "title_en": text, "title_fa": text}
    if not isinstance(raw_field, dict):
        return None

    title_en = str(raw_field.get("title_en", raw_field.get("en", "")) or "").strip()
    title_fa = str(raw_field.get("title_fa", raw_field.get("fa", "")) or "").strip()
    key = str(raw_field.get("key") or "").strip()

    if not title_en and title_fa:
        title_en = title_fa
    if not title_fa and title_en:
        title_fa = title_en
    if not title_en and not title_fa:
        return None
    if not key:
        key = title_en or title_fa or f"custom_field_{index + 1}"

    return {"key": key, "title_en": title_en, "title_fa": title_fa}


class RtlTextDelegate(QStyledItemDelegate):
    """Create right-to-left editors for Persian section titles."""

    def createEditor(self, parent, option, index):  # noqa: N802
        editor = super().createEditor(parent, option, index)
        if editor is not None:
            editor.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        return editor


class AppSettingsDialog(QDialog):
    """Edit application-wide preferences without changing model settings."""

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self.setWindowTitle("Settings")
        self.setMinimumSize(760, 560)
        self.resize(900, 650)
        self._build_ui()
        self._load()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_general_tab(), "General")
        self._tabs.addTab(self._build_report_tab(), "Report")
        self._drawing_tab_index = self._tabs.addTab(self._build_drawing_tab(), "Drawing")
        self._tabs.addTab(self._build_optimization_tab(), "Optimization")
        layout.addWidget(self._tabs)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Apply
        )
        self._buttons.accepted.connect(self._accept)
        self._buttons.rejected.connect(self.reject)
        self._buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        layout.addWidget(self._buttons)

    def _build_general_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        appearance_group = QGroupBox("Appearance")
        form = QFormLayout(appearance_group)
        self._appearance_combo = QComboBox()
        self._appearance_combo.addItem("Light", False)
        self._appearance_combo.addItem("Dark", True)
        form.addRow("Color mode:", self._appearance_combo)

        self._language_combo = QComboBox()
        self._language_combo.addItem("English", "en")
        self._language_combo.addItem("Persian", "fa")
        form.addRow("Application language:", self._language_combo)
        layout.addWidget(appearance_group)

        progress_group = QGroupBox("Progress display")
        progress_form = QFormLayout(progress_group)
        self._busy_dialog_combo = QComboBox()
        self._busy_dialog_combo.addItem(
            "Docked preview and log (no busy window)", False
        )
        self._busy_dialog_combo.addItem(
            "Busy dialog window (spinner + live log)", True
        )
        self._busy_dialog_combo.setToolTip(
            "How long-running commands show progress.\n"
            "The docked ETABS preview and Log dock stay visible in both modes."
        )
        progress_form.addRow("While a command runs:", self._busy_dialog_combo)
        layout.addWidget(progress_group)

        excel_group = QGroupBox("Excel sheets")
        excel_form = QFormLayout(excel_group)
        self._excel_header_check = QCheckBox(
            "Add a header image to every Excel sheet"
        )
        self._excel_header_check.setToolTip(
            "When enabled, every worksheet is printed with the chosen picture "
            "in its page header (like a company letterhead)."
        )
        excel_form.addRow("", self._excel_header_check)
        header_image_row = QHBoxLayout()
        self._excel_header_image_edit = QLineEdit()
        self._excel_header_image_edit.setPlaceholderText(
            "Choose a JPEG/PNG image file"
        )
        header_image_browse = QPushButton("Browse…")
        header_image_browse.clicked.connect(self._browse_excel_header_image)
        header_image_clear = QPushButton("Clear")
        header_image_clear.clicked.connect(self._excel_header_image_edit.clear)
        header_image_row.addWidget(self._excel_header_image_edit, 1)
        header_image_row.addWidget(header_image_browse)
        header_image_row.addWidget(header_image_clear)
        excel_form.addRow("Header image:", header_image_row)
        layout.addWidget(excel_group)
        layout.addStretch()
        return tab

    def _build_drawing_tab(self) -> QWidget:
        tabs = QTabWidget()
        slab_tab = QWidget()
        layout = QVBoxLayout(slab_tab)
        layout.addWidget(
            QLabel(
                "Named sets configure the slab-rebar drawing dialog, including scope, "
                "optimizer, bar, hook, and output parameters."
            )
        )

        self._slab_rebar_sets_list = QListWidget()
        self._slab_rebar_sets_list.setAlternatingRowColors(True)
        self._slab_rebar_sets_list.itemDoubleClicked.connect(self._edit_slab_rebar_set)
        layout.addWidget(self._slab_rebar_sets_list, 1)

        buttons = QHBoxLayout()
        self._add_slab_set_button = QPushButton("Add Set")
        self._add_slab_set_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogNewFolder)
        )
        self._add_slab_set_button.clicked.connect(self._add_slab_rebar_set)
        self._edit_slab_set_button = QPushButton("Edit Set")
        self._edit_slab_set_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        )
        self._edit_slab_set_button.clicked.connect(self._edit_slab_rebar_set)
        self._delete_slab_set_button = QPushButton("Delete Set")
        self._delete_slab_set_button.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon)
        )
        self._delete_slab_set_button.clicked.connect(self._delete_slab_rebar_set)
        buttons.addWidget(self._add_slab_set_button)
        buttons.addWidget(self._edit_slab_set_button)
        buttons.addWidget(self._delete_slab_set_button)
        buttons.addStretch()
        layout.addLayout(buttons)

        tabs.addTab(slab_tab, "Slab")
        return tabs

    def _build_optimization_tab(self) -> QWidget:
        tab = QScrollArea()
        tab.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.addWidget(
            QLabel(
                "Shared defaults every new Concrete Optimization run starts from — "
                "configure once here instead of per model."
            )
        )
        self._optimization_settings_tabs = QTabWidget()
        layout.addWidget(self._optimization_settings_tabs)

        algorithm_tab = QWidget()
        algorithm_layout = QVBoxLayout(algorithm_tab)

        algorithm_box = QGroupBox("Algorithm")
        form = QFormLayout(algorithm_box)
        self._opt_algorithm_combo = QComboBox()
        self._opt_algorithm_combo.addItem("DGBM (ML-assisted screening)", "DGBM")
        self._opt_algorithm_combo.addItem("SOS (Symbiotic Organisms Search)", "SOS")
        if not dgbm_available():
            self._opt_algorithm_combo.model().item(0).setEnabled(False)
        self._opt_algorithm_combo.currentIndexChanged.connect(self._on_opt_algorithm_changed)
        form.addRow("Algorithm", self._opt_algorithm_combo)

        self._opt_population_spin = QSpinBox()
        self._opt_population_spin.setRange(2, 500)
        form.addRow("Population size", self._opt_population_spin)
        self._opt_max_iterations_spin = QSpinBox()
        self._opt_max_iterations_spin.setRange(1, 2000)
        form.addRow("Max iterations", self._opt_max_iterations_spin)

        self._opt_seed_check = QCheckBox("Fixed seed")
        self._opt_seed_spin = QSpinBox()
        self._opt_seed_spin.setRange(0, 2**31 - 1)
        seed_row = QHBoxLayout()
        seed_row.addWidget(self._opt_seed_check)
        seed_row.addWidget(self._opt_seed_spin)
        seed_row_widget = QWidget()
        seed_row_widget.setLayout(seed_row)
        form.addRow("Seed", seed_row_widget)

        self._opt_patience_check = QCheckBox("Stop early after N iterations without improvement")
        self._opt_patience_spin = QSpinBox()
        self._opt_patience_spin.setRange(1, 2000)
        patience_row = QHBoxLayout()
        patience_row.addWidget(self._opt_patience_check)
        patience_row.addWidget(self._opt_patience_spin)
        patience_row_widget = QWidget()
        patience_row_widget.setLayout(patience_row)
        form.addRow("Patience", patience_row_widget)
        self._opt_evaluate_current_model_check = QCheckBox("Evaluate current model as baseline")
        self._opt_evaluate_current_model_check.setToolTip(
            "Score the open model before candidate sections are assigned."
        )
        form.addRow(self._opt_evaluate_current_model_check)
        algorithm_layout.addWidget(algorithm_box)

        self._opt_dgbm_box = QGroupBox("DGBM Settings")
        dgbm_form = QFormLayout(self._opt_dgbm_box)
        self._opt_dgbm_warmup_spin = QSpinBox()
        self._opt_dgbm_warmup_spin.setRange(0, 100)
        dgbm_form.addRow("Warmup iterations", self._opt_dgbm_warmup_spin)
        self._opt_dgbm_min_samples_spin = QSpinBox()
        self._opt_dgbm_min_samples_spin.setRange(2, 1000)
        dgbm_form.addRow("Minimum samples", self._opt_dgbm_min_samples_spin)
        self._opt_dgbm_retrain_interval_spin = QSpinBox()
        self._opt_dgbm_retrain_interval_spin.setRange(1, 1000)
        dgbm_form.addRow("Retrain interval", self._opt_dgbm_retrain_interval_spin)
        self._opt_dgbm_exploration_rate_spin = QDoubleSpinBox()
        self._opt_dgbm_exploration_rate_spin.setRange(0.0, 1.0)
        self._opt_dgbm_exploration_rate_spin.setSingleStep(0.05)
        dgbm_form.addRow("Exploration rate", self._opt_dgbm_exploration_rate_spin)
        self._opt_dgbm_promising_margin_spin = QDoubleSpinBox()
        self._opt_dgbm_promising_margin_spin.setRange(0.0, 10.0)
        self._opt_dgbm_promising_margin_spin.setSingleStep(0.05)
        dgbm_form.addRow("Promising margin", self._opt_dgbm_promising_margin_spin)
        self._opt_dgbm_min_real_evals_spin = QSpinBox()
        self._opt_dgbm_min_real_evals_spin.setRange(1, 100)
        dgbm_form.addRow("Min. real evaluations / iteration", self._opt_dgbm_min_real_evals_spin)
        self._opt_dgbm_n_estimators_spin = QSpinBox()
        self._opt_dgbm_n_estimators_spin.setRange(1, 5000)
        dgbm_form.addRow("LightGBM estimators", self._opt_dgbm_n_estimators_spin)
        algorithm_layout.addWidget(self._opt_dgbm_box)

        algorithm_layout.addStretch()
        self._optimization_settings_tabs.addTab(algorithm_tab, "Algorithm")

        catalog_tab = QWidget()
        catalog_layout = QVBoxLayout(catalog_tab)
        catalog_box = QGroupBox("Catalog Defaults")
        catalog_form = QFormLayout(catalog_box)
        self._opt_step_widgets: dict[str, dict[str, Any]] = {}
        for key, label in (
            ("column_width", "Column width"),
            ("column_height", "Column height"),
            ("beam_width", "Beam width"),
            ("beam_height", "Beam height"),
        ):
            row = QHBoxLayout()
            enabled_check = QCheckBox("Vary")
            step_box = QSpinBox()
            step_box.setRange(1, 1000)
            step_box.setSuffix(" cm")
            levels_box = QSpinBox()
            levels_box.setRange(1, 10)
            levels_box.setPrefix("levels: ")
            row.addWidget(enabled_check)
            row.addWidget(step_box)
            row.addWidget(levels_box)
            row_widget = QWidget()
            row_widget.setLayout(row)
            catalog_form.addRow(label, row_widget)
            self._opt_step_widgets[key] = {
                "enabled": enabled_check,
                "step": step_box,
                "levels": levels_box,
            }

        self._opt_bar_levels_spin = QSpinBox()
        self._opt_bar_levels_spin.setRange(1, 10)
        catalog_form.addRow("Longitudinal bar levels", self._opt_bar_levels_spin)
        self._opt_bar_catalog_edit = QLineEdit()
        catalog_form.addRow("Longitudinal bar sizes (mm)", self._opt_bar_catalog_edit)
        self._opt_concrete_fc_check = QCheckBox("Vary concrete f'c")
        catalog_form.addRow(self._opt_concrete_fc_check)
        self._opt_concrete_fc_catalog_edit = QLineEdit()
        catalog_form.addRow("Concrete f'c values (MPa)", self._opt_concrete_fc_catalog_edit)
        self._opt_rebar_fy_check = QCheckBox("Vary rebar fy")
        catalog_form.addRow(self._opt_rebar_fy_check)
        self._opt_rebar_fy_catalog_edit = QLineEdit()
        catalog_form.addRow("Rebar fy values (MPa)", self._opt_rebar_fy_catalog_edit)
        catalog_layout.addWidget(catalog_box)
        catalog_layout.addStretch()
        self._optimization_settings_tabs.addTab(catalog_tab, "Catalog Defaults")

        materials_tab = QWidget()
        materials_layout = QVBoxLayout(materials_tab)
        materials_row = QHBoxLayout()

        materials_box = QGroupBox("Materials")
        materials_form = QFormLayout(materials_box)
        self._opt_tie_material_edit = QLineEdit()
        materials_form.addRow("Tie material", self._opt_tie_material_edit)
        self._opt_tie_size_spin = QSpinBox()
        self._opt_tie_size_spin.setRange(6, 40)
        materials_form.addRow("Tie size (mm)", self._opt_tie_size_spin)
        self._opt_tie_spacing_spin = QDoubleSpinBox()
        self._opt_tie_spacing_spin.setRange(10.0, 1000.0)
        materials_form.addRow("Tie spacing (mm)", self._opt_tie_spacing_spin)
        self._opt_cover_spin = QDoubleSpinBox()
        self._opt_cover_spin.setRange(0.0, 200.0)
        materials_form.addRow("Cover (mm)", self._opt_cover_spin)
        self._opt_default_fu_factor_spin = QDoubleSpinBox()
        self._opt_default_fu_factor_spin.setRange(1.01, 5.0)
        self._opt_default_fu_factor_spin.setSingleStep(0.05)
        materials_form.addRow("Default fu / fy factor", self._opt_default_fu_factor_spin)
        self._opt_corner_bar_catalog_edit = QLineEdit()
        self._opt_corner_bar_catalog_edit.setPlaceholderText(
            "comma-separated bar sizes, ascending"
        )
        materials_form.addRow("Corner bar size catalog", self._opt_corner_bar_catalog_edit)

        self._opt_rebar_fu_table = QTableWidget(0, 2)
        self._opt_rebar_fu_table.setHorizontalHeaderLabels(["fy (MPa)", "fu (MPa)"])
        self._configure_optimization_table(self._opt_rebar_fu_table)
        materials_form.addRow("Rebar fy to fu", self._opt_rebar_fu_table)
        materials_form.addRow(self._table_buttons(self._opt_rebar_fu_table))
        materials_row.addWidget(materials_box, 1)

        price_box = QGroupBox("Price")
        price_form = QFormLayout(price_box)
        self._opt_concrete_price_table = QTableWidget(0, 2)
        self._opt_concrete_price_table.setHorizontalHeaderLabels(
            ["f'c (MPa)", "Price / m3"]
        )
        self._configure_optimization_table(self._opt_concrete_price_table)
        price_form.addRow("Concrete prices", self._opt_concrete_price_table)
        price_form.addRow(self._table_buttons(self._opt_concrete_price_table))

        self._opt_default_rebar_price_spin = QDoubleSpinBox()
        self._opt_default_rebar_price_spin.setRange(0.0, 1e9)
        self._opt_default_rebar_price_spin.setDecimals(3)
        price_form.addRow(
            "Default rebar price / kg", self._opt_default_rebar_price_spin
        )
        self._opt_rebar_price_table = QTableWidget(0, 2)
        self._opt_rebar_price_table.setHorizontalHeaderLabels(
            ["Bar size (mm)", "Price / kg"]
        )
        self._configure_optimization_table(self._opt_rebar_price_table)
        price_form.addRow("Rebar price overrides", self._opt_rebar_price_table)
        price_form.addRow(self._table_buttons(self._opt_rebar_price_table))

        self._opt_concrete_density_spin = QDoubleSpinBox()
        self._opt_concrete_density_spin.setRange(1.0, 10000.0)
        price_form.addRow("Concrete density (kg/m3)", self._opt_concrete_density_spin)
        self._opt_steel_density_spin = QDoubleSpinBox()
        self._opt_steel_density_spin.setRange(1.0, 20000.0)
        price_form.addRow("Steel density (kg/m3)", self._opt_steel_density_spin)
        materials_row.addWidget(price_box, 1)
        materials_layout.addLayout(materials_row)
        materials_layout.addStretch()
        self._optimization_settings_tabs.addTab(materials_tab, "Materials and Price")

        controls_tab = QWidget()
        controls_layout = QVBoxLayout(controls_tab)
        controls_box = QGroupBox("Engineering Controls")
        controls_box_layout = QVBoxLayout(controls_box)
        controls_table = QTableWidget(5, 4)
        controls_table.setHorizontalHeaderLabels(
            ["Control", "Enabled", "Policy", "Penalty weight"]
        )
        controls_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        control_rows = (
            ("design_results", "Design Results"),
            ("column_pmm", "Column PMM"),
            ("joint_shear", "Joint Shear"),
            ("drift", "Drift"),
            ("torsion", "Torsion"),
        )
        self._opt_control_settings_widgets: dict[str, dict[str, Any]] = {}
        for row, (name, label) in enumerate(control_rows):
            controls_table.setItem(row, 0, QTableWidgetItem(label))
            enabled_check = QCheckBox()
            policy_combo = QComboBox()
            policy_combo.addItem("Hard", "hard")
            policy_combo.addItem("Soft", "soft")
            penalty_spin = QDoubleSpinBox()
            penalty_spin.setRange(0.01, 1000.0)
            penalty_spin.setDecimals(2)
            penalty_spin.setSingleStep(0.5)
            controls_table.setCellWidget(row, 1, enabled_check)
            controls_table.setCellWidget(row, 2, policy_combo)
            controls_table.setCellWidget(row, 3, penalty_spin)
            self._opt_control_settings_widgets[name] = {
                "enabled": enabled_check,
                "policy": policy_combo,
                "penalty_weight": penalty_spin,
            }
        controls_table.resizeColumnsToContents()
        controls_box_layout.addWidget(controls_table)

        self._opt_design_results_enabled_check = self._opt_control_settings_widgets[
            "design_results"
        ]["enabled"]
        self._opt_pmm_enabled_check = self._opt_control_settings_widgets["column_pmm"][
            "enabled"
        ]
        self._opt_pmm_limit_spin = QDoubleSpinBox()
        self._opt_pmm_limit_spin.setRange(0.1, 5.0)
        self._opt_torsion_enabled_check = self._opt_control_settings_widgets["torsion"][
            "enabled"
        ]
        self._opt_torsion_severe_limit_spin = QDoubleSpinBox()
        self._opt_torsion_severe_limit_spin.setRange(0.1, 5.0)
        self._opt_torsion_severe_limit_spin.setToolTip(
            "Ratio above which the torsion penalty grows even faster"
        )
        self._opt_torsion_penalty_factor_spin = QDoubleSpinBox()
        self._opt_torsion_penalty_factor_spin.setRange(1.0, 50.0)
        self._opt_torsion_severe_penalty_factor_spin = QDoubleSpinBox()
        self._opt_torsion_severe_penalty_factor_spin.setRange(1.0, 100.0)
        self._opt_torsion_penalty_weight_spin = self._opt_control_settings_widgets[
            "torsion"
        ]["penalty_weight"]
        self._opt_drift_enabled_check = self._opt_control_settings_widgets["drift"]["enabled"]
        self._opt_drift_torsion_limit_spin = QDoubleSpinBox()
        self._opt_drift_torsion_limit_spin.setRange(0.1, 5.0)
        self._opt_drift_torsion_limit_spin.setToolTip(
            "Torsion ratio above which Max Drift is used instead of Avg Drift"
        )
        self._opt_drift_analysis_mode_combo = QComboBox()
        self._opt_drift_analysis_mode_combo.addItem("Use model setting", "model")
        self._opt_drift_analysis_mode_combo.addItem("Static analysis", "static")
        self._opt_drift_analysis_mode_combo.addItem("Dynamic analysis", "dynamic")
        self._opt_joint_shear_enabled_check = self._opt_control_settings_widgets["joint_shear"][
            "enabled"
        ]
        self._opt_joint_shear_limit_spin = QDoubleSpinBox()
        self._opt_joint_shear_limit_spin.setRange(0.1, 5.0)

        limits_box = QGroupBox("Control Limits and Parameters")
        limits_form = QFormLayout(limits_box)
        limits_form.addRow("Column PMM limit", self._opt_pmm_limit_spin)
        limits_form.addRow("Torsion severe limit", self._opt_torsion_severe_limit_spin)
        limits_form.addRow("Torsion penalty factor", self._opt_torsion_penalty_factor_spin)
        limits_form.addRow(
            "Torsion severe penalty factor",
            self._opt_torsion_severe_penalty_factor_spin,
        )
        limits_form.addRow("Drift / torsion limit", self._opt_drift_torsion_limit_spin)
        limits_form.addRow("Drift analysis mode", self._opt_drift_analysis_mode_combo)
        limits_form.addRow("Joint shear limit", self._opt_joint_shear_limit_spin)

        controls_row = QHBoxLayout()
        controls_row.addWidget(controls_box, 1)
        controls_row.addWidget(limits_box, 1)
        controls_layout.addLayout(controls_row)

        geometry_box = QGroupBox("Geometric Constraints")
        geometry_layout = QVBoxLayout(geometry_box)
        self._opt_beam_within_column_check = QCheckBox(
            "Beam must fit within connected column faces"
        )
        geometry_layout.addWidget(self._opt_beam_within_column_check)
        self._opt_stacked_column_check = QCheckBox(
            "Column must not be weaker than the column below it"
        )
        geometry_layout.addWidget(self._opt_stacked_column_check)
        self._opt_stacked_checks_list = QListWidget()
        self._opt_stacked_checks_list.setMaximumHeight(140)
        geometry_layout.addWidget(QLabel("Stacked column checks"))
        geometry_layout.addWidget(self._opt_stacked_checks_list)
        self._opt_rebar_slop_check = QCheckBox("Allow 10mm rebar-slop tolerance")
        geometry_layout.addWidget(self._opt_rebar_slop_check)
        self._opt_use_next_corner_bar_check = QCheckBox(
            "Corner bar one size larger than longitudinal bar"
        )
        geometry_layout.addWidget(self._opt_use_next_corner_bar_check)
        controls_layout.addWidget(geometry_box)
        controls_layout.addStretch()
        self._optimization_settings_tabs.addTab(controls_tab, "Controls and Constraints")
        layout.addStretch()
        tab.setWidget(content)
        return tab

    @staticmethod
    def _configure_optimization_table(table: QTableWidget) -> None:
        table.setMinimumHeight(130)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

    @staticmethod
    def _table_buttons(table: QTableWidget) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        add_button = QPushButton("Add")
        add_button.clicked.connect(lambda: table.setRowCount(table.rowCount() + 1))
        remove_button = QPushButton("Remove Selected")
        remove_button.clicked.connect(lambda: _remove_selected_rows(table))
        layout.addWidget(add_button)
        layout.addWidget(remove_button)
        layout.addStretch(1)
        return widget

    def _on_opt_algorithm_changed(self) -> None:
        self._opt_dgbm_box.setVisible(self._opt_algorithm_combo.currentData() == "DGBM")

    def _build_report_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        options = QGroupBox("Report Defaults")
        form = QFormLayout(options)
        self._workers_spin = QSpinBox()
        self._workers_spin.setRange(1, 16)
        self._workers_spin.setToolTip("Parallel workers are used only for image rendering")
        form.addRow("Image workers:", self._workers_spin)

        self._toc_check = QCheckBox("Include table of contents")
        form.addRow("", self._toc_check)
        self._fallback_check = QCheckBox("Read from ETABS when saved results are missing")
        form.addRow("", self._fallback_check)
        layout.addWidget(options)

        company_group = QGroupBox("Company Information")
        company_layout = QVBoxLayout(company_group)
        language_grid = QGridLayout()
        language_grid.addWidget(QLabel("Field"), 0, 0)
        language_grid.addWidget(QLabel("English"), 0, 1)
        language_grid.addWidget(QLabel("Persian"), 0, 2)
        self._company_name_en_edit = QLineEdit()
        self._company_name_fa_edit = QLineEdit()
        language_grid.addWidget(QLabel("Company name"), 1, 0)
        language_grid.addWidget(self._company_name_en_edit, 1, 1)
        language_grid.addWidget(self._company_name_fa_edit, 1, 2)

        self._engineer_en_edit = QLineEdit()
        self._engineer_fa_edit = QLineEdit()
        language_grid.addWidget(QLabel("Engineer"), 2, 0)
        language_grid.addWidget(self._engineer_en_edit, 2, 1)
        language_grid.addWidget(self._engineer_fa_edit, 2, 2)
        language_grid.setColumnStretch(1, 1)
        language_grid.setColumnStretch(2, 1)
        company_layout.addLayout(language_grid)

        logo_row = QHBoxLayout()
        self._company_logo_edit = QLineEdit()
        self._company_logo_edit.setReadOnly(True)
        logo_browse_button = QPushButton("Browse…")
        logo_browse_button.clicked.connect(self._browse_company_logo)
        logo_row.addWidget(self._company_logo_edit, 1)
        logo_row.addWidget(logo_browse_button)
        company_layout.addLayout(logo_row)
        logo_label = QLabel("Company logo:")
        logo_label.setBuddy(self._company_logo_edit)
        logo_row.insertWidget(0, logo_label)

        # Backward-compatible aliases used by older tests/callers.
        self._company_name_edit = self._company_name_en_edit
        self._engineer_edit = self._engineer_en_edit
        layout.addWidget(company_group)

        custom_fields_group = QGroupBox("Custom Project Fields")
        custom_fields_layout = QVBoxLayout(custom_fields_group)
        custom_fields_layout.addWidget(
            QLabel("Extra fields shown in the report's Project Information table.")
        )
        self._custom_fields_table = QTableWidget(0, 3)
        self._custom_fields_table.setHorizontalHeaderLabels(["Field", "English", "Persian"])
        self._custom_fields_table.setAlternatingRowColors(True)
        self._custom_fields_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._custom_fields_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        custom_header = self._custom_fields_table.horizontalHeader()
        custom_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        custom_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        custom_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._custom_fields_table.setItemDelegateForColumn(
            2, RtlTextDelegate(self._custom_fields_table)
        )
        custom_fields_layout.addWidget(self._custom_fields_table)
        custom_fields_buttons = QHBoxLayout()
        add_field_button = QPushButton("Add…")
        add_field_button.clicked.connect(self._add_custom_field)
        remove_field_button = QPushButton("Remove Selected")
        remove_field_button.clicked.connect(self._remove_custom_field)
        custom_fields_buttons.addWidget(add_field_button)
        custom_fields_buttons.addWidget(remove_field_button)
        custom_fields_buttons.addStretch()
        custom_fields_layout.addLayout(custom_fields_buttons)
        layout.addWidget(custom_fields_group)

        layout.addWidget(QLabel("Drag rows to set report order. Double-click titles to edit."))
        self._sections = QTreeWidget()
        self._sections.setColumnCount(4)
        self._sections.setHeaderLabels(
            ["Include", "English title", "Persian title", "Read from ETABS"]
        )
        self._sections.setRootIsDecorated(False)
        self._sections.setAlternatingRowColors(True)
        self._sections.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._sections.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._sections.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._sections.setItemDelegateForColumn(2, RtlTextDelegate(self._sections))
        header = self._sections.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self._sections, 1)

        self._restore_button = QPushButton("Restore Report Defaults")
        self._restore_button.clicked.connect(self._restore_report_defaults)
        layout.addWidget(self._restore_button)
        return tab

    def _load(self) -> None:
        self._set_combo_data(self._appearance_combo, bool(self._settings.get("dark_theme", False)))
        self._set_combo_data(self._language_combo, self._settings.get("language", "en"))
        self._set_combo_data(
            self._busy_dialog_combo,
            bool(self._settings.get("show_busy_dialog", False)),
        )
        self._excel_header_check.setChecked(
            bool(self._settings.get("excel_header_enabled", False))
        )
        self._excel_header_image_edit.setText(
            str(self._settings.get("excel_header_image_path", "") or "")
        )
        report = self._settings.get("report") or default_report_preferences()
        drawing = self._settings.get("drawing") or default_drawing_preferences()
        self._load_report(copy.deepcopy(report))
        self._load_drawing(
            copy.deepcopy(drawing)
        )
        self._load_optimization(load_optimization_settings())

    def _load_drawing(self, drawing: dict) -> None:
        self._slab_rebar_sets = copy.deepcopy(drawing.get("slab_rebar_sets", []))
        self._active_slab_rebar_set = str(drawing.get("active_slab_rebar_set", ""))
        self._refresh_slab_rebar_sets(self._active_slab_rebar_set)

    def _refresh_slab_rebar_sets(self, selected_name: str = "") -> None:
        self._slab_rebar_sets_list.clear()
        selected_row = -1
        for row, drawing_set in enumerate(self._slab_rebar_sets):
            name = str(drawing_set.get("name", ""))
            self._slab_rebar_sets_list.addItem(name)
            if name == selected_name:
                selected_row = row
        if self._slab_rebar_sets:
            self._slab_rebar_sets_list.setCurrentRow(max(selected_row, 0))

    def _selected_slab_rebar_set_row(self) -> int:
        return self._slab_rebar_sets_list.currentRow()

    def _has_slab_rebar_set_name(self, name: str, exclude_row: int = -1) -> bool:
        key = name.casefold()
        return any(
            row != exclude_row and str(drawing_set.get("name", "")).casefold() == key
            for row, drawing_set in enumerate(self._slab_rebar_sets)
        )

    def _add_slab_rebar_set(self) -> None:
        from civiltools.gui.dialogs.slab_rebar_set_dialog import SlabRebarSetDialog

        dialog = SlabRebarSetDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        drawing_set = dialog.drawing_set()
        if self._has_slab_rebar_set_name(drawing_set["name"]):
            QMessageBox.warning(self, "Duplicate Set", "A drawing set with this name exists.")
            return
        self._slab_rebar_sets.append(drawing_set)
        self._refresh_slab_rebar_sets(drawing_set["name"])

    def _edit_slab_rebar_set(self, *_args) -> None:
        row = self._selected_slab_rebar_set_row()
        if row < 0:
            return
        from civiltools.gui.dialogs.slab_rebar_set_dialog import SlabRebarSetDialog

        dialog = SlabRebarSetDialog(self._slab_rebar_sets[row], self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        drawing_set = dialog.drawing_set()
        if self._has_slab_rebar_set_name(drawing_set["name"], exclude_row=row):
            QMessageBox.warning(self, "Duplicate Set", "A drawing set with this name exists.")
            return
        old_name = self._slab_rebar_sets[row]["name"]
        self._slab_rebar_sets[row] = drawing_set
        if self._active_slab_rebar_set == old_name:
            self._active_slab_rebar_set = drawing_set["name"]
        self._refresh_slab_rebar_sets(drawing_set["name"])

    def _delete_slab_rebar_set(self) -> None:
        row = self._selected_slab_rebar_set_row()
        if row < 0:
            return
        name = self._slab_rebar_sets[row]["name"]
        answer = QMessageBox.question(
            self,
            "Delete Drawing Set",
            f'Delete the drawing set "{name}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        del self._slab_rebar_sets[row]
        if self._active_slab_rebar_set == name:
            self._active_slab_rebar_set = (
                self._slab_rebar_sets[0]["name"] if self._slab_rebar_sets else ""
            )
        self._refresh_slab_rebar_sets(self._active_slab_rebar_set)

    def _drawing_values(self) -> dict:
        names = {drawing_set["name"] for drawing_set in self._slab_rebar_sets}
        active = self._active_slab_rebar_set
        if active not in names:
            active = self._slab_rebar_sets[0]["name"] if self._slab_rebar_sets else ""
        return {
            "active_slab_rebar_set": active,
            "slab_rebar_sets": copy.deepcopy(self._slab_rebar_sets),
        }

    def _load_optimization(self, settings: dict) -> None:
        algorithm = settings["algorithm"]
        index = self._opt_algorithm_combo.findData(str(algorithm.get("algorithm", "DGBM")))
        self._opt_algorithm_combo.setCurrentIndex(max(index, 0))
        self._opt_population_spin.setValue(int(algorithm.get("population_size", 6)))
        self._opt_max_iterations_spin.setValue(int(algorithm.get("max_iterations", 8)))
        seed = algorithm.get("seed")
        self._opt_seed_check.setChecked(seed is not None)
        self._opt_seed_spin.setValue(int(seed) if seed is not None else 42)
        patience = algorithm.get("patience")
        self._opt_patience_check.setChecked(patience is not None)
        self._opt_patience_spin.setValue(int(patience) if patience is not None else 2)
        self._opt_evaluate_current_model_check.setChecked(
            bool(algorithm.get("evaluate_current_model", True))
        )
        self._opt_dgbm_warmup_spin.setValue(int(algorithm.get("dgbm_warmup_iterations", 0)))
        self._opt_dgbm_min_samples_spin.setValue(int(algorithm.get("dgbm_minimum_samples", 6)))
        self._opt_dgbm_retrain_interval_spin.setValue(
            int(algorithm.get("dgbm_retrain_interval", 4))
        )
        self._opt_dgbm_exploration_rate_spin.setValue(
            float(algorithm.get("dgbm_exploration_rate", 0.05))
        )
        self._opt_dgbm_promising_margin_spin.setValue(
            float(algorithm.get("dgbm_promising_margin", 0.25))
        )
        self._opt_dgbm_min_real_evals_spin.setValue(
            int(algorithm.get("dgbm_minimum_real_evaluations_per_iteration", 1))
        )
        self._opt_dgbm_n_estimators_spin.setValue(
            int(algorithm.get("dgbm_n_estimators", 100))
        )
        self._on_opt_algorithm_changed()

        catalog = settings["catalog"]
        for key, widgets in self._opt_step_widgets.items():
            entry = catalog.get(key, {})
            widgets["enabled"].setChecked(bool(entry.get("enabled", True)))
            widgets["step"].setValue(_format_dimension_step_cm(float(entry.get("step", 50.0))))
            widgets["levels"].setValue(int(entry.get("levels", 1)))
        self._opt_bar_levels_spin.setValue(
            int(catalog.get("longitudinal_bar_size", {}).get("levels", 1))
        )
        self._opt_bar_catalog_edit.setText(
            ", ".join(
                str(value)
                for value in catalog.get("longitudinal_bar_size", {}).get("catalog", [])
            )
        )
        self._opt_concrete_fc_check.setChecked(
            bool(catalog.get("concrete_fc", {}).get("enabled", False))
        )
        self._opt_concrete_fc_catalog_edit.setText(
            ", ".join(
                str(value) for value in catalog.get("concrete_fc", {}).get("catalog", [])
            )
        )
        self._opt_rebar_fy_check.setChecked(bool(catalog.get("rebar_fy", {}).get("enabled", False)))
        self._opt_rebar_fy_catalog_edit.setText(
            ", ".join(str(value) for value in catalog.get("rebar_fy", {}).get("catalog", []))
        )

        detailing = settings["detailing"]
        self._opt_tie_material_edit.setText(str(detailing.get("tie_material", "")))
        self._opt_tie_size_spin.setValue(int(detailing.get("tie_size", 10)))
        self._opt_tie_spacing_spin.setValue(float(detailing.get("tie_spacing", 100.0)))
        self._opt_cover_spin.setValue(float(detailing.get("cover", 40.0)))
        self._opt_default_fu_factor_spin.setValue(
            float(detailing.get("default_fu_factor", 1.25))
        )
        self._opt_corner_bar_catalog_edit.setText(
            ", ".join(str(value) for value in detailing.get("corner_bar_size_catalog", []))
        )
        _set_table_rows(
            self._opt_rebar_fu_table,
            list(detailing.get("rebar_fu_by_fy", {}).items()),
        )

        cost = settings["cost"]
        _set_table_rows(
            self._opt_concrete_price_table,
            list(cost.get("concrete_prices", {}).items()),
        )
        self._opt_default_rebar_price_spin.setValue(
            float(cost.get("default_rebar_price", 0.0))
        )
        _set_table_rows(
            self._opt_rebar_price_table,
            list(cost.get("rebar_prices", {}).items()),
        )
        self._opt_concrete_density_spin.setValue(float(cost.get("concrete_density", 2400.0)))
        self._opt_steel_density_spin.setValue(float(cost.get("steel_density", 7850.0)))

        controls = settings["controls"]
        control_defaults = {
            "design_results": (True, "hard", 1.0),
            "column_pmm": (True, "hard", 1.0),
            "joint_shear": (True, "hard", 1.0),
            "drift": (True, "hard", 1.0),
            "torsion": (True, "soft", 2.0),
        }
        for name, (default_enabled, default_policy, default_weight) in control_defaults.items():
            widgets = self._opt_control_settings_widgets[name]
            widgets["enabled"].setChecked(
                bool(controls.get(f"{name}_enabled", default_enabled))
            )
            policy_index = widgets["policy"].findData(
                str(controls.get(f"{name}_policy", default_policy))
            )
            widgets["policy"].setCurrentIndex(max(policy_index, 0))
            widgets["penalty_weight"].setValue(
                float(controls.get(f"{name}_penalty_weight", default_weight))
            )
        self._opt_pmm_enabled_check.setChecked(bool(controls.get("column_pmm_enabled", True)))
        self._opt_pmm_limit_spin.setValue(float(controls.get("column_pmm_limit", 1.0)))
        self._opt_torsion_enabled_check.setChecked(bool(controls.get("torsion_enabled", True)))
        self._opt_torsion_severe_limit_spin.setValue(
            float(controls.get("torsion_severe_limit", 1.4))
        )
        self._opt_torsion_penalty_factor_spin.setValue(
            float(controls.get("torsion_penalty_factor", 3.0))
        )
        self._opt_torsion_severe_penalty_factor_spin.setValue(
            float(controls.get("torsion_severe_penalty_factor", 10.0))
        )
        self._opt_torsion_penalty_weight_spin.setValue(
            float(controls.get("torsion_penalty_weight", 2.0))
        )
        self._opt_drift_enabled_check.setChecked(bool(controls.get("drift_enabled", True)))
        self._opt_drift_torsion_limit_spin.setValue(
            float(controls.get("drift_torsion_limit", 1.2))
        )
        index = self._opt_drift_analysis_mode_combo.findData(
            str(controls.get("drift_analysis_mode", "model"))
        )
        self._opt_drift_analysis_mode_combo.setCurrentIndex(max(index, 0))
        self._opt_joint_shear_enabled_check.setChecked(
            bool(controls.get("joint_shear_enabled", True))
        )
        self._opt_joint_shear_limit_spin.setValue(
            float(controls.get("joint_shear_limit", 1.0))
        )

        geometric = settings["geometric"]
        self._opt_beam_within_column_check.setChecked(
            bool(geometric.get("beam_within_column_enabled", False))
        )
        self._opt_stacked_column_check.setChecked(
            bool(geometric.get("stacked_column_enabled", False))
        )
        _fill_checked_list(
            self._opt_stacked_checks_list,
            list(STACKED_COLUMN_CHECK_CHOICES),
            set(geometric.get("stacked_column_checks", STACKED_COLUMN_CHECK_CHOICES)),
        )
        self._opt_rebar_slop_check.setChecked(bool(geometric.get("rebar_slop_enabled", False)))
        self._opt_use_next_corner_bar_check.setChecked(
            bool(geometric.get("use_next_corner_bar_size", False))
        )

    def _load_report(self, report: dict) -> None:
        self._workers_spin.setValue(report.get("workers", 4))
        self._toc_check.setChecked(report.get("include_table_of_contents", True))
        self._fallback_check.setChecked(report.get("fallback_to_etabs_if_missing", True))
        company_name_legacy = str(report.get("company_name", "") or "")
        self._company_name_en_edit.setText(report.get("company_name_en", "") or company_name_legacy)
        self._company_name_fa_edit.setText(report.get("company_name_fa", "") or company_name_legacy)
        self._company_logo_edit.setText(report.get("company_logo_path", ""))
        engineer_legacy = str(report.get("engineer", "") or "")
        self._engineer_en_edit.setText(report.get("engineer_en", "") or engineer_legacy)
        self._engineer_fa_edit.setText(report.get("engineer_fa", "") or engineer_legacy)
        self._custom_fields_table.setRowCount(0)
        for index, raw_field in enumerate(report.get("custom_project_fields", [])):
            field = _normalize_custom_field_entry(raw_field, index)
            if not field:
                continue
            self._append_custom_field_row(field)
        self._sections.clear()
        for section in report.get("sections", []):
            item = QTreeWidgetItem(
                ["", section["title_en"], section["title_fa"], ""]
            )
            item.setData(1, Qt.ItemDataRole.UserRole, section["key"])
            item.setFlags(
                item.flags()
                | Qt.ItemFlag.ItemIsEditable
                | Qt.ItemFlag.ItemIsDragEnabled
                | Qt.ItemFlag.ItemIsDropEnabled
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            item.setCheckState(
                0,
                Qt.CheckState.Checked if section["included"] else Qt.CheckState.Unchecked,
            )
            item.setCheckState(
                3,
                Qt.CheckState.Checked
                if section["read_from_etabs"]
                else Qt.CheckState.Unchecked,
            )
            item.setTextAlignment(2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._sections.addTopLevelItem(item)

    @staticmethod
    def _set_combo_data(combo: QComboBox, value) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _browse_company_logo(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Company Logo",
            self._company_logo_edit.text() or "",
            "Image Files (*.png *.jpg *.jpeg *.bmp)",
        )
        if selected:
            self._company_logo_edit.setText(selected)

    def _browse_excel_header_image(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Excel Header Image",
            self._excel_header_image_edit.text() or "",
            "Image Files (*.png *.jpg *.jpeg *.bmp)",
        )
        if selected:
            self._excel_header_image_edit.setText(selected)

    def _add_custom_field(self) -> None:
        title_en, ok = QInputDialog.getText(self, "Add Custom Field", "English label:")
        if not ok:
            return
        title_fa, ok = QInputDialog.getText(self, "Add Custom Field", "Persian label:")
        if not ok:
            return

        title_en = title_en.strip()
        title_fa = title_fa.strip()
        if not title_en and not title_fa:
            return
        if not title_en:
            title_en = title_fa
        if not title_fa:
            title_fa = title_en

        field = {
            "key": title_en,
            "title_en": title_en,
            "title_fa": title_fa,
        }
        existing_keys = {
            self._custom_fields_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            for row in range(self._custom_fields_table.rowCount())
            if self._custom_fields_table.item(row, 0) is not None
        }
        if field["key"] in existing_keys:
            QMessageBox.warning(self, "Duplicate Field", "This field label already exists.")
            return
        self._append_custom_field_row(field)

    def _append_custom_field_row(self, field: dict[str, str]) -> None:
        row = self._custom_fields_table.rowCount()
        self._custom_fields_table.insertRow(row)
        key_item = QTableWidgetItem(field["key"])
        key_item.setData(Qt.ItemDataRole.UserRole, field["key"])
        self._custom_fields_table.setItem(row, 0, key_item)
        self._custom_fields_table.setItem(row, 1, QTableWidgetItem(field["title_en"]))
        self._custom_fields_table.setItem(row, 2, QTableWidgetItem(field["title_fa"]))

    def _remove_custom_field(self) -> None:
        rows = sorted(
            {index.row() for index in self._custom_fields_table.selectionModel().selectedRows()},
            reverse=True,
        )
        for row in rows:
            self._custom_fields_table.removeRow(row)

    def _report_values(self) -> dict | None:
        sections = []
        for index in range(self._sections.topLevelItemCount()):
            item = self._sections.topLevelItem(index)
            title_en = item.text(1).strip()
            title_fa = item.text(2).strip()
            if not title_en or not title_fa:
                QMessageBox.warning(
                    self,
                    "Invalid Section Title",
                    "English and Persian section titles cannot be empty.",
                )
                return None
            sections.append(
                {
                    "key": item.data(1, Qt.ItemDataRole.UserRole),
                    "title_en": title_en,
                    "title_fa": title_fa,
                    "included": item.checkState(0) == Qt.CheckState.Checked,
                    "read_from_etabs": item.checkState(3) == Qt.CheckState.Checked,
                }
            )
        custom_project_fields: list[dict[str, str]] = []
        seen_custom_keys: set[str] = set()
        for index in range(self._custom_fields_table.rowCount()):
            key_item = self._custom_fields_table.item(index, 0)
            title_en_item = self._custom_fields_table.item(index, 1)
            title_fa_item = self._custom_fields_table.item(index, 2)
            field = _normalize_custom_field_entry(
                {
                    "key": key_item.data(Qt.ItemDataRole.UserRole) if key_item else "",
                    "title_en": title_en_item.text() if title_en_item else "",
                    "title_fa": title_fa_item.text() if title_fa_item else "",
                },
                index,
            )
            if field is None or field["key"] in seen_custom_keys:
                continue
            seen_custom_keys.add(field["key"])
            custom_project_fields.append(field)

        return {
            "language": self._settings.get("report", {}).get("language", "en"),
            "workers": self._workers_spin.value(),
            "include_table_of_contents": self._toc_check.isChecked(),
            "fallback_to_etabs_if_missing": self._fallback_check.isChecked(),
            "company_name_en": self._company_name_en_edit.text().strip(),
            "company_name_fa": self._company_name_fa_edit.text().strip(),
            "company_name": (
                self._company_name_en_edit.text().strip()
                or self._company_name_fa_edit.text().strip()
            ),
            "company_logo_path": self._company_logo_edit.text().strip(),
            "engineer_en": self._engineer_en_edit.text().strip(),
            "engineer_fa": self._engineer_fa_edit.text().strip(),
            "engineer": (
                self._engineer_en_edit.text().strip()
                or self._engineer_fa_edit.text().strip()
            ),
            "custom_project_fields": custom_project_fields,
            "sections": sections,
        }

    def _apply(self) -> bool:
        excel_header_enabled = self._excel_header_check.isChecked()
        excel_header_image_path = self._excel_header_image_edit.text().strip()
        if excel_header_enabled:
            if not excel_header_image_path:
                QMessageBox.warning(
                    self,
                    "Excel Header Image",
                    "Choose an image file for the Excel sheet header, "
                    "or turn the option off.",
                )
                return False
            if not Path(excel_header_image_path).is_file():
                QMessageBox.warning(
                    self,
                    "Excel Header Image",
                    "The selected Excel header image does not exist:\n"
                    f"{excel_header_image_path}",
                )
                return False
        report = self._report_values()
        if report is None:
            return False
        self._settings.update(
            {
                "dark_theme": self._appearance_combo.currentData(),
                "language": self._language_combo.currentData(),
                "show_busy_dialog": bool(self._busy_dialog_combo.currentData()),
                "excel_header_enabled": excel_header_enabled,
                "excel_header_image_path": excel_header_image_path,
                "report": report,
                "drawing": self._drawing_values(),
            }
        )
        save_optimization_settings(self._optimization_values())
        return True

    def _optimization_values(self) -> dict:
        current = load_optimization_settings()
        current["algorithm"] = {
            "algorithm": self._opt_algorithm_combo.currentData(),
            "population_size": self._opt_population_spin.value(),
            "max_iterations": self._opt_max_iterations_spin.value(),
            "seed": self._opt_seed_spin.value() if self._opt_seed_check.isChecked() else None,
            "patience": (
                self._opt_patience_spin.value() if self._opt_patience_check.isChecked() else None
            ),
            "evaluate_current_model": self._opt_evaluate_current_model_check.isChecked(),
            "dgbm_warmup_iterations": self._opt_dgbm_warmup_spin.value(),
            "dgbm_minimum_samples": self._opt_dgbm_min_samples_spin.value(),
            "dgbm_retrain_interval": self._opt_dgbm_retrain_interval_spin.value(),
            "dgbm_exploration_rate": self._opt_dgbm_exploration_rate_spin.value(),
            "dgbm_promising_margin": self._opt_dgbm_promising_margin_spin.value(),
            "dgbm_minimum_real_evaluations_per_iteration": (
                self._opt_dgbm_min_real_evals_spin.value()
            ),
            "dgbm_n_estimators": self._opt_dgbm_n_estimators_spin.value(),
        }
        for key, widgets in self._opt_step_widgets.items():
            entry = current["catalog"].setdefault(key, {})
            entry["enabled"] = widgets["enabled"].isChecked()
            entry["step"] = float(widgets["step"].value()) * 10.0
            entry["levels"] = widgets["levels"].value()
        bar_entry = current["catalog"].setdefault("longitudinal_bar_size", {})
        bar_entry["levels"] = self._opt_bar_levels_spin.value()
        bar_entry.setdefault("enabled", True)
        bar_entry["catalog"] = _parse_catalog(self._opt_bar_catalog_edit.text())
        concrete_entry = current["catalog"].setdefault("concrete_fc", {})
        concrete_entry["enabled"] = self._opt_concrete_fc_check.isChecked()
        concrete_entry["catalog"] = _parse_catalog(
            self._opt_concrete_fc_catalog_edit.text()
        )
        rebar_entry = current["catalog"].setdefault("rebar_fy", {})
        rebar_entry["enabled"] = self._opt_rebar_fy_check.isChecked()
        rebar_entry["catalog"] = _parse_catalog(self._opt_rebar_fy_catalog_edit.text())

        current["detailing"] = {
            "tie_material": self._opt_tie_material_edit.text().strip(),
            "tie_size": self._opt_tie_size_spin.value(),
            "tie_spacing": self._opt_tie_spacing_spin.value(),
            "cover": self._opt_cover_spin.value(),
            "default_fu_factor": self._opt_default_fu_factor_spin.value(),
            "rebar_fu_by_fy": _table_rows_as_dict(self._opt_rebar_fu_table),
            "corner_bar_size_catalog": _parse_catalog(
                self._opt_corner_bar_catalog_edit.text()
            ),
        }
        current["cost"] = {
            "concrete_prices": _table_rows_as_dict(self._opt_concrete_price_table),
            "default_rebar_price": self._opt_default_rebar_price_spin.value(),
            "rebar_prices": _table_rows_as_dict(self._opt_rebar_price_table),
            "concrete_density": self._opt_concrete_density_spin.value(),
            "steel_density": self._opt_steel_density_spin.value(),
        }
        current.setdefault("controls", {}).update(
            {
                "design_results_enabled": self._opt_control_settings_widgets[
                    "design_results"
                ]["enabled"].isChecked(),
                "design_results_policy": self._opt_control_settings_widgets[
                    "design_results"
                ]["policy"].currentData(),
                "design_results_penalty_weight": self._opt_control_settings_widgets[
                    "design_results"
                ]["penalty_weight"].value(),
                "column_pmm_enabled": self._opt_pmm_enabled_check.isChecked(),
                "column_pmm_policy": self._opt_control_settings_widgets["column_pmm"][
                    "policy"
                ].currentData(),
                "column_pmm_penalty_weight": self._opt_control_settings_widgets[
                    "column_pmm"
                ]["penalty_weight"].value(),
                "column_pmm_limit": self._opt_pmm_limit_spin.value(),
                "torsion_enabled": self._opt_torsion_enabled_check.isChecked(),
                "torsion_policy": self._opt_control_settings_widgets["torsion"][
                    "policy"
                ].currentData(),
                "torsion_severe_limit": self._opt_torsion_severe_limit_spin.value(),
                "torsion_penalty_factor": self._opt_torsion_penalty_factor_spin.value(),
                "torsion_severe_penalty_factor": (
                    self._opt_torsion_severe_penalty_factor_spin.value()
                ),
                "torsion_penalty_weight": self._opt_torsion_penalty_weight_spin.value(),
                "drift_enabled": self._opt_drift_enabled_check.isChecked(),
                "drift_policy": self._opt_control_settings_widgets["drift"][
                    "policy"
                ].currentData(),
                "drift_penalty_weight": self._opt_control_settings_widgets["drift"][
                    "penalty_weight"
                ].value(),
                "drift_torsion_limit": self._opt_drift_torsion_limit_spin.value(),
                "drift_analysis_mode": self._opt_drift_analysis_mode_combo.currentData(),
                "joint_shear_enabled": self._opt_joint_shear_enabled_check.isChecked(),
                "joint_shear_policy": self._opt_control_settings_widgets["joint_shear"][
                    "policy"
                ].currentData(),
                "joint_shear_penalty_weight": self._opt_control_settings_widgets[
                    "joint_shear"
                ]["penalty_weight"].value(),
                "joint_shear_limit": self._opt_joint_shear_limit_spin.value(),
            }
        )
        current.setdefault("geometric", {}).update(
            {
                "beam_within_column_enabled": self._opt_beam_within_column_check.isChecked(),
                "stacked_column_enabled": self._opt_stacked_column_check.isChecked(),
                "stacked_column_checks": _checked_items(self._opt_stacked_checks_list),
                "rebar_slop_enabled": self._opt_rebar_slop_check.isChecked(),
                "use_next_corner_bar_size": self._opt_use_next_corner_bar_check.isChecked(),
            }
        )
        return current

    def _accept(self) -> None:
        if self._apply():
            self.accept()

    def _restore_report_defaults(self) -> None:
        self._load_report(default_report_preferences())

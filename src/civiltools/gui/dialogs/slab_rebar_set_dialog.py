"""Editor for named slab-rebar drawing parameter sets."""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from civiltools.config import SLAB_REBAR_BAR_SIZES, default_slab_rebar_drawing_values


class SlabRebarSetDialog(QDialog):
    """Create or edit one named slab-rebar drawing set."""

    def __init__(self, drawing_set: dict | None = None, parent=None):
        super().__init__(parent)
        self._initial = copy.deepcopy(drawing_set or {})
        self._values = {
            **default_slab_rebar_drawing_values(),
            **copy.deepcopy(self._initial.get("values", {})),
        }
        self.setWindowTitle("Slab Rebar Drawing Set")
        self.setMinimumSize(720, 620)
        self._build_ui()
        self._load_values()

    @staticmethod
    def _double_spin(
        minimum: float, maximum: float, suffix: str = ""
    ) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSuffix(suffix)
        return spin

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        name_form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Mahanit")
        name_form.addRow("Set name:", self.name_edit)
        layout.addLayout(name_form)

        tabs = QTabWidget()
        tabs.addTab(self._build_section_tab(), "Section")
        tabs.addTab(self._build_optimizer_tab(), "Optimizer")
        tabs.addTab(self._build_bars_hooks_tab(), "Bars && Hooks")
        tabs.addTab(self._build_output_tab(), "Output")
        layout.addWidget(tabs, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _build_section_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        scope_group = QGroupBox("Drawing Scope")
        scope_form = QFormLayout(scope_group)
        layer_row = QHBoxLayout()
        self.layer_checks = {}
        for layer in ("A", "B", "Other"):
            check = QCheckBox(f"Layer {layer}")
            self.layer_checks[layer] = check
            layer_row.addWidget(check)
        layer_row.addStretch()
        layer_widget = QWidget()
        layer_widget.setLayout(layer_row)
        scope_form.addRow("Layers:", layer_widget)

        self.separate_layers_check = QCheckBox("Create one plan per layer")
        scope_form.addRow("", self.separate_layers_check)
        face_row = QHBoxLayout()
        self.top_check = QCheckBox("Top rebar")
        self.bottom_check = QCheckBox("Bottom rebar")
        face_row.addWidget(self.top_check)
        face_row.addWidget(self.bottom_check)
        face_row.addStretch()
        face_widget = QWidget()
        face_widget.setLayout(face_row)
        scope_form.addRow("Locations:", face_widget)
        layout.addWidget(scope_group)

        section_group = QGroupBox("Section && Minimum Reinforcement")
        section_form = QFormLayout(section_group)
        self.apply_min_check = QCheckBox("Apply Mabhas 9 minimum reinforcement check")
        section_form.addRow("", self.apply_min_check)
        self.min_fc_spin = self._double_spin(10, 80, " MPa")
        self.min_fy_spin = self._double_spin(200, 600, " MPa")
        self.min_bw_spin = self._double_spin(1, 200, " cm")
        self.min_d_spin = self._double_spin(1, 200, " cm")
        self.cover_spin = self._double_spin(0, 200, " mm")
        section_form.addRow("Concrete f'c:", self.min_fc_spin)
        section_form.addRow("Rebar fy:", self.min_fy_spin)
        section_form.addRow("Web width bw:", self.min_bw_spin)
        section_form.addRow("Effective depth d:", self.min_d_spin)
        section_form.addRow("Cover:", self.cover_spin)
        layout.addWidget(section_group)
        layout.addStretch()
        return tab

    def _build_optimizer_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        group = QGroupBox("Optimizer Parameters")
        form = QFormLayout(group)
        self.continuous_top_spin = self._double_spin(0, 100000, " mm²")
        self.continuous_bottom_spin = self._double_spin(0, 100000, " mm²")
        self.region_threshold_spin = self._double_spin(0, 100000, " mm²")
        self.min_area_threshold_spin = self._double_spin(0, 100000, " mm²")
        self.extend_length_spin = self._double_spin(0, 10000, " mm")
        self.min_bar_length_spin = self._double_spin(0, 10000, " mm")
        form.addRow("Continuous rebar top:", self.continuous_top_spin)
        form.addRow("Continuous rebar bottom:", self.continuous_bottom_spin)
        form.addRow("Region threshold:", self.region_threshold_spin)
        form.addRow("Minimum area threshold:", self.min_area_threshold_spin)
        form.addRow("Extend length:", self.extend_length_spin)
        form.addRow("Minimum bar length:", self.min_bar_length_spin)
        layout.addWidget(group)
        layout.addStretch()
        return tab

    def _build_bars_hooks_tab(self) -> QWidget:
        tab = QWidget()
        columns = QHBoxLayout(tab)

        bars_group = QGroupBox("Bar Sizes && Priority")
        bars_layout = QVBoxLayout(bars_group)
        bars_layout.addWidget(QLabel("Check allowed sizes. Top rows have higher priority."))
        self.bar_list = QListWidget()
        self.bar_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        bars_layout.addWidget(self.bar_list)
        move_row = QHBoxLayout()
        up_button = QPushButton("Move Up")
        up_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowUp))
        up_button.clicked.connect(lambda: self._move_bar(-1))
        down_button = QPushButton("Move Down")
        down_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowDown))
        down_button.clicked.connect(lambda: self._move_bar(1))
        move_row.addWidget(up_button)
        move_row.addWidget(down_button)
        bars_layout.addLayout(move_row)
        self.single_size_check = QCheckBox("Single size per region")
        bars_layout.addWidget(self.single_size_check)
        bars_form = QFormLayout()
        self.max_bars_spin = QSpinBox()
        self.max_bars_spin.setRange(1, 10)
        bars_form.addRow("Max bars per region:", self.max_bars_spin)
        bars_layout.addLayout(bars_form)
        columns.addWidget(bars_group, 1)

        hooks_group = QGroupBox("90° Hooks && Detailing")
        hooks_layout = QVBoxLayout(hooks_group)
        self.auto_hook_check = QCheckBox("Auto hooks at slab edges and openings")
        hooks_layout.addWidget(self.auto_hook_check)
        self.automatic_hook_length_check = QCheckBox(
            "Hook length = 12 × maximum bar diameter"
        )
        self.automatic_hook_length_check.toggled.connect(
            lambda checked: self.hook_length_spin.setEnabled(not checked)
        )
        hooks_layout.addWidget(self.automatic_hook_length_check)
        hooks_form = QFormLayout()
        self.hook_length_spin = self._double_spin(0, 1000, " mm")
        self.support_zone_spin = self._double_spin(0, 5000, " mm")
        hooks_form.addRow("Manual hook length:", self.hook_length_spin)
        hooks_form.addRow("Support zone:", self.support_zone_spin)
        hooks_layout.addLayout(hooks_form)
        hooks_layout.addStretch()
        columns.addWidget(hooks_group, 1)
        return tab

    def _build_output_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        group = QGroupBox("Generated Files")
        group_layout = QVBoxLayout(group)
        self.write_dxf_check = QCheckBox("Write DXF plan(s)")
        self.write_summary_check = QCheckBox("Write station summary table (Excel)")
        self.open_output_check = QCheckBox("Open generated files when finished")
        group_layout.addWidget(self.write_dxf_check)
        group_layout.addWidget(self.write_summary_check)
        group_layout.addWidget(self.open_output_check)
        layout.addWidget(group)
        layout.addStretch()
        return tab

    def _load_values(self) -> None:
        values = self._values
        self.name_edit.setText(str(self._initial.get("name", "")))
        selected_layers = set(values["layers"])
        for layer, check in self.layer_checks.items():
            check.setChecked(layer in selected_layers)
        self.separate_layers_check.setChecked(values["separate_layers"])
        self.top_check.setChecked(values["top"])
        self.bottom_check.setChecked(values["bottom"])
        self.apply_min_check.setChecked(values["apply_min_reinforcement"])
        self.min_fc_spin.setValue(values["min_fc"])
        self.min_fy_spin.setValue(values["min_fy"])
        self.min_bw_spin.setValue(values["min_bw"])
        self.min_d_spin.setValue(values["min_d"])
        self.cover_spin.setValue(values["cover"])
        self.continuous_top_spin.setValue(values["continuous_top"])
        self.continuous_bottom_spin.setValue(values["continuous_bottom"])
        self.region_threshold_spin.setValue(values["region_threshold"])
        self.min_area_threshold_spin.setValue(values["min_area_threshold"])
        self.extend_length_spin.setValue(values["extend_length"])
        self.min_bar_length_spin.setValue(values["min_bar_length"])
        self._populate_bars(values["bar_priority"], values["allowed_bar_sizes"])
        self.single_size_check.setChecked(values["single_size_only"])
        self.max_bars_spin.setValue(values["max_bars_per_region"])
        self.auto_hook_check.setChecked(values["auto_hook_at_boundary"])
        self.automatic_hook_length_check.setChecked(values["automatic_hook_length"])
        self.hook_length_spin.setValue(values["hook_length"])
        self.hook_length_spin.setEnabled(not values["automatic_hook_length"])
        self.support_zone_spin.setValue(values["support_zone"])
        self.write_dxf_check.setChecked(values["write_dxf"])
        self.write_summary_check.setChecked(values["write_summary"])
        self.open_output_check.setChecked(values["open_output"])

    def _populate_bars(self, priority: list[str], allowed: list[str]) -> None:
        self.bar_list.clear()
        ordered = [size for size in priority if size in SLAB_REBAR_BAR_SIZES]
        ordered.extend(size for size in SLAB_REBAR_BAR_SIZES if size not in ordered)
        for size in ordered:
            diameter = size.removeprefix("phi")
            item = QListWidgetItem(f"Φ{diameter}")
            item.setData(Qt.ItemDataRole.UserRole, size)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if size in allowed else Qt.CheckState.Unchecked
            )
            self.bar_list.addItem(item)

    def _move_bar(self, direction: int) -> None:
        row = self.bar_list.currentRow()
        destination = row + direction
        if row < 0 or destination < 0 or destination >= self.bar_list.count():
            return
        item = self.bar_list.takeItem(row)
        self.bar_list.insertItem(destination, item)
        self.bar_list.setCurrentRow(destination)

    def _bar_values(self) -> tuple[list[str], list[str]]:
        priority = []
        allowed = []
        for index in range(self.bar_list.count()):
            item = self.bar_list.item(index)
            size = item.data(Qt.ItemDataRole.UserRole)
            priority.append(size)
            if item.checkState() == Qt.CheckState.Checked:
                allowed.append(size)
        return priority, allowed

    def _validate_and_accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Set Name", "Enter a name for the drawing set.")
            return
        if not any(check.isChecked() for check in self.layer_checks.values()):
            QMessageBox.warning(self, "Drawing Scope", "Select at least one layer.")
            return
        if not (self.top_check.isChecked() or self.bottom_check.isChecked()):
            QMessageBox.warning(self, "Drawing Scope", "Select top or bottom rebar.")
            return
        _, allowed = self._bar_values()
        if not allowed:
            QMessageBox.warning(self, "Bar Sizes", "Select at least one bar size.")
            return
        self.accept()

    def drawing_set(self) -> dict:
        """Return the edited set in the application settings schema."""
        priority, allowed = self._bar_values()
        return {
            "name": self.name_edit.text().strip(),
            "values": {
                "layers": [
                    layer for layer, check in self.layer_checks.items() if check.isChecked()
                ],
                "separate_layers": self.separate_layers_check.isChecked(),
                "top": self.top_check.isChecked(),
                "bottom": self.bottom_check.isChecked(),
                "apply_min_reinforcement": self.apply_min_check.isChecked(),
                "min_fc": self.min_fc_spin.value(),
                "min_fy": self.min_fy_spin.value(),
                "min_bw": self.min_bw_spin.value(),
                "min_d": self.min_d_spin.value(),
                "cover": self.cover_spin.value(),
                "continuous_top": self.continuous_top_spin.value(),
                "continuous_bottom": self.continuous_bottom_spin.value(),
                "region_threshold": self.region_threshold_spin.value(),
                "min_area_threshold": self.min_area_threshold_spin.value(),
                "extend_length": self.extend_length_spin.value(),
                "min_bar_length": self.min_bar_length_spin.value(),
                "allowed_bar_sizes": allowed,
                "bar_priority": priority,
                "single_size_only": self.single_size_check.isChecked(),
                "max_bars_per_region": self.max_bars_spin.value(),
                "auto_hook_at_boundary": self.auto_hook_check.isChecked(),
                "automatic_hook_length": self.automatic_hook_length_check.isChecked(),
                "hook_length": self.hook_length_spin.value(),
                "support_zone": self.support_zone_spin.value(),
                "write_dxf": self.write_dxf_check.isChecked(),
                "write_summary": self.write_summary_check.isChecked(),
                "open_output": self.open_output_check.isChecked(),
            },
        }

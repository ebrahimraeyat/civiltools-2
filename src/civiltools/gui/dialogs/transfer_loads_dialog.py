"""Transfer support reactions between corresponding joints in two ETABS models."""

from __future__ import annotations

from typing import Any

import pandas as pd
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from civiltools.commands.base import CommandResult
from civiltools.gui.dialogs.copy_elements_dialog import _ModelPanel
from civiltools.gui.helpers import set_dialog_icon


class TransferLoadsWorker(QThread):
    """Run the ETABS transfer outside the dialog event loop."""

    finished = Signal(list)
    error = Signal(str)

    def __init__(
        self,
        source_etabs: Any,
        target_etabs: Any,
        source_level: float,
        target_level: float,
        load_case_map: dict[str, str],
        replace: bool,
        multiplier: float,
        parent=None,
    ):
        super().__init__(parent)
        self._source_etabs = source_etabs
        self._target_etabs = target_etabs
        self._source_level = source_level
        self._target_level = target_level
        self._load_case_map = load_case_map
        self._replace = replace
        self._multiplier = multiplier

    def run(self):
        try:
            from civiltools.commands.transfer_loads import transfer_loads_between_models

            not_applied = transfer_loads_between_models(
                self._source_etabs,
                self._target_etabs,
                self._source_level,
                self._target_level,
                self._load_case_map,
                replace=self._replace,
                multiplier=self._multiplier,
            )
            self.finished.emit(not_applied)
        except Exception as exc:
            self.error.emit(str(exc))


class TransferLoadsDialog(QDialog):
    """Transfer joint reactions from a source ETABS model into a target model."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._result: CommandResult | None = None
        self._worker: TransferLoadsWorker | None = None

        self.setWindowTitle("Transfer Loads Between ETABS Models")
        self.setMinimumWidth(760)
        set_dialog_icon(self, "transfer_loads_between_two_files.svg")

        root = QVBoxLayout(self)
        self.source_panel = _ModelPanel("Source Model", self)
        self.target_panel = _ModelPanel("Target Model", self)
        root.addWidget(self.source_panel)
        root.addWidget(self.target_panel)

        connection_row = QHBoxLayout()
        self.connect_source_button = QPushButton("Connect Source")
        self.connect_target_button = QPushButton("Connect Target")
        self.refresh_options_button = QPushButton("Refresh Stories and Load Cases")
        self.refresh_options_button.setEnabled(False)
        connection_row.addWidget(self.connect_source_button)
        connection_row.addWidget(self.connect_target_button)
        connection_row.addWidget(self.refresh_options_button)
        connection_row.addStretch()
        root.addLayout(connection_row)

        level_group = QGroupBox("Transfer Levels")
        level_layout = QFormLayout(level_group)
        self.source_level_combo = QComboBox()
        self.target_level_combo = QComboBox()
        level_layout.addRow("Source story:", self.source_level_combo)
        level_layout.addRow("Target story:", self.target_level_combo)
        root.addWidget(level_group)

        mapping_group = QGroupBox("Load Case Mapping")
        mapping_layout = QVBoxLayout(mapping_group)
        self.mapping_table = QTableWidget(0, 2)
        self.mapping_table.setHorizontalHeaderLabels(["Source Load Case", "Target Load Case"])
        self.mapping_table.horizontalHeader().setStretchLastSection(True)
        self.mapping_table.verticalHeader().setVisible(False)
        self.mapping_table.setMinimumHeight(180)
        mapping_layout.addWidget(self.mapping_table)
        root.addWidget(mapping_group)

        options_group = QGroupBox("Transfer Options")
        options_layout = QHBoxLayout(options_group)
        self.replace_loads_check = QCheckBox("Replace existing target point loads")
        self.multiplier_spin = QDoubleSpinBox()
        self.multiplier_spin.setRange(-100.0, 100.0)
        self.multiplier_spin.setDecimals(3)
        self.multiplier_spin.setSingleStep(0.05)
        self.multiplier_spin.setValue(1.0)
        options_layout.addWidget(self.replace_loads_check)
        options_layout.addStretch()
        options_layout.addWidget(QLabel("Multiplier:"))
        options_layout.addWidget(self.multiplier_spin)
        root.addWidget(options_group)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        root.addWidget(self.progress)
        self.status_label = QLabel("Connect source and target models to begin.")
        root.addWidget(self.status_label)

        button_row = QHBoxLayout()
        self.transfer_button = QPushButton("Transfer Loads")
        self.transfer_button.setDefault(True)
        self.close_button = QPushButton("Close")
        button_row.addStretch()
        button_row.addWidget(self.transfer_button)
        button_row.addWidget(self.close_button)
        root.addLayout(button_row)

        self.connect_source_button.clicked.connect(lambda: self._connect_panel(self.source_panel))
        self.connect_target_button.clicked.connect(lambda: self._connect_panel(self.target_panel))
        self.refresh_options_button.clicked.connect(self._refresh_transfer_options)
        self.transfer_button.clicked.connect(self._start_transfer)
        self.close_button.clicked.connect(self.reject)

    @property
    def result(self) -> CommandResult | None:
        return self._result

    def _connect_panel(self, panel: _ModelPanel):
        self.status_label.setText("Connecting...")
        self.status_label.repaint()
        ok, message = panel.connect_selected()
        panel.status_label.setText(message)
        panel.status_label.setStyleSheet(
            "color: #006400; font-weight: 600;" if ok else "color: #b00020;"
        )
        self.status_label.setText(message)

        if self.source_panel.is_connected and self.target_panel.is_connected:
            self.refresh_options_button.setEnabled(True)
            self._refresh_transfer_options()

    def _refresh_transfer_options(self):
        if not (self.source_panel.is_connected and self.target_panel.is_connected):
            QMessageBox.warning(self, "Models Not Connected", "Connect both models first.")
            return

        try:
            source_stories = self.source_panel.etabs.story.get_sorted_story_and_levels(
                reverse=False,
                include_base=True,
                unit="m",
            )
            target_stories = self.target_panel.etabs.story.get_sorted_story_and_levels(
                reverse=False,
                include_base=True,
                unit="m",
            )
            source_cases = self.source_panel.etabs.load_cases.get_load_cases()
            target_cases = self.target_panel.etabs.load_cases.get_load_cases()
        except Exception as exc:
            QMessageBox.critical(self, "Read Model Data", str(exc))
            return

        self._populate_levels(self.source_level_combo, source_stories)
        self._populate_levels(self.target_level_combo, target_stories)
        self._populate_load_case_mapping(source_cases, target_cases)
        self.status_label.setText(
            "Stories and load cases loaded. Review the mappings, then transfer."
        )

    @staticmethod
    def _populate_levels(combo: QComboBox, stories: list[tuple[str, float]]):
        combo.clear()
        for story_name, elevation in stories:
            combo.addItem(f"{story_name} ({elevation:.3f} m)", float(elevation))

    def _populate_load_case_mapping(self, source_cases: list[str], target_cases: list[str]):
        self.mapping_table.setRowCount(len(source_cases))
        for row, source_case in enumerate(source_cases):
            source_item = QTableWidgetItem(source_case)
            source_item.setFlags(source_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.mapping_table.setItem(row, 0, source_item)

            target_combo = QComboBox()
            target_combo.addItem("Do not transfer", None)
            for target_case in target_cases:
                target_combo.addItem(target_case, target_case)
            matched_index = target_combo.findData(source_case)
            target_combo.setCurrentIndex(matched_index if matched_index >= 0 else 0)
            self.mapping_table.setCellWidget(row, 1, target_combo)

    def _load_case_mapping(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for row in range(self.mapping_table.rowCount()):
            source_item = self.mapping_table.item(row, 0)
            target_combo = self.mapping_table.cellWidget(row, 1)
            if source_item is None or not isinstance(target_combo, QComboBox):
                continue
            target_case = target_combo.currentData()
            if target_case is not None:
                mapping[source_item.text()] = str(target_case)
        return mapping

    def _start_transfer(self):
        if not self.source_panel.is_connected or not self.target_panel.is_connected:
            QMessageBox.warning(self, "Models Not Connected", "Connect both models first.")
            return

        source_level = self.source_level_combo.currentData()
        target_level = self.target_level_combo.currentData()
        if source_level is None or target_level is None:
            QMessageBox.warning(
                self,
                "Levels Not Selected",
                "Select source and target stories first.",
            )
            return

        load_case_map = self._load_case_mapping()
        if not load_case_map:
            QMessageBox.warning(self, "Load Cases Not Mapped", "Map at least one source load case.")
            return

        self._set_running(True)
        self.progress.setRange(0, 0)
        self.status_label.setText("Running source analysis and transferring joint reactions...")
        self._worker = TransferLoadsWorker(
            source_etabs=self.source_panel.etabs,
            target_etabs=self.target_panel.etabs,
            source_level=float(source_level),
            target_level=float(target_level),
            load_case_map=load_case_map,
            replace=self.replace_loads_check.isChecked(),
            multiplier=self.multiplier_spin.value(),
            parent=self,
        )
        self._worker.finished.connect(self._on_transfer_finished)
        self._worker.error.connect(self._on_transfer_error)
        self._worker.start()

    def _on_transfer_finished(self, not_applied: list[tuple[str, str]]):
        self._set_running(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        dataframe = pd.DataFrame(not_applied, columns=["Source Point", "Source Load Case"])
        self._result = CommandResult(
            title="Transfer Loads",
            dataframe=dataframe,
            ok=True,
            summary=(
                f"Transferred {len(self._load_case_mapping())} mapped load cases. "
                f"Not applied: {len(not_applied)} reactions."
            ),
        )
        self.status_label.setText("Load transfer completed.")
        self.accept()

    def _on_transfer_error(self, message: str):
        self._set_running(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status_label.setText("Load transfer failed.")
        QMessageBox.critical(self, "Load Transfer Error", message)

    def _set_running(self, running: bool):
        self.connect_source_button.setEnabled(not running)
        self.connect_target_button.setEnabled(not running)
        self.refresh_options_button.setEnabled(not running)
        self.transfer_button.setEnabled(not running)
        self.close_button.setEnabled(not running)

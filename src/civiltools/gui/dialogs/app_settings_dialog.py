"""Application-wide General and Report settings dialog."""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyledItemDelegate,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from civiltools.config import Settings, default_report_preferences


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
        layout.addStretch()
        return tab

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
        self._custom_fields_table.setItemDelegateForColumn(2, RtlTextDelegate(self._custom_fields_table))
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
        self._load_report(copy.deepcopy(self._settings.get("report", default_report_preferences())))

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
        report = self._report_values()
        if report is None:
            return False
        self._settings.update(
            {
                "dark_theme": self._appearance_combo.currentData(),
                "language": self._language_combo.currentData(),
                "report": report,
            }
        )
        return True

    def _accept(self) -> None:
        if self._apply():
            self.accept()

    def _restore_report_defaults(self) -> None:
        self._load_report(default_report_preferences())

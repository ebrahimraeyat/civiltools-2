"""Import ETABS Model options dialog.

Ported from py_widget/import_model.py and widgets/import_model.ui.  The
original showed its small options form and closed it, leaving the imported
model in the FreeCAD main window.  Here the dialog collects the checkboxes,
performs the extraction, closes, and MainWindow presents the model in its
own 3D viewer tab.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from civiltools.commands.base import CommandResult
from civiltools.core import BuildingModel
from civiltools.core.etabs_model_import import ImportOptions, build_building_model
from civiltools.gui.helpers import set_dialog_icon
from civiltools.gui.icons import icon


class ImportModelDialog(QDialog):
    """Choose what to import from ETABS; closes when Import is clicked."""

    def __init__(self, etabs, parent=None):
        super().__init__(parent)
        self.etabs = etabs
        self._existing_model: BuildingModel | None = None
        self._model: BuildingModel | None = None
        self._result: CommandResult | None = None

        self.setWindowTitle("Import ETABS Model")
        set_dialog_icon(self, "import.svg")

        root = QVBoxLayout(self)

        # ── Options (mirrors the original .ui checkboxes) ────────────
        options_row = QHBoxLayout()
        frames_group = QGroupBox("Frames")
        frames_layout = QVBoxLayout(frames_group)
        self.cb_beams = QCheckBox("Beams")
        self.cb_columns = QCheckBox("Columns")
        self.cb_braces = QCheckBox("Braces")
        for cb in (self.cb_beams, self.cb_columns, self.cb_braces):
            cb.setChecked(True)
            frames_layout.addWidget(cb)
        options_row.addWidget(frames_group)

        areas_group = QGroupBox("Areas")
        areas_layout = QVBoxLayout(areas_group)
        self.cb_floors = QCheckBox("Floors")
        self.cb_walls = QCheckBox("Walls")
        self.cb_openings = QCheckBox("Openings")
        for cb in (self.cb_floors, self.cb_walls, self.cb_openings):
            cb.setChecked(True)
            areas_layout.addWidget(cb)
        options_row.addWidget(areas_group)
        root.addLayout(options_row)

        flags_row = QHBoxLayout()
        self.cb_new_model = QCheckBox("New Model")
        self.cb_new_model.setChecked(True)
        self.cb_selections = QCheckBox("Selections")
        self.cb_selections.setChecked(False)
        flags_row.addWidget(self.cb_new_model)
        flags_row.addWidget(self.cb_selections)
        flags_row.addStretch(1)
        root.addLayout(flags_row)

        # ── Actions ──────────────────────────────────────────────────
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton(icon("cancel.svg"), "Cancel")
        self.btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(self.btn_cancel)

        self.btn_import = QPushButton(icon("import.svg"), "Import")
        self.btn_import.setDefault(True)
        self.btn_import.clicked.connect(self._on_import)
        buttons.addWidget(self.btn_import)
        root.addLayout(buttons)

    # ── Options / existing model ─────────────────────────────────────

    def options(self) -> ImportOptions:
        return ImportOptions(
            import_beams=self.cb_beams.isChecked(),
            import_columns=self.cb_columns.isChecked(),
            import_braces=self.cb_braces.isChecked(),
            import_floors=self.cb_floors.isChecked(),
            import_walls=self.cb_walls.isChecked(),
            import_openings=self.cb_openings.isChecked(),
            new_model=self.cb_new_model.isChecked(),
        )

    def set_existing_model(self, model: BuildingModel | None) -> None:
        """Provide the model currently shown in MainWindow for New Model=False."""
        self._existing_model = model

    # ── Import flow ──────────────────────────────────────────────────

    def extract_geometry(self) -> dict:
        """Extract geometry in metres, restoring ETABS display units afterwards."""
        original_units = self.etabs.get_current_unit()
        try:
            self.etabs.set_current_unit("kgf", "m")
            return self.etabs.visualization.extract_model(
                selected_only=self.cb_selections.isChecked(),
            )
        finally:
            self.etabs.set_current_unit(*original_units)

    def import_from_etabs(self) -> BuildingModel:
        extracted = self.extract_geometry()
        options = self.options()
        existing = None if options.new_model else self._existing_model
        model = build_building_model(extracted, options, existing=existing)
        self._model = model
        self._result = self._build_result(model)
        return model

    @property
    def viewer_model(self) -> BuildingModel | None:
        """Model handed to MainWindow for display after the dialog closes."""
        return self._model

    def _on_import(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.import_from_etabs()
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Import ETABS Model", str(exc))
            return
        QApplication.restoreOverrideCursor()
        self.accept()

    # ── Result summary ───────────────────────────────────────────────

    @staticmethod
    def _build_result(model: BuildingModel) -> CommandResult:
        counts: dict[str, int] = {}
        for element in model.elements:
            counts[element.element_type] = counts.get(element.element_type, 0) + 1
        rows = [[kind, count] for kind, count in sorted(counts.items())]
        summary = (
            f"{len(model.elements)} elements imported"
            if model.elements
            else "No elements imported."
        )
        return CommandResult(
            title="Import ETABS Model",
            headers=["Element Type", "Count"],
            rows=rows,
            summary=summary,
            ok=True,
        )

    @property
    def result(self) -> CommandResult | None:
        return self._result

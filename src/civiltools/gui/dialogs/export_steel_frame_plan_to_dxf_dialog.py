"""Export the steel frame plan to a DXF file.

The drawing itself is
``etabs_api.etabs_api_export.export_steel_frame_plan_to_dxf``; this module
only collects the output file, the stories and the drawing options from the
user.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.dialogs.export_plans_to_dxf_dialog import (
    default_dxf_path,
    with_dxf_suffix,
)
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

#: Folder and base name the ETABS API convention uses for the steel plan.
PLAN_FOLDER = "plan"
PLAN_NAME = "export_plans_to_dxf"


def default_steel_plan_path(etabs: Any) -> Path | None:
    """Default DXF path: ``<model folder>/plan/<model>_export_plans_to_dxf.dxf``.

    Uses ``get_new_filename_in_folder_and_add_name`` from ``etabs_api``, as
    documented for the steel frame exporter. Falls back to the model's own
    path with a ``.dxf`` suffix, or ``None`` when the model was never saved.
    """
    get_new = getattr(etabs, "get_new_filename_in_folder_and_add_name", None)
    if callable(get_new):
        try:
            model = getattr(etabs, "get_filename", None)
            if callable(model) and not model():
                return None
            result = get_new(PLAN_FOLDER, PLAN_NAME)
            filename = result[1] if isinstance(result, (tuple, list)) else result
            if filename:
                return Path(filename).with_suffix(".dxf")
        except Exception:
            pass
    return default_dxf_path(etabs)


def story_names(etabs: Any) -> list[str]:
    """Story names offered for selection (empty when unavailable)."""
    story = getattr(etabs, "story", None)
    for name in ("storyname_and_levels", "get_story_names"):
        getter = getattr(story, name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            continue
        if isinstance(value, dict):
            return list(value.keys())
        if value:
            return list(value)
    return []


class ExportSteelFramePlanToDxfDialog(QDialog):
    """Ask for an output file, stories and options, and export the steel plan."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(
            str(_UI_DIR / "import_export" / "export_steel_frame_plan_to_dxf.ui")
        )
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Export Steel Frame Plan to DXF")
        self.resize(self.ui.size())
        set_dialog_icon(self, "dxf.svg")

        self._fill_filename()
        self._fill_stories()
        self._create_connections()

    def _fill_filename(self) -> None:
        path = default_steel_plan_path(self._etabs)
        if path is not None:
            self.ui.filename.setText(str(path))

    def _fill_stories(self) -> None:
        names = story_names(self._etabs)
        self.ui.stories.clear()
        self.ui.stories.addItems(names)
        for index in range(self.ui.stories.count()):
            self.ui.stories.item(index).setSelected(True)

    def _create_connections(self) -> None:
        self.ui.browse.clicked.connect(self._browse)
        self.ui.export_button.clicked.connect(self._export)
        self.ui.cancel_pushbutton.clicked.connect(self.reject)

    def _browse(self) -> None:
        current = self.ui.filename.text().strip()
        start_dir = str(Path(current).parent) if current else ""
        filename, _ = QFileDialog.getSaveFileName(
            self, "Select file", start_dir, "dxf (*.dxf)"
        )
        if not filename:
            return
        self.ui.filename.setText(with_dxf_suffix(filename))

    def _selected_stories(self) -> list[str] | None:
        """Selected stories, or ``None`` when every story is to be drawn."""
        list_widget = self.ui.stories
        if list_widget.count() == 0:
            return None
        chosen = [item.text() for item in list_widget.selectedItems()]
        if len(chosen) == list_widget.count():
            return None
        return chosen

    def _export(self) -> None:
        filename = self.ui.filename.text().strip()
        if not filename:
            QMessageBox.warning(
                self, "Export Steel Frame Plan to DXF", "Choose an output file first."
            )
            return
        filename = with_dxf_suffix(filename)
        stories = self._selected_stories()
        if stories == []:
            QMessageBox.warning(
                self, "Export Steel Frame Plan to DXF", "Select at least one story."
            )
            return
        open_file = self.ui.open_checkbox.isChecked()
        trim_intersections = self.ui.trim_intersections.isChecked()
        draw_centerline = self.ui.draw_centerline.isChecked()
        draw_column_labels = self.ui.draw_column_labels.isChecked()

        target = Path(filename)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "Export Error", str(exc))
            return

        try:
            with BusyDialog(
                "Export Steel Frame Plan to DXF",
                status_text="Drawing the steel frame plan and writing the DXF…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                dlg.run(
                    lambda: _export_steel_frame_plan(
                        self._etabs,
                        target,
                        open_file=open_file,
                        stories=stories,
                        trim_intersections=trim_intersections,
                        draw_centerline=draw_centerline,
                        draw_column_labels=draw_column_labels,
                    )
                )
        except Exception as exc:
            QMessageBox.critical(self, "Export Error", str(exc))
            return

        self._result = CommandResult(
            title="Export Steel Frame Plan to DXF",
            summary=f"Steel frame plan exported to {filename}",
            ok=True,
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result


def _export_steel_frame_plan(
    etabs: Any,
    filename: Path,
    *,
    open_file: bool,
    stories: list[str] | None,
    trim_intersections: bool,
    draw_centerline: bool,
    draw_column_labels: bool,
):
    """Call the library exporter; imported lazily so startup stays light."""
    from etabs_api.etabs_api_export import export_steel_frame_plan_to_dxf

    return export_steel_frame_plan_to_dxf(
        etabs=etabs,
        filename=filename,
        Open_file=open_file,
        stories=stories,
        trim_intersections=trim_intersections,
        draw_centerline=draw_centerline,
        draw_column_labels=draw_column_labels,
    )

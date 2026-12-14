"""
Export plan views of every story to a single DXF.

Ported from civilTools/py_widget/import_export/export_plans_to_dxf.py.
The drawing itself is ``etabs_api.etabs_api_export.export_plans_to_dxf.export_to_dxf``;
this module only collects the file name and the two options from the user.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def default_dxf_path(etabs: Any) -> Path | None:
    """Return the model's own path with a ``.dxf`` suffix.

    The original offered the DXF next to the .EDB. A model that was never
    saved has no path, so the field is left empty for the user to fill in.
    """
    get_filename = getattr(etabs, "get_filename", None)
    if get_filename is None:
        return None
    try:
        name = get_filename()
    except Exception:
        return None
    if not name:
        return None
    return Path(name).with_suffix(".dxf")


def with_dxf_suffix(filename: str) -> str:
    """Append ``.dxf`` unless the name already ends with it (any case)."""
    filename = filename.strip()
    if not filename:
        return filename
    if Path(filename).suffix.lower() == ".dxf":
        return filename
    return filename + ".dxf"


class ExportPlansToDxfDialog(QDialog):
    """Ask for an output file and export every story plan into one DXF."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "import_export" / "export_plans_to_dxf.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Export Plans to DXF")
        self.resize(self.ui.size())
        set_dialog_icon(self, "dxf.svg")

        self._fill_filename()
        self._create_connections()

    def _fill_filename(self) -> None:
        name = default_dxf_path(self._etabs)
        if name is not None:
            self.ui.filename.setText(str(name))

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

    def _export(self) -> None:
        filename = self.ui.filename.text().strip()
        if not filename:
            QMessageBox.warning(self, "Export Plans to DXF", "Choose an output file first.")
            return
        filename = with_dxf_suffix(filename)
        draw_offset_beam = self.ui.draw_beam_wide.isChecked()
        open_file = self.ui.open_checkbox.isChecked()

        try:
            with BusyDialog(
                "Export Plans to DXF",
                status_text="Drawing every story plan and writing the DXF…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                dlg.run(
                    lambda: _export_to_dxf(
                        self._etabs,
                        filename,
                        draw_offset_beam=draw_offset_beam,
                        open_file=open_file,
                    )
                )
        except Exception as exc:
            QMessageBox.critical(self, "Export Error", str(exc))
            return

        self._result = CommandResult(
            title="Export Plans to DXF",
            summary=f"Plans exported to {filename}",
            ok=True,
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result


def _export_to_dxf(etabs: Any, filename: str, *, draw_offset_beam: bool, open_file: bool):
    """Call the library exporter; imported lazily so startup stays light."""
    from etabs_api.etabs_api_export.export_plans_to_dxf import export_to_dxf

    return export_to_dxf(
        etabs=etabs,
        filename=filename,
        Open_file=open_file,
        draw_offset_beam=draw_offset_beam,
    )

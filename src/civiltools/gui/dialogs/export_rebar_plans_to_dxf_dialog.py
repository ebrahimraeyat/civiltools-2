"""
Export beam rebar plans to DXF.

Ported from civilTools/py_widget/import_export/export_rebar_plans_to_dxf.py.
The drawing is ``etabs_api.etabs_api_export.export_plans_to_dxf.export_to_dxf_beam_rebars``;
this module only builds the rebar strings, the default file name and the
frame list the exporter needs.
"""

from __future__ import annotations

import random
import string
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

#: Bar diameters offered by the original's combo boxes.
BAR_DIAMETERS = ("8", "10", "12", "14", "16", "18", "20", "22", "25", "28", "30", "32")

#: A beam with no torsion design still needs a spec for the exporter.
DEFAULT_TORSION = "0~16"

#: QLabel name -> icon file; the original took these from a .qrc resource.
_LABEL_ICONS = {
    "label": "phi_rebar.svg",
    "label_2": "phi_rebar.svg",
    "label_3": "add.svg",
    "label_5": "phi_rebar.svg",
    "label_6": "add.svg",
    "label_7": "phi_rebar.svg",
    "label_10": "phi_rebar.svg",
    "label_12": "top_rebars.svg",
    "label_14": "tor_rebars.svg",
    "label_15": "bot_rebars.svg",
}


def rebar_spec(number: int, diameter: str, number2: int = 0, diameter2: str = "") -> str:
    """Build the exporter's ``3~16`` / ``3~16+2~12`` notation."""
    spec = f"{number}~{diameter}"
    if number2:
        spec += f"+{number2}~{diameter2 or diameter}"
    return spec


def plans_filename(
    top: str, bot: str, torsion: str, folder: Path, token: str | None = None
) -> Path:
    """Return ``<folder>/<top>__<bot>__<torsion>_____<5 chars>.dxf``.

    The original put the file next to the model in a ``plans`` folder and used
    a random suffix so repeated exports never overwrite each other.
    """
    token = token if token is not None else "".join(
        random.choices(string.ascii_letters + string.digits, k=5)
    )
    name = f"{top}__{bot}__{torsion}_____{token}.dxf"
    return Path(folder) / name


def default_output_path(etabs: Any, top: str, bot: str, torsion: str) -> Path | None:
    """``<model folder>/plans`` with a fresh file name, or None for an unsaved model."""
    get_filepath = getattr(etabs, "get_filepath", None)
    if get_filepath is None:
        return None
    try:
        folder = Path(get_filepath()) / "plans"
    except Exception:
        return None
    return plans_filename(top, bot, torsion, folder)


def frame_names_for_export(etabs: Any, selection_only: bool) -> list[str]:
    """Frames to draw: the current selection, or every beam and column.

    The original fell back to the previous selection when nothing was
    selected, then gave up with a warning.
    """
    if selection_only:
        names = etabs.select_obj.get_selected_obj_type(2)
        if not names:
            etabs.select_obj.get_previous_selection()
            names = etabs.select_obj.get_selected_obj_type(2)
        return list(names or [])
    names, _columns = etabs.frame_obj.get_beams_columns()
    return list(names or [])


class ExportRebarPlansToDxfDialog(QDialog):
    """Collect the bar specs and export beam rebar plans to a DXF."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "import_export" / "export_rebar_plans_to_dxf.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Export Rebar Plans to DXF")
        self.resize(self.ui.size())
        set_dialog_icon(self, "dxf.svg")

        self._set_label_icons()
        self._sync_specs()
        self._fill_filename()
        self._create_connections()

    def _set_label_icons(self) -> None:
        """Restore the label pixmaps the .qrc used to supply."""
        from civiltools.gui.icons import icon

        for name, icon_name in _LABEL_ICONS.items():
            label = getattr(self.ui, name, None)
            if label is not None:
                label.setPixmap(icon(icon_name).pixmap(24, 24))

    # ── rebar specs ─────────────────────────────────────────────────────
    def _sync_specs(self) -> None:
        self.ui.top_rebars.setText(
            rebar_spec(
                self.ui.top_number_1.value(),
                self.ui.top_phi_1.currentText(),
                self.ui.top_number_2.value(),
                self.ui.top_phi_2.currentText(),
            )
        )
        self.ui.bot_rebars.setText(
            rebar_spec(
                self.ui.bot_number_1.value(),
                self.ui.bot_phi_1.currentText(),
                self.ui.bot_number_2.value(),
                self.ui.bot_phi_2.currentText(),
            )
        )
        number = self.ui.torsion_number.value()
        self.ui.torsion_rebars.setText(
            rebar_spec(number, self.ui.torsion_phi.currentText()) if number else ""
        )

    def _fill_filename(self) -> None:
        path = default_output_path(
            self._etabs,
            self.ui.top_rebars.text(),
            self.ui.bot_rebars.text(),
            self.ui.torsion_rebars.text(),
        )
        self.ui.filename.setText(str(path) if path is not None else "")

    def _create_connections(self) -> None:
        for widget in (
            self.ui.top_number_1,
            self.ui.top_number_2,
            self.ui.bot_number_1,
            self.ui.bot_number_2,
        ):
            widget.valueChanged.connect(self._sync_specs)
        for widget in (
            self.ui.top_phi_1,
            self.ui.top_phi_2,
            self.ui.bot_phi_1,
            self.ui.bot_phi_2,
        ):
            widget.currentIndexChanged.connect(self._sync_specs)
        self.ui.torsion_number.valueChanged.connect(self._sync_specs)
        self.ui.torsion_phi.currentIndexChanged.connect(self._sync_specs)
        for line_edit in (self.ui.top_rebars, self.ui.bot_rebars, self.ui.torsion_rebars):
            line_edit.textChanged.connect(self._fill_filename)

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
        if not filename.lower().endswith(".dxf"):
            filename += ".dxf"
        self.ui.filename.setText(filename)

    # ── export ──────────────────────────────────────────────────────────
    def _export(self) -> None:
        filename = self.ui.filename.text().strip()
        if not filename:
            return
        top = self.ui.top_rebars.text()
        bot = self.ui.bot_rebars.text()
        torsion = self.ui.torsion_rebars.text() or DEFAULT_TORSION
        selection_only = self.ui.selection_checkbox.isChecked()

        if self.ui.moment_redistribution_groupbox.isChecked():
            positive = self.ui.moment_redistribution_positive_coefficient.value()
            negative = self.ui.moment_redistribution_negative_coefficient.value()
        else:
            positive = negative = 1.0

        names = frame_names_for_export(self._etabs, selection_only)
        if not names:
            QMessageBox.warning(
                self,
                "Concrete Beams",
                "There is no concrete beam in the ETABS model."
                if not selection_only
                else "There is no concrete beam selected in the ETABS model.",
            )
            return

        try:
            with BusyDialog(
                "Export Rebar Plans to DXF",
                status_text=f"Drawing rebar plans for {len(names)} frame(s)…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                dlg.run(
                    lambda: export_rebar_plans(
                        self._etabs,
                        filename=filename,
                        frame_names=names,
                        top_rebars=top,
                        bot_rebars=bot,
                        torsion_rebar=torsion,
                        positive=positive,
                        negative=negative,
                        ignore_rebar_area=self.ui.ignore_area.value(),
                        open_file=self.ui.open_checkbox.isChecked(),
                    )
                )
        except Exception as exc:
            QMessageBox.critical(self, "Export Error", str(exc))
            return

        self._result = CommandResult(
            title="Export Rebar Plans to DXF",
            summary=f"Rebar plans for {len(names)} frame(s) exported to {filename}",
            ok=True,
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result


def export_rebar_plans(
    etabs: Any,
    *,
    filename: str,
    frame_names: list[str],
    top_rebars: str,
    bot_rebars: str,
    torsion_rebar: str,
    positive: float,
    negative: float,
    ignore_rebar_area: float,
    open_file: bool,
):
    """Call the library exporter; imported lazily so startup stays light."""
    from etabs_api.etabs_api_export.export_plans_to_dxf import export_to_dxf_beam_rebars

    return export_to_dxf_beam_rebars(
        etabs=etabs,
        filename=filename,
        Open_file=open_file,
        top_rebars=top_rebars,
        bot_rebars=bot_rebars,
        torsion_rebar=torsion_rebar,
        frame_names=frame_names,
        moment_redistribution_positive_coefficient=positive,
        moment_redistribution_negative_coefficient=negative,
        ignore_rebar_area=ignore_rebar_area,
    )

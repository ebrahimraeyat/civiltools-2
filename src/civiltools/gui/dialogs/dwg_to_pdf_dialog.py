"""
DWG to PDF dialog — plot the selected AutoCAD blocks into one PDF.

Ported from civilTools/py_widget/import_export/export_dwg_to_pdf.py.
The plotting itself is ``civiltools.dxf.autocad_plot``.

The original showed a raster preview of the first sheet through QtWebEngine
and pdf2image. Both are heavy (and the web engine is excluded from the
release build), and a picture of one sheet says nothing about the thing this
tool gets wrong — the page order. The preview here lists the sheets in the
order they will be plotted, which is the check the user actually needs.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.dxf import autocad_plot
from civiltools.dxf.autocad_plot import AutocadPlotter, PlotError
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon
from civiltools.gui.icons import icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

#: radio widget name -> (horizontal, vertical, prefer_dir)
ORDER_CHOICES = {
    "left_up_vertical": ("left", "up", "vertical"),
    "right_up_vertical": ("right", "up", "vertical"),
    "left_down_vertical": ("left", "down", "vertical"),
    "right_down_vertical": ("right", "down", "vertical"),
    "left_up_horizontal": ("left", "up", "horizontal"),
    "right_up_horizontal": ("right", "up", "horizontal"),
    "left_down_horizontal": ("left", "down", "horizontal"),
    "right_down_horizontal": ("right", "down", "horizontal"),
}

#: radio widget name -> icon file, as the original .ui declared them.
ORDER_ICONS = {
    "left_up_vertical": "left-up_vertical.svg",
    "right_up_vertical": "right-up_vertical.svg",
    "left_down_vertical": "left-down_vertical.svg",
    "right_down_vertical": "right-bottom_vertical.svg",
    "left_up_horizontal": "left-up_horizental.svg",
    "right_up_horizontal": "right-up_horizental.svg",
    "left_down_horizontal": "left-down_horizental.svg",
    "right_down_horizontal": "right-down_horizental.svg",
}

#: button widget name -> icon file, as the original .ui declared them.
BUTTON_ICONS = {
    "select_blocks_button": "dwg_to_pdf.svg",
    "export_button": "PDF_file_icon.svg",
    "auto_numbering": "123.svg",
    "cancel_pushbutton": "cancel.svg",
}


def apply_icons(ui: Any) -> None:
    """Put the original's icons back on the order radios and the buttons.

    The ported ``.ui`` was stripped of its ``<iconset>`` elements because they
    pointed at Qt resources, which this app does not ship. The same images are
    on disk in ``gui/icons``, so they are set from Python instead.
    """
    for name, filename in {**ORDER_ICONS, **BUTTON_ICONS}.items():
        widget = getattr(ui, name, None)
        if widget is not None:
            widget.setIcon(icon(filename))


#: ``rtl_digits_combobox`` index -> reverse_digits argument.
RTL_CHOICES: dict[int, bool | None] = {0: None, 1: True, 2: False}


def reverse_digits_choice(ui: Any) -> bool | None:
    """Read the RTL combo: auto (None), always True, never False."""
    return RTL_CHOICES.get(ui.rtl_digits_combobox.currentIndex(), None)


def selected_order(ui: Any) -> tuple[str, str, str]:
    """Read the checked radio into ``(horizontal, vertical, prefer_dir)``."""
    for name, choice in ORDER_CHOICES.items():
        widget = getattr(ui, name, None)
        if widget is not None and widget.isChecked():
            return choice
    return ORDER_CHOICES["left_up_vertical"]


def describe_order(block_ids: list[Any], boxes: dict[Any, tuple]) -> str:
    """One line per sheet, in plot order, for the preview label."""
    order = autocad_plot.sort_blocks_by_position(boxes)
    if not order:
        return "No blocks selected."
    lines = [
        f"{index}. block {block_id}  (x={boxes[block_id][0]:.0f}, y={boxes[block_id][1]:.0f})"
        for index, block_id in enumerate(order, start=1)
    ]
    return f"{len(order)} sheet(s), plotted in this order:\n" + "\n".join(lines)


class DwgToPdfDialog(QDialog):
    """Plot every selected AutoCAD block to its own page, then merge them."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._result: CommandResult | None = None
        self._plotter: AutocadPlotter | None = None
        self._connect_error = ""
        self._census: dict[str, autocad_plot.BlockCensus] = {}
        #: Picked position for a new SHEET_NO definition, in block coordinates;
        #: None keeps the original's default offset.
        self._attribute_offset: tuple[float, float] | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "import_export" / "export_dwg_to_pdf.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("DWG to PDF")
        self.resize(self.ui.size())
        set_dialog_icon(self, "dwg_to_pdf.svg")
        apply_icons(self.ui)
        self.ui.pattern_tokens.addItems(autocad_plot.PATTERN_TOKENS)

        self._connect_autocad()
        self._fill_setup()
        self._create_connections()

    # ── AutoCAD ─────────────────────────────────────────────────────────
    def _connect_autocad(self) -> None:
        try:
            self._plotter = AutocadPlotter()
        except PlotError as exc:
            self._connect_error = str(exc)
            return
        self.ui.drawing_names.clear()
        self.ui.drawing_names.addItems(self._plotter.open_drawing_names())
        self.ui.drawing_names.setCurrentText(self._plotter.drawing_name)
        self._fill_block_names()

    def _fill_block_names(self) -> None:
        """List the blocks that are actually inserted, and pick the title block."""
        self.ui.block_names.clear()
        census = {info.name: info for info in self._plotter.block_names_by_frequency()}
        self._census = census
        self.ui.block_names.addItems(list(census))
        default = autocad_plot.default_block_name(census)
        if default is not None:
            self.ui.block_names.setCurrentText(default)

    # ── setup lists ─────────────────────────────────────────────────────
    def _fill_setup(self) -> None:
        devices = autocad_plot.pdf_devices(autocad_plot.plot_devices())
        self.ui.printers.clear()
        self.ui.printers.addItems(devices)
        if autocad_plot.DEFAULT_CONFIG in devices:
            self.ui.printers.setCurrentText(autocad_plot.DEFAULT_CONFIG)

        styles = autocad_plot.plot_styles()
        self.ui.plot_style.clear()
        self.ui.plot_style.addItems(styles)
        if autocad_plot.DEFAULT_STYLE in styles:
            self.ui.plot_style.setCurrentText(autocad_plot.DEFAULT_STYLE)

        self._fill_paper_sizes()

    def _fill_paper_sizes(self) -> None:
        self.ui.paper_size_combobox.clear()
        self.ui.paper_size_combobox.addItems(
            self._media_names(self.ui.printers.currentText())
        )
        self._apply_paper_for_block()

    def _media_names(self, device: str) -> list[str]:
        if self._plotter is None:
            return [autocad_plot.DEFAULT_PAPER]
        try:
            layout = self._plotter.doc.ActiveLayout
            layout.ConfigName = device
            names = list(layout.GetCanonicalMediaNames())
        except Exception:
            return [autocad_plot.DEFAULT_PAPER]
        default = autocad_plot.find_media(names, autocad_plot.DEFAULT_PAPER)
        if default is not None:
            self.ui.paper_size_combobox.setCurrentText(default)
        return names or [autocad_plot.DEFAULT_PAPER]

    def _apply_paper_for_block(self) -> None:
        """Select the paper closest to the size of the block being plotted."""
        info = self._census.get(self.ui.block_names.currentText())
        if info is None:
            return
        media = [
            self.ui.paper_size_combobox.itemText(index)
            for index in range(self.ui.paper_size_combobox.count())
        ]
        paper = autocad_plot.closest_paper(info.width, info.height, media)
        if paper:
            self.ui.paper_size_combobox.setCurrentText(paper)

    def _create_connections(self) -> None:
        self.ui.printers.currentIndexChanged.connect(self._fill_paper_sizes)
        self.ui.block_names.currentIndexChanged.connect(self._apply_paper_for_block)
        self.ui.select_blocks_button.clicked.connect(self._select_blocks)
        self.ui.export_button.clicked.connect(self._export)
        self.ui.auto_numbering.clicked.connect(self._auto_numbering)
        self.ui.insert_token_button.clicked.connect(self._insert_pattern_token)
        self.ui.remove_token_button.clicked.connect(self._remove_pattern_token)
        self.ui.pick_position_button.clicked.connect(self._pick_attribute_position)
        self.ui.cancel_pushbutton.clicked.connect(self.reject)
        self.ui.drawing_names.currentIndexChanged.connect(self._change_drawing)

    def _insert_pattern_token(self) -> None:
        field = self.ui.sheet_pattern
        text, cursor = autocad_plot.insert_token(
            field.text(), field.cursorPosition(), self.ui.pattern_tokens.currentText()
        )
        field.setText(text)
        field.setCursorPosition(cursor)

    def _remove_pattern_token(self) -> None:
        field = self.ui.sheet_pattern
        text, cursor = autocad_plot.remove_token(
            field.text(), field.cursorPosition()
        )
        field.setText(text)
        field.setCursorPosition(cursor)

    def _update_position_label(self) -> None:
        if self._attribute_offset is None:
            self.ui.position_label.setText("Position: default (5, 5)")
            return
        x, y = self._attribute_offset
        self.ui.position_label.setText(f"Position: ({x:.2f}, {y:.2f}) from the block base")

    def _pick_attribute_position(self) -> None:
        """Let the user click where the sheet number should sit on a sheet."""
        plotter = self._require_plotter()
        if plotter is None:
            return
        if not plotter.block_ids:
            QMessageBox.warning(
                self,
                "Attribute Position",
                "Select the blocks first, then pick a point on one of the sheets.",
            )
            return
        try:
            offset = plotter.pick_attribute_offset()
        except PlotError as exc:
            QMessageBox.warning(self, "Attribute Position", str(exc))
            return
        except Exception as exc:  # COM failure while asking AutoCAD for the point
            QMessageBox.critical(self, "Attribute Position", str(exc))
            return
        if offset is None:
            return  # the pick was cancelled
        self._attribute_offset = offset
        self._update_position_label()

    # ── actions ─────────────────────────────────────────────────────────
    def _require_plotter(self) -> AutocadPlotter | None:
        if self._plotter is None:
            QMessageBox.warning(
                self, "AutoCAD", self._connect_error or "AutoCAD is not available."
            )
        return self._plotter

    def _change_drawing(self) -> None:
        plotter = self._require_plotter()
        if plotter is None:
            return
        try:
            plotter.activate_drawing(self.ui.drawing_names.currentText())
        except PlotError as exc:
            QMessageBox.critical(self, "Drawing", str(exc))
            return
        plotter.block_ids = []
        self._attribute_offset = None
        self._update_position_label()
        self._fill_block_names()
        self.ui.select_blocks_button.setText("Select Blocks")
        self.ui.export_button.setEnabled(False)
        self.ui.auto_numbering.setEnabled(False)
        self.ui.preview_label.setText("No blocks selected.")

    def _select_blocks(self) -> None:
        plotter = self._require_plotter()
        if plotter is None:
            return
        try:
            if self.ui.select_block_by_name.isChecked():
                plotter.select_blocks_by_name(self.ui.block_names.currentText())
            else:
                plotter.select_blocks_on_screen()
        except Exception as exc:
            QMessageBox.critical(self, "Selection", str(exc))
            return

        if not plotter.block_ids:
            self.ui.preview_label.setText("No blocks selected.")
            QMessageBox.warning(
                self, "Selection", "Please select some blocks in the AutoCAD file."
            )
            return

        self.ui.preview_label.setText(describe_order(plotter.block_ids, plotter.bounding_boxes()))
        self.ui.select_blocks_button.setText(f"{len(plotter.block_ids)} blocks selected")
        self.ui.auto_numbering.setEnabled(True)
        self.ui.export_button.setEnabled(True)

    def _auto_numbering(self) -> None:
        plotter = self._require_plotter()
        if plotter is None:
            return
        horizontal, vertical, prefer_dir = selected_order(self.ui)
        reverse_digits = reverse_digits_choice(self.ui)
        pattern = self.ui.sheet_pattern.text().strip()
        try:
            with BusyDialog(
                "Auto Numbering",
                status_text="Clearing the old numbers and writing the new ones…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                def run():
                    with plotter.on_this_thread() as worker:
                        return worker.number_blocks(
                            horizontal=horizontal,
                            vertical=vertical,
                            prefer_dir=prefer_dir,
                            reverse_digits=reverse_digits,
                            pattern=pattern,
                            attribute_offset=self._attribute_offset,
                        )

                count = dlg.run(run)
        except Exception as exc:
            QMessageBox.critical(self, "Auto Numbering", str(exc))
            return
        width = len(str(count))
        example = autocad_plot.render_sheet_label(
            pattern, 1, count, bool(reverse_digits), width
        )
        QMessageBox.information(
            self,
            "Auto Numbering",
            f"{count} sheets were numbered in {plotter.drawing_name}.\n"
            f"Labels run from {example} to "
            f"{autocad_plot.sheet_label(count, count, bool(reverse_digits), width)}.",
        )

    def _check_output_pdf(self, plotter: AutocadPlotter) -> bool:
        """Check the same-name PDF before plotting; offer to free it if locked."""
        resolver = getattr(plotter, "output_pdf_path", None)
        if not callable(resolver):
            return True
        try:
            target = resolver()
        except Exception as exc:
            QMessageBox.critical(self, "DWG to PDF", str(exc))
            return False
        problem = autocad_plot.output_file_problem(target)
        if problem is None:
            return True
        if problem == "folder":
            QMessageBox.critical(
                self,
                "DWG to PDF",
                f"Cannot write to the drawing folder:\n{target.parent}",
            )
            return False
        if problem == "readonly":
            message = (
                f"The output PDF is read-only:\n{target}\n\n"
                "Make it writable and overwrite it?"
            )
        else:
            holders = autocad_plot.file_holders(target)
            names = ", ".join(
                sorted({holder.name for holder in holders if holder.name})
            ) or "another program"
            message = (
                f"The output PDF is open or locked by {names}:\n{target}\n\n"
                "Close it and overwrite the PDF?"
            )
        answer = QMessageBox.question(
            self,
            "DWG to PDF",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        try:
            autocad_plot.free_output_file(target)
        except (PlotError, OSError) as exc:
            QMessageBox.critical(self, "DWG to PDF", str(exc))
            return False
        return True

    def _export(self) -> None:
        plotter = self._require_plotter()
        if plotter is None:
            return
        if not plotter.block_ids:
            QMessageBox.warning(
                self, "Selection", "Please select some blocks in the AutoCAD file."
            )
            return
        if not self._check_output_pdf(plotter):
            return

        horizontal, vertical, prefer_dir = selected_order(self.ui)
        way = int(self.ui.way_combobox.currentText())
        remove_pdfs = self.ui.remove_pdf_checkbox.isChecked()
        open_pdf = self.ui.open_pdf_checkbox.isChecked()
        config_name = self.ui.printers.currentText()
        stylesheet = self.ui.plot_style.currentText()
        paper_size = self.ui.paper_size_combobox.currentText()
        orientation = self.ui.orientation_combobox.currentText()

        try:
            with BusyDialog(
                "DWG to PDF",
                status_text="Plotting each sheet and merging the pages…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                def run():
                    with plotter.on_this_thread() as worker:
                        return worker.export(
                            horizontal=horizontal,
                            vertical=vertical,
                            prefer_dir=prefer_dir,
                            remove_pdfs=remove_pdfs,
                            way=way,
                            config_name=config_name,
                            stylesheet=stylesheet,
                            paper_size=paper_size,
                            orientation=orientation,
                            progress=lambda index, total: dlg.set_status(
                                f"Plotting sheet {index} of {total}…"
                            ),
                        )

                output = dlg.run(run)
        except Exception as exc:
            QMessageBox.critical(self, "Plot Error", str(exc))
            return

        if output is None:
            return
        self._result = CommandResult(
            title="DWG to PDF",
            summary=f"{len(plotter.block_ids)} sheet(s) plotted to {output}",
            ok=True,
        )
        QMessageBox.information(self, "DWG to PDF", f"PDF written to {output}")
        if open_pdf:
            _open_pdf(output)
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result


def _open_pdf(path: Path | str) -> None:
    """Show *path* in the system's default PDF viewer, as the original did."""
    path = Path(path)
    if not path.exists():
        return
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]  # Windows viewer
    except OSError:
        pass

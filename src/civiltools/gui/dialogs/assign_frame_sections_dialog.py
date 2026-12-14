"""
Assign an existing frame section to the selected beams/columns on some stories.

Ported from civilTools/py_widget/assign/assign_frame_sections.py.
Everything that touches ETABS is a library call: the section lists come from
``frame_obj.concrete_section_names`` / ``other_sections`` and the assignment is
``frame_obj.assign_sections_stories``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.gui.busy_dialog import BusyDialog
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def section_type(beams: bool, columns: bool) -> str:
    """The ``sec_type`` argument ``assign_sections_stories`` expects."""
    if beams:
        return "beam"
    if columns:
        return "column"
    return "other"


def filter_frames(names: list[str], predicate=None) -> list[str]:
    """Keep only the frames the chosen section type allows."""
    if predicate is None:
        return list(names)
    return [name for name in names if predicate(name)]


def matches_filter(text: str, needle: str) -> bool:
    """The section list filter: a plain case-sensitive substring test."""
    return needle in text


class AssignFrameSectionsDialog(QDialog):
    """Pick a section and a story list, then assign it to the selection."""

    def __init__(self, etabs: Any = None, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "assign" / "assign_frame_sections.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Assign Frame Sections")
        self.resize(self.ui.size())
        set_dialog_icon(self, "assign_frame_sections.svg")

        self.beam_names = etabs.frame_obj.concrete_section_names("Beam")
        self.column_names = etabs.frame_obj.concrete_section_names("Column")
        self.other_names = etabs.frame_obj.other_sections(
            self.beam_names + self.column_names
        )

        self._fill_stories()
        self._fill_sections()
        self._create_connections()
        # The original restored the previous selection so Assign has something
        # to work with even after the user clicked around the model.
        etabs.select_obj.get_previous_selection()

    # ── lists ───────────────────────────────────────────────────────────
    def _fill_stories(self) -> None:
        stories = self._etabs.story.get_story_names()
        self.ui.stories.clear()
        self.ui.stories.addItems(stories)
        for i in range(self.ui.stories.count()):
            self.ui.stories.item(i).setSelected(True)

    def _fill_sections(self) -> None:
        self.ui.sections.clear()
        if self.ui.all_sections.isChecked():
            self.ui.sections.addItems(self.other_names)
        elif self.ui.beams.isChecked():
            self.ui.sections.addItems(self.beam_names)
        elif self.ui.columns.isChecked():
            self.ui.sections.addItems(self.column_names)
        if self.ui.sections.count() > 0:
            self.ui.sections.setCurrentRow(0)

    def _filter_sections(self) -> None:
        needle = self.ui.filter_line.text()
        for i in range(self.ui.sections.count()):
            item = self.ui.sections.item(i)
            item.setHidden(not matches_filter(item.text(), needle))

    def _create_connections(self) -> None:
        self.ui.all_sections.clicked.connect(self._fill_sections)
        self.ui.beams.clicked.connect(self._fill_sections)
        self.ui.columns.clicked.connect(self._fill_sections)
        self.ui.filter_line.textChanged.connect(self._filter_sections)
        self.ui.assign_button.clicked.connect(self._assign)
        self.ui.cancel_button.clicked.connect(self.reject)

    # ── the run ─────────────────────────────────────────────────────────
    def _assign(self) -> None:
        current = self.ui.sections.currentItem()
        if current is None:
            QMessageBox.warning(self, "Assign", "Select a section first.")
            return
        sec_name = current.text()
        stories = [item.text() for item in self.ui.stories.selectedItems()]
        if not stories:
            QMessageBox.warning(self, "Assign", "Select at least one story.")
            return

        sec_type = section_type(
            self.ui.beams.isChecked(), self.ui.columns.isChecked()
        )
        if sec_type == "beam":
            predicate = self._etabs.frame_obj.is_beam
        elif sec_type == "column":
            predicate = self._etabs.frame_obj.is_column
        else:
            predicate = None

        selected = self._etabs.select_obj.get_selected_obj_type(2)
        names = filter_frames(selected, predicate)
        if not names:
            QMessageBox.warning(
                self, "Assign", "Select the frames to assign in the ETABS model."
            )
            return

        def run():
            self._etabs.unlock_model()
            return self._etabs.frame_obj.assign_sections_stories(
                sec_name=sec_name,
                stories=stories,
                frame_names=names,
                sec_type=sec_type,
            )

        try:
            with BusyDialog(
                "Assign Frame Sections",
                status_text=f"Assigning {sec_name} to {len(names)} frame(s)…",
                parent=self,
                disable_widgets=[self.ui],
            ) as dlg:
                dlg.run(run)
        except Exception as exc:
            QMessageBox.critical(self, "Assign Error", str(exc))
            return

        self._result = CommandResult(
            title="Assign Frame Sections",
            summary=(
                f"{sec_name} assigned to {len(names)} {sec_type} frame(s) "
                f"on {len(stories)} story(ies)"
            ),
            ok=True,
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result

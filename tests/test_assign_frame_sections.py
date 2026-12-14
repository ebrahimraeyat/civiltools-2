"""Tests for the Assign Frame Sections port.

Ported from civilTools/py_widget/assign/assign_frame_sections.py.
"""

from __future__ import annotations

import pytest

from civiltools.gui.dialogs.assign_frame_sections_dialog import (
    AssignFrameSectionsDialog,
    filter_frames,
    matches_filter,
    section_type,
)


# ── pure helpers ───────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("beams", "columns", "expected"),
    [
        (True, False, "beam"),
        (False, True, "column"),
        (False, False, "other"),
        (True, True, "beam"),
    ],
)
def test_section_type(beams, columns, expected):
    assert section_type(beams, columns) == expected


def test_filter_frames_keeps_only_the_matching_frames():
    is_beam = lambda name: name.startswith("B")  # noqa: E731 - a stand-in predicate
    assert filter_frames(["B1", "C1", "B2"], is_beam) == ["B1", "B2"]


def test_filter_frames_without_a_predicate_keeps_everything():
    assert filter_frames(["B1", "C1"], None) == ["B1", "C1"]


@pytest.mark.parametrize(
    ("text", "needle", "expected"),
    [
        ("IPE300", "IPE", True),
        ("IPE300", "300", True),
        ("IPE300", "ipe", False),  # the original used a case-sensitive contains
        ("IPE300", "", True),
    ],
)
def test_matches_filter(text, needle, expected):
    assert matches_filter(text, needle) is expected


# ── the dialog ─────────────────────────────────────────────────────────
class _FrameObj:
    def __init__(self, beams, columns, others):
        self._beams = beams
        self._columns = columns
        self._others = others
        self.assigned = []

    def concrete_section_names(self, type_="Beam"):
        return self._beams if type_ == "Beam" else self._columns

    def other_sections(self, sections):
        return list(self._others)

    def is_beam(self, name):
        return name in self._beams

    def is_column(self, name):
        return name in self._columns

    def assign_sections_stories(self, sec_name, stories, frame_names, sec_type):
        self.assigned.append((sec_name, list(stories), list(frame_names), sec_type))
        return 0


class _Story:
    def __init__(self, names):
        self._names = names

    def get_story_names(self):
        return list(self._names)


class _Select:
    def __init__(self, selected):
        self.selected = list(selected)
        self.previous_called = False

    def get_previous_selection(self):
        self.previous_called = True

    def get_selected_obj_type(self, n):
        return list(self.selected)


class _Etabs:
    def __init__(self, selected=("B1", "C1"), others=("IPE300",)):
        self.frame_obj = _FrameObj(["B1", "B2"], ["C1"], others)
        self.story = _Story(["Story1", "Story2"])
        self.select_obj = _Select(selected)
        self.unlocked = 0

    def unlock_model(self):
        self.unlocked += 1


def test_command_is_registered_under_assign():
    from civiltools.commands import REGISTRY

    assert "assign_frame_sections" in REGISTRY
    cmd = REGISTRY["assign_frame_sections"]
    assert cmd.menu_path == "Assign"
    assert cmd.dialog_class.endswith("AssignFrameSectionsDialog")


def test_dialog_loads_its_ui_and_fills_both_lists(qtbot):
    etabs = _Etabs()
    dlg = AssignFrameSectionsDialog(etabs)
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Assign Frame Sections"
    assert etabs.select_obj.previous_called
    stories = [
        dlg.ui.stories.item(i).text() for i in range(dlg.ui.stories.count())
    ]
    assert stories == ["Story1", "Story2"]
    assert dlg.ui.stories.item(0).isSelected()
    # Beams is the checked radio in the original .ui.
    assert dlg.ui.beams.isChecked()
    sections = [
        dlg.ui.sections.item(i).text() for i in range(dlg.ui.sections.count())
    ]
    assert sections == ["B1", "B2"]


def test_filter_hides_non_matching_sections(qtbot):
    etabs = _Etabs()
    dlg = AssignFrameSectionsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.filter_line.setText("B2")

    hidden = {
        dlg.ui.sections.item(i).text(): dlg.ui.sections.item(i).isHidden()
        for i in range(dlg.ui.sections.count())
    }
    assert hidden == {"B1": True, "B2": False}


def test_assign_sends_only_the_matching_selected_frames(qtbot, monkeypatch):
    etabs = _Etabs(selected=("B1", "C1", "B2"))
    dlg = AssignFrameSectionsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.filter_line.setText("B1")
    dlg.ui.sections.setCurrentRow(0)
    dlg._assign()

    assert etabs.unlocked == 1
    assert etabs.frame_obj.assigned == [
        ("B1", ["Story1", "Story2"], ["B1", "B2"], "beam")
    ]


def test_assign_with_the_all_sections_radio_keeps_every_selected_frame(
    qtbot, monkeypatch
):
    etabs = _Etabs(selected=("B1", "C1"))
    dlg = AssignFrameSectionsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.all_sections.click()
    assert dlg.ui.sections.item(0).text() == "IPE300"
    dlg._assign()

    assert etabs.frame_obj.assigned == [
        ("IPE300", ["Story1", "Story2"], ["B1", "C1"], "other")
    ]


def test_assign_warns_when_no_frame_is_selected(qtbot, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.assign_frame_sections_dialog.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )
    etabs = _Etabs(selected=())
    dlg = AssignFrameSectionsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg._assign()

    assert warnings
    assert etabs.frame_obj.assigned == []

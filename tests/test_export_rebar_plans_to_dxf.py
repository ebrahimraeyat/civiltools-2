"""Tests for the Export Rebar Plans to DXF port.

Ported from civilTools/py_widget/import_export/export_rebar_plans_to_dxf.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from civiltools.gui.dialogs.export_rebar_plans_to_dxf_dialog import (
    DEFAULT_TORSION,
    ExportRebarPlansToDxfDialog,
    default_output_path,
    frame_names_for_export,
    plans_filename,
    rebar_spec,
)


# ── rebar notation ─────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((3, "16"), "3~16"),
        ((3, "16", 2, "12"), "3~16+2~12"),
        ((4, "20", 0, "12"), "4~20"),
        ((0, "16"), "0~16"),
    ],
)
def test_rebar_spec(args, expected):
    assert rebar_spec(*args) == expected


def test_second_bar_group_is_dropped_when_its_count_is_zero():
    """The original only appended the second group when its number was non-zero."""
    assert rebar_spec(3, "16", 0, "20") == "3~16"


# ── file name ──────────────────────────────────────────────────────────
def test_plans_filename_keeps_the_original_shape():
    path = plans_filename("3~16", "4~18", "2~12", Path("C:/model/plans"), token="abc12")
    assert path.name == "3~16__4~18__2~12_____abc12.dxf"
    assert path.parent == Path("C:/model/plans")


def test_plans_filename_token_is_random_by_default():
    folder = Path("C:/model/plans")
    first = plans_filename("3~16", "4~18", "", folder)
    second = plans_filename("3~16", "4~18", "", folder)
    assert first != second


class _FakeEtabs:
    def __init__(self, filepath):
        self._filepath = filepath

    def get_filepath(self):
        if isinstance(self._filepath, Exception):
            raise self._filepath
        return self._filepath


def test_default_output_path_lives_in_a_plans_folder_next_to_the_model():
    path = default_output_path(_FakeEtabs("C:/model"), "3~16", "4~18", "2~12")
    assert path.parent == Path("C:/model/plans")
    assert path.suffix == ".dxf"


def test_default_output_path_is_none_without_a_model_path():
    assert default_output_path(_FakeEtabs(RuntimeError("unsaved")), "a", "b", "c") is None
    assert default_output_path(object(), "a", "b", "c") is None


# ── frame selection ────────────────────────────────────────────────────
class _FakeSelect:
    def __init__(self, current, previous=None):
        self.current = current
        self.previous = previous or []
        self.previous_called = False

    def get_selected_obj_type(self, n):
        assert n == 2
        return list(self.current)

    def get_previous_selection(self):
        self.previous_called = True
        self.current = list(self.previous)


class _FakeFrames:
    def __init__(self, beams, columns=()):
        self._beams = list(beams)
        self._columns = list(columns)

    def get_beams_columns(self):
        return self._beams, self._columns


class _SelectionEtabs:
    def __init__(self, current, previous=None, beams=(), columns=()):
        self.select_obj = _FakeSelect(current, previous)
        self.frame_obj = _FakeFrames(beams, columns)


def test_selection_mode_uses_the_current_selection():
    etabs = _SelectionEtabs(current=["B1", "B2"])
    assert frame_names_for_export(etabs, selection_only=True) == ["B1", "B2"]
    assert not etabs.select_obj.previous_called


def test_selection_mode_falls_back_to_the_previous_selection():
    """The original retried with PreviousSelection when nothing was selected."""
    etabs = _SelectionEtabs(current=[], previous=["B7"])
    assert frame_names_for_export(etabs, selection_only=True) == ["B7"]
    assert etabs.select_obj.previous_called


def test_selection_mode_returns_empty_when_both_selections_are_empty():
    etabs = _SelectionEtabs(current=[], previous=[])
    assert frame_names_for_export(etabs, selection_only=True) == []


def test_all_mode_uses_every_beam_and_ignores_the_selection():
    etabs = _SelectionEtabs(current=["B1"], beams=["B1", "B2", "B3"])
    assert frame_names_for_export(etabs, selection_only=False) == ["B1", "B2", "B3"]


# ── registration and the dialog ────────────────────────────────────────
def test_command_is_registered_under_drawing():
    from civiltools.commands import REGISTRY

    assert "export_rebar_plans_to_dxf" in REGISTRY
    cmd = REGISTRY["export_rebar_plans_to_dxf"]
    assert cmd.menu_path == "Drawing"
    assert cmd.dialog_class.endswith("ExportRebarPlansToDxfDialog")


def test_default_torsion_spec_matches_the_original():
    assert DEFAULT_TORSION == "0~16"


def test_dialog_loads_its_ui_and_fills_the_specs(qtbot):
    etabs = _FakeEtabs("C:/model")
    dlg = ExportRebarPlansToDxfDialog(etabs)
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Export Rebar Plans to DXF"
    # The .ui defaults: 3 bars on top, 3 on the bottom, no torsion.
    assert dlg.ui.top_rebars.text() == "3~16"
    assert dlg.ui.bot_rebars.text() == "3~16"
    assert dlg.ui.torsion_rebars.text() == ""
    assert dlg.ui.filename.text().startswith(str(Path("C:/model/plans")))
    assert dlg.ui.filename.text().endswith(".dxf")

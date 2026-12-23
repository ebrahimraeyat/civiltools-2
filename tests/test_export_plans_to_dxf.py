"""Tests for the Export Plans to DXF port.

Ported from civilTools/py_widget/import_export/export_plans_to_dxf.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from civiltools.gui.dialogs.export_plans_to_dxf_dialog import (
    default_dxf_path,
    with_dxf_suffix,
)


class _FakeEtabs:
    def __init__(self, filename):
        self._filename = filename
        self.raised = False

    def get_filename(self):
        if isinstance(self._filename, Exception):
            raise self._filename
        return self._filename


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (Path("C:/models/building.EDB"), Path("C:/models/building.dxf")),
        (Path("C:/models/building.edb"), Path("C:/models/building.dxf")),
        (Path("C:/models/no_suffix"), Path("C:/models/no_suffix.dxf")),
    ],
)
def test_default_path_replaces_the_model_suffix(stored, expected):
    assert default_dxf_path(_FakeEtabs(stored)) == expected


def test_default_path_is_none_for_an_unsaved_model():
    assert default_dxf_path(_FakeEtabs(None)) is None


def test_default_path_survives_a_model_that_cannot_report_its_name():
    """The original wrapped this in a bare except: an unsaved model must not crash the dialog."""
    assert default_dxf_path(_FakeEtabs(RuntimeError("no model"))) is None


def test_default_path_without_get_filename():
    assert default_dxf_path(object()) is None


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("C:/out/plan.dxf", "C:/out/plan.dxf"),
        ("C:/out/plan.DXF", "C:/out/plan.DXF"),
        ("C:/out/plan", "C:/out/plan.dxf"),
        ("C:/out/my.plan", "C:/out/my.plan.dxf"),
        ("  C:/out/plan  ", "C:/out/plan.dxf"),
        ("", ""),
    ],
)
def test_with_dxf_suffix(typed, expected):
    assert with_dxf_suffix(typed) == expected


def test_command_is_registered_under_drawing():
    from civiltools.commands import REGISTRY

    assert "export_plans_to_dxf" in REGISTRY
    cmd = REGISTRY["export_plans_to_dxf"]
    assert cmd.menu_path == "Drawing"
    assert cmd.dialog_class.endswith("ExportPlansToDxfDialog")


def test_dialog_loads_its_ui_and_prefills_the_output_name(qtbot):
    """The .ui must parse with QUiLoader and open on the model's own DXF path."""
    from civiltools.gui.dialogs.export_plans_to_dxf_dialog import (
        ExportPlansToDxfDialog,
    )

    dlg = ExportPlansToDxfDialog(_FakeEtabs(Path("C:/models/building.EDB")))
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Export Plans to DXF"
    assert dlg.ui.filename.text() == str(Path("C:/models/building.dxf"))
    # Both options are ticked in the original's .ui and must stay that way.
    assert dlg.ui.draw_beam_wide.isChecked()
    assert dlg.ui.open_checkbox.isChecked()

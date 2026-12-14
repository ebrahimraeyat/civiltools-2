"""Tests for the nonlinear-deflection combination command.

Ported from civilTools/py_widget/define/
create_load_combinations_for_nonlinear_deflection.py.
"""

from __future__ import annotations

import pytest

from civiltools.gui.dialogs.nonlinear_deflection_combinations_dialog import (
    NonlinearDeflectionCombinationsDialog,
    lives_list,
)


def test_lives_are_concatenated_in_the_original_order():
    groups = {
        "lives": ["L1", "L2"],
        "lives_5": ["L5"],
        "RoofLive": ["ROOF"],
        "Snow": ["SNOW"],
    }
    assert lives_list(groups) == ["L1", "L2", "L5", "ROOF", "SNOW"]


def test_missing_groups_are_skipped():
    assert lives_list({"lives": ["L1"]}) == ["L1"]
    assert lives_list({}) == []


class _Patterns:
    def __init__(self, types, patterns=None):
        self._types = types
        self._patterns = patterns if patterns is not None else list(types)

    def get_load_patterns(self):
        return list(self._patterns)

    def get_load_type(self, name):
        return self._types.get(name)

    def add(self, name, type_num):
        self._types[name] = type_num
        self._patterns.append(name)
        return 0


class _Area:
    def __init__(self):
        self.calls = []

    def create_deflection_combinations(self, **kwargs):
        self.calls.append(kwargs)
        return ("NL1", "NL2", "NL3")


class _Etabs:
    def __init__(self):
        self.load_patterns = _Patterns({"DEAD": 1, "LIVE": 3, "SDEAD": 2})
        self.area = _Area()


def test_command_is_registered_under_define():
    from civiltools.commands import REGISTRY

    assert "nonlinear_deflection_combinations" in REGISTRY
    cmd = REGISTRY["nonlinear_deflection_combinations"]
    assert cmd.menu_path == "Define"
    assert cmd.dialog_class.endswith("NonlinearDeflectionCombinationsDialog")


def test_dialog_loads_its_ui_and_fills_the_combos(qtbot):
    etabs = _Etabs()
    dlg = NonlinearDeflectionCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Load Combinations for Nonlinear Deflection"
    dead_items = [
        dlg.ui.dead_combobox.itemText(i) for i in range(dlg.ui.dead_combobox.count())
    ]
    assert "DEAD" in dead_items
    live_items = [
        dlg.ui.live_combobox.itemText(i) for i in range(dlg.ui.live_combobox.count())
    ]
    assert live_items == ["", "LIVE"]
    # The original's default lambda is 2.0 and the live share 0.25.
    assert dlg.ui.landa.value() == pytest.approx(2.0)
    assert dlg.ui.live_percentage_spinbox.value() == pytest.approx(0.25)


def test_create_passes_the_groups_and_lambda_to_the_library(qtbot, monkeypatch):
    etabs = _Etabs()
    dlg = NonlinearDeflectionCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.dead_combobox.setCurrentText("DEAD")
    dlg.ui.live_combobox.setCurrentText("LIVE")
    dlg.ui.landa.setValue(1.5)
    dlg.ui.live_percentage_spinbox.setValue(0.3)

    # The dialog confirms with a modal box; skip it in the test.
    monkeypatch.setattr(
        "civiltools.gui.dialogs.nonlinear_deflection_combinations_dialog.QMessageBox.information",
        lambda *a, **k: None,
    )
    dlg._create()

    assert len(etabs.area.calls) == 1
    call = etabs.area.calls[0]
    assert call["dead"] == ["DEAD"]
    assert call["lives"] == ["LIVE"]
    # The only super-dead pattern in the model is preselected by the combo.
    assert call["supper_dead"] == ["SDEAD"]
    assert call["landa"] == pytest.approx(1.5)
    assert call["lives_percentage"] == pytest.approx(0.3)


def test_a_typed_live_pattern_is_created_before_use(qtbot, monkeypatch):
    etabs = _Etabs()
    dlg = NonlinearDeflectionCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.live_combobox.setCurrentText("NEW_LIVE")
    monkeypatch.setattr(
        "civiltools.gui.dialogs.nonlinear_deflection_combinations_dialog.QMessageBox.information",
        lambda *a, **k: None,
    )
    dlg._create()

    assert etabs.load_patterns.get_load_type("NEW_LIVE") == 3
    assert etabs.area.calls[0]["lives"] == ["NEW_LIVE"]

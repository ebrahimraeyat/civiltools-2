"""Tests for the Create Push Combo port.

Ported from civilTools/py_widget/define/create_load_combination.py.
"""

from __future__ import annotations

import pytest

from civiltools.gui.dialogs.push_load_combination_dialog import (
    DEFAULT_NAMES,
    ENVELOPE,
    PushLoadCombinationDialog,
)


class _LoadCombinations:
    def __init__(self, by_type):
        self._by_type = by_type
        self.added = []

    def get_load_combinations_of_type(self, load_type):
        return self._by_type.get(load_type, [])

    def add_load_combination(self, combo_name, load_case_names, scale_factor, type_):
        self.added.append((combo_name, list(load_case_names), scale_factor, type_))
        return 0


class _Database:
    def __init__(self, by_design=None):
        self._by_design = by_design or {}

    def get_design_load_combinations(self, type_):
        return self._by_design.get(type_)


class _Etabs:
    def __init__(self, by_type=None, by_design=None):
        self.load_combinations = _LoadCombinations(by_type or {})
        self.database = _Database(by_design)


ALL = ["COMB1", "COMB2", "COMB3"]


def test_command_is_registered_under_define():
    from civiltools.commands import REGISTRY

    assert "create_push_load_combination" in REGISTRY
    cmd = REGISTRY["create_push_load_combination"]
    assert cmd.menu_path == "Define"
    assert cmd.dialog_class.endswith("PushLoadCombinationDialog")


def test_default_names_match_the_original():
    assert DEFAULT_NAMES == {"SEISMIC": "PUSH_SEISMIC", "GRAVITY": "PUSH_GRAV"}


def test_default_combination_type_is_envelope():
    """The original always passed type_=1 (envelope)."""
    assert ENVELOPE == 1


def test_dialog_loads_its_ui_and_lists_every_combination(qtbot):
    etabs = _Etabs(by_type={"ALL": ALL})
    dlg = PushLoadCombinationDialog(etabs)
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Create Push Load Combination"
    listed = [
        dlg.ui.load_combinations_list.item(i).text()
        for i in range(dlg.ui.load_combinations_list.count())
    ]
    assert listed == sorted(ALL)


def test_seismic_radio_names_the_combination(qtbot):
    etabs = _Etabs(by_type={"ALL": ALL, "SEISMIC": ["COMB2"]})
    dlg = PushLoadCombinationDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.seismic_load_type.click()

    assert dlg.ui.combo_name.text() == "PUSH_SEISMIC"
    listed = [
        dlg.ui.load_combinations_list.item(i).text()
        for i in range(dlg.ui.load_combinations_list.count())
    ]
    assert listed == ["COMB2"]


def test_gravity_radio_names_the_combination(qtbot):
    etabs = _Etabs(by_type={"ALL": ALL, "GRAVITY": ["COMB1"]})
    dlg = PushLoadCombinationDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.gravity_load_type.click()

    assert dlg.ui.combo_name.text() == "PUSH_GRAV"


def test_create_writes_an_envelope_with_the_chosen_cases(qtbot, monkeypatch):
    etabs = _Etabs(by_type={"ALL": ALL})
    dlg = PushLoadCombinationDialog(etabs)
    qtbot.addWidget(dlg)

    list_widget = dlg.ui.load_combinations_list
    for i in range(list_widget.count()):
        if list_widget.item(i).text() in ("COMB1", "COMB3"):
            list_widget.item(i).setSelected(True)
    dlg.ui.combo_name.setText("PUSH_X")
    dlg.ui.scale_factor.setValue(1.5)

    monkeypatch.setattr(
        "civiltools.gui.dialogs.push_load_combination_dialog.QMessageBox.information",
        lambda *a, **k: None,
    )
    dlg._create()

    assert etabs.load_combinations.added == [
        ("PUSH_X", ["COMB1", "COMB3"], pytest.approx(1.5), 1)
    ]


def test_create_does_nothing_without_a_selection(qtbot):
    etabs = _Etabs(by_type={"ALL": ALL})
    dlg = PushLoadCombinationDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.combo_name.setText("PUSH_X")
    dlg._create()

    assert etabs.load_combinations.added == []

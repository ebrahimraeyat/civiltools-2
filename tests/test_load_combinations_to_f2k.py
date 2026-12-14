"""Tests for the Add Load Combinations to F2K port.

Ported from civilTools/py_widget/define/load_combinations_to_f2k.py.
"""

from __future__ import annotations

import pytest

from civiltools.gui.dialogs.load_combinations_to_f2k_dialog import (
    LoadCombinationsToF2kDialog,
    combinations_for,
    with_f2k_suffix,
)


class _FakeLoadCombinations:
    def __init__(self, by_type):
        self._by_type = by_type
        self.calls = []

    def get_load_combinations_of_type(self, load_type):
        self.calls.append(load_type)
        return self._by_type.get(load_type, [])


class _FakeDatabase:
    def __init__(self, by_design):
        self._by_design = by_design
        self.calls = []

    def get_design_load_combinations(self, type_):
        self.calls.append(type_)
        return self._by_design.get(type_)


class _FakeEtabs:
    def __init__(self, by_type=None, by_design=None):
        self.load_combinations = _FakeLoadCombinations(by_type or {})
        self.database = _FakeDatabase(by_design or {})


ALL = ["COMB1", "COMB2", "COMB3", "COMB4"]


def test_all_load_type_returns_every_combination():
    etabs = _FakeEtabs(by_type={"ALL": ALL})
    assert combinations_for(etabs, "ALL") == sorted(ALL)
    assert etabs.load_combinations.calls == ["ALL"]
    assert etabs.database.calls == []


def test_seismic_load_type_is_passed_through_to_the_library():
    etabs = _FakeEtabs(by_type={"SEISMIC": ["COMB2", "COMB4"]})
    assert combinations_for(etabs, "SEISMIC") == ["COMB2", "COMB4"]
    assert etabs.load_combinations.calls == ["SEISMIC"]


def test_design_type_intersects_the_load_type_result():
    etabs = _FakeEtabs(
        by_type={"ALL": ALL},
        by_design={"concrete": ["COMB1", "COMB3", "COMB9"]},
    )
    assert combinations_for(etabs, "ALL", "concrete") == ["COMB1", "COMB3"]
    assert etabs.database.calls == ["concrete"]


def test_a_design_type_without_combinations_yields_none():
    """The original replaced a None design table with [] rather than crashing."""
    etabs = _FakeEtabs(by_type={"ALL": ALL}, by_design={"steel": None})
    assert combinations_for(etabs, "ALL", "steel") == []


def test_missing_load_combinations_list_is_treated_as_empty():
    etabs = _FakeEtabs(by_type={"ALL": None})
    assert combinations_for(etabs, "ALL") == []


def test_unknown_load_type_raises_rather_than_silently_using_all():
    etabs = _FakeEtabs(by_type={"ALL": ALL})
    with pytest.raises(ValueError, match="Unknown load type"):
        combinations_for(etabs, "EARTHQUAKE")


def test_unknown_design_type_raises():
    etabs = _FakeEtabs(by_type={"ALL": ALL})
    with pytest.raises(ValueError, match="Unknown design type"):
        combinations_for(etabs, "ALL", "masonry")


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("C:/safe/model.f2k", "C:/safe/model.f2k"),
        ("C:/safe/model.F2K", "C:/safe/model.F2K"),
        ("C:/safe/model", "C:/safe/model.f2k"),
        ("  C:/safe/model  ", "C:/safe/model.f2k"),
        ("", ""),
    ],
)
def test_with_f2k_suffix(typed, expected):
    assert with_f2k_suffix(typed) == expected


def test_command_is_registered_under_define():
    from civiltools.commands import REGISTRY

    assert "load_combinations_to_f2k" in REGISTRY
    cmd = REGISTRY["load_combinations_to_f2k"]
    assert cmd.menu_path == "Define"
    assert cmd.dialog_class.endswith("LoadCombinationsToF2kDialog")


def test_dialog_loads_its_ui_and_lists_all_combinations(qtbot):
    etabs = _FakeEtabs(by_type={"ALL": ALL})
    dlg = LoadCombinationsToF2kDialog(etabs)
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Add Load Combinations to F2K File"
    assert dlg.ui.all_load_type.isChecked()
    assert not dlg.ui.design_type_group.isChecked()
    listed = [
        dlg.ui.load_combinations_list.item(i).text()
        for i in range(dlg.ui.load_combinations_list.count())
    ]
    assert listed == sorted(ALL)


def test_switching_load_type_refills_the_list(qtbot):
    etabs = _FakeEtabs(by_type={"ALL": ALL, "SEISMIC": ["COMB2"]})
    dlg = LoadCombinationsToF2kDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.seismic_load_type.click()

    listed = [
        dlg.ui.load_combinations_list.item(i).text()
        for i in range(dlg.ui.load_combinations_list.count())
    ]
    assert listed == ["COMB2"]


def test_ticks_design_type_narrows_the_list(qtbot):
    etabs = _FakeEtabs(
        by_type={"ALL": ALL},
        by_design={"concrete": ["COMB1", "COMB4"]},
    )
    dlg = LoadCombinationsToF2kDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.design_type_group.setChecked(True)
    dlg._fill_load_combinations()

    listed = [
        dlg.ui.load_combinations_list.item(i).text()
        for i in range(dlg.ui.load_combinations_list.count())
    ]
    assert listed == ["COMB1", "COMB4"]

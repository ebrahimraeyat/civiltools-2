"""Tests for the Create Load Combinations dialog.

Ported from civilTools/py_widget/define/create_load_combinations.py.
"""

from __future__ import annotations

import json

import pytest

from civiltools.gui.dialogs.create_load_combinations_dialog import (
    CreateLoadCombinationsDialog,
    collect_equivalent_loads,
    combo_type_int,
    format_missing_loadcases_message,
    get_acc,
)

_MODULE = "civiltools.gui.dialogs.create_load_combinations_dialog"


def _patch_messages(monkeypatch):
    calls = {"warning": [], "critical": [], "information": []}
    for kind in calls:
        monkeypatch.setattr(
            f"{_MODULE}.QMessageBox.{kind}",
            lambda *args, _kind=kind, **kwargs: calls[_kind].append((args, kwargs)),
        )
    return calls


def _full_selection():
    return {
        "dead_combobox": "DEAD",
        "sdead_combobox": "SDEAD",
        "partition_dead_combobox": "PD",
        "live_combobox": "LIVE",
        "live_parking_combobox": "PARK",
        "lred_combobox": "LRED",
        "partition_live_combobox": "PL",
        "live5_combobox": "LIVE5",
        "lred5_combobox": "LRED5",
        "lroof_combobox": "LROOF",
        "snow_combobox": "SNOW",
        "ex_combobox": "EX",
        "exp_combobox": "EXP",
        "exn_combobox": "EXN",
        "ey_combobox": "EY",
        "eyp_combobox": "EYP",
        "eyn_combobox": "EYN",
        "ev_combobox": "EV",
    }


# ── pure helpers ────────────────────────────────────────────────────────
def test_get_acc_maps_risk_levels_and_rejects_unknown():
    assert get_acc("خیلی زیاد") == 0.35
    assert get_acc("زیاد") == 0.30
    assert get_acc("متوسط") == 0.25
    assert get_acc("کم") == 0.20
    with pytest.raises(ValueError, match="Unknown risk level"):
        get_acc("نامعتبر")


def test_combo_type_int_normalises_library_strings():
    assert combo_type_int("Linear Add") == 0
    assert combo_type_int("envelope") == 1
    assert combo_type_int(3) == 3
    with pytest.raises(ValueError, match="Unknown load combination type"):
        combo_type_int("Something else")


def test_collect_equivalent_loads_groups_and_missing_patterns():
    groups, to_add = collect_equivalent_loads(
        _full_selection(),
        {"DEAD"},
        partition_dead=True,
        partition_live=True,
    )
    assert groups["Dead"] == ["DEAD", "SDEAD", "PD"]
    assert groups["L"] == ["LIVE", "PARK", "LRED", "PL"]
    assert groups["L_5"] == ["LIVE5", "LRED5"]
    assert groups["RoofLive"] == ["LROOF"]
    assert groups["Snow"] == ["SNOW"]
    for key in ("EX", "EXP", "EXN", "EY", "EYP", "EYN"):
        assert groups[key] == [key]
    assert groups["EV"] == ["EV"]
    assert "EX1" not in groups
    assert "HXP" not in groups

    # DEAD already exists; the rest need creating with the original types.
    assert ("DEAD", 1, 1) not in to_add
    assert ("SDEAD", 2, 0) in to_add
    assert ("PD", 1, 0) in to_add
    assert ("PARK", 3, 0) in to_add
    assert ("LRED", 4, 0) in to_add
    assert ("LIVE5", 3, 0) in to_add
    assert ("LRED5", 4, 0) in to_add
    assert ("LROOF", 11, 0) in to_add
    assert ("SNOW", 7, 0) in to_add
    assert ("EX", 5, 0) in to_add
    assert ("EV", 8, 0) in to_add


def test_collect_equivalent_loads_respects_condition_flags():
    selection = _full_selection()
    selection.update({
        "ex1_combobox": "EX1",
        "exp1_combobox": "EXP1",
        "exn1_combobox": "EXN1",
        "ey1_combobox": "EY1",
        "eyp1_combobox": "EYP1",
        "eyn1_combobox": "EYN1",
        "hxp_combobox": "HXP",
        "hxn_combobox": "HXN",
        "hyp_combobox": "HYP",
        "hyn_combobox": "HYN",
    })
    groups, to_add = collect_equivalent_loads(
        selection,
        set(),
        partition_dead=False,
        partition_live=False,
        second_system=True,
        dynamic_loads={"SX": ["SX_LC"], "AngularDynamic": ["Spec1"]},
        retaining_wall=True,
    )
    assert groups["Dead"] == ["DEAD", "SDEAD"]
    assert groups["L"] == ["LIVE", "PARK", "LRED"]
    assert groups["EX1"] == ["EX1"]
    assert groups["EYN1"] == ["EYN1"]
    assert groups["SX"] == ["SX_LC"]
    assert groups["AngularDynamic"] == ["Spec1"]
    assert groups["HXP"] == ["HXP"]
    assert groups["HYN"] == ["HYN"]
    assert ("EX1", 5, 0) in to_add
    assert ("HXP", 8, 0) in to_add
    # Dynamic entries are load cases, not load patterns to add.
    assert all(entry[0] != "SX_LC" for entry in to_add)


def test_collect_equivalent_loads_skips_empty_and_duplicate_added_names():
    selection = {
        "dead_combobox": "DEAD",
        "live_combobox": "LIVE",
        "ev_combobox": "",
    }
    groups, to_add = collect_equivalent_loads(selection, set())
    assert groups == {"Dead": ["DEAD"], "L": ["LIVE"]}
    assert to_add == [("DEAD", 1, 1), ("LIVE", 3, 0)]

    # The same missing name picked for two groups is only created once.
    selection = {"dead_combobox": "SHARED", "live_combobox": "SHARED"}
    groups, to_add = collect_equivalent_loads(selection, set())
    assert groups == {"Dead": ["SHARED"], "L": ["SHARED"]}
    assert to_add == [("SHARED", 1, 1)]


def test_format_missing_loadcases_message_lists_names():
    message = format_missing_loadcases_message({"B_CASE", "A_CASE"})
    assert "A_CASE" in message
    assert "B_CASE" in message


# ── fake ETABS ──────────────────────────────────────────────────────────
class _SapLoadPatterns:
    def __init__(self, patterns):
        self._patterns = patterns

    def GetLoadType(self, name):  # noqa: N802 - ETABS COM method name
        return (self._patterns.types.get(name),)


class _SapModel:
    def __init__(self, patterns, settings):
        self.LoadPatterns = _SapLoadPatterns(patterns)
        self._settings = settings

    def GetProjectInfo(self, _index):  # noqa: N802 - ETABS COM method name
        return (0, "Company Name", [json.dumps(self._settings)])


class _LoadPatterns:
    def __init__(self, types):
        self.types = dict(types)
        self.added = []

    def get_load_patterns(self):
        return list(self.types)

    def get_load_type(self, name):
        return self.types.get(name)

    def add(self, name, load_type, self_wt_multiplier=0, add_analysis_case=True):
        self.added.append((name, load_type, self_wt_multiplier))
        self.types[name] = load_type
        return 0

    def get_seismic_load_patterns(self, drifts=False):
        if drifts:
            return tuple(set() for _ in range(6))
        # (xdir, xdir_minus, xdir_plus, ydir, ydir_minus, ydir_plus)
        return ({"EX"}, {"EXN"}, {"EXP"}, {"EY"}, {"EYN"}, {"EYP"})


class _LoadCases:
    def __init__(self, cases):
        self.cases = list(cases)

    def get_load_cases(self):
        return list(self.cases)


class _LoadCombinations:
    def __init__(self, data):
        self.data = data
        self.calls = []
        self.applied = []

    def generate_concrete_load_combinations(self, **kwargs):
        self.calls.append(kwargs)
        return list(self.data)

    def apply_load_combinations(self, data, overwrite_existing=True):
        self.applied.append((list(data), overwrite_existing))
        return list(dict.fromkeys(data[0::4]))


_DEFAULT_PATTERNS = {
    "DEAD": 1,
    "SDEAD": 2,
    "PART": 1,
    "LIVE": 3,
    "LIVE5": 3,
    "PARK": 3,
    "LRED": 4,
    "LROOF": 11,
    "SNOW": 7,
    "MASS": 8,
    "EV": 8,
    "EX": 5,
    "EXP": 5,
    "EXN": 5,
    "EY": 5,
    "EYP": 5,
    "EYN": 5,
}


class _Etabs:
    def __init__(self, settings=None, data=None, cases=None):
        self.settings = dict(settings or {})
        self.load_patterns = _LoadPatterns(_DEFAULT_PATTERNS)
        self.SapModel = _SapModel(self.load_patterns, self.settings)
        self.load_cases = _LoadCases(cases or [])
        self.load_combinations = _LoadCombinations(
            data if data is not None else []
        )
        self.dynamic = ("SX", "SXE", "SY", "SYE")
        self.angular = {}
        self.unlock_calls = 0

    def get_filename(self):
        return "model.edb"

    def get_filename_with_suffix(self):
        return "model.edb"

    def unlock_model(self):
        self.unlock_calls += 1

    def get_dynamic_loadcases(self, d=None):
        return self.dynamic

    def get_angular_dynamic_loadcases(self, d=None):
        return self.angular

    def get_first_system_seismic(self, d=None):
        return ("EX", "EXN", "EXP", "EY", "EYN", "EYP")

    def get_second_system_seismic(self, d=None):
        return ("EX", "EXN", "EXP", "EY", "EYN", "EYP")

    def get_first_system_seismic_drift(self, d=None):
        return ("EX", "EXN", "EXP", "EY", "EYN", "EYP")

    def get_second_system_seismic_drift(self, d=None):
        return ("EX", "EXN", "EXP", "EY", "EYN", "EYP")


_STATIC_SETTINGS = {
    "dynamic_analysis_groupbox": False,
    "activate_second_system": False,
    "retaining_wall_groupbox": False,
    "dead_combobox": "DEAD",
    "sdead_combobox": "SDEAD",
    "live_combobox": "LIVE",
    "live_parking_combobox": "PARK",
    "lred_combobox": "LRED",
    "live5_combobox": "LIVE5",
    "lroof_combobox": "LROOF",
    "snow_combobox": "SNOW",
    "ev_combobox": "EV",
    "ex_combobox": "EX",
    "exp_combobox": "EXP",
    "exn_combobox": "EXN",
    "ey_combobox": "EY",
    "eyp_combobox": "EYP",
    "eyn_combobox": "EYN",
    "rhox_combobox": "1.2",
    "rhoy_combobox": "1",
    "rhox1_combobox": "1.2",
    "rhoy1_combobox": "1",
    "risk_level": "زیاد",
    "importance_factor": "1.2",
}


_DATA = [
    "Static-1", "Linear Add", "DEAD", 1.2,
    "Static-1", "Linear Add", "LIVE", 1.6,
    "Static-2", "Linear Add", "DEAD", 0.9,
    "Static-2", "Linear Add", "EX", 1.0,
]


def test_dialog_fills_patterns_and_seismic_combos(qtbot):
    etabs = _Etabs()
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    dead_items = [
        dlg.ui.dead_combobox.itemText(i) for i in range(dlg.ui.dead_combobox.count())
    ]
    assert dead_items == ["DEAD", "PART"]
    live_items = [
        dlg.ui.live_combobox.itemText(i) for i in range(dlg.ui.live_combobox.count())
    ]
    assert live_items[0] == ""
    assert {"LIVE", "LIVE5", "PARK", "LRED", "LROOF"} <= set(live_items)
    assert dlg.ui.live5_combobox.currentText() == "LIVE5"
    assert dlg.ui.ev_combobox.currentText() == "EV"
    assert dlg.ui.mass_combobox.currentText() == "MASS"
    for widget_name, expected in (
        ("ex_combobox", "EX"),
        ("exp_combobox", "EXP"),
        ("exn_combobox", "EXN"),
        ("ey_combobox", "EY"),
        ("eyp_combobox", "EYP"),
        ("eyn_combobox", "EYN"),
    ):
        assert getattr(dlg.ui, widget_name).currentText() == expected
    # Dynamic is checked by default in the UI, so the prefix follows it.
    assert dlg.ui.dynamic_analysis_groupbox.isChecked()
    assert dlg.ui.prefix.text() == "Dynamic-"


def test_create_calls_library_without_equal_and_previews_tree(qtbot, monkeypatch):
    messages = _patch_messages(monkeypatch)
    etabs = _Etabs(
        settings=_STATIC_SETTINGS,
        data=_DATA,
        cases=["DEAD", "LIVE", "EX"],
    )
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)
    dlg.ui.code_combobox.setCurrentText("CSA")

    dlg._create()

    assert len(etabs.load_combinations.calls) == 1
    kwargs = etabs.load_combinations.calls[0]
    assert "equal" not in kwargs
    assert "type_" not in kwargs
    assert etabs.unlock_calls == 1

    assert kwargs["equivalent_loads"] == {
        "Dead": ["DEAD", "SDEAD"],
        "L": ["LIVE", "PARK", "LRED"],
        "L_5": ["LIVE5"],
        "RoofLive": ["LROOF"],
        "Snow": ["SNOW"],
        "EX": ["EX"],
        "EXP": ["EXP"],
        "EXN": ["EXN"],
        "EY": ["EY"],
        "EYP": ["EYP"],
        "EYN": ["EYN"],
        "EV": ["EV"],
    }
    assert kwargs["prefix"] == "Static-"
    assert kwargs["suffix"] == ""
    assert kwargs["rho_x"] == pytest.approx(1.2)
    assert kwargs["rho_y"] == pytest.approx(1.0)
    assert kwargs["rho_x1"] == pytest.approx(1.2)
    assert kwargs["rho_y1"] == pytest.approx(1.0)
    assert kwargs["design_type"] == "LRFD"
    assert kwargs["separate_direction"] is False
    assert kwargs["ev_negative"] is True
    assert kwargs["A"] == pytest.approx(0.30)
    assert kwargs["I"] == pytest.approx(1.2)
    assert kwargs["sequence_numbering"] is False
    assert kwargs["add_notional_loads"] is False
    assert kwargs["retaining_wall"] is False
    assert kwargs["omega_x"] == 0
    assert kwargs["omega_y"] == 0
    assert kwargs["omega_x1"] == 0
    assert kwargs["omega_y1"] == 0
    assert kwargs["code"] == "CSA"
    assert kwargs["dynamic"] == ""

    model = dlg.ui.load_combinations_view.model()
    assert model.rowCount() == 2
    assert model.columnCount() == 2
    root1 = model.item(0)
    assert root1.text() == "Static-1"
    assert root1.rowCount() == 2
    assert root1.child(0).text() == "DEAD"
    assert root1.child(1).text() == "LIVE"
    assert root1.child(0, 1).text() == "1.2"
    assert root1.child(1, 1).text() == "1.6"
    root2 = model.item(1)
    assert root2.text() == "Static-2"
    assert root2.child(1).text() == "EX"
    assert messages["warning"] == []
    assert messages["critical"] == []


def test_missing_patterns_are_created_before_generation(qtbot, monkeypatch):
    _patch_messages(monkeypatch)
    etabs = _Etabs(
        settings={"dynamic_analysis_groupbox": False, "activate_second_system": False},
        data=_DATA,
        cases=["DEAD", "LIVE", "EX"],
    )
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)
    dlg.ui.dead_combobox.setCurrentText("NEW_DEAD")
    dlg.ui.live_combobox.setCurrentText("NEW_LIVE")
    dlg.ui.ev_combobox.setCurrentText("NEW_EV")

    dlg._create()

    assert etabs.load_patterns.added == [
        ("NEW_DEAD", 1, 1),
        ("NEW_LIVE", 3, 0),
        ("NEW_EV", 8, 0),
    ]
    groups = etabs.load_combinations.calls[0]["equivalent_loads"]
    assert groups["Dead"][0] == "NEW_DEAD"
    assert groups["L"][0] == "NEW_LIVE"
    assert groups["EV"] == ["NEW_EV"]


def test_dynamic_100_30_uses_project_settings_loadcases(qtbot, monkeypatch):
    _patch_messages(monkeypatch)
    etabs = _Etabs(
        settings={"dynamic_analysis_groupbox": True, "activate_second_system": False},
        data=_DATA,
        cases=["DEAD", "LIVE", "EX"],
    )
    etabs.dynamic = ("SX_LC", "SXE_LC", "SY_LC", "SYE_LC")
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)
    assert dlg.ui.prefix.text() == "Dynamic-"

    dlg._create()

    kwargs = etabs.load_combinations.calls[0]
    assert kwargs["dynamic"] == "100-30"
    eq = kwargs["equivalent_loads"]
    assert eq["SX"] == ["SX_LC"]
    assert eq["SXE"] == ["SXE_LC"]
    assert eq["SY"] == ["SY_LC"]
    assert eq["SYE"] == ["SYE_LC"]


def test_angular_mode_maps_spectra(qtbot, monkeypatch):
    _patch_messages(monkeypatch)
    etabs = _Etabs(
        settings={"dynamic_analysis_groupbox": True, "activate_second_system": False},
        data=_DATA,
        cases=["DEAD", "LIVE", "EX"],
    )
    etabs.angular = {"0": ("SC0", "SpecA"), "90": ("SC90", "SpecB")}
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)
    dlg.ui.angular_response_spectrum_checkbox.setChecked(True)
    dlg._set_prefix_name()

    assert dlg.ui.prefix.text() == "Angular-"
    dlg._create()

    kwargs = etabs.load_combinations.calls[0]
    assert kwargs["dynamic"] == "angular"
    assert kwargs["equivalent_loads"]["AngularDynamic"] == ["SpecA", "SpecB"]
    assert "SX" not in kwargs["equivalent_loads"]


def test_asd_click_updates_prefix_and_options(qtbot, monkeypatch):
    _patch_messages(monkeypatch)
    etabs = _Etabs(
        settings=_STATIC_SETTINGS,
        data=_DATA,
        cases=["DEAD", "LIVE", "EX"],
    )
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.add_notional.setChecked(True)
    dlg.ui.asd.click()
    assert dlg.ui.prefix.text() == "Soil-Static-"
    assert not dlg.ui.ev_negative.isChecked()
    assert not dlg.ui.add_notional.isChecked()
    assert not dlg.ui.add_notional.isEnabled()

    dlg._create()
    kwargs = etabs.load_combinations.calls[0]
    assert kwargs["design_type"] == "ASD"
    assert kwargs["ev_negative"] is False
    assert kwargs["add_notional_loads"] is False

    dlg.ui.lrfd.click()
    assert dlg.ui.prefix.text() == "Static-"
    assert dlg.ui.ev_negative.isChecked()
    assert dlg.ui.add_notional.isEnabled()


def test_partition_checkboxes_are_mutually_exclusive(qtbot):
    etabs = _Etabs(settings={"dynamic_analysis_groupbox": False})
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    # The UI starts with partition-dead checked.
    assert dlg.ui.partition_dead_checkbox.isChecked()
    dlg.ui.partition_dead_checkbox.setChecked(False)
    assert dlg.ui.partition_live_checkbox.isChecked()
    assert not dlg.ui.partition_dead_combobox.isEnabled()
    assert dlg.ui.partition_live_combobox.isEnabled()

    dlg.ui.partition_live_checkbox.setChecked(False)
    assert dlg.ui.partition_dead_checkbox.isChecked()
    assert dlg.ui.partition_dead_combobox.isEnabled()
    assert not dlg.ui.partition_live_combobox.isEnabled()


def test_ostan_city_updates_risk_level(qtbot):
    etabs = _Etabs(settings={"dynamic_analysis_groupbox": False})
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    ostan_index = dlg.ui.ostan.findText("آذربایجان شرقی")
    assert ostan_index >= 0
    dlg.ui.ostan.setCurrentIndex(ostan_index)
    city_index = dlg.ui.city.findText("آذرشهر")
    assert city_index >= 0
    dlg.ui.city.setCurrentIndex(city_index)
    # آذرشهر is A=2 -> زیاد
    assert dlg.ui.risk_level.currentText() == "زیاد"

    dlg.ui.city.setCurrentIndex(dlg.ui.city.findText("آمند"))
    # آمند is A=1 -> خیلی زیاد
    assert dlg.ui.risk_level.currentText() == "خیلی زیاد"


def test_export_warns_and_skips_when_load_cases_are_missing(qtbot, monkeypatch):
    messages = _patch_messages(monkeypatch)
    data = [
        "Static-1", "Linear Add", "DEAD", 1.2,
        "Static-1", "Linear Add", "MISSING_CASE", 1.0,
    ]
    etabs = _Etabs(settings=_STATIC_SETTINGS, data=data, cases=["DEAD"])
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg._create()
    assert len(messages["warning"]) == 1
    assert "MISSING_CASE" in messages["warning"][0][0][2]

    dlg._export_to_etabs()
    # Still not exported; the warning is shown again.
    assert len(messages["warning"]) == 2
    assert etabs.load_combinations.applied == []
    assert dlg.result is None


def test_export_normalises_type_and_accepts(qtbot, monkeypatch):
    messages = _patch_messages(monkeypatch)
    etabs = _Etabs(
        settings=_STATIC_SETTINGS,
        data=_DATA,
        cases=["DEAD", "LIVE", "EX"],
    )
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg._create()
    dlg._export_to_etabs()

    assert len(etabs.load_combinations.applied) == 1
    applied_data, overwrite = etabs.load_combinations.applied[0]
    assert overwrite is True
    assert applied_data == [
        "Static-1", 0, "DEAD", 1.2,
        "Static-1", 0, "LIVE", 1.6,
        "Static-2", 0, "DEAD", 0.9,
        "Static-2", 0, "EX", 1.0,
    ]
    assert len(messages["information"]) == 1
    info_text = messages["information"][0][0][2]
    assert "2" in info_text
    assert "model.edb" in info_text

    result = dlg.result
    assert result is not None
    assert result.ok is True
    assert "2 load combinations" in result.summary
    assert "model.edb" in result.summary


def test_export_without_create_generates_first(qtbot, monkeypatch):
    _patch_messages(monkeypatch)
    etabs = _Etabs(
        settings=_STATIC_SETTINGS,
        data=_DATA,
        cases=["DEAD", "LIVE", "EX"],
    )
    dlg = CreateLoadCombinationsDialog(etabs)
    qtbot.addWidget(dlg)

    dlg._export_to_etabs()

    assert len(etabs.load_combinations.calls) == 1
    assert len(etabs.load_combinations.applied) == 1
    assert dlg.result is not None
    assert dlg.result.ok is True

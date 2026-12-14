"""Tests for the Slab Deflection port.

Ported from civilTools/py_widget/control/control_deflection_of_slab.py.
"""

from __future__ import annotations

import pandas as pd
import pytest

from civiltools.gui.dialogs.slab_deflection_dialog import (
    LIVE,
    ROOF_LIVE,
    SNOW,
    collect_equivalent_loads,
    summarise_mesh_results,
)


def _selection(**kwargs):
    keys = (
        "dead_combobox",
        "sdead_combobox",
        "partition_combobox",
        "live_combobox",
        "lred_combobox",
        "live5_combobox",
        "lroof_combobox",
        "snow_combobox",
    )
    return {k: kwargs.get(k, "") for k in keys}


def test_dead_and_supper_dead_are_split_as_the_original_did():
    groups, _ = collect_equivalent_loads(
        _selection(dead_combobox="DEAD", sdead_combobox="SDEAD", partition_combobox="PART"),
        existing_patterns={"DEAD", "SDEAD", "PART"},
    )
    assert groups["dead"] == ["DEAD"]
    assert groups["supper_dead"] == ["SDEAD", "PART"]


def test_partition_alone_still_forms_the_supper_dead_group():
    groups, _ = collect_equivalent_loads(
        _selection(partition_combobox="PART"), existing_patterns={"PART"}
    )
    assert groups["supper_dead"] == ["PART"]
    assert "dead" not in groups


def test_every_live_group_ends_up_in_one_lives_list():
    groups, _ = collect_equivalent_loads(
        _selection(
            live_combobox="LIVE",
            lred_combobox="LRED",
            live5_combobox="LIVE5",
            lroof_combobox="ROOF",
            snow_combobox="SNOW",
        ),
        existing_patterns={"LIVE", "LRED", "LIVE5", "ROOF", "SNOW"},
    )
    # L, L_5, RoofLive and Snow are kept apart here because the caller
    # concatenates them, exactly as the original did.
    assert groups["lives"] == ["LIVE", "LRED"]
    assert groups["lives_5"] == ["LIVE5"]
    assert groups["RoofLive"] == ["ROOF"]
    assert groups["Snow"] == ["SNOW"]


def test_missing_patterns_are_created_with_the_original_type_numbers():
    _, to_add = collect_equivalent_loads(
        _selection(
            live_combobox="NEW_LIVE",
            lred_combobox="NEW_LRED",
            live5_combobox="NEW_LIVE5",
            lroof_combobox="NEW_ROOF",
            snow_combobox="NEW_SNOW",
        ),
        existing_patterns=set(),
    )
    assert to_add == [
        ("NEW_LIVE", LIVE),
        ("NEW_LRED", 4),
        ("NEW_LIVE5", LIVE),
        ("NEW_ROOF", ROOF_LIVE),
        ("NEW_SNOW", SNOW),
    ]


def test_existing_patterns_are_not_created_again():
    _, to_add = collect_equivalent_loads(
        _selection(live_combobox="LIVE"), existing_patterns={"LIVE"}
    )
    assert to_add == []


def test_parking_is_ignored_like_the_original():
    groups, to_add = collect_equivalent_loads(
        _selection(live_parking_combobox="PARK"), existing_patterns=set()
    )
    assert groups == {}
    assert to_add == []


def test_empty_selection_yields_nothing():
    groups, to_add = collect_equivalent_loads(_selection(), existing_patterns=set())
    assert groups == {}
    assert to_add == []


def test_mesh_results_become_a_table_sorted_by_absolute_dz():
    mesh = {
        "Nodes": {"1": (0.0, 0.0, 0.0), "2": (1.0, 0.0, 0.0), "3": (2.0, 0.0, 0.0)},
        "Results": [
            {
                "time": 1,
                "disp": {
                    "1": (0.1, 0.2, -5.0),
                    "2": (0.0, 0.0, 1.0),
                    "3": (0.0, 0.0, 3.0),
                },
            }
        ],
    }
    df = summarise_mesh_results(mesh)

    assert list(df.columns) == ["Node", "X", "Y", "Z", "dx", "dy", "dz"]
    assert list(df["Node"]) == ["1", "3", "2"]
    assert df.iloc[0]["dz"] == -5.0


def test_mesh_without_results_still_produces_the_node_rows():
    mesh = {"Nodes": {"1": (0.0, 0.0, 0.0)}, "Results": []}
    df = summarise_mesh_results(mesh)

    assert len(df) == 1
    assert pd.isna(df.iloc[0]["dz"])


def test_empty_mesh_yields_an_empty_frame_with_columns():
    df = summarise_mesh_results({})
    assert df.empty
    assert "dz" in df.columns


def test_command_is_registered_under_control():
    from civiltools.commands import REGISTRY

    assert "slab_deflection" in REGISTRY
    cmd = REGISTRY["slab_deflection"]
    assert cmd.menu_path == "Control"
    assert cmd.dialog_class.endswith("SlabDeflectionDialog")


def test_dialog_loads_its_ui_and_fills_the_live_combos(qtbot):
    from civiltools.gui.dialogs.slab_deflection_dialog import SlabDeflectionDialog

    class _Patterns:
        _types = {"DEAD": 1, "LIVE": 3, "LRED": 4, "ROOF": 11}

        def get_load_patterns(self):
            return list(self._types)

        def get_load_type(self, name):
            return self._types[name]

    class _Etabs:
        load_patterns = _Patterns()

    dlg = SlabDeflectionDialog(_Etabs())
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Slab Deflection"
    live_items = [dlg.ui.live_combobox.itemText(i) for i in range(dlg.ui.live_combobox.count())]
    assert live_items == ["", "LIVE", "LRED", "ROOF"]
    # Section defaults are the original's, in centimetres.
    assert dlg.ui.s1_spinbox.value() == pytest.approx(80)
    assert dlg.ui.d_spinbox.value() == pytest.approx(30)
    assert dlg.ui.live_percentage_spinbox.value() == pytest.approx(0.25)

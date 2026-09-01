"""Tests for slab-rebar drawing set application."""

from __future__ import annotations

from civiltools.config import Settings, default_slab_rebar_drawing_values
from civiltools.gui.dialogs.slab_rebar_plan_dialog import SlabRebarPlanDialog


def test_named_drawing_set_applies_all_parameter_groups(qtbot, tmp_path):
    settings = Settings(path=tmp_path / "settings.json")
    values = default_slab_rebar_drawing_values()
    values.update(
        {
            "layers": ["B", "Other"],
            "separate_layers": True,
            "top": False,
            "bottom": True,
            "apply_min_reinforcement": False,
            "min_fc": 35.0,
            "min_fy": 400.0,
            "min_bw": 15.0,
            "min_d": 30.0,
            "cover": 30.0,
            "continuous_top": 225.0,
            "continuous_bottom": 175.0,
            "region_threshold": 20.0,
            "min_area_threshold": 30.0,
            "extend_length": 400.0,
            "min_bar_length": 1200.0,
            "bar_priority": ["phi16", "phi12"],
            "allowed_bar_sizes": ["phi16"],
            "single_size_only": False,
            "max_bars_per_region": 5,
            "auto_hook_at_boundary": False,
            "automatic_hook_length": False,
            "hook_length": 240.0,
            "support_zone": 450.0,
            "write_dxf": False,
            "write_summary": True,
            "open_output": False,
        }
    )
    settings.set(
        "drawing",
        {
            "active_slab_rebar_set": "Mahanit",
            "slab_rebar_sets": [{"name": "Mahanit", "values": values}],
        },
    )

    dialog = SlabRebarPlanDialog(None, settings=settings)
    qtbot.addWidget(dialog)

    assert dialog.combo_drawing_set.currentText() == "Mahanit"
    assert not dialog.chk_layer_a.isChecked()
    assert dialog.chk_layer_b.isChecked()
    assert dialog.chk_layer_other.isChecked()
    assert dialog.chk_separate_layers.isChecked()
    assert not dialog.chk_top.isChecked()
    assert dialog.chk_bottom.isChecked()
    assert not dialog.chk_apply_min.isChecked()
    assert dialog.spin_min_fc.value() == 35.0
    assert dialog.spin_min_fy.value() == 400.0
    assert dialog.spin_min_bw.value() == 15.0
    assert dialog.spin_min_d.value() == 30.0
    assert dialog.spin_cover.value() == 30.0
    assert dialog.spin_cont_top.value() == 225.0
    assert dialog.spin_cont_bot.value() == 175.0
    assert dialog.spin_region_thr.value() == 20.0
    assert dialog.spin_min_area.value() == 30.0
    assert dialog.spin_extend.value() == 400.0
    assert dialog.spin_min_bar.value() == 1200.0
    assert dialog._get_bar_selection()[0] == ["phi16"]
    assert dialog._get_bar_selection()[1][0] == "phi16"
    assert not dialog.chk_single_size.isChecked()
    assert dialog.spin_max_bars.value() == 5
    assert not dialog.chk_auto_hook.isChecked()
    assert not dialog.chk_hook_auto_len.isChecked()
    assert dialog.spin_hook_len.value() == 240.0
    assert dialog.spin_hook_len.isEnabled()
    assert dialog.spin_support_zone.value() == 450.0
    assert not dialog.chk_write_dxf.isChecked()
    assert dialog.chk_write_summary.isChecked()
    assert not dialog.chk_open_output.isChecked()


def test_selecting_drawing_set_updates_active_set(qtbot, tmp_path):
    settings = Settings(path=tmp_path / "settings.json")
    first = default_slab_rebar_drawing_values()
    second = {**default_slab_rebar_drawing_values(), "continuous_top": 300.0}
    settings.set(
        "drawing",
        {
            "active_slab_rebar_set": "Default",
            "slab_rebar_sets": [
                {"name": "Default", "values": first},
                {"name": "Mahanit", "values": second},
            ],
        },
    )
    dialog = SlabRebarPlanDialog(None, settings=settings)
    qtbot.addWidget(dialog)

    dialog.combo_drawing_set.setCurrentText("Mahanit")

    assert dialog.spin_cont_top.value() == 300.0
    assert Settings(path=tmp_path / "settings.json").get("drawing")[
        "active_slab_rebar_set"
    ] == "Mahanit"

"""Regression tests for the joint-shear dialog."""

from __future__ import annotations

import pandas as pd

from civiltools.gui.dialogs.joint_shear_dialog import JointShearDialog


def test_finished_uses_structure_type_selected_before_worker_start(qtbot):
    dialog = JointShearDialog(object())
    qtbot.addWidget(dialog)
    dialog._structure_type = "Sway Special"

    dialog._on_finished(pd.DataFrame([{"Status": "OK"}]))

    assert dialog.report_params["structure_type"] == "Sway Special"

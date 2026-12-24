"""GUI tests for application-wide settings."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog, QMessageBox, QScrollArea, QTableWidgetItem

from civiltools.building.optimization_config import OptimizationRunConfig
from civiltools.config import Settings
from civiltools.gui.dialogs.app_settings_dialog import AppSettingsDialog, RtlTextDelegate
from civiltools.gui.main_window import MainWindow


def _section_item(dialog: AppSettingsDialog, key: str):
    for index in range(dialog._sections.topLevelItemCount()):
        item = dialog._sections.topLevelItem(index)
        if item.data(1, Qt.ItemDataRole.UserRole) == key:
            return item
    raise AssertionError(f"Missing section row: {key}")


def test_settings_dialog_saves_general_and_report_preferences(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    settings = Settings(path=tmp_path / "settings.json")
    dialog = AppSettingsDialog(settings)
    qtbot.addWidget(dialog)

    assert dialog._tabs.count() == 4
    assert dialog._tabs.tabText(dialog._drawing_tab_index) == "Drawing"
    assert isinstance(dialog._sections.itemDelegateForColumn(2), RtlTextDelegate)
    assert dialog._workers_spin.minimum() == 1
    assert dialog._workers_spin.maximum() == 16

    drift = _section_item(dialog, "drift")
    drift.setText(1, "Drift Results")
    drift.setText(2, "نتایج دریفت")
    drift.setCheckState(0, Qt.CheckState.Unchecked)
    drift.setCheckState(3, Qt.CheckState.Checked)
    dialog._appearance_combo.setCurrentIndex(dialog._appearance_combo.findData(True))
    dialog._language_combo.setCurrentIndex(dialog._language_combo.findData("en"))
    dialog._workers_spin.setValue(7)
    dialog._apply()

    restored = Settings(path=tmp_path / "settings.json")
    report = restored.get("report")
    saved_drift = next(section for section in report["sections"] if section["key"] == "drift")
    assert saved_drift["title_en"] == "Drift Results"
    assert saved_drift["title_fa"] == "نتایج دریفت"
    assert saved_drift["included"] is False
    assert saved_drift["read_from_etabs"] is True
    assert report["workers"] == 7
    assert restored.get("dark_theme") is True
    assert restored.get("language") == "en"


def test_settings_dialog_cancel_does_not_persist_edits(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    settings = Settings(path=tmp_path / "settings.json")
    original_title = settings.get("report")["sections"][0]["title_en"]
    dialog = AppSettingsDialog(settings)
    qtbot.addWidget(dialog)

    dialog._sections.topLevelItem(0).setText(1, "Unsaved")
    dialog.reject()

    restored = Settings(path=tmp_path / "settings.json")
    assert restored.get("report")["sections"][0]["title_en"] == original_title


def test_help_menu_contains_application_settings(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    window = MainWindow(settings=Settings(path=tmp_path / "settings.json"))
    qtbot.addWidget(window)

    settings_actions = [
        action
        for action in window.findChildren(QAction)
        if action.text().replace("&", "") == "Settings..."
    ]
    assert len(settings_actions) == 1
    assert settings_actions[0].shortcut().toString() == "Ctrl+,"
    assert settings_actions[0].menu() is None


def test_settings_dialog_saves_bilingual_custom_project_fields(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    settings = Settings(path=tmp_path / "settings.json")
    dialog = AppSettingsDialog(settings)
    qtbot.addWidget(dialog)

    dialog._company_name_en_edit.setText("Acme Co")
    dialog._company_name_fa_edit.setText("اکمه")
    dialog._engineer_en_edit.setText("Jane Doe")
    dialog._engineer_fa_edit.setText("جین دو")

    dialog._append_custom_field_row(
        {
            "key": "contract_no",
            "title_en": "Contract No.",
            "title_fa": "شماره قرارداد",
        }
    )
    assert dialog._custom_fields_table.rowCount() == 1
    assert dialog._custom_fields_table.item(0, 1).text() == "Contract No."
    assert dialog._custom_fields_table.item(0, 2).text() == "شماره قرارداد"
    assert dialog._apply() is True

    report = Settings(path=tmp_path / "settings.json").get("report")
    assert report["company_name_en"] == "Acme Co"
    assert report["company_name_fa"] == "اکمه"
    assert report["engineer_en"] == "Jane Doe"
    assert report["engineer_fa"] == "جین دو"
    assert report["custom_project_fields"][-1] == {
        "key": "contract_no",
        "title_en": "Contract No.",
        "title_fa": "شماره قرارداد",
    }


def test_settings_dialog_saves_optimization_defaults(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    settings = Settings(path=tmp_path / "settings.json")
    dialog = AppSettingsDialog(settings)
    qtbot.addWidget(dialog)

    assert dialog._opt_algorithm_combo.currentData() == "DGBM"
    assert dialog._opt_population_spin.value() == 6
    assert dialog._opt_max_iterations_spin.value() == 8
    assert dialog._opt_seed_check.isChecked() is True
    assert dialog._opt_seed_spin.value() == 42
    assert dialog._opt_patience_check.isChecked() is True
    assert dialog._opt_patience_spin.value() == 2
    assert dialog._opt_dgbm_warmup_spin.value() == 0
    assert dialog._opt_dgbm_min_samples_spin.value() == 6
    assert dialog._opt_dgbm_retrain_interval_spin.value() == 4
    assert dialog._opt_dgbm_exploration_rate_spin.value() == 0.05
    assert dialog._opt_dgbm_promising_margin_spin.value() == 0.25
    assert dialog._opt_dgbm_n_estimators_spin.value() == 100
    assert dialog._opt_evaluate_current_model_check.isChecked() is True
    assert dialog._opt_concrete_fc_check.isChecked() is False
    assert dialog._opt_rebar_fy_check.isChecked() is False
    assert dialog._optimization_settings_tabs.count() == 4
    assert [
        dialog._optimization_settings_tabs.tabText(index)
        for index in range(dialog._optimization_settings_tabs.count())
    ] == [
        "Algorithm",
        "Catalog Defaults",
        "Materials and Price",
        "Controls and Constraints",
    ]
    assert dialog._opt_step_widgets["beam_width"]["enabled"].isChecked() is True
    assert dialog._opt_step_widgets["beam_width"]["step"].value() == 5
    assert dialog._opt_step_widgets["beam_width"]["levels"].value() == 1
    assert dialog._opt_bar_levels_spin.value() == 1
    assert isinstance(dialog._tabs.widget(3), QScrollArea)
    assert dialog._tabs.widget(3).widget().layout() is not None
    assert dialog._opt_bar_catalog_edit.text().startswith("8, 10, 12")
    assert dialog._opt_concrete_fc_catalog_edit.text() == "20, 25, 30, 35, 40, 45, 50"
    assert dialog._opt_rebar_fy_catalog_edit.text() == "300, 340, 400, 500"
    assert dialog._opt_pmm_enabled_check.isChecked() is True
    assert dialog._opt_pmm_limit_spin.value() == 1.0
    dialog._opt_control_settings_widgets["column_pmm"]["policy"].setCurrentIndex(
        dialog._opt_control_settings_widgets["column_pmm"]["policy"].findData("soft")
    )
    dialog._opt_control_settings_widgets["column_pmm"]["penalty_weight"].setValue(4.5)
    dialog._opt_control_settings_widgets["joint_shear"]["penalty_weight"].setValue(3.0)
    assert dialog._opt_torsion_enabled_check.isChecked() is True
    assert dialog._opt_torsion_severe_limit_spin.value() == 1.4
    assert dialog._opt_drift_enabled_check.isChecked() is True
    assert dialog._opt_drift_torsion_limit_spin.value() == 1.2
    assert dialog._opt_joint_shear_enabled_check.isChecked() is True
    assert dialog._opt_joint_shear_limit_spin.value() == 1.0
    assert dialog._opt_beam_within_column_check.isChecked() is False
    assert dialog._opt_stacked_column_check.isChecked() is False
    assert dialog._opt_stacked_checks_list.count() == 7
    assert not hasattr(dialog, "_opt_pmm_ratio_column_edit")
    assert not hasattr(dialog, "_opt_torsion_ratio_column_edit")
    assert not hasattr(dialog, "_opt_drift_average_column_edit")
    assert not hasattr(dialog, "_opt_drift_maximum_column_edit")
    assert not hasattr(dialog, "_opt_drift_allowable_column_edit")
    assert not hasattr(dialog, "_opt_joint_shear_ratio_columns_edit")

    dialog._opt_population_spin.setValue(10)
    dialog._opt_concrete_fc_check.setChecked(True)
    dialog._opt_step_widgets["beam_width"]["enabled"].setChecked(False)
    dialog._opt_pmm_limit_spin.setValue(0.85)
    dialog._opt_torsion_enabled_check.setChecked(False)
    dialog._opt_beam_within_column_check.setChecked(True)
    dialog._opt_stacked_checks_list.item(0).setCheckState(Qt.CheckState.Unchecked)
    dialog._opt_tie_material_edit.setText("AIII")
    dialog._opt_default_fu_factor_spin.setValue(1.3)
    dialog._opt_drift_analysis_mode_combo.setCurrentIndex(
        dialog._opt_drift_analysis_mode_combo.findData("dynamic")
    )
    dialog._opt_default_rebar_price_spin.setValue(2.5)
    dialog._opt_concrete_price_table.setItem(0, 1, QTableWidgetItem("125"))
    assert dialog._apply() is True

    from civiltools.commands.optimization_settings import load_optimization_settings

    saved = load_optimization_settings()
    assert saved["algorithm"]["population_size"] == 10
    assert saved["catalog"]["concrete_fc"]["enabled"] is True
    assert saved["catalog"]["beam_width"]["enabled"] is False
    assert saved["controls"]["column_pmm_limit"] == 0.85
    assert saved["controls"]["column_pmm_policy"] == "soft"
    assert saved["controls"]["column_pmm_penalty_weight"] == 4.5
    assert saved["controls"]["joint_shear_penalty_weight"] == 3.0
    assert saved["controls"]["torsion_enabled"] is False
    assert saved["detailing"]["tie_material"] == "AIII"
    assert saved["detailing"]["default_fu_factor"] == 1.3
    assert saved["controls"]["drift_analysis_mode"] == "dynamic"
    assert saved["geometric"]["beam_within_column_enabled"] is True
    assert "section_area" not in saved["geometric"]["stacked_column_checks"]
    assert saved["cost"]["default_rebar_price"] == 2.5
    assert saved["cost"]["concrete_prices"]["20"] == "125"

    run_config = OptimizationRunConfig.from_global_defaults()
    assert run_config.algorithm["population_size"] == 10
    assert run_config.detailing["tie_material"] == "AIII"
    assert run_config.cost["default_rebar_price"] == 2.5
    assert run_config.controls["torsion_enabled"] is False
    assert run_config.geometric["beam_within_column_enabled"] is True


def test_settings_dialog_manages_and_saves_slab_rebar_sets(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    settings = Settings(path=tmp_path / "settings.json")
    dialog = AppSettingsDialog(settings)
    qtbot.addWidget(dialog)

    from civiltools.config import default_slab_rebar_drawing_values
    from civiltools.gui.dialogs.slab_rebar_set_dialog import SlabRebarSetDialog

    edited_set = {
        "name": "Mahanit",
        "values": {
            **default_slab_rebar_drawing_values(),
            "continuous_top": 225.0,
        },
    }
    monkeypatch.setattr(
        SlabRebarSetDialog,
        "exec",
        lambda self: QDialog.DialogCode.Accepted,
    )
    monkeypatch.setattr(SlabRebarSetDialog, "drawing_set", lambda self: edited_set)
    dialog._add_slab_rebar_set()
    assert dialog._slab_rebar_sets_list.currentItem().text() == "Mahanit"

    renamed_set = {**edited_set, "name": "Mahanit Office"}
    monkeypatch.setattr(SlabRebarSetDialog, "drawing_set", lambda self: renamed_set)
    dialog._edit_slab_rebar_set()
    assert dialog._slab_rebar_sets_list.currentItem().text() == "Mahanit Office"
    assert dialog._apply() is True

    restored = Settings(path=tmp_path / "settings.json").get("drawing")
    saved = next(item for item in restored["slab_rebar_sets"] if item["name"] == "Mahanit Office")
    assert saved["values"]["continuous_top"] == 225.0

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    dialog._delete_slab_rebar_set()
    assert all(item["name"] != "Mahanit Office" for item in dialog._slab_rebar_sets)
    assert dialog._apply() is True
    restored = Settings(path=tmp_path / "settings.json").get("drawing")
    assert all(item["name"] != "Mahanit Office" for item in restored["slab_rebar_sets"])



def test_settings_dialog_saves_busy_dialog_mode(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    settings = Settings(path=tmp_path / "settings.json")
    assert settings.get("show_busy_dialog") is False
    dialog = AppSettingsDialog(settings)
    qtbot.addWidget(dialog)
    assert dialog._busy_dialog_combo.currentData() is False

    dialog._busy_dialog_combo.setCurrentIndex(
        dialog._busy_dialog_combo.findData(True)
    )
    assert dialog._apply() is True
    assert Settings(path=tmp_path / "settings.json").get("show_busy_dialog") is True

    reloaded = AppSettingsDialog(Settings(path=tmp_path / "settings.json"))
    qtbot.addWidget(reloaded)
    assert reloaded._busy_dialog_combo.currentData() is True


def test_settings_dialog_saves_excel_header_option(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    warnings: list[tuple] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args)
    )
    settings = Settings(path=tmp_path / "settings.json")
    assert settings.get("excel_header_enabled") is False
    dialog = AppSettingsDialog(settings)
    qtbot.addWidget(dialog)
    assert dialog._excel_header_check.isChecked() is False
    assert dialog._excel_header_image_edit.text() == ""

    image = tmp_path / "letterhead.jpg"
    image.write_bytes(b"image")
    dialog._excel_header_check.setChecked(True)

    dialog._excel_header_image_edit.setText(str(tmp_path / "missing.jpg"))
    assert dialog._apply() is False
    assert warnings
    assert Settings(path=tmp_path / "settings.json").get("excel_header_enabled") is False

    dialog._excel_header_image_edit.setText(str(image))
    assert dialog._apply() is True
    restored = Settings(path=tmp_path / "settings.json")
    assert restored.get("excel_header_enabled") is True
    assert restored.get("excel_header_image_path") == str(image)

    reloaded = AppSettingsDialog(restored)
    qtbot.addWidget(reloaded)
    assert reloaded._excel_header_check.isChecked() is True
    assert reloaded._excel_header_image_edit.text() == str(image)

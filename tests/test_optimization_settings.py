"""Tests for the shared (all-models) Concrete Optimization default settings."""

from __future__ import annotations

import json

from civiltools.commands.optimization_settings import (
    default_settings,
    load_optimization_settings,
    save_optimization_settings,
)


def test_default_settings_shape():
    settings = default_settings()
    assert set(settings) == {
        "catalog", "detailing", "cost", "controls", "geometric", "algorithm",
    }
    assert settings["algorithm"]["algorithm"] == "DGBM"
    assert settings["controls"]["column_pmm_enabled"] is True


def test_save_and_load_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    settings = default_settings()
    settings["algorithm"]["population_size"] = 99
    save_optimization_settings(settings)
    loaded = load_optimization_settings()
    assert loaded["algorithm"]["population_size"] == 99


def test_load_merges_missing_keys_with_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    (tmp_path / "optimization_settings.json").write_text(
        json.dumps({"algorithm": {"population_size": 5}}), encoding="utf-8"
    )
    loaded = load_optimization_settings()
    assert loaded["algorithm"]["population_size"] == 5
    assert loaded["algorithm"]["max_iterations"] == 8
    assert "catalog" in loaded


def test_load_returns_defaults_when_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    loaded = load_optimization_settings()
    assert loaded == default_settings()


def test_dimension_step_display_uses_cm_without_decimals():
    from civiltools.gui.dialogs.optimization_dialog import _format_dimension_step_cm

    assert _format_dimension_step_cm(50.0) == 5
    assert _format_dimension_step_cm(75.0) == 8


def test_save_as_working_model_uses_etabs_api_helper_and_keeps_original_intact(tmp_path):
    from civiltools.gui.dialogs.optimization_worker import save_as_working_model

    original = tmp_path / "original_model.edb"
    original.write_bytes(b"model-data")

    class FakeSapModel:
        def GetModelFilename(self):  # noqa: N802 - mirrors ETABS COM API
            return str(original)

    class FakeEtabs:
        def __init__(self):
            self.SapModel = FakeSapModel()
            self.save_calls = []

        def save_in_folder_and_add_name(self, *, folder_name, name):
            self.save_calls.append((folder_name, name))
            target = original.parent / folder_name / f"{original.stem}_{name}.EDB"
            target.parent.mkdir()
            target.write_bytes(b"model-data")
            return original, target

    etabs = FakeEtabs()
    saved_path = save_as_working_model(etabs)

    assert saved_path is not None
    assert saved_path.parent.name == "optimization_results"
    expected_name = "opt_" + saved_path.stem.rsplit("_opt_", 1)[1]
    assert etabs.save_calls == [("optimization_results", expected_name)]
    assert saved_path != original
    assert original.read_bytes() == b"model-data"

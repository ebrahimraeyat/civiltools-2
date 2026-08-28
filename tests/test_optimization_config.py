"""Tests for the per-model Concrete Optimization run configuration."""

from __future__ import annotations

from civiltools.building.optimization_config import OptimizationRunConfig


def test_from_global_defaults_seeds_all_sections(tmp_path, monkeypatch):
    monkeypatch.setattr("civiltools.commands.optimization_settings.config_dir", lambda: tmp_path)
    rc = OptimizationRunConfig.from_global_defaults()
    assert rc.algorithm["algorithm"] == "DGBM"
    assert rc.controls["column_pmm_enabled"] is True
    assert rc.use_all_members is True
    assert rc.beam_names == []


def test_save_and_load_roundtrip(tmp_path):
    rc = OptimizationRunConfig.from_global_defaults()
    rc.use_all_members = False
    rc.beam_names = ["B1", "B2"]
    rc.column_names = ["C1"]
    rc.catalog_json_path = str(tmp_path / "catalog.json")
    path = tmp_path / "model_optimization_config.json"
    rc.save(path)

    loaded = OptimizationRunConfig.load(path)
    assert loaded.beam_names == ["B1", "B2"]
    assert loaded.column_names == ["C1"]
    assert loaded.catalog_json_path == rc.catalog_json_path
    assert loaded.algorithm == rc.algorithm
    assert loaded.use_all_members is False


def test_default_config_path_convention(tmp_path):
    model_path = tmp_path / "MyBuilding.EDB"
    expected = tmp_path / "MyBuilding_optimization_config.json"
    assert OptimizationRunConfig.default_config_path(model_path) == expected


def test_load_for_model_returns_none_when_missing(tmp_path):
    model_path = tmp_path / "NoConfig.EDB"
    assert OptimizationRunConfig.load_for_model(model_path) is None


def test_load_for_model_returns_saved_config(tmp_path):
    model_path = tmp_path / "Building.EDB"
    rc = OptimizationRunConfig.from_global_defaults()
    rc.use_all_members = False
    rc.beam_names = ["B9"]
    rc.save(OptimizationRunConfig.default_config_path(model_path))

    loaded = OptimizationRunConfig.load_for_model(model_path)
    assert loaded is not None
    assert loaded.beam_names == ["B9"]

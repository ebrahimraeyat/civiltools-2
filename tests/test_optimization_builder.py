"""Tests for translating an OptimizationRunConfig into etabs_api.optimization
objects, using a stub ``etabs`` (no real ETABS instance required).

Geometric constraints (beam-within-column / stacked-column) call ETABS
immediately while being *built* (they discover connectivity eagerly), so
they are left disabled here and are covered by manual/integration testing
against a live model instead.
"""

from __future__ import annotations

import json

import pytest

from civiltools.building.optimization_builder import build_optimization_objects
from civiltools.building.optimization_config import OptimizationRunConfig

etabs_api_optimization = pytest.importorskip("etabs_api.optimization")


def _write_catalog(tmp_path) -> str:
    catalog = {
        "beams": {
            "B1": {
                "width": {"enabled": True, "choices": [300, 350, 400]},
                "height": {"enabled": True, "choices": [500, 550]},
                "concrete_fc": {"enabled": False, "choices": [30]},
                "rebar_fy": {"enabled": False, "choices": [400]},
            },
        },
        "columns": {
            "C1": {
                "width": {"enabled": True, "choices": [450, 500]},
                "height": {"enabled": True, "choices": [450, 500]},
                "concrete_fc": {"enabled": False, "choices": [30]},
                "rebar_fy": {"enabled": False, "choices": [400]},
                "longitudinal_bar_size": {"enabled": True, "choices": [20, 25]},
                "bars_2dir": {"enabled": False, "choices": [3]},
                "bars_3dir": {"enabled": False, "choices": [3]},
            },
        },
    }
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    return str(path)


def _base_run_config(tmp_path) -> OptimizationRunConfig:
    rc = OptimizationRunConfig.from_global_defaults()
    rc.use_all_members = False
    rc.beam_names = ["B1"]
    rc.column_names = ["C1"]
    rc.catalog_json_path = _write_catalog(tmp_path)
    rc.detailing["tie_material"] = "TIE_FY300"
    rc.detailing["rebar_fu_by_fy"] = {"400": 600, "500": 650}
    rc.cost["concrete_prices"] = {"30": 100.0}
    return rc


def test_build_optimization_objects_sos(tmp_path):
    rc = _base_run_config(tmp_path)
    rc.algorithm["algorithm"] = "SOS"
    rc.algorithm["population_size"] = 6
    rc.algorithm["max_iterations"] = 3

    config, evaluator, algorithm, settings, dgbm_settings = build_optimization_objects(
        rc, etabs=object()
    )

    assert algorithm == "SOS"
    assert dgbm_settings is None
    assert settings is not None
    assert settings.population_size == 6
    assert settings.max_iterations == 3
    assert isinstance(config, etabs_api_optimization.GroupedConcreteOptimizationConfig)
    assert isinstance(evaluator, etabs_api_optimization.ETABSConcreteEvaluator)
    # design_results is always present; controls default to all enabled.
    control_names = {control.name for control in evaluator.controls}
    assert control_names == {"design_results", "column_pmm", "torsion", "drift", "joint_shear"}


def test_build_optimization_objects_dgbm_uses_dgbm_settings(tmp_path):
    rc = _base_run_config(tmp_path)
    rc.algorithm["algorithm"] = "DGBM"
    rc.algorithm["population_size"] = 4
    rc.algorithm["max_iterations"] = 2

    config, evaluator, algorithm, settings, dgbm_settings = build_optimization_objects(
        rc, etabs=object()
    )

    assert algorithm == "DGBM"
    assert settings is None
    assert dgbm_settings is not None
    assert dgbm_settings.optimization.population_size == 4


def test_build_optimization_objects_disabled_controls_are_excluded(tmp_path):
    rc = _base_run_config(tmp_path)
    rc.controls["torsion_enabled"] = False
    rc.controls["drift_enabled"] = False
    rc.controls["joint_shear_enabled"] = False

    _, evaluator, _, _, _ = build_optimization_objects(rc, etabs=object())

    control_names = {control.name for control in evaluator.controls}
    assert control_names == {"design_results", "column_pmm"}


def test_build_optimization_objects_requires_catalog(tmp_path):
    rc = _base_run_config(tmp_path)
    rc.catalog_json_path = ""

    with pytest.raises(ValueError):
        build_optimization_objects(rc, etabs=object())

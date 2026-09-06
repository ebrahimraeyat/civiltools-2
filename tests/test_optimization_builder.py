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

from civiltools.building.optimization_builder import (
    build_optimization_objects,
    generate_catalog_for_run_config,
    get_current_design,
)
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


class _CatalogEtabsStub:
    software = "ETABS"

    def __init__(self):
        self.frame_obj = self.FrameObj()
        self.SapModel = self.SapModelStub()
        self.prop_frame = self.PropFrame()

    def set_current_unit(self, force, length):
        raise AssertionError("catalog generation should fail before upstream ETABS reads")

    class FrameObj:
        def get_beams_columns(self, type_=None):
            return ["B1"], []

    class SapModelStub:
        FrameObj = None

        def __init__(self):
            self.FrameObj = self.FrameObjStub()

        class FrameObjStub:
            def GetSection(self, member_name):  # noqa: N802 - ETABS COM method name
                return ("T_BEAM", 0)

    class PropFrame:
        def get_rectangle(self, section):
            return None

        def get_type_oapi(self, section):
            return 24

        def get_rebar_beam(self, section):
            return ("REBAR",)

        def get_rebar_column(self, section):
            return ("REBAR",)


def test_generate_catalog_reports_non_rectangular_members(tmp_path):
    rc = _base_run_config(tmp_path)
    rc.catalog_json_path = str(tmp_path / "generated_catalog.json")
    rc.use_all_members = True

    with pytest.raises(ValueError) as exc_info:
        generate_catalog_for_run_config(rc, _CatalogEtabsStub())

    message = str(exc_info.value)
    assert "rectangular concrete beam/column sections" in message
    assert "B1" in message
    assert "T_BEAM" in message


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
    rc.algorithm["dgbm_promising_margin"] = 0.4
    rc.algorithm["dgbm_n_estimators"] = 25

    config, evaluator, algorithm, settings, dgbm_settings = build_optimization_objects(
        rc, etabs=object()
    )

    assert algorithm == "DGBM"
    assert settings is None
    assert dgbm_settings is not None
    assert dgbm_settings.optimization.population_size == 4
    assert dgbm_settings.promising_margin == 0.4
    assert dgbm_settings.n_estimators == 25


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


def test_get_current_design_maps_groups_to_choice_indices(tmp_path, monkeypatch):
    rc = _base_run_config(tmp_path)
    config, *_ = build_optimization_objects(rc, etabs=object())
    members, groups = etabs_api_optimization.build_property_groups_from_catalog_file(
        rc.catalog_json_path
    )

    def fake_read(etabs, beam_names, column_names):
        assert list(beam_names) == ["B1"]
        assert list(column_names) == ["C1"]
        return {
            "beams": {"B1": {"width": 340.0, "height": 500.0}},
            "columns": {"C1": {"width": 500.0, "height": 450.0, "longitudinal_bar_size": 25}},
        }

    monkeypatch.setattr(
        etabs_api_optimization, "read_current_member_properties", fake_read
    )

    design = get_current_design(object(), members, groups)

    assert design is not None
    # etabs_api rejects a seed_design whose keys are not exactly the design variables.
    assert set(design) == {variable.name for variable in config.design_space().variables}

    by_name = {group.name: group for group in groups}
    decoded = {
        name: dict(zip(by_name[name].properties, by_name[name].choices[index]))
        for name, index in design.items()
    }
    beam_group = next(group for group in groups if group.members == ("B1",))
    column_group = next(group for group in groups if group.members == ("C1",))
    assert decoded[beam_group.name] == {"width": 350, "height": 500}
    assert decoded[column_group.name] == {
        "width": 500,
        "height": 450,
        "longitudinal_bar_size": 25,
    }

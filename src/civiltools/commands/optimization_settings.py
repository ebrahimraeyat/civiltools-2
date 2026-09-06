# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Global (all-models) default settings for the Concrete Optimization command.

Mirrors the ``controls_input_settings.py`` pattern: one JSON file under
``config_dir()``, loaded and deep-merged with defaults so new fields added
later don't break an older saved file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from civiltools.config import config_dir

__all__ = ["load_optimization_settings", "save_optimization_settings", "default_settings"]


def _default_settings() -> dict[str, Any]:
    return {
        "catalog": {
            "column_width": {"enabled": True, "step": 50.0, "levels": 1},
            "column_height": {"enabled": True, "step": 50.0, "levels": 1},
            "beam_width": {"enabled": True, "step": 50.0, "levels": 1},
            "beam_height": {"enabled": True, "step": 50.0, "levels": 1},
            "longitudinal_bar_size": {
                "enabled": True,
                "catalog": [8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 30, 32],
                "levels": 1,
            },
            "concrete_fc": {"enabled": False, "catalog": [20, 25, 30, 35, 40, 45, 50], "levels": 1},
            "rebar_fy": {"enabled": False, "catalog": [300, 340, 400, 500], "levels": 1},
        },
        "detailing": {
            "tie_material": "",
            "tie_size": 10,
            "tie_spacing": 100.0,
            "cover": 40.0,
            "rebar_fu_by_fy": {"300": 500, "340": 500, "400": 600, "500": 650},
            "default_fu_factor": 1.25,
            "corner_bar_size_catalog": [8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 30, 32],
        },
        "cost": {
            "concrete_prices": {
                "20": 0.0, "25": 0.0, "30": 0.0, "35": 0.0, "40": 0.0, "45": 0.0, "50": 0.0,
            },
            "default_rebar_price": 0.0,
            "rebar_prices": {},
            "concrete_density": 2400.0,
            "steel_density": 7850.0,
        },
        "controls": {
            "design_results_enabled": True,
            "design_results_policy": "hard",
            "design_results_penalty_weight": 1.0,
            "column_pmm_enabled": True,
            "column_pmm_policy": "hard",
            "column_pmm_penalty_weight": 1.0,
            "column_pmm_limit": 1.0,
            "torsion_enabled": True,
            "torsion_policy": "soft",
            "torsion_penalty_weight": 2.0,
            "torsion_severe_limit": 1.4,
            "torsion_penalty_factor": 3.0,
            "torsion_severe_penalty_factor": 10.0,
            "drift_enabled": True,
            "drift_policy": "hard",
            "drift_penalty_weight": 1.0,
            "drift_torsion_limit": 1.2,
            "drift_analysis_mode": "model",
            "joint_shear_enabled": True,
            "joint_shear_policy": "hard",
            "joint_shear_penalty_weight": 1.0,
            "joint_shear_limit": 1.0,
            "fail_fast_hard_controls": False,
        },
        "geometric": {
            "beam_within_column_enabled": False,
            "stacked_column_enabled": False,
            "stacked_column_checks": [
                "section_area",
                "corner_rebar_size",
                "longitudinal_rebar_size",
                "total_rebar_area",
                "section_dimension",
                "rebar_number",
                "material",
            ],
            "rebar_slop_enabled": False,
            "use_next_corner_bar_size": False,
        },
        "algorithm": {
            "algorithm": "DGBM",
            "population_size": 6,
            "max_iterations": 8,
            "seed": 42,
            "patience": 2,
            "dgbm_warmup_iterations": 0,
            "dgbm_minimum_samples": 6,
            "dgbm_retrain_interval": 4,
            "dgbm_exploration_rate": 0.05,
            "dgbm_promising_margin": 0.25,
            "dgbm_minimum_real_evaluations_per_iteration": 1,
            "dgbm_n_estimators": 100,
            "evaluate_current_model": True,
        },
    }


def default_settings() -> dict[str, Any]:
    return json.loads(json.dumps(_default_settings()))


def _settings_path() -> Path:
    return config_dir() / "optimization_settings.json"


def _deep_merge(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = dict(defaults)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_optimization_settings() -> dict[str, Any]:
    path = _settings_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return _deep_merge(_default_settings(), data)
        except (OSError, json.JSONDecodeError):
            pass
    return default_settings()


def save_optimization_settings(settings: dict[str, Any]) -> None:
    _settings_path().write_text(
        json.dumps(settings, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

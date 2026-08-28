"""Translate an ``OptimizationRunConfig`` into live ``etabs_api.optimization`` objects.

Kept separate from the dataclass itself so the ETABS-facing wiring (which
etabs_api symbols to import, how each settings dict maps onto a constructor)
lives in one place and can be unit-tested against a stub ``etabs``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from civiltools.building.optimization_config import OptimizationRunConfig


def generate_catalog_for_run_config(run_config: OptimizationRunConfig, etabs: Any) -> Path:
    """Read current member properties and write the editable auto-catalog JSON."""
    from etabs_api.optimization import (
        DEFAULT_BAR_SIZE_CATALOG,
        DEFAULT_CONCRETE_FC_CATALOG,
        DEFAULT_REBAR_FY_CATALOG,
        AutoCatalogConfig,
        CatalogTolerance,
        StepTolerance,
        generate_editable_catalog,
    )

    catalog = run_config.catalog

    def _step(name: str) -> StepTolerance:
        entry = catalog.get(name, {})
        return StepTolerance(
            step=float(entry.get("step", 50.0)),
            levels=int(entry.get("levels", 1)),
            enabled=bool(entry.get("enabled", True)),
        )

    def _catalog_tolerance(name: str, default_catalog: tuple) -> CatalogTolerance:
        entry = catalog.get(name, {})
        values = tuple(entry.get("catalog") or default_catalog)
        return CatalogTolerance(
            catalog=values,
            levels=int(entry.get("levels", 1)),
            enabled=bool(entry.get("enabled", True)),
        )

    config = AutoCatalogConfig(
        column_width=_step("column_width"),
        column_height=_step("column_height"),
        beam_width=_step("beam_width"),
        beam_height=_step("beam_height"),
        longitudinal_bar_size=_catalog_tolerance("longitudinal_bar_size", DEFAULT_BAR_SIZE_CATALOG),
        concrete_fc=_catalog_tolerance("concrete_fc", DEFAULT_CONCRETE_FC_CATALOG),
        rebar_fy=_catalog_tolerance("rebar_fy", DEFAULT_REBAR_FY_CATALOG),
    )

    beam_names = None if run_config.use_all_members else (run_config.beam_names or None)
    column_names = None if run_config.use_all_members else (run_config.column_names or None)
    json_path = Path(run_config.catalog_json_path) if run_config.catalog_json_path else None
    return generate_editable_catalog(
        etabs,
        beam_names=beam_names,
        column_names=column_names,
        config=config,
        json_path=json_path,
    )


def build_optimization_objects(
    run_config: OptimizationRunConfig,
    etabs: Any,
    *,
    cancel_requested: Callable[[], bool] | None = None,
):
    """Build ``(config, evaluator, algorithm, settings, dgbm_settings)`` for a run."""
    from etabs_api.optimization import (
        AutoCatalogApplyDesignConfig,
        ControlSpec,
        DGBMSettings,
        ETABSConcreteEvaluator,
        ETABSMaterialCostCollector,
        GroupedConcreteOptimizationConfig,
        MaterialCostConfig,
        MemberCheckExclusions,
        OptimizationSettings,
        build_property_groups_from_catalog_file,
        design_results_control,
        make_auto_catalog_apply_design,
        make_beam_within_column_constraint,
        make_column_pmm_control,
        make_drift_control,
        make_joint_shear_control,
        make_stacked_column_constraint,
        make_torsion_control,
    )
    from etabs_api.prop_frame import CompareTwoColumnsEnum

    if not run_config.catalog_json_path:
        raise ValueError("No catalog JSON has been generated yet — use 'Generate Catalog' first")
    members, property_groups = build_property_groups_from_catalog_file(run_config.catalog_json_path)

    geometric = run_config.geometric
    detailing = run_config.detailing
    conditional_parameters: tuple = ()
    if geometric.get("beam_within_column_enabled"):
        conditional_parameters += (
            make_beam_within_column_constraint(etabs, run_config.beam_names),
        )
    if geometric.get("stacked_column_enabled"):
        checks = tuple(
            CompareTwoColumnsEnum[name] for name in geometric.get("stacked_column_checks", ())
        )
        if geometric.get("rebar_slop_enabled") and CompareTwoColumnsEnum.rebar_slop not in checks:
            checks += (CompareTwoColumnsEnum.rebar_slop,)
        exclusions = None
        if run_config.roof_column_exclusions:
            exclusions = MemberCheckExclusions(
                by_check={"longitudinal_rebar_size": frozenset(run_config.roof_column_exclusions)}
            )
        conditional_parameters += (
            make_stacked_column_constraint(
                etabs,
                run_config.column_names,
                checks=checks,
                exclusions=exclusions,
                bar_size_catalog=tuple(detailing.get("corner_bar_size_catalog", ())),
                use_next_corner_bar_size=bool(geometric.get("use_next_corner_bar_size", False)),
            ),
        )

    config = GroupedConcreteOptimizationConfig(
        members=members,
        property_groups=property_groups,
        conditional_parameters=conditional_parameters,
    )

    apply_design = make_auto_catalog_apply_design(
        AutoCatalogApplyDesignConfig(
            tie_material=detailing["tie_material"],
            tie_size=int(detailing["tie_size"]),
            tie_space=float(detailing["tie_spacing"]),
            cover=float(detailing["cover"]),
            rebar_fu_by_fy={int(k): int(v) for k, v in detailing.get("rebar_fu_by_fy", {}).items()},
            corner_bar_size_catalog=tuple(detailing.get("corner_bar_size_catalog", ())),
            use_next_corner_bar_size=bool(geometric.get("use_next_corner_bar_size", False)),
        )
    )

    cost = run_config.cost
    cost_config = MaterialCostConfig(
        concrete_prices={float(k): float(v) for k, v in cost.get("concrete_prices", {}).items()},
        default_rebar_price=float(cost.get("default_rebar_price", 0.0)),
        rebar_prices={int(k): float(v) for k, v in cost.get("rebar_prices", {}).items()},
        concrete_density=float(cost.get("concrete_density", 2400.0)),
        steel_density=float(cost.get("steel_density", 7850.0)),
    )
    quantity_collector = ETABSMaterialCostCollector(cost_config)

    controls_cfg = run_config.controls
    controls: list[ControlSpec] = [
        ControlSpec("design_results", design_results_control, policy="hard"),
    ]
    if controls_cfg.get("column_pmm_enabled", True):
        controls.append(
            ControlSpec(
                "column_pmm",
                make_column_pmm_control(float(controls_cfg.get("column_pmm_limit", 1.0))),
                policy="hard",
            )
        )
    # Torsion must be evaluated before drift: drift reuses whatever dataset
    # torsion fetched (including a forced dynamic rerun for tall, irregular buildings).
    if controls_cfg.get("torsion_enabled", True):
        controls.append(
            ControlSpec(
                "torsion",
                make_torsion_control(
                    torsion_limit=float(controls_cfg.get("drift_torsion_limit", 1.2)),
                    severe_torsion_limit=float(controls_cfg.get("torsion_severe_limit", 1.4)),
                    torsional_penalty_factor=float(
                        controls_cfg.get("torsion_penalty_factor", 3.0)
                    ),
                    severe_penalty_factor=float(
                        controls_cfg.get("torsion_severe_penalty_factor", 10.0)
                    ),
                ),
                policy="soft",
                penalty_weight=float(controls_cfg.get("torsion_penalty_weight", 2.0)),
            )
        )
    if controls_cfg.get("drift_enabled", True):
        controls.append(
            ControlSpec(
                "drift",
                make_drift_control(
                    torsion_limit=float(controls_cfg.get("drift_torsion_limit", 1.2))
                ),
                policy="hard",
            )
        )
    if controls_cfg.get("joint_shear_enabled", True):
        controls.append(
            ControlSpec(
                "joint_shear",
                make_joint_shear_control(limit=float(controls_cfg.get("joint_shear_limit", 1.0))),
                policy="hard",
            )
        )

    evaluator = ETABSConcreteEvaluator(
        etabs,
        apply_design,
        quantity_collector=quantity_collector,
        controls=tuple(controls),
        cancel_requested=cancel_requested,
    )

    algo_cfg = run_config.algorithm
    algorithm = str(algo_cfg.get("algorithm", "SOS")).upper()
    settings = OptimizationSettings(
        population_size=int(algo_cfg.get("population_size", 20)),
        max_iterations=int(algo_cfg.get("max_iterations", 50)),
        seed=algo_cfg.get("seed"),
        patience=algo_cfg.get("patience"),
    )
    dgbm_settings = None
    if algorithm == "DGBM":
        dgbm_settings = DGBMSettings(
            optimization=settings,
            warmup_iterations=int(algo_cfg.get("dgbm_warmup_iterations", 3)),
            minimum_samples=int(algo_cfg.get("dgbm_minimum_samples", 20)),
            retrain_interval=int(algo_cfg.get("dgbm_retrain_interval", 10)),
            exploration_rate=float(algo_cfg.get("dgbm_exploration_rate", 0.15)),
            minimum_real_evaluations_per_iteration=int(
                algo_cfg.get("dgbm_minimum_real_evaluations_per_iteration", 1)
            ),
        )
        settings = None  # run_concrete_optimization rejects passing both for DGBM

    return config, evaluator, algorithm, settings, dgbm_settings


def dgbm_available() -> bool:
    """Whether ``lightgbm`` is installed, so the DGBM algorithm option can be offered."""
    import importlib.util

    return importlib.util.find_spec("lightgbm") is not None


def get_current_design(
    etabs: Any,
    config: Any,
    property_groups: dict[str, Any],
) -> dict[str, int] | None:
    """Read current member properties from ETABS and return as design indices.

    Returns a design dictionary with indices into the property choices,
    or None if the current design cannot be extracted (seeding is optional).
    """
    try:
        design = {}

        for group_name, group_data in property_groups.items():
            member_name = group_data["member"]
            is_beam = group_data.get("is_beam", False)

            # Get member properties from ETABS
            try:
                if is_beam:
                    # For beams: get section property name and read from it
                    sect = etabs.frame_obj.get_section_name(member_name)
                    if not sect:
                        return None
                    # Read section properties (width, height, rebar, concrete grade)
                    current_props = {
                        "width": etabs.prop_frame.get_section_b3(sect),
                        "height": etabs.prop_frame.get_section_d(sect),
                    }
                else:
                    # For columns: similar approach
                    sect = etabs.frame_obj.get_section_name(member_name)
                    if not sect:
                        return None
                    current_props = {
                        "width": etabs.prop_frame.get_section_b3(sect),
                        "height": etabs.prop_frame.get_section_d(sect),
                    }
            except Exception:
                return None

            # Map current properties to indices in choices
            for prop_name, prop_spec in group_data.get("properties", {}).items():
                if prop_name not in current_props:
                    continue

                current_value = current_props.get(prop_name)
                if current_value is None:
                    continue

                choices = prop_spec.get("choices", [])

                # Find closest match in choices (for tolerance)
                try:
                    if isinstance(current_value, (int, float)) and choices:
                        # Find exact match or closest value
                        candidates = [c for c in choices if isinstance(c, (int, float))]
                        if candidates:
                            distances = [abs(c - current_value) for c in candidates]
                            closest_index = distances.index(min(distances))
                            design[f"{member_name}_{prop_name}"] = closest_index
                except (ValueError, IndexError, TypeError):
                    continue

        return design if design else None
    except Exception:
        # Silently fail — seeding is optional
        return None

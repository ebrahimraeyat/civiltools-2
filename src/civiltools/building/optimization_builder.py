"""Translate an ``OptimizationRunConfig`` into live ``etabs_api.optimization`` objects.

Kept separate from the dataclass itself so the ETABS-facing wiring (which
etabs_api symbols to import, how each settings dict maps onto a constructor)
lives in one place and can be unit-tested against a stub ``etabs``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, cast

from civiltools.building.optimization_config import OptimizationRunConfig

_COLUMN_PMM_RATIO_COLUMN = "PMMRatio"
_TORSION_RATIO_COLUMN = "Ratio"
_DRIFT_AVERAGE_COLUMN = "Avg Drift"
_DRIFT_MAXIMUM_COLUMN = "Max Drift"
_DRIFT_ALLOWABLE_COLUMN = "Allowable Drift"
_JOINT_SHEAR_RATIO_COLUMNS = ("JSMajRatio", "JSMinRatio")


def _resolve_catalog_members(
    run_config: OptimizationRunConfig,
    etabs: Any,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    beam_names = None if run_config.use_all_members else tuple(run_config.beam_names)
    column_names = None if run_config.use_all_members else tuple(run_config.column_names)
    if beam_names is None or column_names is None:
        auto_beams, auto_columns = etabs.frame_obj.get_beams_columns(type_=2)
        if beam_names is None:
            beam_names = tuple(auto_beams)
        if column_names is None:
            column_names = tuple(auto_columns)
    return tuple(beam_names), tuple(column_names)


def _section_for_member(etabs: Any, member_name: str) -> str:
    try:
        return str(etabs.SapModel.FrameObj.GetSection(member_name)[0])
    except Exception as exc:
        message = f"Could not read section assignment for member {member_name!r}: {exc}"
        raise ValueError(message) from exc


def _section_type_label(etabs: Any, section: str) -> str:
    get_type_oapi = getattr(etabs.prop_frame, "get_type_oapi", None)
    if not callable(get_type_oapi):
        return ""
    try:
        section_type = get_type_oapi(section)
    except Exception:
        return ""
    if section_type is None:
        return ""
    return f" (OAPI type {section_type})"


def _validate_catalog_members(
    run_config: OptimizationRunConfig,
    etabs: Any,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    beam_names, column_names = _resolve_catalog_members(run_config, etabs)
    problems: list[str] = []
    checks = (
        ("Beam", beam_names, etabs.prop_frame.get_rebar_beam),
        ("Column", column_names, etabs.prop_frame.get_rebar_column),
    )
    for member_type, member_names, get_rebar in checks:
        for member_name in member_names:
            section = _section_for_member(etabs, member_name)
            if not section:
                problems.append(f"{member_type} {member_name!r} has no assigned section")
                continue
            if etabs.prop_frame.get_rectangle(section) is None:
                details = _section_type_label(etabs, section)
                problems.append(
                    f"{member_type} {member_name!r} uses section {section!r}{details}, "
                    "which is not rectangular"
                )
                continue
            if get_rebar(section) is None:
                problems.append(
                    f"{member_type} {member_name!r} uses section {section!r}, "
                    "which has no concrete rebar data"
                )

    if problems:
        shown = "\n".join(f"- {problem}" for problem in problems[:20])
        if len(problems) > 20:
            shown += f"\n- ... and {len(problems) - 20} more"
        raise ValueError(
            "Concrete optimization catalog supports only rectangular concrete "
            f"beam/column sections.\n{shown}"
        )
    return beam_names, column_names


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

    beam_names, column_names = _validate_catalog_members(run_config, etabs)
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
        ControlConfiguration,
        ControlSetup,
        DGBMSettings,
        DriftAnalysisMode,
        DriftColumns,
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
            default_fu_factor=float(detailing.get("default_fu_factor", 1.25)),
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
        corner_bar_size_catalog=tuple(detailing.get("corner_bar_size_catalog", ())),
        use_next_corner_bar_size=bool(geometric.get("use_next_corner_bar_size", False)),
    )
    quantity_collector = ETABSMaterialCostCollector(cost_config)

    controls_cfg = run_config.controls
    control_callbacks: dict[str, Callable] = {
        "design_results": design_results_control,
    }
    control_configurations = [
        ControlConfiguration(
            name="design_results",
            enabled=bool(controls_cfg.get("design_results_enabled", True)),
            policy=str(controls_cfg.get("design_results_policy", "hard")),
            penalty_weight=float(controls_cfg.get("design_results_penalty_weight", 1.0)),
            order=10,
        ),
    ]
    if controls_cfg.get("column_pmm_enabled", True):
        control_callbacks["column_pmm"] = make_column_pmm_control(
            float(controls_cfg.get("column_pmm_limit", 1.0)),
            ratio_column=_COLUMN_PMM_RATIO_COLUMN,
        )
        control_configurations.append(
            ControlConfiguration(
                name="column_pmm",
                enabled=True,
                policy=str(controls_cfg.get("column_pmm_policy", "hard")),
                penalty_weight=float(controls_cfg.get("column_pmm_penalty_weight", 1.0)),
                order=20,
            )
        )
    # Torsion must be evaluated before drift: drift reuses whatever dataset
    # torsion fetched (including a forced dynamic rerun for tall, irregular buildings).
    if controls_cfg.get("torsion_enabled", True):
        control_callbacks["torsion"] = make_torsion_control(
            torsion_limit=float(controls_cfg.get("drift_torsion_limit", 1.2)),
            severe_torsion_limit=float(controls_cfg.get("torsion_severe_limit", 1.4)),
            torsional_penalty_factor=float(controls_cfg.get("torsion_penalty_factor", 3.0)),
            severe_penalty_factor=float(
                controls_cfg.get("torsion_severe_penalty_factor", 10.0)
            ),
            ratio_column=_TORSION_RATIO_COLUMN,
        )
        control_configurations.append(
            ControlConfiguration(
                name="torsion",
                enabled=True,
                policy=str(controls_cfg.get("torsion_policy", "soft")),
                penalty_weight=float(controls_cfg.get("torsion_penalty_weight", 2.0)),
                order=30,
            )
        )
    if controls_cfg.get("drift_enabled", True):
        control_callbacks["drift"] = make_drift_control(
            torsion_limit=float(controls_cfg.get("drift_torsion_limit", 1.2)),
            analysis_mode=cast(
                DriftAnalysisMode,
                str(controls_cfg.get("drift_analysis_mode", "model")),
            ),
            drift_columns=DriftColumns(
                average=_DRIFT_AVERAGE_COLUMN,
                maximum=_DRIFT_MAXIMUM_COLUMN,
                allowable=_DRIFT_ALLOWABLE_COLUMN,
            ),
            torsion_ratio_column=_TORSION_RATIO_COLUMN,
        )
        control_configurations.append(
            ControlConfiguration(
                name="drift",
                enabled=True,
                policy=str(controls_cfg.get("drift_policy", "hard")),
                penalty_weight=float(controls_cfg.get("drift_penalty_weight", 1.0)),
                order=40,
            )
        )
    if controls_cfg.get("joint_shear_enabled", True):
        control_callbacks["joint_shear"] = make_joint_shear_control(
            limit=float(controls_cfg.get("joint_shear_limit", 1.0)),
            ratio_columns=_JOINT_SHEAR_RATIO_COLUMNS,
        )
        control_configurations.append(
            ControlConfiguration(
                name="joint_shear",
                enabled=True,
                policy=str(controls_cfg.get("joint_shear_policy", "hard")),
                penalty_weight=float(controls_cfg.get("joint_shear_penalty_weight", 1.0)),
                order=50,
            )
        )

    control_setup = ControlSetup(
        controls=tuple(control_configurations),
        fail_fast_hard_controls=bool(controls_cfg.get("fail_fast_hard_controls", False)),
    )
    controls = control_setup.bind(control_callbacks)

    evaluator = ETABSConcreteEvaluator(
        etabs,
        apply_design,
        quantity_collector=quantity_collector,
        controls=controls,
        fail_fast_hard_controls=control_setup.fail_fast_hard_controls,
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
            promising_margin=float(algo_cfg.get("dgbm_promising_margin", 0.25)),
            n_estimators=int(algo_cfg.get("dgbm_n_estimators", 100)),
        )
        settings = None  # run_concrete_optimization rejects passing both for DGBM

    return config, evaluator, algorithm, settings, dgbm_settings


def dgbm_available() -> bool:
    """Whether ``lightgbm`` is installed, so the DGBM algorithm option can be offered."""
    import importlib.util

    return importlib.util.find_spec("lightgbm") is not None


def _nearest_choice(value: Any, choices: Sequence[Any]) -> Any:
    """Snap a current model value onto the closest catalog choice."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        numeric = [choice for choice in choices if isinstance(choice, (int, float))]
        if numeric:
            return min(numeric, key=lambda choice: abs(choice - value))
    return value if value in choices else choices[0]


def get_current_design(
    etabs: Any,
    members: Sequence[Any],
    property_groups: Sequence[Any],
) -> dict[str, int] | None:
    """Map the model's current properties onto design-space choice indices.

    ``members``/``property_groups`` are the two values returned by
    ``build_property_groups_from_catalog_file``. Keys are group names, matching
    the design variables etabs_api validates ``seed_design`` against. Returns
    None if the current design cannot be read (seeding is optional).
    """
    from etabs_api.optimization import read_current_member_properties

    try:
        beam_names = [member.name for member in members if member.member_type == "beam"]
        column_names = [member.name for member in members if member.member_type == "column"]
        current = read_current_member_properties(etabs, beam_names, column_names)
        current_by_member = {**current.get("beams", {}), **current.get("columns", {})}

        design: dict[str, int] = {}
        for group in property_groups:
            current_props = next(
                (current_by_member[name] for name in group.members if name in current_by_member),
                None,
            )
            if current_props is None:
                continue
            target = tuple(
                _nearest_choice(current_props.get(property_name), choices)
                for property_name, choices in group.properties.items()
            )
            try:
                design[group.name] = group.choices.index(target)
            except ValueError:
                # Combination filtered out by allowed_combinations — skip this group.
                continue

        return design if design else None
    except Exception:
        # Silently fail — seeding is optional
        return None

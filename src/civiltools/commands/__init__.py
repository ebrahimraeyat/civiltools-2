"""
Command registry — all structural commands auto-register here.

Each command is a subclass of ``BaseCommand``.  The ``REGISTRY`` dict
maps command_id → command class for easy menu / toolbar wiring.
"""

from civiltools.commands.base import BaseCommand, CommandResult

REGISTRY: dict[str, type[BaseCommand]] = {}


def register(cls: type[BaseCommand]) -> type[BaseCommand]:
    """Class decorator — registers a command by its *command_id*."""
    REGISTRY[cls.command_id] = cls
    return cls


# Import command modules so they register themselves on import.
from civiltools.commands import (  # noqa: E402, F401
    # ── Original 5 ──────────────────────────────────────────────
    torsion,
    drift,
    joint_shear,
    design_columns,
    dynamic_scale,
    # ── Edit ────────────────────────────────────────────────────
    settings,
    edit_commands,
    # ── Control ─────────────────────────────────────────────────
    aj_correction,
    weakness,
    story_stiffness,
    beam_deflection,
    slab_deflection,
    columns_100_30,
    columns_control,
    controls_input,
    high_pressure_columns,
    story_forces,
    diaphragm_forces,
    irregularity_of_mass,
    create_period_file,
    # ── Assign ──────────────────────────────────────────────────
    earthquake_factor,
    beam_j,
    assign_commands,
    assign_frame_sections,
    live_load,
    # ── Define ──────────────────────────────────────────────────
    explode_seismic,
    define_commands,
    define_axes,
    load_combinations_to_f2k,
    nonlinear_deflection_combinations,
    create_push_load_combination,
    # ── Tools ───────────────────────────────────────────────────
    tools_commands,
    import_model,
    backups,
    extract_rebars,
    fast_listofer,
    listofer_checks,
    optimization,
    zip_files,
    # ── Drawing ─────────────────────────────────────────────────
    export_plans_to_dxf,
    export_rebar_plans_to_dxf,
    export_steel_frame_plan_to_dxf,
    slab_rebar_plan,
    dwg_to_pdf,
    # ── Shear Wall ──────────────────────────────────────────────
    shearwall_commands,
    # ── Wind ────────────────────────────────────────────────────
    wind_commands,
)

__all__ = ["BaseCommand", "CommandResult", "REGISTRY", "register"]

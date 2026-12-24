"""Icon resource helpers."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon

_ICONS_DIR = Path(__file__).resolve().parent


def icon(name: str) -> QIcon:
    """Return a QIcon for the given icon filename (e.g. ``'torsion.svg'``).

    Falls back to a null QIcon if the file does not exist.
    """
    path = _ICONS_DIR / name
    if path.exists():
        return QIcon(str(path))
    # Try without extension
    for ext in ('.svg', '.png'):
        candidate = _ICONS_DIR / f"{name}{ext}"
        if candidate.exists():
            return QIcon(str(candidate))
    return QIcon()


def icon_path(name: str) -> str:
    """Return the absolute path string for an icon file."""
    path = _ICONS_DIR / name
    if path.exists():
        return str(path)
    for ext in ('.svg', '.png'):
        candidate = _ICONS_DIR / f"{name}{ext}"
        if candidate.exists():
            return str(candidate)
    return ""


# Mapping: command_id → icon filename
COMMAND_ICONS: dict[str, str] = {
    "torsion": "torsion.svg",
    "drift": "drift.svg",
    "joint_shear": "joint_shear.svg",
    "design_columns": "run_concrete_design.svg",
    "columns_control": "columns_control.svg",
    "dynamic_scale": "balance.svg",
    "settings": "settings.svg",
    "edit_frame_sections": "property_editor.svg",
    "aj_correction": "show_aj.svg",
    "live_load": "wall_load.svg",
    "get_weakness": "weakness.svg",
    "show_weakness": "show_weakness.svg",
    "story_stiffness": "stiffness.svg",
    "show_story_stiffness": "show_stiffness.svg",
    "beam_deflection": "deflection.svg",
    "columns_100_30": "100_30.svg",
    "high_pressure_columns": "high_pressure_columns.svg",
    "story_forces": "shear.svg",
    "diaphragm_forces": "mass.svg",
    "earthquake_factor": "cfactor.svg",
    "beam_j": "beam_j_torsion.svg",
    "assigns": "assigns.svg",
    "assign_modifiers": "assign_modifiers.svg",
    "assign_ev": "assign_ev.svg",
    "wall_load": "wall_load.svg",
    "explode_seismic": "explode.svg",
    "import_model": "import.svg",
    "create_load_combinations": "load_combination.svg",
    "create_spectral": "spectral.svg",
    "create_section_cuts": "cut.svg",
    "rename_concrete_sections": "frame_sections.svg",
    "match_property": "match_property.svg",
    "offset": "offset.svg",
    "create_25percent": "create_25percent_file.svg",
    "extract_rebars": "rebars.svg",
    "fast_listofer": "rebars.svg",
    "check_rebar_drawing": "checklist_pdf_control.svg",
    "column_listofer": "rebars.svg",
    "copy_elements_between_models": "transfer_loads_between_two_files.svg",
    "transfer_loads_between_models": "transfer_loads_between_two_files.svg",
    "controls_input": "checklist_pdf_control.svg",
    "irregularity_of_mass": "mass.svg",
    "assign_frame_sections": "assign_frame_sections.svg",
    "billboard_wind": "load.svg",
    "connect_beam": "connect.svg",
    "create_materials": "materials.svg",
    "create_period_file": "time.svg",
    "create_push_load_combination": "load_combinations.svg",
    "define_axes": "grid_lines.svg",
    "delete_backups": "clear.png",
    "distance": "distance.svg",
    "dwg_to_pdf": "dwg_to_pdf.svg",
    "expand_load_sets": "expand_area_load_sets.jpg",
    "export_plans_to_dxf": "dxf.svg",
    "export_rebar_plans_to_dxf": "beam_rebar.svg",
    "export_steel_frame_plan_to_dxf": "dxf.svg",
    "load_combinations_to_f2k": "load_combinations_to_f2k.svg",
    "nonlinear_deflection_combinations": "create_load_combinations_for_nonlinear_deflection.svg",
    "optimization": "run_concrete_design.svg",
    "restore_backup": "restore_backup.svg",
    "slab_deflection": "deflection_of_slab.png",
    "slab_rebar_plan": "rebars.svg",
    "update_wall_load": "brick-wall.svg",
    "zip_files": "file_extension_png.png",
}

FALLBACK_ICON = "civiltools.svg"


def command_icon(command_id: str) -> QIcon:
    """Return the icon for a command, without needing an entry in ``COMMAND_ICONS``.

    Resolution order: the explicit mapping, then an icon file named after the
    command id (``<command_id>.svg`` / ``.png``), then a generic app icon. This
    keeps newly added commands from silently rendering without an icon.
    """
    if not command_id:
        return icon(FALLBACK_ICON)
    mapped = COMMAND_ICONS.get(command_id)
    if mapped:
        resolved = icon(mapped)
        if not resolved.isNull():
            return resolved
    return icon(command_id) if icon_path(command_id) else icon(FALLBACK_ICON)


# Special icons for app-level use
APP_ICON = "civiltools.svg"
CONNECT_ICON = "connect.svg"
REPORT_ICON = "word.svg"
QUIT_ICON = "quit.svg"
HELP_ICON = "about.svg"

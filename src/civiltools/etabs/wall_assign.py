"""Assign wall loads drawn on the imported model to ETABS frames.

The FreeCAD original did this in ``frame_obj.assign_wall_loads_to_etabs``,
reading FreeCAD wall objects.  Here the walls are :class:`BeamWall` records
of the in-memory model; every ETABS operation still goes through
``etabs_api`` (``assign_gravity_load_from_wall`` and the wall settings dict
used by the "Update Wall Loads" command).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from civiltools.core import BeamWall, BuildingModel


def _frame_name(beam) -> str:
    props = beam.properties or {}
    name = props.get("etabs_name")
    if name:
        return str(name)
    uid = str(beam.uid)
    return uid.split(":", 1)[1] if uid.startswith("frame:") else uid


def assign_walls_to_etabs(
    etabs: Any,
    model: BuildingModel,
    walls: Iterable[BeamWall] | None = None,
) -> dict:
    """Assign gravity loads for *walls* (default: all drawn walls).

    Returns ``{"applied": n, "skipped": m, "errors": [...]}``.
    """
    wall_list = list(model.beam_walls if walls is None else walls)
    result: dict[str, Any] = {"applied": 0, "skipped": 0, "errors": []}
    if not wall_list:
        return result

    beams = {
        elem.uid: elem
        for elem in model.elements
        if elem.element_type == "beam"
    }
    original_units = etabs.get_current_unit()
    settings = None
    try:
        settings = etabs.get_settings_from_model()
    except Exception:
        settings = None
    beam_wall_props: dict[str, dict] = {}
    if isinstance(settings, dict):
        beam_wall_props = settings.setdefault("beams_wall_loads", {})

    try:
        etabs.set_current_unit("kgf", "m")
        unlock = getattr(etabs, "unlock_model", None)
        if callable(unlock):
            unlock()
        loaded_names: set[str] = set()
        for wall in wall_list:
            beam = beams.get(wall.beam_uid)
            if beam is None:
                result["skipped"] += 1
                result["errors"].append(f"Beam {wall.beam_uid} is not in the model")
                continue
            name = _frame_name(beam)
            replace = bool(wall.replace) and name not in loaded_names
            try:
                etabs.frame_obj.assign_gravity_load_from_wall(
                    name=name,
                    loadpat=wall.loadpat,
                    mass_per_area=wall.mass_per_area,
                    dist1=wall.dist1,
                    dist2=wall.dist2,
                    relative=wall.relative,
                    replace=replace,
                    height=wall.height,
                    none_beam_h=wall.none_beam_h,
                    parapet=wall.parapet,
                    height_from_below=wall.height_from_below,
                    opening_ratio=wall.opening_ratio,
                )
            except Exception as exc:  # noqa: BLE001 - reported per wall
                result["skipped"] += 1
                result["errors"].append(f"{name}: {exc}")
                continue
            loaded_names.add(name)
            result["applied"] += 1
            if wall.auto_height and beam_wall_props is not None:
                values = {
                    "wall_loadpat": wall.loadpat,
                    "wall_weight_per_area": wall.mass_per_area,
                    "wall_opening_ratio": wall.opening_ratio,
                    "wall_dist1": wall.dist1,
                    "wall_dist2": wall.dist2,
                    "height_from_below": wall.height_from_below,
                    "parapet": wall.parapet,
                    "none_beam_h": wall.none_beam_h,
                }
                for key, value in values.items():
                    beam_wall_props.setdefault(key, {})[name] = value

        if settings is not None and beam_wall_props:
            try:
                etabs.update_setting(settings)
            except Exception as exc:  # noqa: BLE001 - load writes already done
                result["errors"].append(f"Save wall settings: {exc}")

        try:
            refresh = getattr(etabs.SapModel.View, "RefreshView", None)
            if callable(refresh):
                refresh()
        except Exception:
            pass
    finally:
        etabs.set_current_unit(*original_units)

    return result

"""Convert extracted ETABS geometry into a BuildingModel for the 3D viewer/IFC.

Ported from import_model.py (FreeCAD original): the original built FreeCAD Arch
objects from ``SapModel.FrameObj.GetAllFrames`` / ``AreaObj.GetAllAreas``; the
standalone app stores the same information in :class:`BuildingModel` instead.
Input geometry is expected in metres (the caller sets ETABS length units).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from civiltools.core import BuildingModel, SectionProfile, Story, StructuralElement
from civiltools.core.geometry3d import vec_length, vec_sub

_FRAME_FLAGS = {
    "beam": "import_beams",
    "column": "import_columns",
    "brace": "import_braces",
}
_AREA_FLAGS = {
    "floor": "import_floors",
    "wall": "import_walls",
    "opening": "import_openings",
}


@dataclass(frozen=True)
class ImportOptions:
    """Which element types to import (mirrors the original dialog checkboxes)."""

    import_beams: bool = True
    import_columns: bool = True
    import_braces: bool = True
    import_floors: bool = True
    import_walls: bool = True
    import_openings: bool = True
    new_model: bool = True

    def allows(self, element_type: str) -> bool:
        if element_type in _FRAME_FLAGS:
            return bool(getattr(self, _FRAME_FLAGS[element_type]))
        if element_type in _AREA_FLAGS:
            return bool(getattr(self, _AREA_FLAGS[element_type]))
        return False


def _as_point(value: Any) -> tuple[float, float, float]:
    x, y, z = value
    return (float(x), float(y), float(z))


def _optional_tuple(value: Any) -> tuple[float, ...] | None:
    if value is None:
        return None
    return tuple(float(c) for c in value)


def _story_objects(extracted: dict) -> list[Story]:
    stories = []
    for item in extracted.get("stories", []) or []:
        stories.append(
            Story(
                name=str(item.name),
                elevation=float(item.elevation),
                height=float(item.height),
            )
        )
    return stories


def _frame_element(frame: Any, options: ImportOptions) -> StructuralElement | None:
    element_type = getattr(frame, "obj_type", "beam")
    if not options.allows(element_type):
        return None

    start = _as_point(frame.start)
    end = _as_point(frame.end)
    # The FreeCAD original skipped zero-length frames.
    if vec_length(vec_sub(end, start)) < 1e-9:
        return None

    label = getattr(frame, "label", None) or frame.name
    story = str(frame.story)
    section = str(getattr(frame, "section", "") or "")
    width = float(frame.width)
    depth = float(frame.height)
    tw = getattr(frame, "tw", None)
    tf = getattr(frame, "tf", None)
    offset = _optional_tuple(getattr(frame, "insertion_offset", None)) or (0.0, 0.0)

    properties = {
        "etabs_name": frame.name,
        "etabs_label": str(label),
        "etabs_story": story,
        "section_type": getattr(frame, "section_type", None),
        "section_shape": getattr(frame, "section_shape", None),
        "section_category": getattr(frame, "section_category", None),
        "tw": float(tw) if tw is not None else None,
        "tf": float(tf) if tf is not None else None,
        "cardinal_point": getattr(frame, "cardinal_point", None),
        "insertion_offset": (float(offset[0]), float(offset[1])),
        "local2": _optional_tuple(getattr(frame, "local2", None)),
        "local3": _optional_tuple(getattr(frame, "local3", None)),
        "rotation": float(getattr(frame, "rotation", 0.0) or 0.0),
    }

    return StructuralElement(
        uid=f"frame:{frame.name}",
        element_type=element_type,
        story=story,
        label=f"{label}_{story}",
        section=section,
        start_point=start,
        end_point=end,
        width=width,
        depth=depth,
        properties=properties,
    )


def _area_element(area: Any, options: ImportOptions) -> StructuralElement | None:
    element_type = getattr(area, "obj_type", "floor")
    if not options.allows(element_type):
        return None

    vertices = [_as_point(v) for v in (area.vertices or [])]
    if len(vertices) < 3:
        return None

    label = getattr(area, "label", None) or area.name
    story = str(area.story)
    properties = {
        "etabs_name": area.name,
        "design_type": getattr(area, "design_type", None),
    }
    return StructuralElement(
        uid=f"area:{area.name}",
        element_type=element_type,
        story=story,
        label=f"{label}_{story}",
        start_point=vertices[0],
        end_point=vertices[2],
        vertices=vertices,
        properties=properties,
    )


def _section_profile(frame: Any) -> SectionProfile | None:
    section = getattr(frame, "section", "") or ""
    if not section:
        return None
    shape = getattr(frame, "section_shape", None) or "R"
    return SectionProfile(
        name=section,
        shape=shape,
        properties={
            "width": float(frame.width),
            "height": float(frame.height),
            "tw": float(frame.tw) if getattr(frame, "tw", None) is not None else 0.0,
            "tf": float(frame.tf) if getattr(frame, "tf", None) is not None else 0.0,
        },
    )


def build_building_model(
    extracted: dict,
    options: ImportOptions | None = None,
    existing: BuildingModel | None = None,
) -> BuildingModel:
    """Build (or update) a BuildingModel from ``extract_model`` output.

    ``new_model=False`` with *existing* updates matching elements (same ETABS
    name) and adds the new ones, like the original's non-"New Model" mode.
    """
    options = options or ImportOptions()
    fresh = options.new_model or existing is None
    model = BuildingModel() if fresh else existing
    assert model is not None

    if fresh:
        model.project_name = str(extracted.get("model_name", "") or "")

    stories = _story_objects(extracted)
    stories.sort(key=lambda story: story.elevation)
    if fresh:
        model.stories = stories
    else:
        by_name = {story.name: story for story in model.stories}
        for story in stories:
            current = by_name.get(story.name)
            if current is None:
                model.stories.append(story)
                by_name[story.name] = story
            else:
                current.elevation = story.elevation
                current.height = story.height
        model.stories.sort(key=lambda story: story.elevation)

    frame_elements: list[StructuralElement] = []
    for frame in extracted.get("frames", []) or []:
        element = _frame_element(frame, options)
        if element is None:
            continue
        frame_elements.append(element)
        profile = _section_profile(frame)
        if profile is not None:
            model.sections[profile.name] = profile

    area_elements: list[StructuralElement] = []
    for area in extracted.get("areas", []) or []:
        element = _area_element(area, options)
        if element is not None:
            area_elements.append(element)

    new_elements = frame_elements + area_elements
    if fresh:
        model.elements = new_elements
    else:
        replaced = {element.uid for element in new_elements}
        model.elements = [
            element for element in model.elements if element.uid not in replaced
        ] + new_elements
    return model

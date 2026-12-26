"""Wall-on-beam drawing rules, ported from FreeCAD ``wall_loads``.

The FreeCAD original (``freecad_py/assign/wall_loads.py``) created Arch walls
along selected beams, with an automatic height (distance from the beam top to
the beam above, or the parapet height on the top storey), then transferred
their gravity load to ETABS frames.  This module keeps the pure engineering
logic: choosing the wall height, creating :class:`BeamWall` records and
splitting the wall trace between ``dist1`` and ``dist2``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from civiltools.core import BeamWall, BuildingModel, StructuralElement
from civiltools.core.geometry3d import (
    Vec3,
    convex_hull_2d,
    frame_end_corners,
    frame_prism_corners,
    vec_length,
    vec_sub,
)

# Defaults from widgets/assign/wall_load_on_frames.ui (FreeCAD original).
DEFAULT_MASS_INTERIOR = 220.0
DEFAULT_MASS_FACADE = 285.0
DEFAULT_OPENING_RATIO = 0.3
DEFAULT_PARAPET = 1.2
DEFAULT_NONE_BEAM_H = 0.15
DEFAULT_USER_HEIGHT = 3.0
WALL_DISPLAY_THICKNESS = 0.2


@dataclass(frozen=True)
class WallDrawOptions:
    """User choices for drawing walls on the selected beams."""

    loadpat: str = ""
    mass_per_area: float = DEFAULT_MASS_INTERIOR
    opening_ratio: float = 0.0
    auto_height: bool = True
    user_height: float | None = None
    parapet: float = DEFAULT_PARAPET
    none_beam_h: float = DEFAULT_NONE_BEAM_H
    height_from_below: bool = False
    dist1: float = 0.0
    dist2: float = 1.0
    relative: bool = True
    replace: bool = True

    def validate(self) -> None:
        if not str(self.loadpat or "").strip():
            raise ValueError("Choose a load pattern before drawing walls.")
        if self.mass_per_area <= 0:
            raise ValueError("Wall mass per area must be positive.")
        if not 0.0 <= self.opening_ratio < 1.0:
            raise ValueError("Opening ratio must be between 0 and 1.")
        if self.dist1 < 0 or self.dist2 <= self.dist1:
            raise ValueError(
                "Segment end (dist 2) must be greater than segment start (dist 1)."
            )
        if self.relative and self.dist2 > 1.0:
            raise ValueError("Relative distances must be between 0 and 1.")
        if self.parapet < 0:
            raise ValueError("Parapet height cannot be negative.")
        if self.none_beam_h < 0:
            raise ValueError("None-beam height cannot be negative.")
        if not self.auto_height and (
            self.user_height is None or self.user_height <= 0
        ):
            raise ValueError("Override wall height must be positive.")


def _frame_kwargs(elem: StructuralElement) -> dict:
    props = elem.properties or {}
    width = elem.width or props.get("width", 0.30)
    height = elem.depth or props.get("depth", 0.50)
    offset = props.get("insertion_offset") or (0.0, 0.0)
    return {
        "local2": props.get("local2"),
        "local3": props.get("local3"),
        "rotation": float(props.get("rotation", 0.0) or 0.0),
        "is_column": elem.element_type == "column",
        "width": float(width),
        "height": float(height),
        "insertion_offset": (float(offset[0]), float(offset[1])),
    }


def frame_end_corners_of(elem: StructuralElement) -> tuple[list[Vec3], list[Vec3]]:
    """Cross-section corners of a structural element at start and end."""
    return frame_end_corners(elem.start_point, elem.end_point, **_frame_kwargs(elem))


def frame_prism_corners_of(elem: StructuralElement) -> list[Vec3]:
    """All eight prism corners of a structural element."""
    return frame_prism_corners(elem.start_point, elem.end_point, **_frame_kwargs(elem))


def frame_plan_polygon(elem: StructuralElement) -> list[tuple[float, float]]:
    """Plan-view (XY) convex footprint of a beam/column element."""
    start_corners, end_corners = frame_end_corners_of(elem)
    xy = [(c[0], c[1]) for c in start_corners + end_corners]
    return convex_hull_2d(xy)


def etabs_label_of(elem: StructuralElement) -> str:
    """ETABS label shared by beams stacked on different storeys."""
    props = elem.properties or {}
    label = props.get("etabs_label")
    if label:
        return str(label)
    text = elem.label or ""
    story = elem.story or ""
    suffix = f"_{story}"
    if story and text.endswith(suffix):
        return text[: -len(suffix)]
    return text.split("_")[0]


def beam_z_bounds(elem: StructuralElement) -> tuple[float, float]:
    """Vertical extent (bottom, top) of an element from its prism corners."""
    start_corners, end_corners = frame_end_corners_of(elem)
    zs = [c[2] for c in start_corners + end_corners]
    return min(zs), max(zs)


def find_above_beam(
    model: BuildingModel, beam: StructuralElement
) -> StructuralElement | None:
    """Same-label beam on the next storey above (FreeCAD ``get_above_beam``)."""
    label = etabs_label_of(beam)
    candidates = [
        other
        for other in model.elements
        if other.element_type == "beam"
        and other.uid != beam.uid
        and etabs_label_of(other) == label
    ]
    if not candidates:
        return None

    stories = sorted(model.stories, key=lambda story: story.elevation)
    story_index = next(
        (i for i, story in enumerate(stories) if story.name == beam.story),
        None,
    )
    if story_index is not None:
        for story in stories[story_index + 1 :]:
            matches = [o for o in candidates if o.story == story.name]
            if matches:
                return matches[0]
        return None

    # Fallback for models without storey metadata: nearest top above.
    current_top = beam_z_bounds(beam)[1]
    above = [
        other
        for other in candidates
        if beam_z_bounds(other)[1] > current_top + 1e-6
    ]
    if not above:
        return None
    return min(above, key=lambda other: beam_z_bounds(other)[1])


def compute_wall_height(
    model: BuildingModel,
    beam: StructuralElement,
    options: WallDrawOptions,
) -> float | None:
    """Wall height for *beam*, or None when the wall should be skipped."""
    if not options.auto_height:
        if options.user_height is None or options.user_height <= 0:
            raise ValueError("Override wall height must be positive.")
        return float(options.user_height)

    if options.height_from_below:
        story = next(
            (s for s in model.stories if s.name == beam.story), None
        )
        if story is None:
            raise ValueError(
                f"Story '{beam.story}' was not found in the imported model."
            )
        depth = float(beam.depth or 0.0)
        height = (story.height - depth) * 0.5
        return height if height > 0 else None

    above = find_above_beam(model, beam)
    if above is None:
        return float(options.parapet) if options.parapet > 0 else None

    if (above.depth or 0.0) > 0:
        above_bottom = beam_z_bounds(above)[0]
    else:
        above_bottom = min(above.start_point[2], above.end_point[2]) - float(
            options.none_beam_h
        )
    if (beam.depth or 0.0) > 0:
        current_top = beam_z_bounds(beam)[1]
    else:
        current_top = max(beam.start_point[2], beam.end_point[2])
    height = above_bottom - current_top
    return height if height > 0 else None


def build_beam_wall(
    model: BuildingModel,
    beam: StructuralElement,
    options: WallDrawOptions,
) -> BeamWall | None:
    height = compute_wall_height(model, beam, options)
    if height is None or height <= 0:
        return None
    return BeamWall(
        beam_uid=beam.uid,
        loadpat=options.loadpat.strip(),
        mass_per_area=float(options.mass_per_area),
        height=float(height),
        opening_ratio=float(options.opening_ratio),
        dist1=float(options.dist1),
        dist2=float(options.dist2),
        relative=bool(options.relative),
        replace=bool(options.replace),
        parapet=float(options.parapet),
        none_beam_h=float(options.none_beam_h),
        height_from_below=bool(options.height_from_below),
        auto_height=bool(options.auto_height),
    )


def draw_walls_on_beams(
    model: BuildingModel,
    beam_uids: Iterable[str],
    options: WallDrawOptions,
    stories: Iterable[str] | None = None,
) -> tuple[list[BeamWall], list[str]]:
    """Create wall records for the selected beams.

    ``stories`` are the floors to draw on.  When it is non-empty the wall is
    drawn on every selected floor along the beam lines (ETABS labels) of the
    selected beams, independent of the storey the selected beam sits on
    (FreeCAD ``add_wall_on_beams(labels, stories)``); a selected beam whose
    own storey is not among *stories* does not get a wall on that storey.
    When *stories* is empty the walls are drawn on the selected beams only.

    Returns ``(added_walls, skipped_beam_uids)``.  With ``options.replace`` any
    previous wall on the target beams is removed first.
    """
    options.validate()
    unique_ids = list(dict.fromkeys(beam_uids))
    beams = {
        e.uid: e for e in model.elements if e.element_type == "beam"
    }
    selected: list[StructuralElement] = []
    skipped: list[str] = []
    for uid in unique_ids:
        beam = beams.get(uid)
        if beam is None:
            skipped.append(uid)
        else:
            selected.append(beam)
    if not selected:
        return [], skipped

    wanted_stories = [str(s) for s in (stories or []) if str(s)]
    if wanted_stories:
        labels = {etabs_label_of(beam) for beam in selected}
        wanted = set(wanted_stories)
        targets = [
            elem
            for elem in model.elements
            if elem.element_type == "beam"
            and etabs_label_of(elem) in labels
            and elem.story in wanted
        ]
    else:
        targets = selected
    if not targets:
        return [], skipped

    if options.replace:
        target_set = {beam.uid for beam in targets}
        model.beam_walls = [
            wall for wall in model.beam_walls if wall.beam_uid not in target_set
        ]

    added: list[BeamWall] = []
    for beam in targets:
        wall = build_beam_wall(model, beam, options)
        if wall is None:
            skipped.append(beam.uid)
            continue
        model.beam_walls.append(wall)
        added.append(wall)
    return added, skipped


def wall_segment_on_beam(
    beam: StructuralElement,
    wall: BeamWall,
) -> tuple[Vec3, Vec3] | None:
    """World-space bottom trace of *wall* along *beam* (between dist1/dist2)."""
    start, end = beam.start_point, beam.end_point
    delta = vec_sub(end, start)
    total = vec_length(delta)
    if total < 1e-9:
        return None
    if wall.relative:
        d1, d2 = wall.dist1 * total, wall.dist2 * total
    else:
        d1, d2 = wall.dist1, wall.dist2
    d1 = max(0.0, min(float(d1), total))
    d2 = max(0.0, min(float(d2), total))
    if d2 - d1 < 1e-9:
        return None

    start_corners, end_corners = frame_end_corners_of(beam)
    top_start = max(c[2] for c in start_corners)
    top_end = max(c[2] for c in end_corners)

    def at(distance: float) -> Vec3:
        frac = distance / total
        return (
            start[0] + delta[0] * frac,
            start[1] + delta[1] * frac,
            top_start + frac * (top_end - top_start),
        )

    return at(d1), at(d2)


def wall_segment_points(
    model: BuildingModel,
    wall: BeamWall,
) -> tuple[Vec3, Vec3] | None:
    beam = next(
        (
            e for e in model.elements
            if e.uid == wall.beam_uid and e.element_type == "beam"
        ),
        None,
    )
    if beam is None:
        return None
    return wall_segment_on_beam(beam, wall)


def wall_footprint_xy(
    beam: StructuralElement,
    wall: BeamWall,
    thickness: float = WALL_DISPLAY_THICKNESS,
) -> list[tuple[float, float]] | None:
    """Plan rectangle of the wall trace, for drawing in the plan view."""
    segment = wall_segment_on_beam(beam, wall)
    if segment is None:
        return None
    p1, p2 = segment
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return None
    nx, ny = -dy / length * thickness / 2.0, dx / length * thickness / 2.0
    return [
        (p1[0] + nx, p1[1] + ny),
        (p2[0] + nx, p2[1] + ny),
        (p2[0] - nx, p2[1] - ny),
        (p1[0] - nx, p1[1] - ny),
    ]


def wall_volume_corners(
    p1: Vec3,
    p2: Vec3,
    height: float,
    thickness: float = WALL_DISPLAY_THICKNESS,
) -> list[Vec3]:
    """Eight corners of the displayed wall prism along *p1* -> *p2*.

    The first four are the bottom face in the same order as the wall face in
    ``viewer.shapes.make_wall_volume``; the last four are the top face.
    """
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 1e-9 or height <= 0:
        return []
    nx, ny = -dy / length * thickness / 2.0, dx / length * thickness / 2.0
    bottom: list[Vec3] = [
        (p1[0] + nx, p1[1] + ny, p1[2]),
        (p2[0] + nx, p2[1] + ny, p2[2]),
        (p2[0] - nx, p2[1] - ny, p2[2]),
        (p1[0] - nx, p1[1] - ny, p1[2]),
    ]
    top = [(x, y, z + height) for x, y, z in bottom]
    return bottom + top


def wall_indices_on_floors(
    model: BuildingModel,
    wall_indices: Iterable[int],
    stories: Iterable[str] | None = None,
) -> list[int]:
    """Wall indices whose beam is on one of *stories*.

    With no story selected every valid wall index is returned (the caller's
    selection alone decides what is removed).
    """
    wanted_stories = [str(s) for s in (stories or []) if str(s)]
    beams = {
        e.uid: e for e in model.elements if e.element_type == "beam"
    }
    result: list[int] = []
    for index in wall_indices:
        if not 0 <= index < len(model.beam_walls):
            continue
        if wanted_stories:
            wall = model.beam_walls[index]
            beam = beams.get(wall.beam_uid)
            if beam is None or beam.story not in wanted_stories:
                continue
        if index not in result:
            result.append(index)
    return result


def remove_walls(
    model: BuildingModel,
    wall_indices: Iterable[int],
) -> list[BeamWall]:
    """Delete the walls at *wall_indices* and return them."""
    wanted = {i for i in wall_indices if 0 <= i < len(model.beam_walls)}
    removed = [
        wall for i, wall in enumerate(model.beam_walls) if i in wanted
    ]
    model.beam_walls = [
        wall for i, wall in enumerate(model.beam_walls) if i not in wanted
    ]
    return removed


def set_wall_height(
    model: BuildingModel,
    wall_index: int,
    height: float,
) -> BeamWall:
    """Set an individual wall's height (override, no longer auto height)."""
    if not 0 <= wall_index < len(model.beam_walls):
        raise IndexError("Wall index is out of range.")
    height = float(height)
    if height <= 0:
        raise ValueError("Wall height must be positive.")
    wall = model.beam_walls[wall_index]
    wall.height = height
    wall.auto_height = False
    return wall

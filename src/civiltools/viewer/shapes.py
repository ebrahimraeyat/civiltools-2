"""
OCC shape builders for structural elements.

Creates OpenCASCADE TopoDS_Shape objects for beams, columns, walls
(with boolean window cuts), floor slabs, and grid axis lines.

All units in **meters**.  No GUI dependencies — pure geometry.
"""

from __future__ import annotations

from OCC.Core.gp import gp_Pnt, gp_Dir, gp_Ax2, gp_Vec, gp_Circ
from OCC.Core.BRepPrimAPI import (
    BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism,
)
from OCC.Core.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace,
)
from OCC.Core.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCC.Core.TopoDS import TopoDS_Shape
from OCC.Core.Quantity import Quantity_Color, Quantity_TOC_RGB

from civiltools.core.geometry3d import (
    frame_local_axes,
    section_outline,
    vec_length,
    vec_sub,
)


# ═══════════════════════════════════════════════════════════════════════════
# Color palette (matches civilTools / FreeCAD scheme)
# ═══════════════════════════════════════════════════════════════════════════

COLORS: dict[str, Quantity_Color] = {
    "beam":    Quantity_Color(0.85, 0.75, 0.00, Quantity_TOC_RGB),   # yellow
    "column":  Quantity_Color(0.00, 0.65, 0.00, Quantity_TOC_RGB),   # green
    "wall":    Quantity_Color(0.80, 0.22, 0.22, Quantity_TOC_RGB),   # red
    "floor":   Quantity_Color(0.65, 0.65, 0.65, Quantity_TOC_RGB),   # gray
    "opening": Quantity_Color(1.00, 0.55, 0.75, Quantity_TOC_RGB),   # pink
    "beam_wall": Quantity_Color(0.00, 0.55, 0.60, Quantity_TOC_RGB),  # teal
    "selected": Quantity_Color(0.95, 0.10, 0.75, Quantity_TOC_RGB),  # magenta
    "axis":    Quantity_Color(0.15, 0.15, 0.75, Quantity_TOC_RGB),   # blue
    "brace":   Quantity_Color(0.60, 0.30, 0.00, Quantity_TOC_RGB),   # brown
}

TRANSPARENCY: dict[str, float] = {
    "beam":   0.0,
    "column": 0.0,
    "wall":   0.25,
    "floor":  0.50,
    "brace":  0.0,
    "beam_wall": 0.35,
}


# ═══════════════════════════════════════════════════════════════════════════
# Shape builders
# ═══════════════════════════════════════════════════════════════════════════

def make_column(
    x: float, y: float, z_base: float, height: float,
    bx: float = 0.50, by: float = 0.50,
) -> TopoDS_Shape:
    """Rectangular column centered at *(x, y)*, extruded from *z_base*."""
    return BRepPrimAPI_MakeBox(
        gp_Pnt(x - bx / 2, y - by / 2, z_base),
        bx, by, height,
    ).Shape()


def make_circular_column(
    x: float, y: float, z_base: float, height: float,
    radius: float = 0.25,
) -> TopoDS_Shape:
    """Circular column centered at *(x, y)*."""
    ax = gp_Ax2(gp_Pnt(x, y, z_base), gp_Dir(0, 0, 1))
    return BRepPrimAPI_MakeCylinder(ax, radius, height).Shape()


def make_beam(
    x1: float, y1: float, x2: float, y2: float, z_top: float,
    width: float = 0.30, depth: float = 0.50,
) -> TopoDS_Shape:
    """Beam between two plan points — top face at *z_top*.

    Handles X-aligned, Y-aligned, and diagonal beams.
    """
    dx, dy = abs(x2 - x1), abs(y2 - y1)

    if dy < 0.001:  # X-aligned
        return BRepPrimAPI_MakeBox(
            gp_Pnt(min(x1, x2), y1 - width / 2, z_top - depth),
            max(dx, 0.01), width, depth,
        ).Shape()

    if dx < 0.001:  # Y-aligned
        return BRepPrimAPI_MakeBox(
            gp_Pnt(x1 - width / 2, min(y1, y2), z_top - depth),
            width, max(dy, 0.01), depth,
        ).Shape()

    # Diagonal — approximate with bounding box (proper would use sweep)
    return BRepPrimAPI_MakeBox(
        gp_Pnt(min(x1, x2), min(y1, y2), z_top - depth),
        max(dx, width), max(dy, width), depth,
    ).Shape()


def make_floor_slab(
    x1: float, y1: float, x2: float, y2: float,
    z_top: float, thickness: float = 0.25,
) -> TopoDS_Shape:
    """Rectangular floor slab — top at *z_top*."""
    return BRepPrimAPI_MakeBox(
        gp_Pnt(min(x1, x2), min(y1, y2), z_top - thickness),
        abs(x2 - x1), abs(y2 - y1), thickness,
    ).Shape()


def make_wall(
    x1: float, y1: float, x2: float, y2: float,
    z_base: float, height: float,
    thickness: float = 0.20,
    openings: list[dict[str, float]] | None = None,
) -> TopoDS_Shape:
    """Axis-aligned wall with optional rectangular openings.

    Each opening dict: ``{'offset': m, 'z_offset': m, 'width': m, 'height': m}``
    """
    dx, dy = x2 - x1, y2 - y1

    if abs(dy) < 0.001:                                   # wall along X
        wall_len = abs(dx)
        x_min = min(x1, x2)
        wall = BRepPrimAPI_MakeBox(
            gp_Pnt(x_min, y1 - thickness / 2, z_base),
            wall_len, thickness, height,
        ).Shape()
        if openings:
            for op in openings:
                cut = BRepPrimAPI_MakeBox(
                    gp_Pnt(x_min + op["offset"],
                            y1 - thickness / 2 - 0.01,
                            z_base + op["z_offset"]),
                    op["width"], thickness + 0.02, op["height"],
                ).Shape()
                wall = BRepAlgoAPI_Cut(wall, cut).Shape()
        return wall

    if abs(dx) < 0.001:                                   # wall along Y
        wall_len = abs(dy)
        y_min = min(y1, y2)
        wall = BRepPrimAPI_MakeBox(
            gp_Pnt(x1 - thickness / 2, y_min, z_base),
            thickness, wall_len, height,
        ).Shape()
        if openings:
            for op in openings:
                cut = BRepPrimAPI_MakeBox(
                    gp_Pnt(x1 - thickness / 2 - 0.01,
                            y_min + op["offset"],
                            z_base + op["z_offset"]),
                    thickness + 0.02, op["width"], op["height"],
                ).Shape()
                wall = BRepAlgoAPI_Cut(wall, cut).Shape()
        return wall

    # Fallback: non-axis-aligned — simple box
    return BRepPrimAPI_MakeBox(
        gp_Pnt(min(x1, x2), min(y1, y2), z_base),
        max(abs(dx), thickness), max(abs(dy), thickness), height,
    ).Shape()


def make_axis_line(
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
) -> TopoDS_Shape:
    """Single edge between two 3D points (for grid axes)."""
    return BRepBuilderAPI_MakeEdge(gp_Pnt(*p1), gp_Pnt(*p2)).Edge()


# ═══════════════════════════════════════════════════════════════════════════
# Imported ETABS geometry (arbitrary sections / polygon areas)
# ═══════════════════════════════════════════════════════════════════════════

def _wire_from_3d_points(points: list[tuple[float, float, float]]) -> object | None:
    """Closed polygonal wire through 3D points, or None if degenerate."""
    cleaned: list[tuple[float, float, float]] = []
    for point in points:
        if cleaned and vec_length(vec_sub(point, cleaned[-1])) < 1e-9:
            continue
        cleaned.append(point)
    if len(cleaned) > 1 and vec_length(vec_sub(cleaned[0], cleaned[-1])) < 1e-9:
        cleaned.pop()
    if len(cleaned) < 3:
        return None

    builder = BRepBuilderAPI_MakePolygon()
    for point in cleaned:
        builder.Add(gp_Pnt(*point))
    builder.Close()
    if not builder.IsDone():
        return None
    return builder.Wire()


def make_section_extrusion(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    local2: tuple[float, float, float] | None = None,
    local3: tuple[float, float, float] | None = None,
    shape: str | None = "R",
    width: float = 0.30,
    height: float = 0.50,
    tw: float | None = None,
    tf: float | None = None,
    insertion_offset: tuple[float, float] = (0.0, 0.0),
    rotation: float = 0.0,
    is_column: bool = False,
) -> TopoDS_Shape | None:
    """Extrude a real cross-section (H/U/RH/R/C) along the frame axis.

    Uses ETABS local axes (``local2``/``local3``) and the cardinal-point
    offset, mirroring ``Arch.makeStructure(profile)`` in the FreeCAD original.
    ``width`` (T2) lies on the returned width axis and ``height`` (T3) on the
    height axis, matching the original's beam/column rotation rules.
    """
    e1, e2, e3 = frame_local_axes(
        start, end, local2, local3, rotation, is_column=is_column
    )
    length = vec_length(vec_sub(end, start))
    if length < 1e-9:
        return None

    outline = section_outline(
        shape, width, height, tw=tw, tf=tf, offset=insertion_offset,
    )

    def to_3d(u: float, v: float) -> tuple[float, float, float]:
        return (
            start[0] + e2[0] * u + e3[0] * v,
            start[1] + e2[1] * u + e3[1] * v,
            start[2] + e2[2] * u + e3[2] * v,
        )

    if outline["kind"] == "circle":
        center = gp_Pnt(*to_3d(*outline["center"]))
        circle = gp_Circ(gp_Ax2(center, gp_Dir(*e1)), outline["radius"])
        edge = BRepBuilderAPI_MakeEdge(circle)
        if not edge.IsDone():
            return None
        wire_builder = BRepBuilderAPI_MakeWire(edge.Edge())
        if not wire_builder.IsDone():
            return None
        outer_wire = wire_builder.Wire()
    else:
        outer_wire = _wire_from_3d_points(
            [to_3d(u, v) for u, v in outline["outer"]]
        )
        if outer_wire is None:
            return None

    face_builder = BRepBuilderAPI_MakeFace(outer_wire, True)
    if not face_builder.IsDone():
        return None

    prism = BRepPrimAPI_MakePrism(
        face_builder.Face(), gp_Vec(e1[0] * length, e1[1] * length, e1[2] * length),
    )
    if not prism.IsDone():
        return None
    shape = prism.Shape()

    inner = outline.get("inner")
    if inner:
        # Build the void as a slightly longer prism and cut it out; adding the
        # inner wire to BRepBuilderAPI_MakeFace creates a second face instead
        # of a hole.
        margin = max(length * 1e-4, 1e-4)
        inner_origin = (
            start[0] - e1[0] * margin,
            start[1] - e1[1] * margin,
            start[2] - e1[2] * margin,
        )

        def inner_to_3d(u: float, v: float) -> tuple[float, float, float]:
            return (
                inner_origin[0] + e2[0] * u + e3[0] * v,
                inner_origin[1] + e2[1] * u + e3[1] * v,
                inner_origin[2] + e2[2] * u + e3[2] * v,
            )

        inner_wire = _wire_from_3d_points([inner_to_3d(u, v) for u, v in inner])
        if inner_wire is not None:
            inner_face = BRepBuilderAPI_MakeFace(inner_wire, True)
            if inner_face.IsDone():
                inner_len = length + 2.0 * margin
                inner_prism = BRepPrimAPI_MakePrism(
                    inner_face.Face(),
                    gp_Vec(e1[0] * inner_len, e1[1] * inner_len, e1[2] * inner_len),
                )
                if inner_prism.IsDone():
                    cut = BRepAlgoAPI_Cut(shape, inner_prism.Shape())
                    if cut.IsDone():
                        shape = cut.Shape()
    return shape


def make_polygon_face(
    vertices: list[tuple[float, float, float]],
) -> TopoDS_Shape | None:
    """Planar face from an ETABS area polygon (floor/wall/opening)."""
    wire = _wire_from_3d_points([tuple(float(c) for c in v) for v in vertices])
    if wire is None:
        return None
    face_builder = BRepBuilderAPI_MakeFace(wire, True)
    if not face_builder.IsDone():
        return None
    return face_builder.Shape()


def make_wall_volume(
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    height: float,
    thickness: float = 0.2,
) -> TopoDS_Shape | None:
    """Vertical wall volume along the bottom trace *p1* -> *p2*."""
    if height <= 0:
        return None
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    length = (dx * dx + dy * dy) ** 0.5
    if length < 1e-9:
        return None
    nx, ny = -dy / length * thickness / 2.0, dx / length * thickness / 2.0
    corners = [
        (p1[0] + nx, p1[1] + ny, p1[2]),
        (p2[0] + nx, p2[1] + ny, p2[2]),
        (p2[0] - nx, p2[1] - ny, p2[2]),
        (p1[0] - nx, p1[1] - ny, p1[2]),
    ]
    wire = _wire_from_3d_points(corners)
    if wire is None:
        return None
    face_builder = BRepBuilderAPI_MakeFace(wire, True)
    if not face_builder.IsDone():
        return None
    prism = BRepPrimAPI_MakePrism(face_builder.Face(), gp_Vec(0.0, 0.0, height))
    if not prism.IsDone():
        return None
    return prism.Shape()

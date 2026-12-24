"""Pure 3D geometry helpers shared by the OCC viewer and IFC export.

No Qt, no OCC, no COM — plain tuples and ``math`` so the profile outlines and
local-axis maths stay unit-testable headless.
"""

from __future__ import annotations

import math

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]


def vec_add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vec_sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vec_scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def vec_dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vec_cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def vec_length(a: Vec3) -> float:
    return math.sqrt(vec_dot(a, a))


def normalize(a: Vec3) -> Vec3:
    length = vec_length(a)
    if length < 1e-12:
        raise ValueError("cannot normalize a zero-length vector")
    return (a[0] / length, a[1] / length, a[2] / length)


def rotate_about_axis(v: Vec3, axis: Vec3, angle_rad: float) -> Vec3:
    """Rodrigues rotation of *v* about unit *axis* by *angle_rad*."""
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)
    k_dot_v = vec_dot(axis, v)
    cross = vec_cross(axis, v)
    return tuple(
        v[i] * cos_a + cross[i] * sin_a + axis[i] * k_dot_v * (1.0 - cos_a)
        for i in range(3)
    )


def frame_local_axes(
    start: Vec3,
    end: Vec3,
    local2: Vec3 | None = None,
    local3: Vec3 | None = None,
    rotation: float = 0.0,
    is_column: bool = False,
) -> tuple[Vec3, Vec3, Vec3]:
    """Return orthonormal ``(e1, width_axis, height_axis)`` for a frame.

    *e1* runs along the member; *width_axis* / *height_axis* are the directions
    of the section dimensions T2 (width) and T3 (height).  ETABS direction
    cosines (*local2*, *local3*) already include *rotation*, so *rotation* is
    only applied to the derived fallback.

    The mapping from ETABS local axes to section axes follows the FreeCAD
    ``import_model`` original: the section height lies on local2 and the width
    on local3, with columns rotated an extra 90 degrees (``rotation += 90``
    there), which flips both signs.  Both cases give right-handed frames
    (``width_axis x height_axis = e1``).
    """
    e1 = normalize(vec_sub(end, start))
    if local2 is not None and local3 is not None:
        l2 = normalize(local2)
        l3 = normalize(local3)
    else:
        angle = math.radians(rotation or 0.0)
        global_z: Vec3 = (0.0, 0.0, 1.0)
        if abs(vec_dot(e1, global_z)) > 0.999:
            # Vertical member: ETABS local2 starts along global X.
            l2 = (math.cos(angle), math.sin(angle), 0.0)
        else:
            l2 = normalize(vec_sub(global_z, vec_scale(e1, vec_dot(global_z, e1))))
            if angle:
                l2 = rotate_about_axis(l2, e1, angle)
        l3 = normalize(vec_cross(e1, l2))

    if is_column:
        return e1, l3, vec_scale(l2, -1.0)
    return e1, vec_scale(l3, -1.0), l2


def _offset_point(point: Vec2, offset: Vec2) -> Vec2:
    return (point[0] + offset[0], point[1] + offset[1])


def _valid_steel_dims(
    width: float, height: float, tw: float | None, tf: float | None
) -> bool:
    if not tw or not tf or tw <= 0 or tf <= 0:
        return False
    return tw < width and tf < height and 2 * tw < width and 2 * tf < height


def _valid_channel_dims(
    width: float, height: float, tw: float | None, tf: float | None
) -> bool:
    """Channel dims: web thickness along height, flange thickness along width."""
    if not tw or not tf or tw <= 0 or tf <= 0:
        return False
    return tw < height and tf < width and 2 * tw < height and 2 * tf < width


def section_outline(
    shape: str | None,
    width: float,
    height: float,
    tw: float | None = None,
    tf: float | None = None,
    offset: Vec2 = (0.0, 0.0),
) -> dict:
    """Return the cross-section outline in local (u, v) coordinates.

    Result is either ``{'kind': 'circle', 'center': (u, v), 'radius': r}`` or
    ``{'kind': 'polygon', 'outer': [...], 'inner': [...] | None}`` where the
    point lists are closed implicitly.  Shape names follow the original
    FreeCAD ``import_model`` mapping: H/U/RH/R/C (any unknown shape is treated
    as a solid rectangle).
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"section dimensions must be positive: {width}x{height}")

    token = (shape or "R").upper()
    offset_width = width

    if token == "C":
        return {
            "kind": "circle",
            "center": offset,
            "radius": offset_width / 2.0,
        }

    hw, hh = width / 2.0, height / 2.0
    dx, dy = offset

    if token in ("H", "IPE") and _valid_steel_dims(width, height, tw, tf):
        tw2 = (tw or 0.0) / 2.0
        outer = [
            (-hw, -hh), (hw, -hh), (hw, -hh + tf), (tw2, -hh + tf),
            (tw2, hh - tf), (hw, hh - tf), (hw, hh), (-hw, hh),
            (-hw, hh - tf), (-tw2, hh - tf), (-tw2, -hh + tf), (-hw, -hh + tf),
        ]
        return {
            "kind": "polygon",
            "outer": [_offset_point(p, offset) for p in outer],
            "inner": None,
        }

    if token in ("U", "UNP") and _valid_channel_dims(width, height, tw, tf):
        # FreeCAD profile orientation: web along the bottom (v = -height/2),
        # flanges along u = +/-width/2, channel opening towards +v.
        outer = [
            (-hw, -hh), (hw, -hh), (hw, hh), (hw - tf, hh),
            (hw - tf, -hh + tw), (-hw + tf, -hh + tw), (-hw + tf, hh), (-hw, hh),
        ]
        return {
            "kind": "polygon",
            "outer": [_offset_point(p, offset) for p in outer],
            "inner": None,
        }

    if token in ("RH", "BOX"):
        outer = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        wall = tw if tw and tw > 0 else tf
        inner = None
        if wall and wall > 0 and 2 * wall < min(width, height):
            iw, ih = hw - wall, hh - wall
            inner = [(-iw, -ih), (iw, -ih), (iw, ih), (-iw, ih)]
        return {
            "kind": "polygon",
            "outer": [_offset_point(p, offset) for p in outer],
            "inner": (
                [_offset_point(p, offset) for p in inner] if inner else None
            ),
        }

    # Rectangular ('R', 'REC', 'G', 'None', unknown) — the original's default
    outer = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return {
        "kind": "polygon",
        "outer": [_offset_point(p, offset) for p in outer],
        "inner": None,
    }

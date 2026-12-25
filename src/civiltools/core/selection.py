"""Pure 2D selection geometry shared by the plan and 3D viewers.

Implements the AutoCAD box-selection rules:

* dragging left-to-right is a *window* selection: only objects completely
  inside the rectangle are selected;
* dragging right-to-left is a *crossing* selection: objects touching or
  inside the rectangle are selected.

No Qt/OCC imports — polygons and points are plain tuples so this stays
headless-testable.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping

from civiltools.core.geometry3d import convex_hull_2d

Point2 = tuple[float, float]
Polygon2 = list[Point2]
Rect = tuple[float, float, float, float]

_EPS = 1e-9


def normalize_rect(rect: Rect) -> Rect:
    x0, y0, x1, y1 = rect
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def point_in_rect(point: Point2, rect: Rect) -> bool:
    x0, y0, x1, y1 = normalize_rect(rect)
    return x0 - _EPS <= point[0] <= x1 + _EPS and y0 - _EPS <= point[1] <= y1 + _EPS


def point_in_polygon(point: Point2, polygon: Polygon2) -> bool:
    """Even-odd ray casting test."""
    if len(polygon) < 3:
        return False
    x, y = point
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / ((yj - yi) or _EPS) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def _point_segment_distance(point: Point2, a: Point2, b: Point2) -> float:
    px, py = point
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    den = dx * dx + dy * dy
    if den < _EPS * _EPS:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / den))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def point_polygon_distance(point: Point2, polygon: Polygon2) -> float:
    """Zero when inside, otherwise the closest distance to an edge."""
    if point_in_polygon(point, polygon):
        return 0.0
    if len(polygon) < 2:
        return math.inf
    n = len(polygon)
    return min(
        _point_segment_distance(point, polygon[i], polygon[(i + 1) % n])
        for i in range(n)
    )


def pick_polygon(
    point: Point2,
    polygons: Mapping[str, Polygon2],
    tolerance: float = 0.0,
) -> str | None:
    """Closest polygon hit by *point* (within *tolerance*)."""
    best_key = None
    best_dist = math.inf
    for key, polygon in polygons.items():
        if len(polygon) < 3:
            continue
        dist = point_polygon_distance(point, polygon)
        if dist <= tolerance and dist < best_dist:
            best_key, best_dist = key, dist
    return best_key


def _orient(a: Point2, b: Point2, c: Point2) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: Point2, b: Point2, p: Point2) -> bool:
    return (
        min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
        and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
    )


def segments_intersect(a: Point2, b: Point2, c: Point2, d: Point2) -> bool:
    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    if (o1 > _EPS and o2 < -_EPS or o1 < -_EPS and o2 > _EPS) and (
        o3 > _EPS and o4 < -_EPS or o3 < -_EPS and o4 > _EPS
    ):
        return True
    if abs(o1) <= _EPS and _on_segment(a, b, c):
        return True
    if abs(o2) <= _EPS and _on_segment(a, b, d):
        return True
    if abs(o3) <= _EPS and _on_segment(c, d, a):
        return True
    if abs(o4) <= _EPS and _on_segment(c, d, b):
        return True
    return False


def polygon_inside_rect(polygon: Polygon2, rect: Rect) -> bool:
    """True when every polygon vertex lies inside *rect* (window selection)."""
    if not polygon:
        return False
    return all(point_in_rect(p, rect) for p in polygon)


def polygon_intersects_rect(polygon: Polygon2, rect: Rect) -> bool:
    """True when the polygon touches or overlaps *rect* (crossing selection)."""
    if len(polygon) < 2:
        return False
    x0, y0, x1, y1 = normalize_rect(rect)
    rect_poly: Polygon2 = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if len(polygon) >= 3:
        if any(point_in_rect(p, rect) for p in polygon):
            return True
        if any(point_in_polygon(p, polygon) for p in rect_poly):
            return True
    n = len(polygon)
    for i in range(n):
        a, b = polygon[i], polygon[(i + 1) % n]
        for j in range(4):
            c, d = rect_poly[j], rect_poly[(j + 1) % 4]
            if segments_intersect(a, b, c, d):
                return True
    return False


def rect_select(
    polygons: Mapping[str, Polygon2],
    start: Point2,
    end: Point2,
) -> tuple[list[str], bool]:
    """Select polygon keys with AutoCAD direction rules.

    Returns ``(selected_keys, crossing)`` where *crossing* is True for a
    right-to-left drag.
    """
    crossing = end[0] < start[0]
    rect = normalize_rect((start[0], start[1], end[0], end[1]))
    test = polygon_intersects_rect if crossing else polygon_inside_rect
    selected = [
        key for key, polygon in polygons.items()
        if len(polygon) >= 2 and test(polygon, rect)
    ]
    return selected, crossing


def projected_screen_polygons(
    corners_by_key: Mapping[str, Iterable[tuple[float, float, float]]],
    project: Callable[[tuple[float, float, float]], Point2],
) -> dict[str, Polygon2]:
    """Project 3D prism corners with *project* and take the 2D convex hull."""
    result: dict[str, Polygon2] = {}
    for key, corners in corners_by_key.items():
        hull = convex_hull_2d([project(tuple(float(c) for c in p)) for p in corners])
        if len(hull) >= 3:
            result[key] = hull
    return result

"""
Waffle-slab rebar skeleton — pure geometry (stages 1-8).

A waffle (joist) floor is drawn as a field of form blocks (قالب‌ها); the ribs
(تیرچه‌ها) are the strips between them and the rebar runs along the rib
centre-lines.  This module turns the form rectangles and the beam bands into
straight bar lines:

1. every form is offset outward by half the rib width, so two neighbouring
   forms share the same rib centre-line (and the perimeter gets its edge rib);
2. collinear offset segments are merged into one segment per rib line;
3. segments are cut where they cross a beam band (the band is the beam
   centre-line ± half its width, extended half its width past both ends
   because the drawing trims beam lines at the form edges, not at the joint);
4. bar pieces that continue each other are joined into one continuous bar:
   same direction, lateral offset within ``bar_join_tolerance`` and end-to-end
   gap within ``bar_join_gap``.  A wider gap is still bridged when a beam
   crosses the line there and the pieces stop in the strip beside its faces
   (at most one beam width past each face): the rib runs into the beam from
   both sides, while a real opening leaves the pieces apart.  With the
   ``"auto"`` bar-join tolerance (the default) two pieces shifted sideways by
   more than the 30 mm straight tolerance are still joined when the gap
   between their facing ends is at least ``bar_join_slope`` times the shift
   (default 6): the facing ends are connected by a 1:N (or flatter) sloping
   diagonal, the bar becomes a polyline through that diagonal
   (:attr:`WaffleRebarLayout.bar_paths`) and the listofer still treats it as
   a straight bar;
5. every free end of a bar is anchored (``anchor_bar_ends``): the bar is
   extended by the tension development length ``ld``; if the extension runs
   into a detected beam band the bar enters the beam — straight ``ld`` from
   the near face when it fits before the far face minus ``cover``, otherwise
   a 90-degree hook bent at the far face minus ``cover`` along the beam;
   if it meets another line of the beam layer/colour (slab edge, opening
   outline) the bar stops ``cover`` (40 mm) before that line and bends 90
   degrees along it for the hook tail ``12 db``; the optional
   ``mode="hook_all"`` hooks every end, also when nothing is in the way
   (straight ``ld``, then ``12 db``).  The two hooks of a bar are always
   drawn on the same side (U shape): a hook that would fall on the other
   side is mirrored about its bend.  ``ld``, ``ldh`` and the tail come
   from :mod:`civiltools.core.aci_rebar` (ACI 318-19, tension bars);
6. bars longer than the stock length are cut into stock bars that overlap by
   the lap splice length (``cut_bars_with_laps``): the splices are placed at
   the span middle for top bars and at one third of the span from the
   supports for bottom bars, using the pre-merge rib pieces of each bar as
   the span boundaries.  Over a lap the second bar is drawn parallel beside
   the first and jogs back to the rib line after the overlap.

The small top-layer bars placed between two ribs (``extract_between_rib_bars``)
go through the same stages 3 and 4 (and then 5 and 6 with their own diameter):
one line per strip through the form centres by default, ``count`` lines at
equal spacing between the two ribs.

Stage 7 (``link_centres``) places the rib links (سنجاقی) along every rib piece
at a regular spacing; they are drawn as small circles in a separate plan.

Stage 8 (``bar_schedule``, ``stock_bar_schedule``, ``link_schedule``) groups
the bars into listofer rows: same diameter, shape (straight ``TI``, one hook
``TL``, two hooks always drawn on the same side ``TU``) and cut length
rounded up to a 1 cm step, with the counts summed.  The listofer is taken
from the stock bars actually drawn: a bar cut at its lap splices is listed
as its separate stock pieces, each no longer than the stock length, with
the hooks of a bar end on the stock piece that holds that end and the
lapped pieces in between straight.

Everything is in millimetres; angles are in degrees (0 = +X, CCW).
No DXF/COM/Qt imports: ``civiltools.dxf.waffle_reader`` feeds this module.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from civiltools.core.aci_rebar import (
    hook_tail_length,
    hooked_development_length,
    lap_splice_length,
    tension_development_length,
)

Point = tuple[float, float]

_EPS = 1e-9

#: |sin(angle)| below which a bar runs along an obstacle line instead of into it
_CROSSING_DOT = 0.3

#: How far (mm) a beam's averaged face may lie from the first obstacle line
#: for that line to count as the beam's near face
_BEAM_FACE_TOL = 25.0

#: Distance (mm) within which a hook leg's start is taken to be a bar end
_HOOK_MATCH_TOL = 1e-6


# ═══════════════════════════════════════════════════════════════════════════
# Data containers
# ═══════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class Segment:
    """A straight segment in plan (mm)."""

    p0: Point
    p1: Point

    @property
    def length(self) -> float:
        return math.hypot(self.p1[0] - self.p0[0], self.p1[1] - self.p0[1])

    @property
    def angle_deg(self) -> float:
        """Undirected direction, ``0 <= angle < 180``."""
        return math.degrees(math.atan2(self.p1[1] - self.p0[1], self.p1[0] - self.p0[0])) % 180.0

    @property
    def midpoint(self) -> Point:
        return (
            0.5 * (self.p0[0] + self.p1[0]),
            0.5 * (self.p0[1] + self.p1[1]),
        )


@dataclass(frozen=True)
class FormRect:
    """One waffle form (قالب) as a four-corner polygon in mm.

    Corners are stored in order (clockwise or counter-clockwise); any convex
    quadrilateral is accepted, although a rectangular form is the normal case.
    """

    corners: tuple[Point, Point, Point, Point]

    def __post_init__(self) -> None:
        if len(self.corners) != 4:
            raise ValueError("A waffle form needs exactly four corners.")
        area2 = 0.0
        for (x0, y0), (x1, y1) in zip(self.corners, self.corners[1:] + self.corners[:1]):
            area2 += x0 * y1 - x1 * y0
        if abs(area2) < 1e-6:
            raise ValueError("A waffle form with zero area was supplied.")

    @property
    def center(self) -> Point:
        xs = [p[0] for p in self.corners]
        ys = [p[1] for p in self.corners]
        return (sum(xs) / 4.0, sum(ys) / 4.0)

    def edges(self) -> tuple[tuple[Point, Point], ...]:
        c = self.corners
        return ((c[0], c[1]), (c[1], c[2]), (c[2], c[3]), (c[3], c[0]))

    def width_height(self) -> tuple[float, float]:
        """Average lengths of the two pairs of opposite sides."""
        c = self.corners
        width = 0.5 * (_dist(c[0], c[1]) + _dist(c[2], c[3]))
        height = 0.5 * (_dist(c[1], c[2]) + _dist(c[3], c[0]))
        return width, height

    @classmethod
    def rectangle(
        cls,
        center: Point,
        width: float,
        height: float,
        angle_deg: float = 0.0,
    ) -> FormRect:
        """Build an axis-rotated rectangle centred at *center*."""
        cx, cy = center
        rad = math.radians(angle_deg)
        ux, uy = math.cos(rad), math.sin(rad)
        vx, vy = -uy, ux
        hw, hh = width / 2.0, height / 2.0
        corners = tuple(
            (cx + sx * hw * ux + sy * hh * vx, cy + sx * hw * uy + sy * hh * vy)
            for sx, sy in ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0))
        )
        return cls(corners)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Beam:
    """A beam centre-line segment plus its width — the band that cuts ribs."""

    p0: Point
    p1: Point
    width: float

    def __post_init__(self) -> None:
        if self.width <= 0:
            raise ValueError("Beam width must be positive.")
        if _dist(self.p0, self.p1) < 1e-6:
            raise ValueError("A zero-length beam centre-line was supplied.")

    @property
    def length(self) -> float:
        return _dist(self.p0, self.p1)


@dataclass(frozen=True)
class WaffleOptions:
    """Tolerances for the lattice / merge stages (all lengths in mm)."""

    rib_width: float | None = None
    """Rib width; inferred from the form gaps when ``None``."""

    angle_tolerance_deg: float = 1.0
    """Two edges whose directions differ by at most this are parallel."""

    line_tolerance: float = 20.0
    """Lateral distance under which two axis segments are on the same line."""

    end_gap_tolerance: float | None = None
    """Longitudinal gap bridged by the merge stage; ``None`` = rib width."""

    bar_join_tolerance: float | str = "auto"
    """Lateral distance under which two bar ends are on the same bar line, mm, or
    ``"auto"`` (the default): the 30 mm straight join plus a sloping join —
    two pieces shifted sideways by more than 30 mm are joined by a straight
    diagonal between their facing ends when the gap between the ends is at
    least :attr:`bar_join_slope` times the shift (default 6, i.e. 1:6 or
    flatter)."""

    bar_join_slope: float = 6.0
    """Steepest sloping join of ``bar_join_tolerance="auto"`` as 1:N: the gap
    between the facing ends must be at least N times their lateral shift.
    6 = 1:6 (the default); a smaller number allows steeper joins, e.g. 4 for
    1:4 across a beam when the panels are offset by half a rib."""

    bar_join_gap: float = 1000.0
    """Longest longitudinal gap bridged between two aligned bar ends."""

    min_segment_length: float = 1.0
    """Numerical slivers shorter than this are dropped."""


_AUTO_BAR_JOIN_TOLERANCE = 30.0
"""Straight lateral tolerance (mm) used by the ``"auto"`` bar-join option."""

_AUTO_BAR_JOIN_SLOPE = 6.0
"""Default 1:6 sloping connector: gap between the ends must be this many times the shift."""


def _validate_bar_join_slope(value: float) -> float:
    """Check ``bar_join_slope`` (1:N, N > 0) and return it as a float."""
    slope = float(value)
    if not math.isfinite(slope) or slope <= 0:
        raise ValueError("bar_join_slope must be positive: 1:N is the steepest sloping join.")
    return slope


def _resolve_bar_join_tolerance(value: float | str) -> tuple[float, bool]:
    """Split ``bar_join_tolerance`` into ``(straight tolerance mm, auto 1:6 join)``.

    A positive number is the lateral tolerance of the straight join only.
    ``"auto"`` is :data:`_AUTO_BAR_JOIN_TOLERANCE` plus the 1:6 sloping join
    of offset pieces (:func:`join_aligned_bar_paths`).
    """
    if isinstance(value, str):
        if value.strip().lower() == "auto":
            return _AUTO_BAR_JOIN_TOLERANCE, True
        raise ValueError("bar_join_tolerance must be a positive number or 'auto'.")
    tol = float(value)
    if not math.isfinite(tol) or tol <= 0:
        raise ValueError("bar_join_tolerance must be positive and bar_join_gap non-negative.")
    return tol, False


@dataclass
class WaffleRebarLayout:
    """Result of stages 1-4."""

    rib_width: float
    axes: list[Segment] = field(default_factory=list)
    """Rib centre-line segments after offsetting and collinear merging."""

    bars: list[Segment] = field(default_factory=list)
    """Continuous bars after cutting at beams and joining across them.

    A bar without a 1:6 jog is its straight line; a bar with one or more
    1:6 sloping joins is the chord from its first to its last vertex, and its
    drawn polyline is :attr:`bar_paths`."""

    bar_paths: list[tuple[Point, ...]] = field(default_factory=list)
    """Centre-line polyline of every bar of :attr:`bars`, in the same order.

    ``(bar.p0, bar.p1)`` for a straight bar; for a bar with 1:6 sloping joins
    the polyline runs along each straight run and through the diagonal
    connector between the facing ends of the joined pieces."""

    bar_pieces: list[list[Segment]] = field(default_factory=list)
    """The rib pieces each bar of :attr:`bars` was joined from, in order along the bar."""

    direction_families_deg: list[float] = field(default_factory=list)


@dataclass(frozen=True)
class AnchorageSettings:
    """End-anchorage settings for one layer of tension bars (ACI 318-19, SI).

    ``fy`` (400 MPa), ``fc`` (30 MPa), ``bar_diameter`` (14 mm) and ``cover``
    (40 mm) are the values the engineer passes in; the remaining factors are
    the ACI 318-19 Table 25.4.2.5 / 25.4.3.2 defaults for uncoated bars in
    normalweight concrete: ``psi_e = 1.0``, ``psi_g`` from :func:`grade_factor`
    of ``fy``, ``lambda = 1.0``, ``psi_r = 1.0`` (hooked bars spaced at least
    ``6 db`` apart, as in the ribs), ``psi_o = 1.25`` (the hook is not inside
    a column core).
    """

    fy: float = 400.0
    """Yield strength, MPa."""

    fc: float = 30.0
    """Specified cylinder strength, MPa."""

    bar_diameter: float = 14.0
    """Bar diameter, mm."""

    cover: float = 40.0
    """Setback of the 90-degree bend before the first obstacle line, mm."""

    top_bars: bool = False
    """``True`` for top bars (``psi_t = 1.3``), ``False`` for bottom bars."""

    mode: str = "auto"
    """``"auto"`` = extend straight ``ld`` and hook only when an obstacle line is
    met on the way; ``"hook_all"`` = hook every end (straight ``ld`` then a
    ``12 db`` hook when nothing is in the way)."""

    psi_e: float = 1.0
    psi_r: float = 1.0
    psi_o: float = 1.25
    lam: float = 1.0

    def __post_init__(self) -> None:
        if self.fy <= 0 or self.fc <= 0:
            raise ValueError("fy and fc must be positive.")
        if self.bar_diameter <= 0:
            raise ValueError("bar_diameter must be positive.")
        if self.cover < 0:
            raise ValueError("cover must not be negative.")
        if self.mode not in ("auto", "hook_all"):
            raise ValueError("mode must be 'auto' or 'hook_all'.")
        if self.psi_e <= 0 or self.psi_r <= 0 or self.psi_o <= 0 or self.lam <= 0:
            raise ValueError("psi_e, psi_r, psi_o and lam must be positive.")

    @property
    def psi_t(self) -> float:
        """Top-bar factor: 1.3 for top bars (over 300 mm of concrete below), else 1.0."""
        return 1.3 if self.top_bars else 1.0

    def development_length(self) -> float:
        """Straight tension development length ``ld`` of this bar (mm)."""
        return tension_development_length(
            self.fy,
            self.fc,
            self.bar_diameter,
            psi_t=self.psi_t,
            psi_e=self.psi_e,
            lam=self.lam,
        )

    def hooked_development_length(self) -> float:
        """Standard 90-degree hook development length ``ldh`` of this bar (mm)."""
        return hooked_development_length(
            self.fy,
            self.fc,
            self.bar_diameter,
            psi_e=self.psi_e,
            psi_r=self.psi_r,
            psi_o=self.psi_o,
            lam=self.lam,
        )

    @property
    def hook_tail(self) -> float:
        """Straight tail after the 90-degree bend: ``12 db`` (mm)."""
        return hook_tail_length(self.bar_diameter)

    def lap_splice_length(self, splice_class: str = "B") -> float:
        """Tension lap splice length of this bar (ACI 318-19 25.5.2.1), mm."""
        return lap_splice_length(
            self.fy,
            self.fc,
            self.bar_diameter,
            splice_class=splice_class,
            psi_t=self.psi_t,
            psi_e=self.psi_e,
            lam=self.lam,
        )


@dataclass(frozen=True)
class BarEnd:
    """How one end of a bar is anchored."""

    kind: str
    """``"straight"`` (``ld`` straight extension) or ``"hook"`` (90-degree hook)."""

    length: float = 0.0
    """Required anchorage length: ``ld`` (straight) or ``ldh`` (hook)."""


@dataclass(frozen=True)
class AnchoredBar:
    """A bar after end anchorage (stage 5)."""

    segment: Segment
    """The bar line, extended by its straight ends and up to the hook bends.

    A bar with a 1:6 sloping join is the chord from its first to its last
    vertex; its drawn centre line is :attr:`polyline`."""

    ends: tuple[BarEnd, BarEnd]
    """Anchorage at ``(p0, p1)`` of the original bar."""

    hooks: tuple[Segment, ...] = ()
    """90-degree hook legs (``12 db``) bent along the obstacle line at hooked ends."""

    path: tuple[Point, ...] | None = None
    """Centre-line polyline of the bar including any 1:6 sloping joins, from
    ``segment.p0`` to ``segment.p1``; ``None`` for a straight bar."""

    @property
    def polyline(self) -> tuple[Point, ...]:
        """Centre-line polyline of the bar: its path with the 1:6 joins, else its line."""
        return self.path if self.path is not None else (self.segment.p0, self.segment.p1)

    @property
    def lines(self) -> tuple[Segment, ...]:
        """All plan segments of the bar: the bar line followed by its hook legs."""
        return (self.segment, *self.hooks)


def hook_leg_lengths(bar: AnchoredBar) -> tuple[float, float]:
    """Total hook-leg length at the ``p0`` end and the ``p1`` end of *bar*, mm.

    A hook leg is bent from the bar end it starts at (``hook.p0`` equals that
    end); ``(0.0, 0.0)`` for a bar with straight ends.
    """
    start = end = 0.0
    for hook in bar.hooks:
        if _dist(hook.p0, bar.segment.p0) <= _HOOK_MATCH_TOL:
            start += hook.length
        elif _dist(hook.p0, bar.segment.p1) <= _HOOK_MATCH_TOL:
            end += hook.length
    return start, end


# ═══════════════════════════════════════════════════════════════════════════
# Small vector helpers
# ═══════════════════════════════════════════════════════════════════════════

def _dist(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _point_on_frame(e: Point, n: Point, c: float, s: float) -> Point:
    return (e[0] * s + n[0] * c, e[1] * s + n[1] * c)


def _world_segment(e: Point, n: Point, c: float, s0: float, s1: float) -> Segment:
    return Segment(_point_on_frame(e, n, c, s0), _point_on_frame(e, n, c, s1))


def _frame(theta_deg: float) -> tuple[Point, Point]:
    rad = math.radians(theta_deg)
    e = (math.cos(rad), math.sin(rad))
    return e, (-e[1], e[0])


def _polyline_length(points: Sequence[Point]) -> float:
    """Developed length of the polyline *points*, mm."""
    return sum(_dist(a, b) for a, b in zip(points, points[1:]))


def _polyline_point(points: Sequence[Point], s: float) -> Point:
    """Point at arclength *s* along the polyline *points* (clamped to its ends)."""
    if s <= 0.0:
        return points[0]
    travelled = 0.0
    for a, b in zip(points, points[1:]):
        step = _dist(a, b)
        if step <= _EPS:
            continue
        if travelled + step >= s - _EPS:
            t = (s - travelled) / step
            t = min(max(t, 0.0), 1.0)
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        travelled += step
    return points[-1]


def _polyline_slice(points: Sequence[Point], s0: float, s1: float) -> list[Point]:
    """Vertices of the polyline between arclength *s0* and *s1* (both included)."""
    if s1 < s0:
        s0, s1 = s1, s0
    result = [_polyline_point(points, s0)]
    travelled = 0.0
    for a, b in zip(points, points[1:]):
        step = _dist(a, b)
        if step <= _EPS:
            continue
        travelled += step
        if s0 + _EPS < travelled < s1 - _EPS:
            result.append(b)
    result.append(_polyline_point(points, s1))
    return result


def _polyline_project(points: Sequence[Point], point: Point) -> float:
    """Arclength of the point of the polyline *points* closest to *point*."""
    best_s = 0.0
    best_d = math.inf
    travelled = 0.0
    for a, b in zip(points, points[1:]):
        step = _dist(a, b)
        if step <= _EPS:
            continue
        ux = (b[0] - a[0]) / step
        uy = (b[1] - a[1]) / step
        t = (point[0] - a[0]) * ux + (point[1] - a[1]) * uy
        t = min(max(t, 0.0), step)
        d = math.hypot(a[0] + ux * t - point[0], a[1] + uy * t - point[1])
        if d < best_d - _EPS:
            best_d = d
            best_s = travelled + t
        travelled += step
    return best_s


# ═══════════════════════════════════════════════════════════════════════════
# Direction clustering
# ═══════════════════════════════════════════════════════════════════════════

def _mean_angle_deg(angles: Sequence[float], weights: Sequence[float]) -> float:
    """Length-weighted circular mean of undirected angles (mod 180°)."""
    sx = sum(w * math.sin(math.radians(2.0 * a)) for a, w in zip(angles, weights))
    cx = sum(w * math.cos(math.radians(2.0 * a)) for a, w in zip(angles, weights))
    if abs(sx) < _EPS and abs(cx) < _EPS:
        return angles[0] % 180.0
    return (0.5 * math.degrees(math.atan2(sx, cx))) % 180.0


def direction_families(
    samples: Sequence[tuple[float, float]],
    tolerance_deg: float,
) -> list[tuple[float, list[int]]]:
    """Group undirected directions (angle mod 180°) into parallel families.

    *samples* is a sequence of ``(angle_deg, weight)``.  Returns a list of
    ``(mean_angle_deg, indices)``; directions whose angle differs by at most
    *tolerance_deg* are in the same family.  The wrap-around at 0°/180° is
    handled by cutting the circular order at its largest gap.
    """
    if not samples:
        return []
    count = len(samples)
    order = sorted(range(count), key=lambda i: samples[i][0] % 180.0)

    best_gap = -1.0
    cut = 0
    for k in range(count):
        a0 = samples[order[k]][0] % 180.0
        a1 = samples[order[(k + 1) % count]][0] % 180.0
        if k == count - 1:
            a1 += 180.0
        gap = a1 - a0
        if gap > best_gap:
            best_gap = gap
            cut = k

    rotated = order[cut + 1:] + order[:cut + 1]
    unwrapped: list[tuple[float, int]] = []
    prev: float | None = None
    for idx in rotated:
        angle = samples[idx][0] % 180.0
        if prev is not None and angle < prev:
            angle += 180.0
        unwrapped.append((angle, idx))
        prev = angle

    groups: list[list[tuple[float, int]]] = []
    current: list[tuple[float, int]] = []
    for item in unwrapped:
        if current and item[0] - current[-1][0] > tolerance_deg:
            groups.append(current)
            current = []
        current.append(item)
    if current:
        groups.append(current)

    result: list[tuple[float, list[int]]] = []
    for group in groups:
        indices = [idx for _, idx in group]
        angles = [samples[idx][0] % 180.0 for idx in indices]
        weights = [samples[idx][1] for idx in indices]
        result.append((_mean_angle_deg(angles, weights), indices))
    return result


# ═══════════════════════════════════════════════════════════════════════════
# Interval / linear helpers
# ═══════════════════════════════════════════════════════════════════════════

def merge_intervals(
    intervals: Sequence[tuple[float, float]],
    gap_tolerance: float,
) -> list[tuple[float, float]]:
    """Union of 1-D intervals, bridging gaps up to *gap_tolerance*."""
    if not intervals:
        return []
    ordered = sorted((min(a, b), max(a, b)) for a, b in intervals)
    merged: list[list[float]] = [[ordered[0][0], ordered[0][1]]]
    for s0, s1 in ordered[1:]:
        if s0 <= merged[-1][1] + gap_tolerance:
            merged[-1][1] = max(merged[-1][1], s1)
        else:
            merged.append([s0, s1])
    return [(a, b) for a, b in merged]


def intersect_intervals(
    a: Sequence[tuple[float, float]],
    b: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Pairwise intersection of two sorted, disjoint interval lists."""
    out: list[tuple[float, float]] = []
    i = j = 0
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if hi > lo:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def _subtract_intervals(
    intervals: Sequence[tuple[float, float]],
    cuts: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Remove every *cuts* interval from *intervals*."""
    if not intervals or not cuts:
        return [(min(a, b), max(a, b)) for a, b in intervals]
    merged_cuts = merge_intervals(cuts, 0.0)
    result: list[tuple[float, float]] = []
    for s0, s1 in intervals:
        pieces: list[tuple[float, float]] = [(min(s0, s1), max(s0, s1))]
        for u, v in merged_cuts:
            next_pieces: list[tuple[float, float]] = []
            for a, b in pieces:
                if v <= a or u >= b:
                    next_pieces.append((a, b))
                    continue
                if u > a:
                    next_pieces.append((a, min(u, b)))
                if v < b:
                    next_pieces.append((max(v, a), b))
            pieces = next_pieces
        result.extend(pieces)
    return result


def _linear_interval(a: float, b: float, lo: float, hi: float) -> tuple[float, float] | None:
    """Solve ``lo <= a + b*s <= hi`` for *s* (``None`` when impossible)."""
    if abs(b) < 1e-12:
        return (float("-inf"), float("inf")) if lo <= a <= hi else None
    t1 = (lo - a) / b
    t2 = (hi - a) / b
    return (t1, t2) if t1 <= t2 else (t2, t1)


# ═══════════════════════════════════════════════════════════════════════════
# Stage 1-2: forms -> rib width and rib axis lines
# ═══════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class _FormEdge:
    a: Point
    b: Point
    angle: float
    length: float
    center: Point


def _form_edges(forms: Sequence[FormRect]) -> list[_FormEdge]:
    edges: list[_FormEdge] = []
    for form in forms:
        center = form.center
        for a, b in form.edges():
            length = _dist(a, b)
            if length <= _EPS:
                continue
            edges.append(
                _FormEdge(
                    a=a,
                    b=b,
                    angle=math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0,
                    length=length,
                    center=center,
                )
            )
    return edges


def infer_rib_width(
    forms: Sequence[FormRect],
    options: WaffleOptions | None = None,
) -> float:
    """Infer the rib width from the gaps between consecutive form edges.

    Two neighbouring forms on the same rib line are separated by exactly the
    rib width ``w``, so the gaps between the form edges lying on one line are
    ``w``.  Measuring along the lines (instead of the distance between the
    edge lines of the whole drawing) keeps separate panels whose grids are
    out of step from feeding false gaps into the estimate.
    Raises ``ValueError`` when no regular gap can be found (pass ``rib_width``).
    """
    opts = options or WaffleOptions()
    form_list = list(forms)
    if not form_list:
        raise ValueError("No waffle forms were supplied.")
    edges = _form_edges(form_list)
    families = direction_families(
        [(edge.angle, edge.length) for edge in edges],
        opts.angle_tolerance_deg,
    )
    typical = statistics.median(min(form.width_height()) for form in form_list)
    small_limit = 0.5 * typical

    candidates: list[float] = []
    for theta, indices in families:
        e, n = _frame(theta)
        on_line: list[tuple[float, float, float]] = []
        for i in indices:
            edge = edges[i]
            c_edge = 0.5 * (_dot(edge.a, n) + _dot(edge.b, n))
            sa, sb = _dot(edge.a, e), _dot(edge.b, e)
            on_line.append((c_edge, min(sa, sb), max(sa, sb)))
        on_line.sort(key=lambda item: item[0])

        # single-linkage clusters of edges that share one line
        line_clusters: list[list[tuple[float, float, float]]] = []
        for item in on_line:
            if line_clusters and item[0] - line_clusters[-1][-1][0] <= opts.line_tolerance:
                line_clusters[-1].append(item)
            else:
                line_clusters.append([item])

        for cluster in line_clusters:
            merged = merge_intervals([(s0, s1) for _, s0, s1 in cluster], 0.0)
            for (_, b0), (a1, _) in zip(merged, merged[1:]):
                gap = a1 - b0
                if opts.line_tolerance < gap < small_limit:
                    candidates.append(gap)

    if not candidates:
        raise ValueError(
            "Could not infer the rib width from the form layout; pass rib_width explicitly."
        )
    return float(statistics.median(candidates))


def _axis_candidates(
    edges: Sequence[_FormEdge],
    member_indices: Sequence[int],
    theta: float,
    rib_width: float,
) -> list[tuple[float, float, float]]:
    """Offset each form edge outward by ``rib_width / 2``.

    The offset is a square-miter offset of the whole form: the edge is moved
    perpendicularly by ``rib_width / 2`` and extended by ``rib_width / 2`` at
    both ends, so offset cells of neighbouring forms meet on the same rib axis.
    Returns ``(c_axis, s0, s1)`` tuples in the family frame.
    """
    e, n = _frame(theta)
    half = rib_width / 2.0
    out: list[tuple[float, float, float]] = []
    for i in member_indices:
        edge = edges[i]
        sa = _dot(edge.a, e)
        sb = _dot(edge.b, e)
        c_edge = 0.5 * (_dot(edge.a, n) + _dot(edge.b, n))
        c_center = _dot(edge.center, n)
        outward = 1.0 if c_edge >= c_center else -1.0
        c_axis = c_edge + outward * half
        s0, s1 = (sa, sb) if sa <= sb else (sb, sa)
        out.append((c_axis, s0 - half, s1 + half))
    return out


def extract_rib_axes(
    forms: Sequence[FormRect],
    beams: Sequence[Beam] = (),
    options: WaffleOptions | None = None,
) -> WaffleRebarLayout:
    """Stages 1-4: form outlines + beam bands -> rib axes and continuous bars."""
    opts = options or WaffleOptions()
    form_list = list(forms)
    beam_list = list(beams)
    if not form_list:
        raise ValueError("No waffle forms were supplied.")
    if opts.line_tolerance <= 0 or opts.angle_tolerance_deg <= 0:
        raise ValueError("angle_tolerance_deg and line_tolerance must be positive.")

    if opts.rib_width is None:
        rib_width = infer_rib_width(form_list, opts)
    else:
        rib_width = float(opts.rib_width)
        if rib_width <= 0:
            raise ValueError("rib_width must be positive.")

    end_gap_tol = (
        float(opts.end_gap_tolerance) if opts.end_gap_tolerance is not None else rib_width
    )
    if end_gap_tol < 0:
        raise ValueError("end_gap_tolerance must not be negative.")
    if opts.bar_join_gap < 0:
        raise ValueError("bar_join_gap must not be negative.")
    _resolve_bar_join_tolerance(opts.bar_join_tolerance)
    _validate_bar_join_slope(opts.bar_join_slope)

    edges = _form_edges(form_list)
    families = direction_families(
        [(edge.angle, edge.length) for edge in edges],
        opts.angle_tolerance_deg,
    )

    axes: list[Segment] = []
    pieces: list[Segment] = []
    for theta, indices in families:
        e, n = _frame(theta)
        candidates = _axis_candidates(edges, indices, theta, rib_width)

        # group axis candidates that land on the same rib centre-line
        candidates.sort(key=lambda item: item[0])
        line_groups: list[list[tuple[float, float, float]]] = []
        for cand in candidates:
            if line_groups:
                group_c = sum(item[0] for item in line_groups[-1]) / len(line_groups[-1])
                if abs(cand[0] - group_c) <= opts.line_tolerance:
                    line_groups[-1].append(cand)
                    continue
            line_groups.append([cand])

        for group in line_groups:
            c_line = sum(item[0] for item in group) / len(group)
            merged = merge_intervals([(s0, s1) for _, s0, s1 in group], end_gap_tol)
            merged = [
                (s0, s1) for s0, s1 in merged if s1 - s0 > opts.min_segment_length
            ]
            if not merged:
                continue
            for s0, s1 in merged:
                axes.append(_world_segment(e, n, c_line, s0, s1))

            # stage 3: cut the line at the beam bands that cross it
            cut = _cut_by_beams(e, n, c_line, merged, beam_list, opts.min_segment_length)
            for s0, s1 in cut:
                pieces.append(_world_segment(e, n, c_line, s0, s1))

    # stage 4: join bar pieces that continue each other (same direction, lateral
    # offset within the tolerance, longitudinal gap within the limit; with the
    # auto tolerance also across a 1:6 sloping connector)
    joined_bars = join_aligned_bar_paths(pieces, opts, beam_list)
    return WaffleRebarLayout(
        rib_width=rib_width,
        axes=axes,
        bars=[segment for segment, _, _ in joined_bars],
        bar_paths=[path for _, path, _ in joined_bars],
        bar_pieces=[member_pieces for _, _, member_pieces in joined_bars],
        direction_families_deg=[theta for theta, _ in families],
    )


def extract_between_rib_bars(
    forms: Sequence[FormRect],
    beams: Sequence[Beam] = (),
    options: WaffleOptions | None = None,
    *,
    count: int = 1,
    rib_width: float | None = None,
    with_paths: bool = False,
) -> tuple[list[Segment], list[list[Segment]]] | tuple[
    list[Segment], list[tuple[Point, ...]], list[list[Segment]]
]:
    """Stages 1-4 for the small top-layer bars placed between two ribs.

    Every row of forms between two neighbouring ribs gets *count* bar lines
    along its centre, dividing the rib-to-rib strip into ``count + 1`` equal
    strips: ``count = 1`` (the default) is the line through the form centres,
    midway between the two ribs; ``count = 2`` sits at one and two thirds of
    the strip.  Each line spans the form row (extended by half a rib, like the
    rib axes), is cut at the beam bands and joined across beams exactly like
    the rib bars.  Returns ``(bars, bar_pieces)`` as :func:`extract_rib_axes`
    does; ``count = 0`` gives no bars.  With ``with_paths=True`` the bar
    centre-line polylines are returned too, as in
    :attr:`WaffleRebarLayout.bar_paths`: ``(bars, bar_paths, bar_pieces)``.
    """
    opts = options or WaffleOptions()
    form_list = list(forms)
    if not form_list:
        raise ValueError("No waffle forms were supplied.")
    if count < 0:
        raise ValueError("count must not be negative.")
    if opts.line_tolerance <= 0 or opts.angle_tolerance_deg <= 0:
        raise ValueError("angle_tolerance_deg and line_tolerance must be positive.")
    if opts.bar_join_gap < 0:
        raise ValueError("bar_join_gap must not be negative.")
    _resolve_bar_join_tolerance(opts.bar_join_tolerance)
    _validate_bar_join_slope(opts.bar_join_slope)
    if count == 0:
        return ([], [], []) if with_paths else ([], [])
    if rib_width is None:
        rib_width = infer_rib_width(form_list, opts)
    else:
        rib_width = float(rib_width)
        if rib_width <= 0:
            raise ValueError("rib_width must be positive.")
    end_gap_tol = (
        float(opts.end_gap_tolerance) if opts.end_gap_tolerance is not None else rib_width
    )
    if end_gap_tol < 0:
        raise ValueError("end_gap_tolerance must not be negative.")

    edges = _form_edges(form_list)
    families = direction_families(
        [(edge.angle, edge.length) for edge in edges],
        opts.angle_tolerance_deg,
    )
    beam_list = list(beams)
    half = rib_width / 2.0
    pieces: list[Segment] = []
    for theta, _ in families:
        e, n = _frame(theta)
        # one centre-line candidate per form, split into `count` lines across
        # the rib-to-rib strip (the form thickness across the line + rib width)
        candidates: list[tuple[float, float, float]] = []
        for form in form_list:
            s_values = [_dot(corner, e) for corner in form.corners]
            n_values = [_dot(corner, n) for corner in form.corners]
            pitch = (max(n_values) - min(n_values)) + rib_width
            c_center = 0.5 * (min(n_values) + max(n_values))
            for k in range(1, count + 1):
                c = c_center + (k - (count + 1) / 2.0) * pitch / (count + 1)
                candidates.append((c, min(s_values) - half, max(s_values) + half))

        # group the candidates that land on the same line and merge the forms
        # of each row into one interval
        candidates.sort(key=lambda item: item[0])
        line_groups: list[list[tuple[float, float, float]]] = []
        for cand in candidates:
            if line_groups:
                group_c = sum(item[0] for item in line_groups[-1]) / len(line_groups[-1])
                if abs(cand[0] - group_c) <= opts.line_tolerance:
                    line_groups[-1].append(cand)
                    continue
            line_groups.append([cand])
        for group in line_groups:
            c_line = sum(item[0] for item in group) / len(group)
            merged = merge_intervals([(s0, s1) for _, s0, s1 in group], end_gap_tol)
            merged = [
                (s0, s1) for s0, s1 in merged if s1 - s0 > opts.min_segment_length
            ]
            if not merged:
                continue
            cut = _cut_by_beams(e, n, c_line, merged, beam_list, opts.min_segment_length)
            for s0, s1 in cut:
                pieces.append(_world_segment(e, n, c_line, s0, s1))

    joined_bars = join_aligned_bar_paths(pieces, opts, beam_list)
    bars = [segment for segment, _, _ in joined_bars]
    paths = [path for _, path, _ in joined_bars]
    member_lists = [member_pieces for _, _, member_pieces in joined_bars]
    if with_paths:
        return bars, paths, member_lists
    return bars, member_lists


def _cut_by_beams(
    e: Point,
    n: Point,
    c_line: float,
    merged: Sequence[tuple[float, float]],
    beams: Sequence[Beam],
    min_length: float,
) -> list[tuple[float, float]]:
    """Stage 3: cut the line ``c_line`` of the family frame at the beam bands.

    Beam lines are trimmed at the form edges in the drawing, so each band is
    extended half its width past both ends to cover the joint with the beam it
    meets.  Intervals shorter than *min_length* are dropped.
    """
    line_point = (n[0] * c_line, n[1] * c_line)
    beam_intervals: list[tuple[float, float]] = []
    for beam in beams:
        interval = _beam_band_interval(
            beam, line_point, e, end_extension=beam.width / 2.0
        )
        if interval is not None:
            beam_intervals.append(interval)
    cut = _subtract_intervals(merged, beam_intervals)
    return [(s0, s1) for s0, s1 in cut if s1 - s0 > min_length]


# ═══════════════════════════════════════════════════════════════════════════
# Stage 3-4: beam band cutting and joining across beams
# ═══════════════════════════════════════════════════════════════════════════

def point_in_beam_band(
    beam: Beam,
    point: Point,
    end_extension: float = 0.0,
) -> bool:
    """True when *point* lies inside the beam band (optionally extended at both ends)."""
    length = beam.length
    bx = (beam.p1[0] - beam.p0[0]) / length
    by = (beam.p1[1] - beam.p0[1]) / length
    dx = point[0] - beam.p0[0]
    dy = point[1] - beam.p0[1]
    along = dx * bx + dy * by
    across = -dx * by + dy * bx
    return -end_extension <= along <= length + end_extension and abs(across) <= beam.width / 2.0


def _beam_band_interval(
    beam: Beam,
    line_point: Point,
    line_dir: Point,
    end_extension: float = 0.0,
) -> tuple[float, float] | None:
    """Interval of ``s`` where ``line_point + s*line_dir`` lies inside the beam band."""
    length = beam.length
    bx = (beam.p1[0] - beam.p0[0]) / length
    by = (beam.p1[1] - beam.p0[1]) / length
    mx, my = -by, bx
    dx = line_point[0] - beam.p0[0]
    dy = line_point[1] - beam.p0[1]

    along = _linear_interval(
        dx * bx + dy * by,
        _dot(line_dir, (bx, by)),
        -end_extension,
        length + end_extension,
    )
    if along is None:
        return None
    half = beam.width / 2.0
    across = _linear_interval(dx * mx + dy * my, _dot(line_dir, (mx, my)), -half, half)
    if across is None:
        return None
    lo = max(along[0], across[0])
    hi = min(along[1], across[1])
    if hi - lo <= _EPS:
        return None
    return lo, hi


def _gap_bridged_by_beam(
    beams: Sequence[Beam],
    line_point: Point,
    line_dir: Point,
    gap_lo: float,
    gap_hi: float,
) -> bool:
    """True when a beam band crossing *line_dir* fills the gap ``[gap_lo, gap_hi]``.

    The beam must cross the line (not run along it), its band must lie inside
    the gap, and the gap must not reach more than the beam width past either
    face: the pieces then stop in the strip between the form row and the beam
    face, which is still the same rib continued across the beam.  A much
    wider gap is an opening and is never bridged.
    """
    for beam in beams:
        length = beam.length
        if length <= _EPS:
            continue
        bx = (beam.p1[0] - beam.p0[0]) / length
        by = (beam.p1[1] - beam.p0[1]) / length
        if abs(_dot(line_dir, (-by, bx))) < _CROSSING_DOT:
            continue
        interval = _beam_band_interval(beam, line_point, line_dir, end_extension=beam.width / 2.0)
        if interval is None:
            continue
        u, v = interval
        if u < gap_lo - 1.0 or v > gap_hi + 1.0:
            continue
        if u - gap_lo <= beam.width + 1.0 and gap_hi - v <= beam.width + 1.0:
            return True
    return False


def join_aligned_segments(
    segments: Sequence[Segment],
    options: WaffleOptions | None = None,
    beams: Sequence[Beam] = (),
) -> list[Segment]:
    """Join bar pieces that continue each other into continuous bars.

    Two pieces belong to the same bar when their directions agree, the
    lateral distance between their lines is at most ``bar_join_tolerance``
    and the longitudinal gap between their ends is at most ``bar_join_gap``
    (negative = overlap).  The pieces are processed from one end to the other
    and each one is attached to the nearest open bar end that qualifies, so a
    beam band in between or a slightly shifted panel does not break the bar.
    A wider gap is still bridged when it is a beam crossing the line with the
    pieces stopping in the strip beside its faces (the rib runs into the beam
    from both sides); otherwise gaps are not filled across openings: a stair
    or lift shaft larger than the gap limit leaves the pieces separate.

    With ``bar_join_tolerance="auto"`` (the default) pieces shifted sideways
    by more than the 30 mm straight tolerance are also joined when the gap
    between their facing ends is at least 6 times the shift: the facing ends
    are connected by a 1:6 (or flatter) sloping diagonal.  The returned
    segment of such a bar is the chord from its first to its last end; its
    drawn polyline is :func:`join_aligned_bar_paths`.
    """
    return [segment for segment, _, _ in join_aligned_bar_paths(segments, options, beams)]


def join_aligned_bars(
    segments: Sequence[Segment],
    options: WaffleOptions | None = None,
    beams: Sequence[Beam] = (),
) -> list[tuple[Segment, list[Segment]]]:
    """Like :func:`join_aligned_segments` but keeps the pieces of every bar.

    Returns ``(bar, pieces)`` pairs; *pieces* are the input segments that were
    joined into *bar*, in order along it.  Their ends are the beam faces of
    each span, which the lap-splice stage uses to place the splices.
    """
    return [
        (segment, pieces)
        for segment, _, pieces in join_aligned_bar_paths(segments, options, beams)
    ]


@dataclass
class _JoinRun:
    """One straight run of a bar being joined: its s range, lateral line and pieces."""

    s0: float
    s1: float
    c: float
    c_sum: float
    weight: float
    members: list[Segment] = field(default_factory=list)

    def add(self, s0: float, s1: float, c: float, seg: Segment) -> None:
        """Attach a piece continuing this run on the same line (within tolerance)."""
        weight = max(s1 - s0, 0.0)
        self.members.append(seg)
        self.c_sum += c * weight
        self.weight += weight
        if self.weight > 0:
            self.c = self.c_sum / self.weight
        self.s0 = min(self.s0, s0)
        self.s1 = max(self.s1, s1)


class _BeamBridgeIndex:
    """The beams crossing one direction family, indexed for the bridged-gap test.

    The beam-band interval on a bar line is recomputed from the precomputed
    beam direction and a spatial grid of beam bands in the family frame
    ``(s along e, c along n)``, so a join query only looks at the few beams
    near the gap instead of every beam of the drawing.
    """

    cell = 2000.0
    """Grid cell size of the index, mm."""

    def __init__(self, beams: Sequence[Beam], e: Point, n: Point) -> None:
        self.e = e
        self.n = n
        self.records: list[tuple[float, ...]] = []
        self.cells: dict[tuple[int, int], list[int]] = {}
        self.max_width = 0.0
        cell = self.cell
        for beam in beams:
            length = beam.length
            if length <= _EPS:
                continue
            bx = (beam.p1[0] - beam.p0[0]) / length
            by = (beam.p1[1] - beam.p0[1]) / length
            mx, my = -by, bx
            across_rate = e[0] * mx + e[1] * my
            if abs(across_rate) < _CROSSING_DOT:
                continue
            half = beam.width / 2.0
            along_hi = length + half
            idx = len(self.records)
            self.records.append(
                (
                    beam.p0[0],
                    beam.p0[1],
                    bx,
                    by,
                    mx,
                    my,
                    half,
                    along_hi,
                    e[0] * bx + e[1] * by,
                    across_rate,
                    beam.width,
                )
            )
            if beam.width > self.max_width:
                self.max_width = beam.width
            s_vals: list[float] = []
            c_vals: list[float] = []
            for lalong in (-half, along_hi):
                for lacross in (-half, half):
                    x = beam.p0[0] + bx * lalong + mx * lacross
                    y = beam.p0[1] + by * lalong + my * lacross
                    s_vals.append(x * e[0] + y * e[1])
                    c_vals.append(x * n[0] + y * n[1])
            for cs in range(math.floor(min(c_vals) / cell), math.floor(max(c_vals) / cell) + 1):
                for ss in range(
                    math.floor(min(s_vals) / cell), math.floor(max(s_vals) / cell) + 1
                ):
                    self.cells.setdefault((cs, ss), []).append(idx)

    def max_bridged_gap(self) -> float:
        """Largest gap (mm) a crossing beam here can fill under the test rules."""
        if not self.records:
            return 0.0
        # gap = (u - gap_lo) + (v - u) + (gap_hi - v)
        #     <= (w + 1) + w / |sin| + (w + 1), with |sin| >= _CROSSING_DOT
        return 2.0 * self.max_width + 2.0 + self.max_width / _CROSSING_DOT

    def bridges(self, c: float, gap_lo: float, gap_hi: float) -> bool:
        """True when a crossing beam fills the gap ``[gap_lo, gap_hi]`` on line *c*."""
        if not self.records:
            return False
        if gap_hi - gap_lo > self.max_bridged_gap() + 2.0:
            return False
        cell = self.cell
        cs = math.floor(c / cell)
        s_first = math.floor((gap_lo - 1.0) / cell)
        s_last = math.floor((gap_hi + 1.0) / cell)
        nx = self.n[0]
        ny = self.n[1]
        seen: set[int] = set()
        for ss in range(s_first, s_last + 1):
            for idx in self.cells.get((cs, ss), ()):
                if idx in seen:
                    continue
                seen.add(idx)
                (
                    px,
                    py,
                    bx,
                    by,
                    mx,
                    my,
                    half,
                    along_hi,
                    along_rate,
                    across_rate,
                    width,
                ) = self.records[idx]
                dx = nx * c - px
                dy = ny * c - py
                a = dx * bx + dy * by
                if abs(along_rate) < 1e-12:
                    if a < -half or a > along_hi:
                        continue
                    lo, hi = -math.inf, math.inf
                else:
                    t1 = (-half - a) / along_rate
                    t2 = (along_hi - a) / along_rate
                    lo, hi = (t1, t2) if t1 <= t2 else (t2, t1)
                x = dx * mx + dy * my
                t1 = (-half - x) / across_rate
                t2 = (half - x) / across_rate
                clo, chi = (t1, t2) if t1 <= t2 else (t2, t1)
                if clo > lo:
                    lo = clo
                if chi < hi:
                    hi = chi
                if hi - lo <= _EPS:
                    continue
                if lo < gap_lo - 1.0 or hi > gap_hi + 1.0:
                    continue
                if lo - gap_lo <= width + 1.0 and gap_hi - hi <= width + 1.0:
                    return True
        return False


def join_aligned_bar_paths(
    segments: Sequence[Segment],
    options: WaffleOptions | None = None,
    beams: Sequence[Beam] = (),
) -> list[tuple[Segment, tuple[Point, ...], list[Segment]]]:
    """Join bar pieces and keep each bar's centre-line polyline.

    Returns ``(bar, path, pieces)`` triples.  A bar whose pieces all lie on
    one line has ``path == (bar.p0, bar.p1)``, the straight bar of
    :func:`join_aligned_bars`.

    With the ``"auto"`` join tolerance, a piece shifted sideways by more than
    the straight tolerance is joined to the end of the bar when the gap
    between the facing ends is at least :attr:`WaffleOptions.bar_join_slope`
    times the shift (slope 1:N or flatter, default 1:6): the new piece starts
    a new straight run of the bar and the diagonal between the two facing ends
    is part of the path (the bar keeps running straight along each piece's own
    line).  The shift has to be bridged like a straight join: the gap is at
    most ``bar_join_gap`` or a beam fills the gap, so a real opening still
    leaves the pieces apart.
    """
    opts = options or WaffleOptions()
    if not segments:
        return []
    tol, auto = _resolve_bar_join_tolerance(opts.bar_join_tolerance)
    slope = _validate_bar_join_slope(opts.bar_join_slope)
    max_gap = opts.bar_join_gap
    beam_list = list(beams)
    # lateral bucket size of the open bar ends, mm
    lat_cell = 500.0

    result: list[tuple[Segment, tuple[Point, ...], list[Segment]]] = []
    families = direction_families(
        [(seg.angle_deg, seg.length) for seg in segments],
        opts.angle_tolerance_deg,
    )
    for theta, indices in families:
        e, n = _frame(theta)
        items: list[tuple[float, float, float, Segment]] = []
        for i in indices:
            seg = segments[i]
            sa, sb = _dot(seg.p0, e), _dot(seg.p1, e)
            ca, cb = _dot(seg.p0, n), _dot(seg.p1, n)
            c = 0.5 * (ca + cb)
            if sa <= sb:
                items.append((sa, sb, c, seg))
            else:
                items.append((sb, sa, c, seg))
        items.sort(key=lambda item: item[0])

        bridge = _BeamBridgeIndex(beam_list, e, n)
        # the widest lateral distance an attachable bar end can have: a
        # straight join is within tol; a sloping join has gap >= slope * offset
        # and the gap is at most the gap limit or what a beam can bridge
        reach = tol
        if auto:
            gap_limit = max(max_gap, bridge.max_bridged_gap())
            reach = max(reach, gap_limit / slope)

        # every bar of this family is a sequence of straight runs; a run holds
        # the pieces joined on one line, a new run starts at a sloping join
        bars: list[list[_JoinRun]] = []
        # open bar ends bucketed by the lateral line of their last run
        buckets: dict[int, set[int]] = {}

        def bucket_of(value: float) -> int:
            return math.floor(value / lat_cell)

        for s0, s1, c, seg in items:
            best: int | None = None
            best_auto = False
            best_key = (math.inf, math.inf)
            candidates: list[int] = []
            for bucket_key in range(bucket_of(c - reach), bucket_of(c + reach) + 1):
                bucket = buckets.get(bucket_key)
                if bucket:
                    candidates.extend(bucket)
            candidates.sort()
            for idx in candidates:
                runs = bars[idx]
                first = runs[0]
                last = runs[-1]
                if s1 < first.s0:
                    continue
                gap = s0 - last.s1
                # attach to the nearest qualifying bar end, and on a tie to the
                # laterally closest one: a piece aligned with a bar end must win
                # over a neighbour a sloped join could also reach.  The gap is
                # rounded to a micron so floating-point noise in the projection
                # does not break the tie before the lateral distance is seen.
                nearest = min(abs(gap), abs(s0 - first.s0))
                offset = abs(c - last.c)
                key = (round(nearest, 3), offset)
                if key >= best_key:
                    continue
                if offset <= tol:
                    if gap > max_gap and not bridge.bridges(c, last.s1, s0):
                        continue
                    best_key = key
                    best = idx
                    best_auto = False
                    continue
                if not auto or gap <= _EPS:
                    continue
                if offset > gap / slope + _EPS:
                    continue
                if gap > max_gap and not bridge.bridges(c, last.s1, s0):
                    continue
                best_key = key
                best = idx
                best_auto = True
            if best is None:
                weight = max(s1 - s0, 0.0)
                idx = len(bars)
                bars.append([_JoinRun(s0, s1, c, c * weight, weight, [seg])])
                buckets.setdefault(bucket_of(c), set()).add(idx)
                continue
            runs = bars[best]
            old_c = runs[-1].c
            weight = max(s1 - s0, 0.0)
            if best_auto:
                runs.append(_JoinRun(s0, s1, c, c * weight, weight, [seg]))
            else:
                runs[-1].add(s0, s1, c, seg)
            new_c = runs[-1].c
            old_key, new_key = bucket_of(old_c), bucket_of(new_c)
            if old_key != new_key:
                buckets[old_key].discard(best)
                buckets.setdefault(new_key, set()).add(best)

        for runs in bars:
            points: list[Point] = []
            pieces: list[Segment] = []
            for run in runs:
                for point in (
                    _point_on_frame(e, n, run.c, run.s0),
                    _point_on_frame(e, n, run.c, run.s1),
                ):
                    if not points or _dist(points[-1], point) > _EPS:
                        points.append(point)
                pieces.extend(run.members)
            if len(points) < 2:
                continue
            result.append((Segment(points[0], points[-1]), tuple(points), pieces))
    return result


# ═══════════════════════════════════════════════════════════════════════════
# Stage 5: end anchorage
# ═══════════════════════════════════════════════════════════════════════════

def _first_obstacle(
    obstacles: Sequence[Segment],
    origin: Point,
    direction: Point,
    reach: float,
) -> tuple[float, Segment, Point] | None:
    """First obstacle line the ray ``origin + t * direction`` meets up to *reach*.

    Returns ``(t, obstacle, hit)``: the distance *t* along the ray (0 when the
    end already lies on the line, never negative), the obstacle line and the
    meeting point.  Lines the ray runs along rather than across (within
    ``_CROSSING_DOT`` of parallel) are ignored, as are lines behind the end
    and lines farther than *reach*.
    """
    best: tuple[float, Segment, Point] | None = None
    dx, dy = direction
    for seg in obstacles:
        length = seg.length
        if length <= _EPS:
            continue
        sx = (seg.p1[0] - seg.p0[0]) / length
        sy = (seg.p1[1] - seg.p0[1]) / length
        denom = dx * sy - dy * sx  # sin of the angle between ray and line
        if abs(denom) < _CROSSING_DOT:
            continue
        qx, qy = seg.p0[0] - origin[0], seg.p0[1] - origin[1]
        t = (qx * sy - qy * sx) / denom
        if t < -_EPS or t > reach + _EPS:
            continue
        if best is not None and t > best[0] + _EPS:
            continue
        w = (qx * dy - qy * dx) / denom  # position on the line, 0..length
        if w < -_EPS or w > length + _EPS:
            continue
        t = max(t, 0.0)
        hit = (origin[0] + dx * t, origin[1] + dy * t)
        best = (t, seg, hit)
    return best


def _hook_leg_direction(obstacle: Segment, hit: Point, bar_dir: Point) -> Point:
    """Unit direction of the 90-degree hook leg at *hit*, along *obstacle*.

    The leg follows the obstacle line the bar met.  The side with more of the
    line left from the meeting point is taken so the hook stays inside it;
    on a tie the left side of the bar direction is taken.
    """
    length = obstacle.length
    left = (-bar_dir[1], bar_dir[0])
    if length <= _EPS:
        return left
    dx = (obstacle.p1[0] - obstacle.p0[0]) / length
    dy = (obstacle.p1[1] - obstacle.p0[1]) / length
    along = (hit[0] - obstacle.p0[0]) * dx + (hit[1] - obstacle.p0[1]) * dy
    room_plus = length - along
    room_minus = along
    if abs(room_plus - room_minus) <= _EPS:
        return (dx, dy) if dx * left[0] + dy * left[1] >= 0.0 else (-dx, -dy)
    return (dx, dy) if room_plus > room_minus else (-dx, -dy)


def _beam_axis(beam: Beam) -> tuple[Point, Point]:
    """Unit direction of the beam axis and its unit normal."""
    length = beam.length
    bx = (beam.p1[0] - beam.p0[0]) / length
    by = (beam.p1[1] - beam.p0[1]) / length
    return (bx, by), (-by, bx)


def _first_beam_ahead(
    beams: Sequence[Beam],
    origin: Point,
    direction: Point,
    reach: float,
) -> tuple[float, float, Beam] | None:
    """Nearest beam band the ray ``origin + s * direction`` runs into up to *reach*.

    Returns ``(u, v, beam)``: the interval of the ray inside the beam band
    (``u`` the near face and ``v`` the far face, measured from *origin*; ``u``
    may be negative when the end is already inside the band).  Beams the ray
    runs along rather than across are ignored, as are bands lying behind the
    end or whose near face is farther than *reach*.
    """
    best: tuple[float, float, Beam] | None = None
    for beam in beams:
        _, normal = _beam_axis(beam)
        if abs(_dot(direction, normal)) < _CROSSING_DOT:
            continue
        interval = _beam_band_interval(beam, origin, direction, end_extension=beam.width / 2.0)
        if interval is None:
            continue
        u, v = interval
        if v <= _EPS or u > reach + _EPS:
            continue
        if best is None or u < best[0]:
            best = (u, v, beam)
    return best


def _beam_leg_direction(beam: Beam, point: Point, bar_dir: Point) -> Point:
    """Unit direction of the 90-degree hook leg at *point*, along the beam axis.

    The leg is perpendicular to the bar and lies on the beam axis; the side
    with more of the beam left (including the half-width joint extension) is
    taken so the hook stays inside the beam.
    """
    axis, _ = _beam_axis(beam)
    along = _dot((point[0] - beam.p0[0], point[1] - beam.p0[1]), axis)
    extension = beam.width / 2.0
    room_plus = beam.length + extension - along
    room_minus = along + extension
    side = axis if room_plus >= room_minus else (-axis[0], -axis[1])
    perp = (-bar_dir[1], bar_dir[0])
    if _dot(perp, side) >= 0.0:
        return perp
    return (-perp[0], -perp[1])


def _same_side_hooks(bar: Segment, hooks: Sequence[Segment]) -> tuple[Segment, ...]:
    """Put the two hooks of one bar on the same side of the bar line (U shape).

    Each end is anchored on its own (along the beam or obstacle line it meets,
    towards the side with more room), so the two hook legs of a bar can end up
    on opposite sides (S shape).  The plan and the listofer draw every
    two-hook bar as a U: the hook at the ``p0`` end stays as anchored and,
    when the ``p1`` end hook bends to the other side, it is mirrored about its
    bend point: same bend, same leg length and same line, the other way along
    it.
    """
    if len(hooks) != 2:
        return tuple(hooks)
    length = bar.length
    if length <= _EPS:
        return tuple(hooks)
    ux = (bar.p1[0] - bar.p0[0]) / length
    uy = (bar.p1[1] - bar.p0[1]) / length
    first, second = hooks[0], hooks[1]
    first_side = ux * (first.p1[1] - first.p0[1]) - uy * (first.p1[0] - first.p0[0])
    second_side = ux * (second.p1[1] - second.p0[1]) - uy * (second.p1[0] - second.p0[0])
    if first_side * second_side >= 0.0:
        return (first, second)
    bend = second.p0
    flipped = Segment(bend, (2.0 * bend[0] - second.p1[0], 2.0 * bend[1] - second.p1[1]))
    return (first, flipped)


def anchor_bar_ends(
    bars: Sequence[Segment],
    obstacles: Sequence[Segment],
    settings: AnchorageSettings | None = None,
    beams: Sequence[Beam] = (),
    paths: Sequence[Sequence[Point] | None] | None = None,
) -> list[AnchoredBar]:
    """Stage 5: anchor both ends of every bar.

    *obstacles* are the raw lines of the beam layer/colour (beam faces, slab
    edges, opening outlines) and *beams* the detected beam bands among them.
    Each end of a bar is extended by the tension development length ``ld``:

    * If the extension runs into a beam band, the bar enters the beam: it
      goes straight for ``ld`` from the near face when that fits before the
      far face minus ``cover`` (``"straight"``); otherwise it runs to the far
      face minus ``cover`` and bends 90 degrees along the beam with the hook
      tail ``12 db`` (``"hook"``).  With ``settings.mode == "hook_all"`` a 90
      degree leg is added at the end of the straight ``ld`` as well, along
      the beam.
    * If it meets any other obstacle line — a slab edge or an opening outline
      that is not the face of a beam — the bar stops ``cover`` (40 mm) before
      the first line it meets and bends 90 degrees along that line
      (``"hook"``).  A bar end that already lies on a line hooks from the end
      itself.
    * Otherwise the bar is extended straight for ``ld`` (``"straight"``).

    With ``settings.mode == "hook_all"`` every end is hooked, also when
    nothing is in the way: the bar extends ``ld`` straight and then bends
    ``12 db`` perpendicular to itself (to the left of the bar direction).

    When both ends of a bar are hooked and the two legs would fall on
    opposite sides of the bar line (S shape), the leg at the ``p1`` end is
    mirrored about its bend (:func:`_same_side_hooks`), so a two-hook bar is
    always drawn as a U with both hooks on the same side.

    *paths* optionally gives per bar its centre-line polyline
    (:attr:`WaffleRebarLayout.bar_paths`, or ``None`` for a straight bar).
    A bar with a 1:6 sloping join is anchored along the line of its first and
    last piece (the direction of the end segment of its path); the path of
    the anchored bar keeps the diagonal and the extended ends.
    """
    cfg = settings or AnchorageSettings()
    ld = cfg.development_length()
    ldh = cfg.hooked_development_length()
    tail = cfg.hook_tail
    beam_list = list(beams)
    if paths is not None and len(paths) != len(bars):
        raise ValueError("bars and paths must have the same length.")
    anchored: list[AnchoredBar] = []
    path_list: Sequence[Sequence[Point] | None] = (
        paths if paths is not None else [None] * len(bars)
    )
    for bar, path in zip(bars, path_list):
        raw: tuple[Point, ...] = (
            tuple(path)
            if path is not None and len(path) >= 2
            else (bar.p0, bar.p1)
        )
        length = bar.length
        if length <= _EPS:
            continue
        ux = (bar.p1[0] - bar.p0[0]) / length
        uy = (bar.p1[1] - bar.p0[1]) / length
        start_len = _dist(raw[0], raw[1])
        end_len = _dist(raw[-2], raw[-1])
        if start_len <= _EPS or end_len <= _EPS:
            continue
        start_dir = (
            -(raw[1][0] - raw[0][0]) / start_len,
            -(raw[1][1] - raw[0][1]) / start_len,
        )
        end_dir = ((raw[-1][0] - raw[-2][0]) / end_len, (raw[-1][1] - raw[-2][1]) / end_len)
        points = [raw[0], raw[-1]]
        ends: list[BarEnd] = []
        hooks: list[Segment] = []
        for index, origin, direction in ((0, raw[0], start_dir), (1, raw[-1], end_dir)):
            obstacle = _first_obstacle(obstacles, origin, direction, ld)
            beam_support = _first_beam_ahead(beam_list, origin, direction, ld)
            # the beam band starts at the first line the end meets (the face
            # position of a paired beam is the average of its face lines)
            if beam_support is not None and (
                obstacle is None or beam_support[0] <= obstacle[0] + _BEAM_FACE_TOL
            ):
                u, v, beam = beam_support
                band = v - u
                if ld <= band - cfg.cover + _EPS:
                    advance = u + ld
                    if advance > 0.0:
                        points[index] = (
                            origin[0] + direction[0] * advance,
                            origin[1] + direction[1] * advance,
                        )
                    if cfg.mode == "hook_all":
                        leg = _beam_leg_direction(beam, points[index], direction)
                        hooks.append(
                            Segment(
                                points[index],
                                (
                                    points[index][0] + leg[0] * tail,
                                    points[index][1] + leg[1] * tail,
                                ),
                            )
                        )
                        ends.append(BarEnd(kind="hook", length=ldh))
                    else:
                        ends.append(BarEnd(kind="straight", length=ld))
                    continue
                # too narrow for a straight ld: bend at the far face minus
                # the cover, inside the beam
                advance = v - cfg.cover
                bend = origin
                if advance > 0.0:
                    bend = (
                        origin[0] + direction[0] * advance,
                        origin[1] + direction[1] * advance,
                    )
                    points[index] = bend
                leg = _beam_leg_direction(beam, bend, direction)
                hooks.append(
                    Segment(bend, (bend[0] + leg[0] * tail, bend[1] + leg[1] * tail))
                )
                ends.append(BarEnd(kind="hook", length=ldh))
                continue
            if obstacle is not None:
                t, line, hit = obstacle
                advance = max(0.0, t - cfg.cover)
                bend = (
                    origin[0] + direction[0] * advance,
                    origin[1] + direction[1] * advance,
                )
                points[index] = bend
                leg = _hook_leg_direction(line, hit, direction)
                hooks.append(
                    Segment(bend, (bend[0] + leg[0] * tail, bend[1] + leg[1] * tail))
                )
                ends.append(BarEnd(kind="hook", length=ldh))
                continue
            end = (origin[0] + direction[0] * ld, origin[1] + direction[1] * ld)
            points[index] = end
            if cfg.mode == "hook_all":
                leg = (-uy, ux)  # left of the bar direction
                hooks.append(
                    Segment(end, (end[0] + leg[0] * tail, end[1] + leg[1] * tail))
                )
                ends.append(BarEnd(kind="hook", length=ldh))
            else:
                ends.append(BarEnd(kind="straight", length=ld))
        extended = (points[0], *raw[1:-1], points[1])
        anchored.append(
            AnchoredBar(
                segment=Segment(points[0], points[1]),
                ends=(ends[0], ends[1]),
                hooks=_same_side_hooks(Segment(points[0], points[1]), hooks),
                path=extended if len(extended) > 2 else None,
            )
        )
    return anchored


# ═══════════════════════════════════════════════════════════════════════════
# Stage 6: stock bars and lap splices
# ═══════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class LapSettings:
    """Stock-bar cut and tension lap-splice settings (stage 6).

    Bars longer than ``stock_length`` are cut into stock bars that overlap by
    the lap length at each splice.  A splice is put inside a span at the
    preferred position: the span middle for top bars, one third from the
    supports (1/3 and 2/3 of the span) for bottom bars.  ``position_offset``
    shifts every automatic splice along the bar, ``lap_length`` overrides the
    ACI 318-19 lap length, and explicit splice positions per bar can be
    passed to :func:`cut_bars_with_laps` as ``manual_centres``.
    """

    stock_length: float = 12000.0
    """Length of the stock bars, mm."""

    splice_class: str = "B"
    """ACI 318-19 tension lap splice class, ``"A"`` or ``"B"``."""

    lap_length: float | None = None
    """Manual lap length, mm; ``None`` = the ACI 318-19 lap of the layer."""

    position_offset: float = 0.0
    """Manual shift of every automatic splice centre along the bar, mm."""

    draw_offset: float = 50.0
    """Perpendicular offset (mm) at which the lapped bar is drawn over a lap."""

    def __post_init__(self) -> None:
        if self.stock_length <= 0:
            raise ValueError("stock_length must be positive.")
        if self.splice_class not in ("A", "B"):
            raise ValueError("splice_class must be 'A' or 'B'.")
        if self.lap_length is not None and self.lap_length <= 0:
            raise ValueError("lap_length must be positive.")
        if self.draw_offset < 0:
            raise ValueError("draw_offset must not be negative.")

    def resolved_lap_length(self, anchorage: AnchorageSettings) -> float:
        """The lap length actually used: the manual override or the ACI value."""
        if self.lap_length is not None:
            return float(self.lap_length)
        return anchorage.lap_splice_length(self.splice_class)


@dataclass(frozen=True)
class StockBar:
    """One stock-length bar produced by cutting a continuous bar at the laps."""

    segment: Segment
    """The stock bar on the rib line, from the lap start to the lap end.

    A stock bar that contains a 1:6 sloping join is the chord between its
    first and last vertex; its centre line is :attr:`path`."""

    polyline: tuple[Point, ...]
    """Plan polyline to draw: beside the previous bar over the lap, a 45-degree
    jog back, then on the rib line."""

    path: tuple[Point, ...] | None = None
    """Centre-line polyline of the stock bar including any 1:6 sloping joins
    (without the lap-jog lane); ``None`` for a straight stock bar."""

    @property
    def length(self) -> float:
        """Developed length of the stock bar, mm (its centre line, no hooks)."""
        if self.path is not None:
            return _polyline_length(self.path)
        return self.segment.length


@dataclass(frozen=True)
class LappedBar:
    """A continuous bar cut into stock bars with lap splices (stage 6)."""

    bar: Segment
    """The whole continuous (anchored) bar on the rib line (the chord of its
    path when the bar has 1:6 sloping joins)."""

    stock_bars: tuple[StockBar, ...]
    splices: tuple[Segment, ...]
    """The overlap zones on the rib line, in order along the bar."""


def _stock_intervals(
    total: float, centres: Sequence[float], lap: float
) -> list[tuple[float, float]]:
    """Stock-bar intervals ``(s_start, s_end)`` along a bar of length *total*."""
    intervals: list[tuple[float, float]] = []
    start = 0.0
    for c in centres:
        intervals.append((start, c + lap / 2.0))
        start = c - lap / 2.0
    intervals.append((start, total))
    return intervals


def _preferred_splice_centres(
    bar: Segment,
    pieces: Sequence[Segment],
    top_bars: bool,
    position_offset: float,
    path: Sequence[Point] | None = None,
) -> list[float]:
    """Preferred splice centres along *bar* from its pre-merge pieces (spans)."""
    total = bar.length
    ux = (bar.p1[0] - bar.p0[0]) / total
    uy = (bar.p1[1] - bar.p0[1]) / total
    fractions = (0.5,) if top_bars else (1.0 / 3.0, 2.0 / 3.0)
    centres: list[float] = []
    for piece in pieces:
        if path is not None and len(path) > 2:
            sa = _polyline_project(path, piece.p0)
            sb = _polyline_project(path, piece.p1)
        else:
            sa = (piece.p0[0] - bar.p0[0]) * ux + (piece.p0[1] - bar.p0[1]) * uy
            sb = (piece.p1[0] - bar.p0[0]) * ux + (piece.p1[1] - bar.p0[1]) * uy
        s0, s1 = (sa, sb) if sa <= sb else (sb, sa)
        if s1 - s0 <= _EPS:
            continue
        for f in fractions:
            centres.append(s0 + f * (s1 - s0) + position_offset)
    return sorted(centres)


def split_bar_with_laps(
    bar: Segment,
    pieces: Sequence[Segment],
    anchorage: AnchorageSettings | None = None,
    laps: LapSettings | None = None,
    *,
    manual_centres: Sequence[float] | None = None,
    hook_lengths: tuple[float, float] = (0.0, 0.0),
    path: Sequence[Point] | None = None,
) -> LappedBar:
    """Cut one continuous (anchored) bar into stock bars with lap splices.

    *pieces* are the rib pieces the bar was joined from
    (:attr:`WaffleRebarLayout.bar_pieces`); their ends are the beam faces of
    each span.  Splice centres are the span mid-points for top bars and the
    1/3 and 2/3 points of the span for bottom bars, shifted by
    ``laps.position_offset``.  A splice is placed only where the stock bar it
    ends still fits ``laps.stock_length``; otherwise the bar is cut at the
    stock length.  *manual_centres* (positions along the bar from its ``p0``)
    replace the automatic placement for this bar.  *hook_lengths* are the
    hook-leg lengths at the ``p0`` and ``p1`` ends of the bar
    (:func:`hook_leg_lengths`): a stock bar must hold its straight part plus
    the hook at its end within the stock length.  *path* is the centre-line
    polyline of the bar when it has 1:6 sloping joins
    (:func:`join_aligned_bar_paths`); the lengths are then measured along the
    path and every stock bar keeps the part of the path it covers.
    """
    cfg = anchorage or AnchorageSettings()
    lap_cfg = laps or LapSettings()
    lap = lap_cfg.resolved_lap_length(cfg)
    stock = lap_cfg.stock_length
    if stock <= lap:
        raise ValueError("stock_length must be greater than the lap length.")
    hook_p0, hook_p1 = float(hook_lengths[0]), float(hook_lengths[1])
    if hook_p0 < 0.0 or hook_p1 < 0.0:
        raise ValueError("hook_lengths must not be negative.")
    if stock <= lap + max(hook_p0, hook_p1) + _EPS:
        raise ValueError("stock_length must exceed the lap length plus the end hook.")
    bar_path: tuple[Point, ...] | None = None if path is None else tuple(path)
    straight = bar_path is None or len(bar_path) == 2
    if bar_path is not None:
        if len(bar_path) < 2:
            raise ValueError("path must have at least two points.")
        if _dist(bar_path[0], bar.p0) > 1.0 or _dist(bar_path[-1], bar.p1) > 1.0:
            raise ValueError("path must start at bar.p0 and end at bar.p1.")
    total = bar.length if straight else _polyline_length(bar_path or ())
    if total <= _EPS:
        raise ValueError("A zero-length bar has no laps to place.")
    ux = (bar.p1[0] - bar.p0[0]) / bar.length
    uy = (bar.p1[1] - bar.p0[1]) / bar.length
    nx, ny = -uy, ux

    def at(s: float, off: float = 0.0) -> Point:
        if straight or bar_path is None:
            return (bar.p0[0] + ux * s + nx * off, bar.p0[1] + uy * s + ny * off)
        point = _polyline_point(bar_path, s)
        return (point[0] + nx * off, point[1] + ny * off)

    def centerline(s0: float, s1: float, off: float = 0.0) -> list[Point]:
        """Points of the bar centre line from *s0* to *s1*, shifted by *off*."""
        if straight or bar_path is None:
            points = [at(s0), at(s1)]
        else:
            points = _polyline_slice(bar_path, s0, s1)
        if off == 0.0:
            return points
        return [(p[0] + nx * off, p[1] + ny * off) for p in points]

    if manual_centres is None and total + hook_p0 + hook_p1 <= stock + _EPS:
        segment = Segment(bar.p0, bar.p1)
        polyline: tuple[Point, ...]
        if straight:
            polyline = (bar.p0, bar.p1)
        else:
            polyline = tuple(centerline(0.0, total))
        return LappedBar(
            bar=bar,
            stock_bars=(
                StockBar(
                    segment=segment,
                    polyline=polyline,
                    path=None if straight else bar_path,
                ),
            ),
            splices=(),
        )

    if manual_centres is not None:
        centres = [float(c) for c in manual_centres]
        for a, b in zip(centres, centres[1:]):
            if b - a <= lap + _EPS:
                raise ValueError("Manual splice centres must be more than a lap apart.")
        if any(c < lap / 2.0 - _EPS or c > total - lap / 2.0 + _EPS for c in centres):
            raise ValueError("Manual splice centre is outside the bar.")
        intervals = _stock_intervals(total, centres, lap)
        for index, (a, b) in enumerate(intervals):
            head = hook_p0 if index == 0 else 0.0
            tail = hook_p1 if index == len(intervals) - 1 else 0.0
            if b - a + head + tail > stock + _EPS:
                raise ValueError(
                    f"Stock bar length {b - a + head + tail:.0f} mm exceeds the stock "
                    f"length {stock:.0f} mm; add or move a splice."
                )
    else:
        candidates = _preferred_splice_centres(
            bar,
            pieces,
            cfg.top_bars,
            lap_cfg.position_offset,
            path=None if straight else bar_path,
        )
        centres = []
        start = 0.0
        while True:
            head = hook_p0 if start <= _EPS else 0.0
            if total + hook_p1 - start + head <= stock + _EPS:
                break
            limit = start + stock - head - lap / 2.0
            feasible = [
                c for c in candidates if start + lap / 2.0 + _EPS < c <= limit + _EPS
            ]
            c = max(feasible) if feasible else limit
            centres.append(c)
            start = c - lap / 2.0
        intervals = _stock_intervals(total, centres, lap)

    jog = lap_cfg.draw_offset
    stock_bars: list[StockBar] = []
    for index, (s0, s1) in enumerate(intervals):
        segment = Segment(at(s0), at(s1))
        line = centerline(s0, s1)
        if index == 0 or jog <= 0.0:
            polyline = tuple(line)
        else:
            c = centres[index - 1]
            lap_end = c + lap / 2.0
            points = centerline(c - lap / 2.0, min(lap_end, s1), jog)
            if s1 > lap_end + _EPS:
                if s1 > lap_end + jog + _EPS:
                    points.extend(centerline(lap_end + jog, s1))
                else:
                    points.append(at(s1, 0.0))
            polyline = tuple(points)
        stock_bars.append(
            StockBar(
                segment=segment,
                polyline=polyline,
                path=tuple(line) if len(line) > 2 else None,
            )
        )

    splices = tuple(Segment(at(c - lap / 2.0), at(c + lap / 2.0)) for c in centres)
    return LappedBar(bar=bar, stock_bars=tuple(stock_bars), splices=splices)


def cut_bars_with_laps(
    bars: Sequence[Segment],
    bar_pieces: Sequence[Sequence[Segment]],
    anchorage: AnchorageSettings | None = None,
    laps: LapSettings | None = None,
    *,
    manual_centres: Mapping[int, Sequence[float]] | None = None,
    hook_lengths: Sequence[tuple[float, float]] | None = None,
    paths: Sequence[Sequence[Point] | None] | None = None,
) -> list[LappedBar]:
    """Stage 6: cut each continuous (anchored) bar into stock bars with laps.

    *bar_pieces* is :attr:`WaffleRebarLayout.bar_pieces` (one list per bar, in
    the same order as *bars*).  *manual_centres* maps the index of a bar to
    explicit splice centres (mm from its ``p0``) for bars whose laps the user
    places by hand.  *hook_lengths* optionally gives per bar the hook-leg
    lengths at its ``p0`` and ``p1`` ends (:func:`hook_leg_lengths`), so the
    stock bars stay within the stock length including the end hooks.  *paths*
    optionally gives per bar its centre-line polyline
    (:attr:`AnchoredBar.polyline`) when the bar has 1:6 sloping joins.
    """
    if len(bars) != len(bar_pieces):
        raise ValueError("bars and bar_pieces must have the same length.")
    if hook_lengths is not None and len(hook_lengths) != len(bars):
        raise ValueError("bars and hook_lengths must have the same length.")
    if paths is not None and len(paths) != len(bars):
        raise ValueError("bars and paths must have the same length.")
    manual = manual_centres or {}
    return [
        split_bar_with_laps(
            bar,
            pieces,
            anchorage,
            laps,
            manual_centres=manual.get(index),
            hook_lengths=(hook_lengths[index] if hook_lengths is not None else (0.0, 0.0)),
            path=paths[index] if paths is not None else None,
        )
        for index, (bar, pieces) in enumerate(zip(bars, bar_pieces))
    ]


# ═══════════════════════════════════════════════════════════════════════════
# Stage 7: rib links (سنجاقی)
# ═══════════════════════════════════════════════════════════════════════════

def link_centres(
    rib_pieces: Sequence[Segment],
    spacing: float = 150.0,
) -> list[Point]:
    """Centres of the rib links (سنجاقی) along every rib piece.

    Each rib piece (a rib between two beams — the pre-merge pieces of
    :attr:`WaffleRebarLayout.bar_pieces`) gets links every *spacing* along
    it: the first link is half a spacing from the piece start and the last
    one half a spacing from its end, so ``floor(length / spacing)`` links fit
    and they are symmetric about the piece centre.  A piece shorter than
    *spacing* gets none.  In plan each link is drawn as a small circle at
    its centre point.
    """
    if spacing <= 0:
        raise ValueError("spacing must be positive.")
    centres: list[Point] = []
    for piece in rib_pieces:
        length = piece.length
        if length <= _EPS:
            continue
        count = int(math.floor(length / spacing + 1e-9))
        if count <= 0:
            continue
        ux = (piece.p1[0] - piece.p0[0]) / length
        uy = (piece.p1[1] - piece.p0[1]) / length
        for k in range(count):
            s = (k + 0.5) * spacing
            centres.append((piece.p0[0] + ux * s, piece.p0[1] + uy * s))
    return centres


# ═══════════════════════════════════════════════════════════════════════════
# Stage 8: listofer (bar schedule) rows
# ═══════════════════════════════════════════════════════════════════════════

#: Listofer shape codes in table order: straight (TI), one 90-degree hook
#: (TL), two 90-degree hooks (TU, always drawn on the same side, U shape),
#: closed tie / link (TC).  ``TS`` (hooks on opposite sides) is no longer
#: produced; it stays in the order so older rows still sort after ``TU``.
_SHAPE_ORDER = {"TI": 0, "TL": 1, "TU": 2, "TS": 3, "TC": 4}


@dataclass(frozen=True)
class ScheduleRow:
    """One listofer row (stage 8): a group of identical bars."""

    diameter: float
    """Bar diameter, mm."""

    shape: str
    """Listofer shape code: ``"TI"`` straight, ``"TL"`` one hook, ``"TU"`` two
    hooks (drawn on the same side, U shape), ``"TC"`` closed tie / link."""

    length: float
    """Cut length of one bar, mm: the straight line plus its hook legs, rounded
    up to the length step."""

    bend: float
    """Hook leg length per bend, mm (0 when the bar has no hook)."""

    count: int
    """Number of bars in the group."""

    @property
    def total_length(self) -> float:
        """Total cut length of the group, mm."""
        return self.length * self.count


def bar_cut_length(bar: AnchoredBar) -> float:
    """Developed (cut) length of an anchored bar, mm.

    The centre-line polyline length (including any 1:6 sloping joins) plus
    the hook legs.
    """
    return _polyline_length(bar.polyline) + sum(hook.length for hook in bar.hooks)


def bar_shape_code(bar: AnchoredBar) -> str:
    """Listofer shape code of an anchored bar, from its 90-degree hooks.

    ``TI`` straight (no hook), ``TL`` one hook, ``TU`` two hooks.  The
    listofer sketch draws the two hooks of a bar on the same side (U shape,
    whatever side each hook leg is drawn on in the plan), so a bar with two
    hooks on opposite sides is also ``TU``, never the S shape ``TS``.
    """
    if not bar.hooks:
        return "TI"
    if len(bar.hooks) == 1:
        return "TL"
    return "TU"


def _schedule_rows(
    entries: Sequence[tuple[float, AnchoredBar]],
    length_step: float,
) -> list[ScheduleRow]:
    """Group ``(diameter, bar)`` entries into ordered listofer rows."""
    if length_step <= 0:
        raise ValueError("length_step must be positive.")
    buckets: dict[tuple[float, str, float, int], int] = {}
    for diameter, bar in entries:
        if diameter <= 0:
            raise ValueError("bar diameter must be positive.")
        if bar.segment.length <= _EPS:
            continue
        shape = bar_shape_code(bar)
        cut = bar_cut_length(bar)
        bend = max((hook.length for hook in bar.hooks), default=0.0)
        steps = int(math.ceil(cut / length_step - 1e-9))
        key = (round(float(diameter), 2), shape, round(bend, 2), steps)
        buckets[key] = buckets.get(key, 0) + 1
    rows = [
        ScheduleRow(
            diameter=diameter,
            shape=shape,
            length=steps * length_step,
            bend=bend,
            count=count,
        )
        for (diameter, shape, bend, steps), count in buckets.items()
    ]
    rows.sort(
        key=lambda row: (
            row.diameter,
            _SHAPE_ORDER.get(row.shape, len(_SHAPE_ORDER)),
            row.length,
            row.bend,
        )
    )
    return rows


def bar_schedule(
    groups: Sequence[tuple[float, Sequence[AnchoredBar]]],
    *,
    length_step: float = 10.0,
) -> list[ScheduleRow]:
    """Group anchored bars into listofer rows (stage 8).

    *groups* pairs each bar diameter (mm) with its bars.  Bars are grouped by
    diameter, shape (:func:`bar_shape_code`), hook leg length and cut length
    rounded up to *length_step* (default 10 mm = 1 cm, the length precision
    of the listofer table); bars that differ only by a few millimetres, such
    as the slightly sloping beam lines, fall into one group.  Rows are ordered
    by diameter, shape and length.  This lists each bar whole; the listofer
    of the drawn bars is :func:`stock_bar_schedule`, which lists the stock
    pieces a lapped bar is cut into.
    """
    entries = [(diameter, bar) for diameter, bars in groups for bar in bars]
    return _schedule_rows(entries, length_step)


def stock_bar_pieces(anchored: AnchoredBar, lapped: LappedBar) -> list[AnchoredBar]:
    """The drawn stock bars of a lapped bar as separate anchored bars.

    *lapped* cuts *anchored* at its lap splices; the hooks bent from the
    ``p0`` end stay on the first stock bar and the hooks at the ``p1`` end
    on the last one, so every stock piece carries the hooks it is drawn with
    and the pieces in between are straight.
    """
    start_hooks = tuple(
        hook for hook in anchored.hooks if _dist(hook.p0, anchored.segment.p0) <= _HOOK_MATCH_TOL
    )
    end_hooks = tuple(
        hook for hook in anchored.hooks if _dist(hook.p0, anchored.segment.p1) <= _HOOK_MATCH_TOL
    )
    last = len(lapped.stock_bars) - 1
    pieces: list[AnchoredBar] = []
    for index, stock in enumerate(lapped.stock_bars):
        hooks = (start_hooks if index == 0 else ()) + (end_hooks if index == last else ())
        pieces.append(
            AnchoredBar(
                segment=stock.segment,
                ends=anchored.ends,
                hooks=hooks,
                path=stock.path,
            )
        )
    return pieces


def stock_bar_schedule(
    groups: Sequence[tuple[float, Sequence[tuple[AnchoredBar, LappedBar]]]],
    *,
    length_step: float = 10.0,
) -> list[ScheduleRow]:
    """Group the stock bars actually drawn into listofer rows (stage 8).

    *groups* pairs each bar diameter (mm) with its ``(anchored, lapped)``
    bars as drawn.  Every stock bar of :func:`stock_bar_pieces` — the pieces
    a continuous bar is cut into at its lap splices, each within the stock
    length — is one entry: an end piece carries the hooks of the bar end it
    holds (shape ``TL``/``TU``) and the pieces between laps are
    straight (``TI``), so a lapped bar is listed as its stock pieces, not as
    one bar longer than the stock.  Grouping, rounding and ordering are as in
    :func:`bar_schedule`.
    """
    entries = [
        (diameter, piece)
        for diameter, pairs in groups
        for anchored, lapped in pairs
        for piece in stock_bar_pieces(anchored, lapped)
    ]
    return _schedule_rows(entries, length_step)


def link_schedule(
    count: int,
    diameter: float,
    link_length: float | None,
    *,
    length_step: float = 10.0,
) -> list[ScheduleRow]:
    """One listofer row for the rib links (سنجاقی) drawn as circles.

    The links are drawn in plan as small circles; the listofer lists *count*
    bars of *diameter* mm with shape ``"TC"`` (closed tie) whose length is
    the given bar length *link_length* mm, rounded up to *length_step*.  No
    row is returned when *count* is zero.  ``link_length=None`` is the
    ``auto`` option (length derived from the geometry), not implemented yet
    and rejected with :class:`NotImplementedError`.
    """
    if count < 0:
        raise ValueError("count must not be negative.")
    if diameter <= 0:
        raise ValueError("diameter must be positive.")
    if link_length is None:
        raise NotImplementedError(
            "auto link length is not implemented yet; pass a link length in mm."
        )
    if link_length <= 0:
        raise ValueError("link_length must be positive.")
    if length_step <= 0:
        raise ValueError("length_step must be positive.")
    if count == 0:
        return []
    steps = int(math.ceil(link_length / length_step - 1e-9))
    return [
        ScheduleRow(
            diameter=float(diameter),
            shape="TC",
            length=steps * length_step,
            bend=0.0,
            count=int(count),
        )
    ]

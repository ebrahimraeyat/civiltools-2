"""
Read waffle-slab forms and beam bands from a DXF drawing.

Waffle forms (قالب‌ها) are usually drawn as anonymous array blocks
(``*U...``) holding many inserts of a small form block, so the reader walks
every INSERT recursively — including MINSERT arrays and nested array blocks —
and collects the closed four-corner polylines that match the user's layer /
colour / block selectors.

Beams are read from the user's beam layers, either as pairs of parallel face
lines (the default: the centre-line and the width are derived) or as single
centre-lines with an explicit width (``beam_mode="centerline"``).  Lines on
the neutral layer ``0`` are selected by their colour alone when
``beam_color`` is given (a slab edge left on layer 0 in the beam colour).
Face pairs are accepted by longest shared overlap first, and a pair whose
band (extended half its width at both ends) would cover a waffle form centre
is discarded — such a pair is two unrelated lines (an opening, a parapet, an
edge strip), not a beam.

The raw lines of those layers are returned too (``WaffleGeometry.beam_lines``):
the end anchorage in :mod:`civiltools.core.waffle_rebar` needs every line a
bar end can run into — beam faces, slab edges and opening outlines — not only
the lines that paired up into a beam.  Closed polylines on the beam layers
are opening outlines (elevator shafts, stair voids) and are kept as well, so
bars stop at them instead of running into the opening.

Everything returned is in millimetres; ``WaffleReadOptions.unit`` says which
unit the drawing itself uses.  The geometry is then handed to
:mod:`civiltools.core.waffle_rebar` for stages 1-4.
"""

from __future__ import annotations

import fnmatch
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import ezdxf
from ezdxf.math import Matrix44, Vec3

from civiltools.core.waffle_rebar import (
    Beam,
    FormRect,
    Segment,
    direction_families,
    intersect_intervals,
    merge_intervals,
    point_in_beam_band,
)

_UNIT_SCALES: dict[str, float] = {"m": 1000.0, "cm": 10.0, "mm": 1.0}
_BYBLOCK = 0
_BYLAYER = 256
_DEFAULT_COLOR = 7

# ═══════════════════════════════════════════════════════════════════════════
# Public data containers
# ═══════════════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class WaffleReadOptions:
    """User selectors and tolerances for reading a waffle plan from DXF.

    All lengths are millimetres (the drawing coordinates are scaled to mm with
    :attr:`unit`).
    """

    unit: str
    """Drawing unit: ``"m"``, ``"cm"`` or ``"mm"``."""

    form_layer: str | None = None
    form_color: int | None = None
    form_block: str | None = None
    """Selectors of the form outline; at least one of the three is required.
    ``form_block`` accepts ``fnmatch`` wildcards on the block name."""

    beam_layers: tuple[str, ...] = ()
    beam_color: int | None = None
    beam_mode: str = "faces"
    """``"faces"`` = pairs of parallel face lines; ``"centerline"`` = single
    centre-lines whose width comes from :attr:`beam_width`."""

    beam_width: float | None = None
    """Required in ``"centerline"`` mode; optional filter in ``"faces"`` mode
    (pairs must then match this width)."""

    beam_gap_range: tuple[float, float] = (100.0, 2000.0)
    """Plausible face-to-face distances (mm) for pairing beam faces."""

    angle_tolerance_deg: float = 1.0
    line_tolerance: float = 20.0
    face_join_tolerance: float = 20.0
    min_segment_length: float = 1.0
    min_beam_length: float = 100.0
    max_depth: int = 8


@dataclass
class WaffleGeometry:
    """Forms, beam-layer lines and beams read from a drawing (millimetres)."""

    forms: list[FormRect] = field(default_factory=list)
    beams: list[Beam] = field(default_factory=list)
    beam_lines: list[Segment] = field(default_factory=list)
    """Raw lines on the beam layers/colour, before pairing: the obstacles a
    bar end is anchored against (beam faces, slab edge, opening outlines)."""
    unit_scale: float = 1.0


# ═══════════════════════════════════════════════════════════════════════════
# Public entry points
# ═══════════════════════════════════════════════════════════════════════════


def read_waffle_geometry(path: str | Path, options: WaffleReadOptions) -> WaffleGeometry:
    """Read a DXF file and return its waffle forms and beams."""
    doc = ezdxf.readfile(str(path))
    return read_waffle_document(doc, options)


def read_waffle_document(doc, options: WaffleReadOptions) -> WaffleGeometry:
    """Read forms, beam lines and beams from an open ``ezdxf`` document."""
    scale = _validate_options(options)
    forms = _collect_forms(doc, options, scale)
    lines = _collect_beam_segments(doc, options, scale) if options.beam_layers else []
    return WaffleGeometry(
        forms=forms,
        beams=_beams_from_segments(lines, options, forms),
        beam_lines=lines,
        unit_scale=scale,
    )


def _validate_options(options: WaffleReadOptions) -> float:
    scale = _UNIT_SCALES.get(options.unit.lower())
    if scale is None:
        raise ValueError(f"Unknown drawing unit {options.unit!r}; use m, cm or mm.")
    if options.form_layer is None and options.form_color is None and options.form_block is None:
        raise ValueError("Specify at least one of form_layer, form_color or form_block.")
    if options.beam_mode not in ("faces", "centerline"):
        raise ValueError("beam_mode must be 'faces' or 'centerline'.")
    if options.beam_mode == "centerline" and options.beam_width is None:
        raise ValueError("beam_width is required when beam_mode='centerline'.")
    if options.beam_width is not None and options.beam_width <= 0:
        raise ValueError("beam_width must be positive.")
    return scale


# ═══════════════════════════════════════════════════════════════════════════
# Colour helpers
# ═══════════════════════════════════════════════════════════════════════════


def _layer_colors(doc) -> dict[str, int]:
    colors: dict[str, int] = {}
    for layer in doc.layers:
        try:
            colors[layer.dxf.name.casefold()] = int(layer.color)
        except Exception:
            continue
    return colors


def _effective_color(entity, parent_color: int, layer_colors: dict[str, int]) -> int:
    color = int(entity.dxf.get("color", _BYLAYER))
    if color == _BYLAYER:
        return layer_colors.get(entity.dxf.layer.casefold(), _DEFAULT_COLOR)
    if color == _BYBLOCK:
        return parent_color
    return color


# ═══════════════════════════════════════════════════════════════════════════
# Forms
# ═══════════════════════════════════════════════════════════════════════════


def _collect_forms(doc, options: WaffleReadOptions, scale: float) -> list[FormRect]:
    msp = doc.modelspace()
    layer_colors = _layer_colors(doc)
    forms: list[FormRect] = []
    seen: set[tuple] = set()

    def add_form(corners_mm: list[tuple[float, float]]) -> None:
        key = tuple(sorted((round(x, 1), round(y, 1)) for x, y in corners_mm))
        if key in seen:
            return
        seen.add(key)
        try:
            forms.append(FormRect(tuple(corners_mm)))  # type: ignore[arg-type]
        except ValueError:
            return

    def visit(entities, matrix: Matrix44, parent_color: int, depth: int, owner: str | None):
        for entity in entities:
            kind = entity.dxftype()
            if kind == "INSERT":
                if depth >= options.max_depth:
                    continue
                yield from _visit_insert(
                    doc, entity, matrix, parent_color, depth, layer_colors, options, visit
                )
            elif kind in ("LWPOLYLINE", "POLYLINE"):
                if not _matches_form(entity, parent_color, owner, options, layer_colors):
                    continue
                corners = _quad_corners(entity)
                if corners is None:
                    continue
                wcs = [matrix.transform(point) for point in corners]
                add_form([(point.x * scale, point.y * scale) for point in wcs])

    list(visit(msp, Matrix44(), _DEFAULT_COLOR, 0, None))
    return forms


def _visit_insert(
    doc,
    insert,
    matrix: Matrix44,
    parent_color: int,
    depth: int,
    layer_colors: dict[str, int],
    options: WaffleReadOptions,
    visit,
):
    block_name = insert.dxf.name
    block = doc.blocks.get(block_name)
    if block is None:
        return
    color = _effective_color(insert, parent_color, layer_colors)
    try:
        cells = list(insert.multi_insert())
    except Exception:
        cells = [insert]
    for cell in cells:
        # ezdxf matrices use row vectors: ``child @ parent`` applies the cell
        # first, then the accumulated parent transform (a parent INSERT with
        # extrusion (0, 0, -1) mirrors its block, as AutoCAD does).
        cell_matrix = cell.matrix44() @ matrix
        yield from visit(block, cell_matrix, color, depth + 1, block_name)


def _matches_form(
    entity,
    parent_color: int,
    owner: str | None,
    options: WaffleReadOptions,
    layer_colors: dict[str, int],
) -> bool:
    if (
        options.form_layer is not None
        and entity.dxf.layer.casefold() != options.form_layer.casefold()
    ):
        return False
    if options.form_color is not None:
        if _effective_color(entity, parent_color, layer_colors) != options.form_color:
            return False
    if options.form_block is not None:
        if owner is None or not fnmatch.fnmatchcase(
            owner.upper(), options.form_block.upper()
        ):
            return False
    return True


def _same_point(a: tuple[float, float], b: tuple[float, float], tol: float = 1e-6) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _quad_corners(entity) -> list[Vec3] | None:
    """Return the four WCS corners of a closed quad polyline, or ``None``."""
    kind = entity.dxftype()
    try:
        if kind == "LWPOLYLINE":
            raw = [(float(x), float(y)) for x, y in entity.get_points("xy")]
            closed = bool(entity.closed)
            if len(raw) == 5 and _same_point(raw[0], raw[-1]):
                raw = raw[:4]
                closed = True
            if not closed or len(raw) != 4:
                return None
            ocs = entity.ocs()
            elevation = float(entity.dxf.get("elevation", 0.0))
            return [ocs.to_wcs(Vec3(x, y, elevation)) for x, y in raw]
        if kind == "POLYLINE":
            if not entity.is_2d_polyline and not entity.is_3d_polyline:
                return None
            points = list(entity.points())
            if not entity.is_closed or len(points) != 4:
                return None
            if entity.is_2d_polyline:
                ocs = entity.ocs()
                return [ocs.to_wcs(point) for point in points]
            return list(points)
    except Exception:
        return None
    return None


# ═══════════════════════════════════════════════════════════════════════════
# Beams
# ═══════════════════════════════════════════════════════════════════════════


def _beams_from_segments(
    segments: Sequence[Segment],
    options: WaffleReadOptions,
    forms: Sequence[FormRect] = (),
) -> list[Beam]:
    if not segments:
        return []
    if options.beam_mode == "centerline":
        beams = _beams_from_centerlines(segments, options)
    else:
        beams = _beams_from_faces(segments, options)
    return [beam for beam in beams if not _beam_band_contains_form(beam, forms)]


def _beam_band_contains_form(beam: Beam, forms: Sequence[FormRect]) -> bool:
    """True when a waffle form centre lies inside the beam band.

    A beam band that swallows a form is not a real beam: it is two unrelated
    parallel lines (an opening, a parapet, an edge strip) that happen to be
    a plausible width apart.  Real beams run between the form panels.  The
    band is extended half its width at both ends, as when the rib lines are
    cut: the outline of a small opening drawn on the beam layer pairs into
    bands whose end extension reaches the forms right beside the opening.
    """
    return any(
        point_in_beam_band(beam, form.center, end_extension=beam.width / 2.0)
        for form in forms
    )


def _collect_beam_segments(
    doc,
    options: WaffleReadOptions,
    scale: float,
) -> list[Segment]:
    msp = doc.modelspace()
    layer_colors = _layer_colors(doc)
    layers = {name.casefold() for name in options.beam_layers}
    segments: list[Segment] = []

    def color_ok(entity) -> bool:
        if options.beam_color is None:
            return True
        return _effective_color(entity, _DEFAULT_COLOR, layer_colors) == options.beam_color

    def selected(entity) -> bool:
        layer = entity.dxf.layer.casefold()
        if layer in layers:
            return color_ok(entity)
        # lines left on the neutral layer 0 are matched by their colour alone
        # (drafting leftovers such as a slab edge drawn on layer 0 in green)
        return layer == "0" and options.beam_color is not None and color_ok(entity)

    def add(p0: tuple[float, float], p1: tuple[float, float]) -> None:
        seg = Segment((p0[0] * scale, p0[1] * scale), (p1[0] * scale, p1[1] * scale))
        if seg.length > options.min_segment_length:
            segments.append(seg)

    def add_polyline(points: list[tuple[float, float]], closed: bool) -> None:
        pairs = list(zip(points[:-1], points[1:]))
        if closed and len(points) > 2:
            pairs.append((points[-1], points[0]))
        for p0, p1 in pairs:
            add(p0, p1)

    for entity in msp:
        if not selected(entity):
            continue
        kind = entity.dxftype()
        if kind == "LINE":
            add((entity.dxf.start.x, entity.dxf.start.y), (entity.dxf.end.x, entity.dxf.end.y))
        elif kind == "LWPOLYLINE":
            # closed polylines are kept too: openings (elevator shafts, stair
            # voids) are drawn as closed outlines on the beam layer, and the
            # bars must stop at them like at any other obstacle line
            ocs = entity.ocs()
            elevation = float(entity.dxf.get("elevation", 0.0))
            points = [
                ocs.to_wcs(Vec3(x, y, elevation)) for x, y in entity.get_points("xy")
            ]
            add_polyline([(p.x, p.y) for p in points], closed=bool(entity.closed))
        elif kind == "MLINE":
            try:
                elements = list(entity.virtual_entities())
            except Exception:
                continue
            for element in elements:
                if element.dxftype() == "LINE":
                    add(
                        (element.dxf.start.x, element.dxf.start.y),
                        (element.dxf.end.x, element.dxf.end.y),
                    )
                elif element.dxftype() == "LWPOLYLINE":
                    ocs = element.ocs()
                    elevation = float(element.dxf.get("elevation", 0.0))
                    points = [
                        ocs.to_wcs(Vec3(x, y, elevation))
                        for x, y in element.get_points("xy")
                    ]
                    add_polyline([(p.x, p.y) for p in points], closed=bool(element.closed))
    return segments


def _project_segment(seg: Segment, e: tuple[float, float], n: tuple[float, float]):
    s0 = seg.p0[0] * e[0] + seg.p0[1] * e[1]
    s1 = seg.p1[0] * e[0] + seg.p1[1] * e[1]
    c = 0.5 * (
        seg.p0[0] * n[0] + seg.p0[1] * n[1] + seg.p1[0] * n[0] + seg.p1[1] * n[1]
    )
    return (min(s0, s1), max(s0, s1), c)


def _frame(theta_deg: float) -> tuple[tuple[float, float], tuple[float, float]]:
    rad = math.radians(theta_deg)
    e = (math.cos(rad), math.sin(rad))
    return e, (-e[1], e[0])


def _world(e, n, c: float, s0: float, s1: float) -> Segment:
    return Segment(
        (e[0] * s0 + n[0] * c, e[1] * s0 + n[1] * c),
        (e[0] * s1 + n[0] * c, e[1] * s1 + n[1] * c),
    )


def _merge_line_intervals(
    items: list[tuple[float, float, float]],
    line_tolerance: float,
    gap_tolerance: float,
) -> list[tuple[float, list[tuple[float, float]]]]:
    """Group projected segments into face lines: ``[(c_line, [(s0, s1), ...]), ...]``."""
    groups: list[list[tuple[float, float, float]]] = []
    for item in sorted(items, key=lambda t: t[2]):
        if groups:
            mean_c = sum(g[2] for g in groups[-1]) / len(groups[-1])
            if abs(item[2] - mean_c) <= line_tolerance:
                groups[-1].append(item)
                continue
        groups.append([item])
    lines: list[tuple[float, list[tuple[float, float]]]] = []
    for group in groups:
        c_line = sum(g[2] for g in group) / len(group)
        intervals = merge_intervals([(g[0], g[1]) for g in group], gap_tolerance)
        lines.append((c_line, intervals))
    return lines


def _pair_gap_ok(gap: float, options: WaffleReadOptions) -> bool:
    if gap <= 0:
        return False
    if options.beam_width is not None:
        tolerance = max(options.line_tolerance, 0.05 * options.beam_width)
        return abs(gap - options.beam_width) <= tolerance
    low, high = options.beam_gap_range
    return low <= gap <= high


def _max_pair_gap(options: WaffleReadOptions) -> float:
    """Largest face-to-face gap worth testing, used to stop the inner loop."""
    if options.beam_width is not None:
        tolerance = max(options.line_tolerance, 0.05 * options.beam_width)
        return options.beam_width + tolerance
    return float(options.beam_gap_range[1])


def _uncovered(
    intervals: Sequence[tuple[float, float]],
    covered: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Parts of *intervals* not already covered by *covered* intervals."""
    if not covered:
        return list(intervals)
    covered = merge_intervals(covered, 0.0)
    result: list[tuple[float, float]] = []
    for s0, s1 in intervals:
        cur = s0
        for c0, c1 in covered:
            if c1 <= cur or c0 >= s1:
                continue
            if c0 > cur:
                result.append((cur, c0))
            cur = max(cur, c1)
            if cur >= s1:
                break
        if cur < s1:
            result.append((cur, s1))
    return result


def _beams_from_faces(segments: list[Segment], options: WaffleReadOptions) -> list[Beam]:
    """Pair parallel beam face lines into centre-lines with a width.

    Pairs are accepted by longest shared overlap first, then narrowest gap, so
    a true beam (two faces running side by side for metres) is never stolen by
    an accidental neighbour: a slab edge line 0.1-1.4 m away that merely
    overlaps the face for a short stretch.  A face line already paired over
    one stretch can still pair over the rest of its length: a slightly sloping
    beam has one face drawn as a single line and the other split into pieces
    whose mean lateral position drifts beyond ``line_tolerance``, and each
    piece still pairs with the opposite face along its own stretch.
    """
    samples = [(seg.angle_deg, seg.length) for seg in segments]
    families = direction_families(samples, options.angle_tolerance_deg)
    max_gap = _max_pair_gap(options)
    beams: list[Beam] = []
    for theta, indices in families:
        e, n = _frame(theta)
        projected = []
        for i in indices:
            s0, s1, c = _project_segment(segments[i], e, n)
            projected.append((s0, s1, c))
        lines = sorted(
            _merge_line_intervals(
                projected,
                options.line_tolerance,
                options.face_join_tolerance,
            ),
            key=lambda item: item[0],
        )
        candidates: list[tuple[float, float, int, int, list[tuple[float, float]]]] = []
        for i in range(len(lines)):
            c_a, iv_a = lines[i]
            for j in range(i + 1, len(lines)):
                c_b, iv_b = lines[j]
                gap = c_b - c_a
                if gap > max_gap:
                    break
                if not _pair_gap_ok(gap, options):
                    continue
                overlaps = intersect_intervals(iv_a, iv_b)
                total = sum(s1 - s0 for s0, s1 in overlaps)
                if total < options.min_beam_length:
                    continue
                candidates.append((total, gap, i, j, overlaps))
        # Overlap lengths within the drift of the projection count as equal and
        # the narrower gap wins.  Projecting the lines into a family frame
        # tilted by a fraction of a degree shifts the s ends of two parallel
        # faces by up to gap * sin(angle tolerance), a fraction of a
        # millimetre; without this a stray line far from a face but overlapping
        # the same stretch could edge out the true partner beside it.
        tie = max(1.0, max_gap * math.sin(math.radians(options.angle_tolerance_deg)))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        ordered: list[tuple[float, float, int, int, list[tuple[float, float]]]] = []
        group: list[tuple[float, float, int, int, list[tuple[float, float]]]] = []
        group_max = 0.0
        for item in candidates:
            if group and item[0] < group_max - tie:
                group.sort(key=lambda cand: cand[1])
                ordered.extend(group)
                group = []
            if not group:
                group_max = item[0]
            group.append(item)
        group.sort(key=lambda cand: cand[1])
        ordered.extend(group)
        covered: list[list[tuple[float, float]]] = [[] for _ in lines]
        for _, gap, i, j, overlaps in ordered:
            free = _uncovered(_uncovered(overlaps, covered[i]), covered[j])
            if sum(s1 - s0 for s0, s1 in free) < options.min_beam_length:
                continue
            c_mid = 0.5 * (lines[i][0] + lines[j][0])
            added: list[tuple[float, float]] = []
            for s0, s1 in free:
                if s1 - s0 < options.min_beam_length:
                    continue
                seg = _world(e, n, c_mid, s0, s1)
                beams.append(Beam(seg.p0, seg.p1, width=gap))
                added.append((s0, s1))
            if added:
                covered[i] = merge_intervals(covered[i] + added, 0.0)
                covered[j] = merge_intervals(covered[j] + added, 0.0)
    return beams


def _beams_from_centerlines(segments: list[Segment], options: WaffleReadOptions) -> list[Beam]:
    assert options.beam_width is not None
    samples = [(seg.angle_deg, seg.length) for seg in segments]
    families = direction_families(samples, options.angle_tolerance_deg)
    beams: list[Beam] = []
    for theta, indices in families:
        e, n = _frame(theta)
        projected = []
        for i in indices:
            s0, s1, c = _project_segment(segments[i], e, n)
            projected.append((s0, s1, c))
        lines = _merge_line_intervals(
            projected,
            options.line_tolerance,
            options.face_join_tolerance,
        )
        for c_line, intervals in lines:
            for s0, s1 in intervals:
                if s1 - s0 < options.min_beam_length:
                    continue
                seg = _world(e, n, c_line, s0, s1)
                beams.append(Beam(seg.p0, seg.p1, width=options.beam_width))
    return beams

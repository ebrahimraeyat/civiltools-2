"""Pure-Python helpers for rebar annotation blocks (no AutoCAD / COM imports).

Kept separate from the COM code so the parsing and geometry rules can be
tested anywhere.

``DES1`` designation rule
-------------------------
The number before the diameter symbol (``T``) is the count in the group, the
number after it is the diameter, and an optional ``<n>x`` prefix repeats the
group: ``2x2T12`` = two groups of two T12 = 4 bars, ``4x12T12@20`` = four
groups of 12 T12 at 20 cm.  Parenthesized notes such as ``(T)``, ``(B)`` and
``(ADD)`` are ignored, and the diameter symbol may be ``T``, ``%%c``, ``Ø``...
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

# L=1200 | L=440~840 | L=2.4m | L=240cm (a bare range like 100~700 is accepted too)
RE_DES2_LEN = re.compile(
    r'L\s*=\s*(\d+(?:\.\d+)?)(?:\s*~\s*(\d+(?:\.\d+)?))?\s*(cm|m)?', re.IGNORECASE)
RE_DES2_BARE_RANGE = re.compile(
    r'^\s*(\d+(?:\.\d+)?)\s*~\s*(\d+(?:\.\d+)?)\s*(cm|m)?\s*$', re.IGNORECASE)
# Des3: code letters (optionally a leading digit, e.g. 2EC) + any numbers.
RE_SHAPE_CODE = re.compile(r'^\s*(\d*[A-Za-z]+)(.*)$')
RE_NUM = re.compile(r'\d+(?:\.\d+)?')

# Rebar designation (DES1): optional repeat "2x" / "2×", optional count
# "31", a diameter symbol (T, %%c, Ø, ...) and the diameter "20"; optional
# spacing "@20".  Parenthesized notes such as "(T)", "(B)", "(ADD)" are
# ignored because the pattern only looks for the numbers it needs.
RE_DES1 = re.compile(
    r'(?:(?P<repeat>\d+)\s*[xX×*]\s*)?'
    r'(?:(?P<count>\d+)\s*)?'
    r'(?:%%[cC]|[∅Ø⌀øφΦT])\s*(?P<diameter>\d+)',
    re.IGNORECASE,
)
RE_DES1_SPACING = re.compile(r'@\s*(\d+(?:\.\d+)?)')

STANDARD_SHAPES = ("TI", "TL", "TU")
# Codes whose L1..Ln mapping is known from the template pictures and the
# drawing's own shape legend.  Others are drawn best-effort.
KNOWN_BEND_SHAPES = ("TI", "TL", "TU", "TS", "TC", "TO", "TGM")


def fmt_num(v: float) -> str:
    return str(int(round(v))) if abs(v - round(v)) < 1e-9 else f"{v:g}"


#: Steel density used for the unit weight of a bar (kg/m³).
STEEL_DENSITY = 7850.0


def unit_weight_kg_per_m(diameter_mm: float) -> float:
    """Unit weight of a rebar (kg/m): ρ × π/4 × d² (rounded to 3 decimals)."""
    d_m = float(diameter_mm) / 1000.0
    return round(STEEL_DENSITY * math.pi / 4.0 * d_m ** 2, 3)


@dataclass(frozen=True)
class BarDesignation:
    """``DES1`` read as count / diameter / spacing / repeat.

    The drawing rule is: the number before ``T`` is the number of bars in the
    group, the number after ``T`` is the diameter, and an optional number
    before ``x``/``×`` repeats the whole group (``2x2T12`` = two groups of two
    T12 = 4 bars).  ``count`` stays the per-group count; use ``total_count``
    for the quantity of the annotation.
    """

    count: int | None = None
    diameter: int | None = None
    spacing: float | None = None
    repeat: int = 1

    @property
    def total_count(self) -> int | None:
        """Bars in the whole annotation (``count * repeat``), else ``None``."""
        if self.count is None:
            return None
        return int(self.count) * max(int(self.repeat or 1), 1)


def parse_bar_designation(des1: str | None) -> BarDesignation:
    """Parse ``31T20@20``, ``T20@20``, ``24T20``, ``2x2T12``, ``4x12T12@20``.

    The ``T`` may be any of AutoCAD's diameter symbols (``T``, ``%%c``,
    ``Ø``, ...).  A repeat prefix ``2x`` multiplies the per-group count; the
    count is kept separately in ``count`` and ``repeat``.  Text in parentheses
    such as ``(T)``, ``(B)`` or ``(ADD)`` is ignored.
    """
    text = str(des1 or "")
    match = RE_DES1.search(text)
    if not match:
        return BarDesignation()
    repeat = match.group("repeat")
    count = match.group("count")
    spacing_match = RE_DES1_SPACING.search(text, match.end())
    return BarDesignation(
        count=int(count) if count else None,
        diameter=int(match.group("diameter")),
        spacing=float(spacing_match.group(1)) if spacing_match else None,
        repeat=int(repeat) if repeat else 1,
    )


def parse_length(text: str | None) -> tuple[float, float, float, str] | None:
    """Parse DES2 -> ``(mean_cm, min_cm, max_cm, display_text)``.

    A range is averaged: ``L=100~700`` gives mean 400 (``440~840`` -> 640);
    the display text keeps the original range.
    """
    source = text or ""
    m = RE_DES2_LEN.search(source) or RE_DES2_BARE_RANGE.match(source)
    if not m:
        return None
    k = 100.0 if (m.group(3) or "").lower() == "m" else 1.0
    a = float(m.group(1)) * k
    if m.group(2):
        b = float(m.group(2)) * k
        lo, hi = min(a, b), max(a, b)
        return (lo + hi) / 2.0, lo, hi, f"{fmt_num(lo)}~{fmt_num(hi)}"
    return a, a, a, fmt_num(a)


@dataclass(frozen=True)
class RebarTextDesignation:
    """One plain Text/MText rebar annotation read from the drawing.

    It carries the same fields a listofer ``DES1``/``DES2`` block does, so
    every command reads the drawing text with one rule.  ``count`` is the
    total number of bars (a ``2x`` repeat prefix is already applied),
    ``length_cm`` the mean length in centimetres.
    """

    count: int | None = None
    diameter: int | None = None
    spacing: float | None = None
    length_cm: float | None = None

    @property
    def has_designation(self) -> bool:
        """True when the text names a rebar diameter."""
        return self.diameter is not None

    @property
    def has_rebar(self) -> bool:
        """True when the text names both a count and a diameter."""
        return self.count is not None and self.diameter is not None

    @property
    def has_length(self) -> bool:
        """True when the text carries an ``L=...`` length."""
        return self.length_cm is not None


def parse_rebar_text(text: str | None) -> RebarTextDesignation:
    """Parse a plain Text/MText rebar annotation.

    Examples:
    ``4∅20@25`` -> count 4, diameter 20, spacing 25;
    ``1Ø20(TOP)`` -> count 1, diameter 20 (parenthesized notes are ignored);
    ``L=2.8m`` -> length 280 cm;
    ``1Ø20(TOP) L=2.8m`` -> both parts from one text.
    The designation and the length reuse :func:`parse_bar_designation` and
    :func:`parse_length`, the same helpers the listofer block annotations use.
    """
    source = str(text or "")
    designation = parse_bar_designation(source)
    length = parse_length(source)
    return RebarTextDesignation(
        count=designation.total_count,
        diameter=designation.diameter,
        spacing=designation.spacing,
        length_cm=length[0] if length else None,
    )


def parse_shape(text: str | None) -> tuple[str, list[float]]:
    """Parse Des3 -> ``(CODE, [numbers])``.

    ``TL40`` -> ('TL', [40]); ``TO135,85`` -> ('TO', [135, 85]);
    ``TGM,100,200,300`` -> ('TGM', [100, 200, 300]); ``2EC,`` -> ('2EC', []).
    Empty text -> ('TI', []).
    """
    text = (text or "").strip()
    if not text:
        return "TI", []
    m = RE_SHAPE_CODE.match(text)
    if not m:
        return "TI", []
    return m.group(1).upper(), [float(x) for x in RE_NUM.findall(m.group(2))]


def shape_bends(code: str, params: list[float]) -> list[float]:
    """Bend / leg lengths (cm) implied by the Des3 numbers."""
    if code == "TI":
        return []
    if code == "TL":
        return params[:1]
    if code in ("TU", "TC"):          # symmetric legs when only one number
        if len(params) >= 2:
            return params[:2]
        return [params[0]] * 2 if params else []
    if code == "TS":
        return params[:2]
    return list(params)


def shape_code_of(rd) -> str:
    """Shape code of a rebar row (``"TO"``), falling back to ``shape_type``."""
    code = str(getattr(rd, "shape_code", "") or "").strip()
    if code:
        return code.upper()
    st = str(getattr(rd, "shape_type", "") or "").strip().upper()
    return {"I": "TI", "L": "TL", "U": "TU"}.get(st, st or "TI")


def shape_block_name(code: str) -> str:
    """Name of the drawing block that pictures *code* (``"TI"``, ``"TO"``...)."""
    code = (code or "TI").strip().upper()
    return {"I": "TI", "L": "TL", "U": "TU"}.get(code, code)


def shape_layout(
    code: str,
    params: list[float] | None,
    total: float,
) -> tuple[dict[str, float], list[str]]:
    """Map a shape code to the ``L1..Ln`` attribute values of its block.

    The convention is the one used by the drawing's own shape legend, where
    ``L`` (the total length) is always the sum of every leg:

    ``TI``  ``[L]``
    ``TL``  ``[L-a, a]``
    ``TU``  ``[L-a-b, a, b]``      (both legs on the same side)
    ``TS``  ``[L-a-b, a, b]``      (legs on opposite sides)
    ``TC``  ``[L-2h, h]``          (closed tie, one leg)
    ``TO``  ``[a, b, (L-2(a+b))/2]``  (closed tie, 135-degree hooks)
    ``TGM`` ``[a, b, c, L-2(a+b+c)]``

    Returns the values in tag order plus any contradiction found (a leg that
    would come out negative, clamped to zero).
    """
    code = (code or "TI").strip().upper()
    total = float(total or 0.0)
    nums = [float(p) for p in (params or [])]
    warnings: list[str] = []

    def leg(name: str, value: float) -> float:
        if value < -1e-9:
            if total > 0.0:
                warnings.append(
                    f"shape {code}: {name} would be {fmt_num(value)} cm "
                    f"(L={fmt_num(total)}); clamped to 0"
                )
            return 0.0
        return value

    if code == "TI" or not nums:
        return {"L1": max(total, 0.0)}, warnings

    if code == "TL":
        a = nums[0]
        return {"L1": leg("L1", total - a), "L2": leg("L2", a)}, warnings

    if code in ("TU", "TS"):
        a, b = (nums[0], nums[1]) if len(nums) >= 2 else (nums[0], nums[0])
        return {
            "L1": leg("L1", total - a - b),
            "L2": leg("L2", a),
            "L3": leg("L3", b),
        }, warnings

    if code == "TC":
        h = nums[0]
        return {"L1": leg("L1", total - 2.0 * h), "L2": leg("L2", h)}, warnings

    if code == "TO":
        a, b = (nums[0], nums[1]) if len(nums) >= 2 else (nums[0], nums[0])
        return {
            "L1": leg("L1", a),
            "L2": leg("L2", b),
            "L3": leg("L3", (total - 2.0 * (a + b)) / 2.0),
        }, warnings

    if code == "TGM" and len(nums) >= 3:
        a, b, c = nums[0], nums[1], nums[2]
        return {
            "L1": leg("L1", a),
            "L2": leg("L2", b),
            "L3": leg("L3", c),
            "L4": leg("L4", total - 2.0 * (a + b + c)),
        }, warnings

    # Unknown code: the straight part carries the rest of the length.
    values = {"L1": leg("L1", total - sum(nums))}
    for i, v in enumerate(nums):
        values[f"L{i + 2}"] = leg(f"L{i + 2}", v)
    if len(nums) == 1:
        values["L3"] = values["L2"]
    return values, warnings


def shape_attr_values(
    code: str,
    params: list[float] | None,
    total: float,
) -> dict[str, str]:
    """``shape_layout`` formatted for AutoCAD / ezdxf attribute values."""
    layout, _warnings = shape_layout(code, params, total)
    return {tag: fmt_num(value) for tag, value in layout.items()}


def shape_type_from_code(code: str) -> str:
    """TI/TL/TU -> 'I'/'L'/'U' (compatible with the original code); others keep the code."""
    return code[1] if code in STANDARD_SHAPES else code


def model_to_cm_factor(unit: str, drawing_scale: float) -> float:
    """Drawn length (model units) -> real length in cm.

    cm drawing: x * scale.  mm drawing: x * scale / 10.
    """
    return float(drawing_scale) * (1.0 if unit == "cm" else 0.1)


# ---------------------------------------------------------------- geometry
def _seg_info(p, a, b) -> tuple[float, float]:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 <= 1e-18 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / l2))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(p[0] - cx, p[1] - cy), math.atan2(dy, dx)


def nearest_on_path(p, pts) -> tuple[float, float]:
    """Return ``(distance, segment_angle_rad)`` of the segment nearest to *p*."""
    best = (float("inf"), 0.0)
    for a, b in zip(pts, pts[1:]):
        d, ang = _seg_info(p, a, b)
        if d < best[0]:
            best = (d, ang)
    return best


def axial_diff(a: float, b: float) -> float:
    """Smallest angle between two undirected directions, 0..pi/2."""
    d = abs(a - b) % math.pi
    return min(d, math.pi - d)


def path_length(pts) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


# ------------------------------------------------------------------ leaders
def match_blocks_to_leaders(
    blocks,
    leaders,
    *,
    tol_abs: float = 5.0,
    tol_rel: float = 0.25,
) -> dict[int, tuple[int, float, tuple[float, float], tuple[float, float]]]:
    """Assign annotation blocks to leaders, one-to-one.

    Parameters
    ----------
    blocks : sequence of ``(x, y)``
        Insertion points of the rebar annotation blocks (``DES1`` + ``DES2``).
    leaders : sequence of ``(p1_xy, p2_xy)``
        The two endpoints of every leader, **in any order** (``AcDbLeader`` and
        ``AcDbMLeader`` report their vertices differently across AutoCAD
        versions, so the order is resolved here).
    tol_abs : float
        Minimum tolerance (drawing units) for the block -> leader distance.
    tol_rel : float
        Additional tolerance as a fraction of the leader length, so long
        leaders still reach their block.

    Returns
    -------
    dict
        ``{block_index: (leader_index, distance, tail_xy, arrow_xy)}``.

        ``tail_xy`` is the leader endpoint that touches the block and
        ``arrow_xy`` is the tip pointing at the drawn rebar.  Each leader is
        used by at most one block and each block gets at most one leader, so a
        dense drawing cannot steal a neighbour's leader.  Closest pairs win.

    Notes
    -----
    The matching is greedy on distance: all block/leader pairs inside the
    tolerance are sorted by distance and consumed in that order.  This is
    deterministic and, for the annotation layouts found in practice, identical
    to the optimal (Hungarian) assignment.
    """
    candidates: list[tuple[float, int, int, tuple[float, float], tuple[float, float]]] = []
    for bi, bp in enumerate(blocks):
        bx, by = float(bp[0]), float(bp[1])
        for li, (p1, p2) in enumerate(leaders):
            d1 = math.hypot(p1[0] - bx, p1[1] - by)
            d2 = math.hypot(p2[0] - bx, p2[1] - by)
            if d1 <= d2:
                near, far, dist = p1, p2, d1
            else:
                near, far, dist = p2, p1, d2
            length = math.hypot(far[0] - near[0], far[1] - near[1])
            if dist <= max(tol_abs, tol_rel * length):
                candidates.append(
                    (dist, bi, li, (float(near[0]), float(near[1])),
                     (float(far[0]), float(far[1])))
                )

    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    assigned: dict[int, tuple[int, float, tuple[float, float], tuple[float, float]]] = {}
    used_leaders: set[int] = set()
    for dist, bi, li, tail, arrow in candidates:
        if bi in assigned or li in used_leaders:
            continue
        assigned[bi] = (li, dist, tail, arrow)
        used_leaders.add(li)
    return assigned


def split_warnings(
    *,
    errors=(),
    warnings=(),
    error_warnings=(),
    info_warnings=(),
) -> tuple[list[str], list[str]]:
    """Split collected messages into ``(red_errors, yellow_infos)``.

    ``errors`` (missing count / diameter / length) and ``error_warnings`` (a
    real contradiction in the drawing, e.g. ``L=`` disagreeing with the drawn
    rebar) are blocking and shown in red.  ``warnings`` (parsing notes such as
    "Des3 empty; TI assumed") and ``info_warnings`` (algorithmic notes such as
    "no leader attached") are advisory and shown in yellow.
    """
    red: list[str] = []
    if errors:
        red.append(f"missing {', '.join(str(e) for e in errors)}")
    red.extend(str(m) for m in error_warnings if m)

    yellow = [str(m) for m in warnings if m]
    yellow.extend(str(m) for m in info_warnings if m)
    return red, yellow

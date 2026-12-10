"""Pure-Python helpers for longitudinal-rebar blocks (no AutoCAD / COM imports).

Kept separate from the COM code so the parsing and geometry rules can be
tested anywhere.
"""

from __future__ import annotations

import math
import re

# L=1200 | L=440~840 | L=2.4m | L=240cm
RE_DES2_LEN = re.compile(
    r'L\s*=\s*(\d+(?:\.\d+)?)(?:\s*~\s*(\d+(?:\.\d+)?))?\s*(cm|m)?', re.IGNORECASE)
# Des3: code letters (optionally a leading digit, e.g. 2EC) + any numbers.
RE_SHAPE_CODE = re.compile(r'^\s*(\d*[A-Za-z]+)(.*)$')
RE_NUM = re.compile(r'\d+(?:\.\d+)?')

STANDARD_SHAPES = ("TI", "TL", "TU")
# Codes whose "L1 = total - bends, L2.. = bends" mapping is known from the
# template pictures (TI, TL, TU, TS, TC).  Others are drawn best-effort.
KNOWN_BEND_SHAPES = ("TI", "TL", "TU", "TS", "TC")


def fmt_num(v: float) -> str:
    return str(int(round(v))) if abs(v - round(v)) < 1e-9 else f"{v:g}"


def parse_length(text: str | None) -> tuple[float, float, float, str] | None:
    """Parse DES2 -> ``(mean_cm, min_cm, max_cm, display_text)``.

    ``L=440~840`` gives mean 640 and display ``"440~840"``.
    """
    m = RE_DES2_LEN.search(text or "")
    if not m:
        return None
    k = 100.0 if (m.group(3) or "").lower() == "m" else 1.0
    a = float(m.group(1)) * k
    if m.group(2):
        b = float(m.group(2)) * k
        lo, hi = min(a, b), max(a, b)
        return (lo + hi) / 2.0, lo, hi, f"{fmt_num(lo)}~{fmt_num(hi)}"
    return a, a, a, fmt_num(a)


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

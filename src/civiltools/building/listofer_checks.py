"""Drawing-error finders for the rebar listofer: one checker per rebar type.

The listofer trusts the annotation blocks (``DES1``/``DES2``/``Des3``/``n``).
This module goes the other way: for one rebar type at a time it reads what the
drawing itself shows and reports where the annotation disagrees with it.  The
same rows feed the listofer later, so a check that passes here is a row the
listofer can trust.

Conventions (measured on the real foundation drawing)
-----------------------------------------------------
* A U-shaped bar (``TU``) is drawn as a bracket mark on a ``U TOP``/``U BOT``
  layer; its drawn path length equals ``L=`` (cm) times the drawing factor.
* A closed stirrup (``TO135,85``) is drawn as a bundle of short parallel
  strokes on the ``KHAMOT`` layer; each stroke's length equals the first leg
  (the width, ``135``), and ``L=`` is the closed perimeter ``2 * (a + b)``
  plus the two hooks.
* The bar row is dimensioned with a linear dimension whose measured span
  contains the mark and whose text sits beside the annotation block.  The
  dimension's direction is read from its bounding box, not from
  ``Rotation``, which reads 0 on vertical dimensions too.
* A row of ``n`` bars at spacing ``s`` spans ``(n - 1) * s`` centre to centre,
  so the dimension / spacing + 1 is the expected count.  A bar may also sit
  half a spacing inside the element, hence ``COUNT_TOL_BARS``.

Only pure Python lives here; the COM scan is in
:mod:`civiltools.building.rebar_drawing_checker`.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from civiltools.building.rebar_block_parsing import shape_layout

# Rebar-type codes, in the drawing's own Des3 notation.
U_SHAPE = "TU"
TO_SHAPE = "TO"

#: A written count may be off by one bar because the last bar can sit half a
#: spacing inside the element instead of exactly on it.
COUNT_TOL_BARS = 1.0
#: Drawn length tolerance: 1 % of the bar length, never below this (cm).
LENGTH_TOL_CM = 3.0
LENGTH_TOL_REL = 0.01

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"

# ``31T20@20`` -> count 31, diameter 20, spacing 20
RE_DES1_COUNTED = re.compile(r"(\d+)\s*T\s*(\d+)\s*@\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
# ``T20@20`` -> diameter 20, spacing 20 (the count is only in ``n``)
RE_DES1_SPACING_ONLY = re.compile(r"T\s*(\d+)\s*@\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
# ``24T20`` -> count 24, diameter 20 (no spacing)
RE_DES1_COUNTED_BARE = re.compile(r"(\d+)\s*T\s*(\d+)", re.IGNORECASE)


def fmt(value: float | None, digits: int = 2) -> str:
    """Format a number for an issue message (``430`` not ``430.000001``)."""
    if value is None:
        return "?"
    return f"{round(float(value), digits):g}"


# ------------------------------------------------------------------ parsing
@dataclass(frozen=True)
class BarDesignation:
    """``DES1`` read as count / diameter / spacing (any of them may be absent)."""

    count: int | None = None
    diameter: int | None = None
    spacing: float | None = None


def parse_bar_designation(des1: str | None) -> BarDesignation:
    """Read ``31T20@20``, ``T20@20`` or ``24T20`` (no spacing)."""
    text = str(des1 or "")
    match = RE_DES1_COUNTED.search(text)
    if match:
        return BarDesignation(int(match.group(1)), int(match.group(2)),
                               float(match.group(3)))
    match = RE_DES1_SPACING_ONLY.search(text)
    if match:
        return BarDesignation(None, int(match.group(1)), float(match.group(2)))
    match = RE_DES1_COUNTED_BARE.search(text)
    if match:
        return BarDesignation(int(match.group(1)), int(match.group(2)), None)
    match = re.search(r"T\s*(\d+)", text, re.IGNORECASE)
    if match:
        return BarDesignation(None, int(match.group(1)), None)
    return BarDesignation()


# -------------------------------------------------------------------- rows
@dataclass
class UBarRow:
    """One U-shaped bar group as read from the drawing.

    ``count`` is the ``n`` attribute, ``stated_count`` the number written in
    ``DES1`` (``31`` in ``31T20@20``).  ``drawn_cm`` is the drawn mark's path
    length, converted with the drawing factor; ``dim_cm`` is the length of the
    dimension line that crosses that mark.
    """

    pos: str = ""
    count: int | None = None
    stated_count: int | None = None
    diameter: int | None = None
    spacing_cm: float | None = None
    length_cm: float | None = None
    drawn_cm: float | None = None
    dim_cm: float | None = None
    shape_code: str = U_SHAPE
    block_xy: tuple[float, float] | None = None
    shape_text: str = ""
    block_id: int | None = None


@dataclass(frozen=True)
class RebarIssue:
    """One drawing mistake (or a note that the check could not run)."""

    kind: str                       # "TU"
    check: str                      # "count" | "length" | "attribute" | "geometry"
    severity: str                   # SEVERITY_ERROR | SEVERITY_WARNING
    message: str
    pos: str = ""
    block_xy: tuple[float, float] | None = None


# ------------------------------------------------------------------- checks
def _written_count(row: UBarRow | StirrupRow) -> int | None:
    """The count a reader sees on the drawing (``DES1``), else the block's ``n``."""
    return row.stated_count if row.stated_count is not None else row.count


def u_shape_expected_count(dim_cm: float | None, spacing_cm: float | None) -> float | None:
    """Bars that fit in *dim_cm* at *spacing_cm*: ``dim / spacing + 1``.

    This is the count the drawing implies; both bars of the element sit on the
    dimension line, hence the ``+ 1``.
    """
    if not dim_cm or not spacing_cm or spacing_cm <= 0.0:
        return None
    return float(dim_cm) / float(spacing_cm) + 1.0


def check_u_shape(
    row: UBarRow,
    *,
    count_tol_bars: float = COUNT_TOL_BARS,
    length_tol_cm: float = LENGTH_TOL_CM,
    length_tol_rel: float = LENGTH_TOL_REL,
) -> list[RebarIssue]:
    """Every mistake this U-shaped bar group shows in the drawing."""
    issues: list[RebarIssue] = []
    kind = row.shape_code or U_SHAPE

    def error(check: str, message: str) -> None:
        issues.append(RebarIssue(kind=kind, check=check, severity=SEVERITY_ERROR,
                                 message=message, pos=row.pos, block_xy=row.block_xy))

    def warning(check: str, message: str) -> None:
        issues.append(RebarIssue(kind=kind, check=check, severity=SEVERITY_WARNING,
                                 message=message, pos=row.pos, block_xy=row.block_xy))

    # ---- count written twice (DES1 and n) -------------------------------
    if row.count is not None and row.stated_count is not None \
            and row.count != row.stated_count:
        error("attribute",
              f"n={row.count} but DES1 states {row.stated_count} bar(s)")

    # ---- count implied by the dimension line ----------------------------
    expected = u_shape_expected_count(row.dim_cm, row.spacing_cm)
    if expected is None:
        if row.dim_cm is None:
            warning("geometry",
                    "no dimension line crosses this U bar, so the count cannot "
                    "be checked")
        elif row.spacing_cm is None:
            warning("count", "DES1 states no spacing (@), so the count cannot be checked")
    elif _written_count(row) is not None \
            and abs(_written_count(row) - expected) > count_tol_bars:
        written = _written_count(row)
        error("count",
              f"{written} bar(s) are written but the dimension {fmt(row.dim_cm)} cm "
              f"with {fmt(row.spacing_cm)} cm spacing makes {fmt(expected)} bar(s)")

    # ---- drawn length against L= ---------------------------------------
    if row.length_cm is None:
        warning("length", "DES2 states no L=, so the bar length cannot be checked")
    elif row.drawn_cm is None:
        warning("collection", "no drawn U shape found for this row")
    else:
        tol = max(length_tol_cm, length_tol_rel * max(row.length_cm, 0.0))
        if abs(row.drawn_cm - row.length_cm) > tol:
            error("length",
                  f"L={fmt(row.length_cm)} cm but the drawn U bar is "
                  f"{fmt(row.drawn_cm)} cm")

    return issues


def check_u_shapes(rows, **kwargs) -> list[RebarIssue]:
    """``check_u_shape`` over every row."""
    issues: list[RebarIssue] = []
    for row in rows:
        issues.extend(check_u_shape(row, **kwargs))
    return issues


# ------------------------------------------------------------------ stirrups
@dataclass
class StirrupRow:
    """One closed stirrup (``TO``) group as read from the drawing.

    ``legs_cm`` are the two side lengths written in ``Des3``: ``TO135,85``
    gives ``(135, 85)`` - the width and height of the closed rectangle.  The
    stirrup is drawn as a bundle of short parallel strokes whose length equals
    the first leg, so ``drawn_cm`` is compared with ``legs_cm[0]``.
    ``length_cm`` is ``L=`` from ``DES2`` and ``dim_cm`` the dimension line
    that crosses the mark, exactly as for a U bar.
    """

    pos: str = ""
    count: int | None = None
    stated_count: int | None = None
    diameter: int | None = None
    spacing_cm: float | None = None
    length_cm: float | None = None
    drawn_cm: float | None = None
    legs_cm: tuple[float, ...] = ()
    dim_cm: float | None = None
    shape_code: str = TO_SHAPE
    block_xy: tuple[float, float] | None = None
    shape_text: str = ""
    block_id: int | None = None


def stirrup_hook_cm(length_cm: float | None,
                    legs_cm: tuple[float, ...] | list[float]) -> float | None:
    """Length of each closing hook of a closed stirrup: ``(L - 2(a+b)) / 2``.

    ``None`` when ``L=`` or the two legs are not stated.  The formula itself
    lives in :func:`civiltools.building.rebar_block_parsing.shape_layout` (the
    same rule the listofer draws the ``TO`` block with), which clamps a
    negative hook to zero; :func:`check_to_stirrup` reports that contradiction
    from ``shape_layout``'s warnings.
    """
    if length_cm is None or len(legs_cm) < 2:
        return None
    values, _warnings = shape_layout(TO_SHAPE, list(legs_cm), length_cm)
    return float(values.get("L3", 0.0))


def check_to_stirrup(
    row: StirrupRow,
    *,
    count_tol_bars: float = COUNT_TOL_BARS,
    length_tol_cm: float = LENGTH_TOL_CM,
    length_tol_rel: float = LENGTH_TOL_REL,
) -> list[RebarIssue]:
    """Every mistake this closed-stirrup (``TO``) group shows in the drawing.

    Same rules as :func:`check_u_shape` for the count (the dimension line over
    the stirrups divided by the spacing, plus one) and the count written twice
    (``n`` and ``DES1``), plus the stirrup's own two checks:

    * ``L=`` must be at least the perimeter ``2 * (a + b)`` of the closed
      rectangle (the rest is the two hooks);
    * the drawn strokes' length must equal the first leg ``a`` of ``Des3``.
    """
    issues: list[RebarIssue] = []
    kind = row.shape_code or TO_SHAPE

    def error(check: str, message: str) -> None:
        issues.append(RebarIssue(kind=kind, check=check, severity=SEVERITY_ERROR,
                                 message=message, pos=row.pos, block_xy=row.block_xy))

    def warning(check: str, message: str) -> None:
        issues.append(RebarIssue(kind=kind, check=check, severity=SEVERITY_WARNING,
                                 message=message, pos=row.pos, block_xy=row.block_xy))

    # ---- count written twice (DES1 and n) -------------------------------
    if row.count is not None and row.stated_count is not None \
            and row.count != row.stated_count:
        error("attribute",
              f"n={row.count} but DES1 states {row.stated_count} bar(s)")

    # ---- count implied by the dimension line ----------------------------
    expected = u_shape_expected_count(row.dim_cm, row.spacing_cm)
    if expected is None:
        if row.dim_cm is None:
            warning("geometry",
                    "no dimension line crosses this stirrup, so the count cannot "
                    "be checked")
        elif row.spacing_cm is None:
            warning("count", "DES1 states no spacing (@), so the count cannot be checked")
    elif _written_count(row) is not None \
            and abs(_written_count(row) - expected) > count_tol_bars:
        written = _written_count(row)
        error("count",
              f"{written} stirrup(s) are written but the dimension {fmt(row.dim_cm)} cm "
              f"with {fmt(row.spacing_cm)} cm spacing makes {fmt(expected)}")

    # ---- closed rectangle: L= against 2 * (a + b) -----------------------
    if len(row.legs_cm) < 2:
        warning("shape",
                "DES3 states no stirrup legs (TO width,height), so the closed "
                "size cannot be checked")
    if row.length_cm is None:
        warning("length", "DES2 states no L=, so the stirrup length cannot be checked")
    elif len(row.legs_cm) >= 2:
        _values, shape_warnings = shape_layout(
            TO_SHAPE, list(row.legs_cm), row.length_cm)
        a, b = float(row.legs_cm[0]), float(row.legs_cm[1])
        if shape_warnings:
            error("length",
                  f"L={fmt(row.length_cm)} cm is shorter than the closed stirrup "
                  f"perimeter 2*({fmt(a)}+{fmt(b)}) = {fmt(2.0 * (a + b))} cm")

    # ---- drawn strokes against the first leg of Des3 --------------------
    if len(row.legs_cm) >= 2:
        if row.drawn_cm is None:
            warning("collection", "no drawn stirrup mark found for this row")
        else:
            leg = float(row.legs_cm[0])
            tol = max(length_tol_cm, length_tol_rel * max(leg, 0.0))
            if abs(row.drawn_cm - leg) > tol:
                error("length",
                      f"TO states a leg of {fmt(leg)} cm but the drawn stirrup "
                      f"lines are {fmt(row.drawn_cm)} cm")

    return issues


def check_to_stirrups(rows, **kwargs) -> list[RebarIssue]:
    """``check_to_stirrup`` over every row."""
    issues: list[RebarIssue] = []
    for row in rows:
        issues.extend(check_to_stirrup(row, **kwargs))
    return issues


# --------------------------------------------------------------- pairing
def cluster_strokes(
    strokes: list[tuple[tuple[float, float, float, float], float]],
    *,
    perp_tol: float = 0.5,
    length_rel_tol: float = 0.02,
) -> list[list[int]]:
    """Group the ``KHAMOT`` strokes that belong to one stirrup mark.

    *strokes* is ``[(bbox, length), ...]``.  Two strokes belong together when
    they are parallel (same axis), have the same length (within 2 %) and span
    (along the stroke) and sit within half a drawing unit of each other across
    the stroke.  Separate stirrups are several units apart, so this never
    merges two of them.

    Returns lists of stroke indices, one list per stirrup mark.
    """
    n = len(strokes)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    info = []
    for bbox, length in strokes:
        x0, y0, x1, y1 = bbox
        width, height = x1 - x0, y1 - y0
        axis = "v" if height >= width else "h"
        if axis == "v":
            along_lo, along_hi = y0, y1
            perp = (x0 + x1) / 2.0
        else:
            along_lo, along_hi = x0, x1
            perp = (y0 + y1) / 2.0
        info.append((axis, float(length), along_lo, along_hi, perp))

    for i in range(n):
        ai, li, lo_i, hi_i, pi = info[i]
        for j in range(i + 1, n):
            aj, lj, lo_j, hi_j, pj = info[j]
            if ai != aj:
                continue
            if abs(li - lj) > length_rel_tol * max(li, lj):
                continue
            overlap = min(hi_i, hi_j) - max(lo_i, lo_j)
            if overlap < 0.5 * min(li, lj):
                continue
            if abs(pi - pj) > perp_tol:
                continue
            union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


@dataclass
class Mark:
    """A drawn shape mark: its bounding box and path length (cm)."""

    cx: float
    cy: float
    length_cm: float | None = None
    layer: str = ""
    bbox: tuple[float, float, float, float] | None = field(default=None, repr=False)


def pair_marks_with_blocks(
    marks: list[Mark],
    blocks: list[tuple[float, float]],
    *,
    row_tol: float = 4.0,
    col_tol: float = 3.0,
) -> list[tuple[int, int | None]]:
    """Bind every mark to the block that sits next to it on the same row.

    The rebar block is written beside its bar, so a candidate pair needs
    ``|dy| <= row_tol`` and ``|dx| <= col_tol``.  Candidates are then taken in
    order of actual distance: the near pair claims the mark and the block
    first.  Rows in this drawing hold one block per mark, so the honest pairs
    are the short ones; the caps stop a crowded sheet from chaining a mark to a
    block two foundations away (which reads as a wrong length and a wrong
    count).

    Returns ``(mark_index, block_index_or_None)`` in mark order; each block is
    used by at most one mark.
    """
    pairs: list[tuple[int, int | None]] = [(mi, None) for mi in range(len(marks))]
    if not marks or not blocks:
        return pairs

    candidates: list[tuple[float, int, int]] = []
    for mi, mark in enumerate(marks):
        for bi, (bx, by) in enumerate(blocks):
            dy = abs(mark.cy - by)
            dx = abs(mark.cx - bx)
            if dy <= row_tol and dx <= col_tol:
                candidates.append((math.hypot(dx, dy), mi, bi))
    candidates.sort()

    taken_marks: set[int] = set()
    taken_blocks: set[int] = set()
    for _dist, mi, bi in candidates:
        if mi in taken_marks or bi in taken_blocks:
            continue
        pairs[mi] = (mi, bi)
        taken_marks.add(mi)
        taken_blocks.add(bi)
    return pairs


def issues_table(issues: list[RebarIssue], *, with_xy: bool = False) -> list[list[str]]:
    """``[["POS", "Kind", "Check", "Severity", "Message"], ...]`` for the UI.

    ``with_xy`` appends the annotation block's coordinates, which is how the
    drafter finds the row in the drawing.
    """
    header = ["POS", "Kind", "Check", "Severity", "Message"]
    if with_xy:
        header.append("XY")
    rows = [header]
    for issue in issues:
        row = [issue.pos, issue.kind, issue.check, issue.severity, issue.message]
        if with_xy:
            row.append(_fmt_xy(issue.block_xy))
        rows.append(row)
    return rows


def _fmt_xy(xy: tuple[float, float] | None) -> str:
    if not xy:
        return ""
    return f"({float(xy[0]):.0f}, {float(xy[1]):.0f})"

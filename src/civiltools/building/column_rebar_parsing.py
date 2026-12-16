"""Pure helpers for the column rebar listofer (no AutoCAD / COM imports).

Everything here is unit-testable headless; the COM side lives in
:mod:`civiltools.building.column_rebar_listofer`.

Drawing model (measured on the real column drawing)
---------------------------------------------------
* Each column elevation is drawn between a ``COLUMN Cn`` title and the next
  title to its right, so the titles are the column boundaries in X.
* ``(N Columns)`` sits right under its title and states how many identical
  columns of that type the sheet contains.
* A rebar annotation is a block carrying ``PO``, ``DES1``, ``DES2``, ``DES3``
  and ``N``.
* ``DES1`` is either a longitudinal designation (``16T20`` = 16 bars of T20
  **per column**) or a stirrup designation (``T12@12`` = T12 at 12 cm).  A
  repeat prefix multiplies the group (``2x2T12`` = 4 bars).
* Shear bars are the ones with a spacing (``@``) or any non-main shape:
  closed ties (``TO`` / ``TC``), zigzag/multi-bend bars (``TS`` / ``TGM``),
  or a short U shape (``TU``, T12 or smaller and under 3 m).  Main bars have
  one of the three main shapes ``TI`` / ``TL`` / ``TU``; a long T12 bar such
  as ``2x2T12 L=1660`` is therefore still a main bar.
* ``N`` is the **total** quantity and already includes the column multiplier:
  on the real drawing C1 has 2 columns and annotates ``16T20`` with ``N=32``,
  C2 has 1 column and ``20T20`` with ``N=20``, C3 has 3 columns and ``20T20``
  with ``N=60``.  The multiplier is therefore a **check**, never a second
  multiplication.
* The leader of a longitudinal annotation is horizontal: its first vertex is
  the arrow tip sitting exactly on the drawn bar and its last vertex is the
  tail under the text.  One leader can serve several blocks, because the
  drawing writes ``16T20+4T25`` as two blocks over a single leader.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from civiltools.building.rebar_block_parsing import (
    BarDesignation,
    nearest_on_path,
    parse_bar_designation,
    parse_shape,
    path_length,
)

# --------------------------------------------------------------- patterns
# "%%UCOLUMN C1" / "COLUMN_C1".  The separator is mandatory so that the plural
# "(2 Columns)" is never mistaken for a title.
RE_COLUMN_TITLE = re.compile(r"\bCOLUMN[\s_\-]+([A-Za-z0-9_.\-]+)", re.IGNORECASE)
# "(2 Columns)" / "3 COLUMNS" / "(1 Column)"
RE_COLUMN_COUNT = re.compile(r"\(?\s*(\d+)\s+COLUMNS?\s*\)?", re.IGNORECASE)
# "T12@12" -> "12"
RE_SPACING = re.compile(r"@\s*(\d+(?:\.\d+)?)")
RE_UNDERLINE_CODE = re.compile(r"%%[uUoOkK]")
RE_DIAMETER_CODE = re.compile(r"%%[cC]")

#: A ``(N Columns)`` text belongs to the title above it.  Anything farther
#: than this (drawing units) is an unrelated text, not a multiplier.
COUNT_TITLE_MAX_DIST = 5.0

#: Two annotations with identical attributes this close are one annotation
#: inserted twice (the real drawing has such duplicates next to the section).
DEDUPE_TOL = 0.5

LONGITUDINAL = "longitudinal"
STIRRUP = "stirrup"
#: The only shapes a main (longitudinal) bar can have.
MAIN_SHAPES = ("TI", "TL", "TU")
#: Non-main shape codes: always a shear bar, even without an ``@`` spacing.
STIRRUP_SHAPES = ("TC", "TO", "TS", "TGM")
#: U-shaped shear bars (``TU``) are recognised by size and length: main bars
#: are usually T14 and larger, shear bars T12 and smaller and under 3 m.
STIRRUP_U_SHAPES = ("TU",)
STIRRUP_MAX_DIAMETER = 12
STIRRUP_MAX_LENGTH_CM = 300.0


# ------------------------------------------------------------------ texts
def clean_text(text: str | None) -> str:
    """Strip AutoCAD ``%%`` formatting codes (``%%UCOLUMN C1`` -> ``COLUMN C1``)."""
    out = RE_UNDERLINE_CODE.sub("", str(text or ""))
    out = RE_DIAMETER_CODE.sub("Ø", out)
    return " ".join(out.split()).strip()


@dataclass
class ColumnInfo:
    """One column type: its title, the multiplier and its place in the sheet."""

    name: str
    x: float
    y: float
    count: int | None = None          # from "(N Columns)"
    count_text: str = ""
    title_text: str = ""
    notes: list[str] = field(default_factory=list)


def parse_column_titles(
    texts: list[tuple[str, float, float]],
) -> list[ColumnInfo]:
    """Build the column list from the sheet's texts, left to right.

    *texts* is ``(text, x, y)`` for every Text/MText entity.  Each
    ``(N Columns)`` is attached to the nearest title, and a title that ends up
    with two different multipliers keeps the first one and records a note.
    """
    columns: list[ColumnInfo] = []
    counts: list[tuple[int, float, float, str]] = []

    for text, x, y in texts:
        clean = clean_text(text)
        if not clean:
            continue
        title = RE_COLUMN_TITLE.search(clean)
        if title is not None:
            columns.append(
                ColumnInfo(
                    name=title.group(1).upper(),
                    x=float(x),
                    y=float(y),
                    title_text=clean,
                )
            )
            continue
        count = RE_COLUMN_COUNT.search(clean)
        if count is not None:
            counts.append((int(count.group(1)), float(x), float(y), clean))

    if not columns:
        return columns

    for value, x, y, text in counts:
        nearest = min(columns, key=lambda c: math.hypot(c.x - x, c.y - y))
        if math.hypot(nearest.x - x, nearest.y - y) > COUNT_TITLE_MAX_DIST:
            continue
        if nearest.count is None:
            nearest.count = value
            nearest.count_text = text
        elif nearest.count != value:
            nearest.notes.append(
                f"two multipliers stated ({nearest.count} and {value}); "
                f"kept {nearest.count}"
            )

    columns.sort(key=lambda c: c.x)
    return columns


def assign_column(
    x: float, columns: list[ColumnInfo], tol: float = 0.5
) -> ColumnInfo | None:
    """Return the column whose title is the last one left of *x*.

    The titles are left-aligned over their elevation, so the greatest title X
    that does not pass *x* (plus *tol*) is the column the point belongs to.
    """
    if not columns:
        return None
    ordered = sorted(columns, key=lambda c: c.x)
    chosen = ordered[0]
    for column in ordered:
        if column.x - tol <= x:
            chosen = column
        else:
            break
    return chosen


# ----------------------------------------------------------- annotations
def annotation_kind(
    des1: str | None,
    des3: str | None = None,
    length_cm: float | None = None,
    diameter: int | None = None,
) -> str:
    """Classify an annotation as ``STIRRUP`` (shear) or ``LONGITUDINAL`` (main).

    * an ``@`` spacing is always a shear designation;
    * main bars have one of the main shapes ``TI`` / ``TL`` / ``TU``; every
      other shape (``TS``, ``TGM``, ``TC``, ``TO``) is a shear bar;
    * a U-shaped bar (``TU``) is shear when its diameter is T12 or smaller and
      its length is under 3 m; a T12 bar with a long length (``2x2T12
      L=1660``) is a main bar.
    """
    if "@" in str(des1 or ""):
        return STIRRUP
    code, _params = parse_shape(des3)
    if code not in MAIN_SHAPES:
        return STIRRUP
    if code in STIRRUP_U_SHAPES:
        designation: BarDesignation = parse_bar_designation(des1)
        dia = diameter if diameter is not None else designation.diameter
        if (
            dia is not None
            and dia <= STIRRUP_MAX_DIAMETER
            and length_cm is not None
            and length_cm <= STIRRUP_MAX_LENGTH_CM
        ):
            return STIRRUP
    return LONGITUDINAL


def spacing_of(des1: str | None) -> str:
    """The spacing text of a stirrup designation (``T12@12`` -> ``"12"``)."""
    match = RE_SPACING.search(str(des1 or ""))
    return match.group(1) if match else ""


def dedupe_annotations(
    entries: list[dict],
    tol: float = DEDUPE_TOL,
) -> tuple[list[dict], list[tuple[dict, dict]]]:
    """Drop annotations inserted twice at the same place.

    Two entries are the same annotation when every attribute matches **and**
    they sit within *tol* of each other.  Returns ``(kept, [(kept, dropped)])``
    so the caller can report every merge instead of silently losing a row.
    """
    kept: list[dict] = []
    dropped: list[tuple[dict, dict]] = []
    seen: dict[tuple, list[dict]] = {}

    for entry in entries:
        key = (
            entry.get("column", ""),
            str(entry.get("pos", entry.get("attrs", {}).get("PO", ""))),
            str(entry.get("des1", entry.get("attrs", {}).get("DES1", ""))),
            str(entry.get("des2", entry.get("attrs", {}).get("DES2", ""))),
            str(entry.get("des3", entry.get("attrs", {}).get("DES3", ""))),
            entry.get("n", entry.get("attrs", {}).get("N")),
        )
        twin = None
        for other in seen.get(key, []):
            if math.hypot(
                float(other["x"]) - float(entry["x"]),
                float(other["y"]) - float(entry["y"]),
            ) <= tol:
                twin = other
                break
        if twin is not None:
            dropped.append((twin, entry))
            continue
        seen.setdefault(key, []).append(entry)
        kept.append(entry)

    return kept, dropped


def verify_count(
    n: int | None,
    per_column_count: int | None,
    column_count: int | None,
) -> str | None:
    """Check ``N`` against ``DES1 count x (N Columns)``.

    Returns a message when the two disagree, ``None`` when the drawing is
    consistent or the comparison is not possible (stirrup designations carry
    no per-column count).
    """
    if n is None:
        return "the N attribute is empty; the quantity is unknown"
    if per_column_count is None or column_count is None:
        return None
    expected = int(per_column_count) * int(column_count)
    if int(n) != expected:
        return (
            f"N={n} but DES1 states {per_column_count} bar(s) x "
            f"{column_count} column(s) = {expected}"
        )
    return None


# --------------------------------------------------------------- leaders
def _distance_to_curves(
    point: tuple[float, float],
    curves: list[tuple[list[tuple[float, float]], tuple[float, float, float, float]]],
    tol: float,
) -> float:
    """Nearest distance from *point* to any curve, ignoring far-away ones."""
    px, py = float(point[0]), float(point[1])
    best = math.inf
    for pts, bbox in curves:
        if (px < bbox[0] - tol or px > bbox[2] + tol
                or py < bbox[1] - tol or py > bbox[3] + tol):
            continue
        distance, _angle = nearest_on_path((px, py), pts)
        if distance < best:
            best = distance
            if best <= 1e-9:
                break
    return best


def resolve_leader_arrow(
    points: list[tuple[float, float]],
    curves: list[tuple[list[tuple[float, float]], tuple[float, float, float, float]]],
    tol: float,
) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
    """Return ``(arrow, tail)`` for one leader.

    AutoCAD stores a leader from its arrow head to its tail, so the first
    vertex is the arrow by default.  The drawn bars settle the ambiguous
    cases: when exactly one end sits on a curve, that end is the arrow.
    """
    if not points:
        return None, None
    if len(points) == 1:
        point = (float(points[0][0]), float(points[0][1]))
        return point, point

    head = (float(points[0][0]), float(points[0][1]))
    tail = (float(points[-1][0]), float(points[-1][1]))
    if not curves:
        return head, tail

    head_distance = _distance_to_curves(head, curves, tol)
    tail_distance = _distance_to_curves(tail, curves, tol)
    if tail_distance < head_distance and tail_distance <= tol:
        return tail, head
    return head, tail


def match_blocks_to_leaders_multi(
    blocks: list[tuple[float, float]],
    leaders: list[dict],
    *,
    tol_abs: float = 2.0,
    tol_rel: float = 0.3,
) -> dict[int, tuple[int, float, tuple[float, float], tuple[float, float]]]:
    """Attach every block to its nearest leader; many blocks may share one.

    Unlike :func:`civiltools.building.rebar_block_parsing.match_blocks_to_leaders`
    this is deliberately **not** one-to-one: the drawing writes
    ``16T20+4T25`` as two blocks above one leader, and both must reach the bar
    the arrow points at.

    *leaders* holds ``{"pts": [(x, y), ...], "arrow": (x, y), "tail": (x, y)}``.
    Returns ``{block_index: (leader_index, distance, tail, arrow)}``.
    """
    assigned: dict[
        int, tuple[int, float, tuple[float, float], tuple[float, float]]
    ] = {}
    if not blocks or not leaders:
        return assigned

    lengths = [path_length(ld["pts"]) for ld in leaders]
    for index, point in enumerate(blocks):
        px, py = float(point[0]), float(point[1])
        best: tuple[float, int] | None = None
        for leader_index, leader in enumerate(leaders):
            distance, _angle = nearest_on_path((px, py), leader["pts"])
            tol = max(tol_abs, tol_rel * lengths[leader_index])
            if distance <= tol and (best is None or distance < best[0] - 1e-12):
                best = (distance, leader_index)
        if best is None:
            continue
        leader = leaders[best[1]]
        assigned[index] = (best[1], best[0], leader["tail"], leader["arrow"])
    return assigned

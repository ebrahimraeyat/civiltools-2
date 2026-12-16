"""POS summary of rebar annotations for the listofer drawn in AutoCAD.

The drawing annotates bars per element: the same position (``PO``) appears on
many elements with the same specification, and the listofer needs one row per
POS with the bar counts added up.  :func:`summarize_pos_items` does that merge.

When bars sharing a POS disagree in specification (diameter, spacing, length
or shape) they are not merged - each specification keeps its own row and the
rows carry a conflict note - so a wrong total never hides behind one POS row.
Items without a POS fall back to the specification grouping.

Pure Python only; the AutoCAD selection / point / drawing side lives in
:mod:`civiltools.building.longitudinal_rebar_from_dwg`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from civiltools.building.listofer_checks import fmt, parse_bar_designation

#: Header row of the POS summary table drawn in AutoCAD.
POS_TABLE_HEADERS = ["POS", "Shape", "Bar", "L (cm)", "Cnt"]


@dataclass
class PosItem:
    """One annotation to summarise: its POS, count and bar specification."""

    pos: str = ""
    count: int | None = None
    diameter: int | None = None
    spacing_cm: float | None = None
    length_cm: float | None = None
    shape: str = ""                 # Des3 text: TU30, TO135,85, TL40 ...
    block_id: int | None = None
    block_xy: tuple[float, float] | None = None


@dataclass
class PosSummaryRow:
    """One row of the POS summary: one POS, total count, one specification."""

    pos: str
    count: int | None
    diameter: int | None = None
    spacing_cm: float | None = None
    length_cm: float | None = None
    shape: str = ""
    merged: int = 1                 # annotations added together in this row
    conflict: str = ""              # non-empty when the POS members disagreed


def _spec_key(item: PosItem) -> tuple:
    """The specification two annotations must share to be added together."""
    shape = str(item.shape or "").strip().upper()
    return (
        item.diameter,
        None if item.length_cm is None else round(float(item.length_cm), 2),
        None if item.spacing_cm is None else round(float(item.spacing_cm), 2),
        shape,
    )


def _description(item: PosItem) -> str:
    bar = f"T{item.diameter}" if item.diameter is not None else "T?"
    if item.spacing_cm is not None:
        bar += f"@{fmt(item.spacing_cm)}"
    length = f" L={fmt(item.length_cm)}" if item.length_cm is not None else ""
    shape = f" {item.shape}" if item.shape else ""
    return f"{bar}{length}{shape}"


def _pos_sort_key(pos: str) -> tuple:
    match = re.match(r"\s*(-?\d+(?:\.\d+)?)", pos or "")
    if match:
        return (0, float(match.group(1)), pos)
    return (1, 0.0, pos or "")


def _sum_or_none(members: list[PosItem]) -> int | None:
    if not members or any(m.count is None for m in members):
        return None
    return sum(int(m.count) for m in members)


def summary_row(pos: str, members: list[PosItem],
                conflict: str = "") -> PosSummaryRow:
    """Build one :class:`PosSummaryRow` from the members that share a spec."""
    first = members[0]
    return PosSummaryRow(
        pos=pos,
        count=_sum_or_none(members),
        diameter=first.diameter,
        spacing_cm=first.spacing_cm,
        length_cm=first.length_cm,
        shape=first.shape,
        merged=len(members),
        conflict=conflict,
    )


def summarize_pos_items(items: Iterable[PosItem]) -> list[PosSummaryRow]:
    """One row per POS with its counts added up.

    Bars that share a POS are added together only when they also share their
    specification (diameter, spacing, length, shape).  When a POS holds
    disagreeing bars each specification keeps its own row and the rows carry
    a ``conflict`` message, matching
    :func:`civiltools.building.listofer_grouping.group_longitudinal_rebars_by_pos`.
    Bars without a POS are grouped by specification.
    """
    groups: dict[str, list[PosItem]] = {}
    without_pos: list[PosItem] = []
    for item in items:
        pos = str(item.pos or "").strip()
        if not pos:
            without_pos.append(item)
        else:
            groups.setdefault(pos, []).append(item)

    rows: list[PosSummaryRow] = []
    for pos, members in groups.items():
        specs: dict[tuple, list[PosItem]] = {}
        for member in members:
            specs.setdefault(_spec_key(member), []).append(member)

        if len(specs) == 1:
            conflict = ""
            if any(m.count is None for m in members):
                conflict = f"POS {pos}: a member has no count; counts were not merged"
            rows.append(summary_row(pos, members, conflict))
            continue

        detail = ", ".join(sorted({_description(m) for m in members}))
        conflict = f"POS {pos}: bars disagree ({detail}); counts were not merged"
        for spec_members in specs.values():
            rows.append(summary_row(pos, spec_members, conflict))

    spec_groups: dict[tuple, list[PosItem]] = {}
    for member in without_pos:
        spec_groups.setdefault(_spec_key(member), []).append(member)
    for spec_members in spec_groups.values():
        rows.append(summary_row("", spec_members))

    rows.sort(key=lambda row: (
        _pos_sort_key(row.pos),
        str(row.shape or "").upper(),
        row.diameter if row.diameter is not None else -1,
        row.length_cm if row.length_cm is not None else -1.0,
    ))
    return rows


def pos_table_values(rows: list[PosSummaryRow]) -> list[list[str]]:
    """Cell texts of the POS summary table body, one row per POS."""
    values: list[list[str]] = []
    for row in rows:
        bar = ""
        if row.diameter is not None:
            bar = f"T{row.diameter}"
            if row.spacing_cm:
                bar += f"@{fmt(row.spacing_cm)}"
        values.append([
            row.pos or "-",
            row.shape or "-",
            bar or "-",
            fmt(row.length_cm) if row.length_cm is not None else "?",
            str(row.count) if row.count is not None else "?",
        ])
    return values


# ------------------------------------------------------- source converters
def pos_items_from_u_rows(rows: Iterable) -> list[PosItem]:
    """Summary items from the U-bar rows of the drawing checker."""
    items: list[PosItem] = []
    for row in rows:
        if row.block_xy is None:
            continue   # a drawn mark without an annotation block
        items.append(PosItem(
            pos=str(row.pos or ""),
            count=row.stated_count if row.stated_count is not None else row.count,
            diameter=row.diameter,
            spacing_cm=row.spacing_cm,
            length_cm=row.length_cm,
            shape=row.shape_text or row.shape_code,
            block_id=row.block_id,
            block_xy=row.block_xy,
        ))
    return items


def pos_items_from_stirrup_rows(rows: Iterable) -> list[PosItem]:
    """Summary items from the stirrup (``TO``) rows of the drawing checker."""
    items: list[PosItem] = []
    for row in rows:
        if row.block_xy is None:
            continue
        shape = row.shape_text
        if not shape and row.legs_cm:
            legs = ",".join(fmt(leg) for leg in row.legs_cm[:2])
            shape = f"{row.shape_code}{legs}"
        items.append(PosItem(
            pos=str(row.pos or ""),
            count=row.stated_count if row.stated_count is not None else row.count,
            diameter=row.diameter,
            spacing_cm=row.spacing_cm,
            length_cm=row.length_cm,
            shape=shape or row.shape_code,
            block_id=row.block_id,
            block_xy=row.block_xy,
        ))
    return items


def pos_items_from_rebar_data(rows: Iterable) -> list[PosItem]:
    """Summary items from parsed listofer rows (column / longitudinal data)."""
    items: list[PosItem] = []
    for rd in rows:
        des1 = str(getattr(rd, "des1", "") or "")
        designation = parse_bar_designation(des1)
        spacing = designation.spacing
        if spacing is None:
            raw = str(getattr(rd, "spacing", "") or "").strip()
            try:
                spacing = float(raw) if raw else None
            except ValueError:
                spacing = None
        shape = str(getattr(rd, "des3", "") or "").strip()
        if not shape:
            shape_type = str(getattr(rd, "shape_type", "") or "").strip()
            shape = f"T{shape_type}" if shape_type else ""
        items.append(PosItem(
            pos=str(getattr(rd, "pos", "") or "").strip(),
            count=(
                getattr(rd, "count", None)
                if getattr(rd, "count", None) is not None
                else designation.total_count
            ),
            diameter=getattr(rd, "diameter", None),
            spacing_cm=spacing,
            length_cm=getattr(rd, "length", None),
            shape=shape,
            block_id=getattr(rd, "block_id", None),
        ))
    return items

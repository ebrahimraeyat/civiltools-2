"""Group identical listofer rows for stirrup / longitudinal schedules.

Pure helpers (no AutoCAD / Qt). Table drawers accept a ``view_mode`` option:

* ``"detailed"`` — one row per parsed item (no merge)
* ``"grouped"`` — merge identical bars into one row
* ``"both"`` — draw both tables (default)

Grouping keys
-------------
Longitudinal
    diameter (mm), total length (cm), shape type (``I`` / ``L`` / ``U``)

Stirrup
    diameter (mm), single cutting length (m), beam width B (cm),
    beam height H (cm)

Aggregation
-----------
* ``count`` / zone count is **summed**
* ``pos`` keeps the **first** item in the group
* derived totals (weight, total length) are recomputed after the merge
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from copy import deepcopy
from typing import Literal, TypeVar

from civiltools.building.extract_stirrups_from_dwg import (
    BeamDimensions,
    StirrupZone,
    calculate_unit_weight,
)
from civiltools.building.longitudinal_rebar_from_dwg import LongitudinalRebarData

ListoferViewMode = Literal["detailed", "grouped", "both"]
DEFAULT_LISTOFER_VIEW_MODE: ListoferViewMode = "both"
VALID_LISTOFER_VIEW_MODES: frozenset[str] = frozenset({"detailed", "grouped", "both"})

T = TypeVar("T")


def normalize_listofer_view_mode(mode: str | None) -> ListoferViewMode:
    """Return a valid view mode; default is ``both``."""
    if mode is None or str(mode).strip() == "":
        return DEFAULT_LISTOFER_VIEW_MODE
    key = str(mode).strip().lower()
    if key not in VALID_LISTOFER_VIEW_MODES:
        allowed = ", ".join(sorted(VALID_LISTOFER_VIEW_MODES))
        raise ValueError(f"Invalid listofer view_mode {mode!r}; expected one of: {allowed}")
    return key  # type: ignore[return-value]


def iter_listofer_views(
    items: Sequence[T],
    group_fn: Callable[[Sequence[T]], list[T]],
    view_mode: str | None = DEFAULT_LISTOFER_VIEW_MODE,
) -> list[tuple[ListoferViewMode, list[T]]]:
    """Expand *view_mode* into one or two ``(label, rows)`` pairs.

    Labels are ``\"detailed\"`` and/or ``\"grouped\"`` so callers can title
    separate tables or DXF outputs.
    """
    mode = normalize_listofer_view_mode(view_mode)
    detailed = list(items)
    if mode == "detailed":
        return [("detailed", detailed)]
    grouped = group_fn(detailed)
    if mode == "grouped":
        return [("grouped", grouped)]
    return [("detailed", detailed), ("grouped", grouped)]


def _round_key(value: float | int | None, ndigits: int) -> float | None:
    if value is None:
        return None
    return round(float(value), ndigits)


def longitudinal_group_key(rd: LongitudinalRebarData) -> tuple:
    """Key: diameter + total length + shape (I/L/U)."""
    shape = (rd.shape_type or "I").strip().upper() or "I"
    return (
        int(rd.diameter) if rd.diameter is not None else None,
        _round_key(rd.length, 3),
        shape,
    )


def stirrup_group_key(zone: StirrupZone) -> tuple:
    """Key: diameter + single length + beam B + beam H."""
    beam = zone.beam or BeamDimensions()
    return (
        int(round(float(zone.diameter or 0.0))),
        _round_key(zone.single_length, 3),
        _round_key(beam.width, 3),
        _round_key(beam.height, 3),
    )


def group_longitudinal_rebars(
    rebars: Iterable[LongitudinalRebarData],
) -> list[LongitudinalRebarData]:
    """Merge longitudinal bars that share diameter, length, and shape.

    * ``count`` is summed
    * ``pos`` is taken from the first member
    * incomplete rows (missing diameter/length/count) stay unmerged as-is
    """
    groups: OrderedDict[tuple, LongitudinalRebarData] = OrderedDict()
    passthrough: list[LongitudinalRebarData] = []

    for rd in rebars:
        if rd.diameter is None or rd.length is None or rd.count is None:
            passthrough.append(deepcopy(rd))
            continue
        key = longitudinal_group_key(rd)
        if key not in groups:
            groups[key] = deepcopy(rd)
            continue
        target = groups[key]
        target.count = int(target.count or 0) + int(rd.count or 0)
        # Keep first pos; append raw texts for traceability.
        if rd.raw_texts:
            target.raw_texts = list(target.raw_texts) + list(rd.raw_texts)
        if rd.errors:
            target.errors = list(dict.fromkeys([*target.errors, *rd.errors]))
        if rd.warnings:
            target.warnings = list(dict.fromkeys([*target.warnings, *rd.warnings]))
        target.check_completeness()

    return list(groups.values()) + passthrough


def longitudinal_pos_group_key(rd: LongitudinalRebarData) -> tuple:
    """Key: **POS only**.

    The drawing already classifies bars by position, so the listofer must not
    invent a second classification.
    """
    return (str(rd.pos or "").strip(),)


def _longitudinal_spec(rd: LongitudinalRebarData) -> tuple:
    """The bar specification that must be identical inside one POS."""
    shape = (rd.shape_type or "I").strip().upper() or "I"
    return (
        int(rd.diameter) if rd.diameter is not None else None,
        _round_key(rd.length, 3),
        shape,
    )


def group_longitudinal_rebars_by_pos(
    rebars: Iterable[LongitudinalRebarData],
) -> list[LongitudinalRebarData]:
    """Merge bars that share a POS and sum their counts.

    POS is the only key.  Every bar inside one POS must also share diameter,
    length and shape; when they do not, the members are **not** merged - each is
    kept as its own row and flagged - so the conflict stays visible instead of
    hiding behind a wrong summed count.  The flagged rows carry a red
    ``error_warnings`` entry when the row type supports it, which is what the
    listofer draws its warning circles from.

    Bars without a POS fall back to the specification grouping, so a drawing
    that omits the ``PO`` attribute still produces a useful summary.
    """
    groups: OrderedDict[str, list[LongitudinalRebarData]] = OrderedDict()
    without_pos: list[LongitudinalRebarData] = []

    for rd in rebars:
        pos = str(rd.pos or "").strip()
        if not pos or rd.diameter is None or rd.length is None or rd.count is None:
            without_pos.append(rd)
            continue
        groups.setdefault(pos, []).append(rd)

    merged: list[LongitudinalRebarData] = []
    for pos, members in groups.items():
        specs = {_longitudinal_spec(m) for m in members}
        if len(specs) == 1:
            target = deepcopy(members[0])
            target.count = sum(int(m.count or 0) for m in members)
            for member in members[1:]:
                if member.raw_texts:
                    target.raw_texts = list(target.raw_texts) + list(member.raw_texts)
                if member.errors:
                    target.errors = list(
                        dict.fromkeys([*target.errors, *member.errors])
                    )
                if member.warnings:
                    target.warnings = list(
                        dict.fromkeys([*target.warnings, *member.warnings])
                    )
            target.check_completeness()
            merged.append(target)
            continue

        detail = ", ".join(
            sorted(
                f"T{_longitudinal_spec(m)[0]} L={_longitudinal_spec(m)[1]}"
                for m in members
            )
        )
        message = f"POS {pos}: bars disagree ({detail}); counts were not merged"
        for member in members:
            row = deepcopy(member)
            bucket = getattr(row, "error_warnings", None)
            if isinstance(bucket, list):
                if message not in bucket:
                    bucket.append(message)
            elif message not in row.warnings:
                row.warnings.append(message)
            merged.append(row)

    # Bars without a POS cannot be grouped by position, so fall back to the
    # specification grouping instead of listing every bar separately.
    return merged + group_longitudinal_rebars(without_pos)


def column_group_key(rd: LongitudinalRebarData) -> tuple:
    """Key: column + POS + kind + diameter + total length + shape (+ spacing).

    The column name is part of the key because two columns routinely reuse the
    same POS numbers.  The kind keeps a stirrup and a longitudinal bar with the
    same diameter and length in separate rows.

    A stirrup also keeps its own ``DES1``, because ``T12@10`` and ``T12@12`` cut
    to the same length are still two different ties; merging them would print
    one of the spacings for both.
    """
    shape = (rd.shape_type or "I").strip().upper() or "I"
    kind = str(getattr(rd, "kind", "") or "").strip()
    des1 = str(rd.des1 or "").strip() if kind == "stirrup" else ""
    return (
        str(getattr(rd, "column", "") or "").strip(),
        str(rd.pos or "").strip(),
        kind,
        int(rd.diameter) if rd.diameter is not None else None,
        _round_key(rd.length, 3),
        shape,
        des1,
    )


def group_column_rebars(
    rebars: Iterable[LongitudinalRebarData],
) -> list[LongitudinalRebarData]:
    """Merge the column listofer rows and sum their counts.

    Rows merge only when column, POS, kind, diameter, length and shape all
    agree, which is what turns the per-storey annotations (``32T20 L=400`` at
    three levels) into one ``96T20 L=400`` row.  A row with a missing diameter,
    length or count is kept as it is, so an incomplete annotation still shows
    up in the table instead of disappearing.
    """
    groups: OrderedDict[tuple, LongitudinalRebarData] = OrderedDict()
    passthrough: list[LongitudinalRebarData] = []

    for rd in rebars:
        if rd.diameter is None or rd.length is None or rd.count is None:
            passthrough.append(deepcopy(rd))
            continue
        key = column_group_key(rd)
        if key not in groups:
            groups[key] = deepcopy(rd)
            continue
        target = groups[key]
        target.count = int(target.count or 0) + int(rd.count or 0)
        if rd.raw_texts:
            target.raw_texts = list(target.raw_texts) + list(rd.raw_texts)
        if rd.errors:
            target.errors = list(dict.fromkeys([*target.errors, *rd.errors]))
        if rd.warnings:
            target.warnings = list(dict.fromkeys([*target.warnings, *rd.warnings]))
        for name in ("error_warnings", "info_warnings"):
            incoming = getattr(rd, name, None)
            if incoming:
                bucket = getattr(target, name, None)
                if isinstance(bucket, list):
                    bucket.extend(
                        m for m in incoming if m not in bucket
                    )
        target.check_completeness()

    return list(groups.values()) + passthrough


def group_stirrup_zones(zones: Iterable[StirrupZone]) -> list[StirrupZone]:
    """Merge stirrup zones that share diameter, single length, B, and H.

    * ``count`` is summed
    * ``pos`` is taken from the first member
    * ``total_length`` / ``total_weight`` are recomputed from the summed count
    * spacing / zone_length / zone_type keep the first member's values
    """
    groups: OrderedDict[tuple, StirrupZone] = OrderedDict()
    passthrough: list[StirrupZone] = []

    for zone in zones:
        if float(zone.diameter or 0.0) <= 0.0 or float(zone.single_length or 0.0) <= 0.0:
            passthrough.append(deepcopy(zone))
            continue
        key = stirrup_group_key(zone)
        if key not in groups:
            groups[key] = deepcopy(zone)
            continue
        target = groups[key]
        target.count = int(target.count or 0) + int(zone.count or 0)
        target.has_add = bool(target.has_add or zone.has_add)
        target.add_count = int(target.add_count or 0) + int(zone.add_count or 0)
        if zone.raw_texts:
            target.raw_texts = list(target.raw_texts) + list(zone.raw_texts)
        if zone.text_ids:
            target.text_ids = list(target.text_ids) + list(zone.text_ids)
        if zone.errors:
            target.errors = list(dict.fromkeys([*target.errors, *zone.errors]))

        # Recompute quantity fields from summed count.
        target.total_length = round(float(target.count) * float(target.single_length), 3)
        if target.unit_weight <= 0.0 and target.diameter > 0:
            target.unit_weight = calculate_unit_weight(target.diameter)
        target.total_weight = round(target.total_length * float(target.unit_weight), 2)

    return list(groups.values()) + passthrough

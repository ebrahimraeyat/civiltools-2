"""Fast listofer-only pass over the civilTools rebar annotation blocks.

This is an *additive* path next to the checking listofers: it reads the same
annotation blocks (``DES1`` / ``DES2`` / ``DES3`` / ``PO`` attributes) but does
**not** verify the drawn rebar, leaders, counts or anything else.  Every row is
taken from the block attributes only, like the old VBA listofer dialog.

Speed comes from doing much less work than the checking pass:

* only ``INSERT`` block references are visited (an AutoCAD selection-set
  filter when available, otherwise a ModelSpace pass that ignores every other
  entity type);
* attributes are read once and cached in memory so the dialog can switch
  block names or renumber without scanning the drawing again;
* no leaders, curves, dimensions or column titles are collected, and no
  geometric matching is run.

The parsing of a row and the table layout are reused from the existing
listofer modules so the output stays consistent with the rest of civilTools.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from civiltools.building import listofer_summary
from civiltools.building.column_rebar_parsing import (
    LONGITUDINAL,
    STIRRUP,
    annotation_kind,
)
from civiltools.building.longitudinal_rebar_sheet_listofer import (
    LongitudinalRebarDataV2,
    LongitudinalRebarExtractor,
)

#: Temporary selection-set name used while scanning block references.
SCAN_SELECTION_SET = "CIVILTOOLS_FAST_LISTOFER_SCAN"


@dataclass
class FastListoferRow(LongitudinalRebarDataV2):
    """One bar parsed from block attributes, without any drawing checks."""

    kind: str = LONGITUDINAL

    def description(self) -> str:
        """Table text: ``32T20 L=650`` for a bar, ``T12@12 L=300`` for a tie."""
        if self.diameter is None:
            return ""
        length = f"L={self.length:g}" if self.length is not None else ""
        if self.kind == STIRRUP:
            return f"{self.des1.strip()} {length}".strip()
        if self.count is None:
            return f"T{self.diameter} {length}".strip()
        return f"{self.count}T{self.diameter} {length}".strip()


def pos_sort_key(pos: str | None) -> tuple[int, float, str]:
    """Sort POS numbers numerically (``2`` before ``10``), then by text."""
    text = str(pos or "").strip()
    match = re.match(r"\s*(-?\d+(?:\.\d+)?)", text)
    if match:
        return (0, float(match.group(1)), text)
    return (1, 0.0, text)


class FastListoferExtractor(LongitudinalRebarExtractor):
    """Scan, parse and summarise annotation blocks without checking them."""

    data_class = FastListoferRow
    group_function_name = "group_longitudinal_rebars_by_pos"

    def __init__(
        self,
        doc: Any = None,
        unit: str = "cm",
        drawing_scale: float = 1.0,
        text_height: float | None = None,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("block_scale", 0.0)
        super().__init__(
            doc=doc,
            unit=unit,
            drawing_scale=drawing_scale,
            **kwargs,
        )
        self.text_height = text_height
        # Cached blocks from the last scan: the dialog filters these instead
        # of going back to AutoCAD on every click.
        self.entries: list[dict[str, Any]] = []
        self.block_counts: dict[str, int] = {}

    # ------------------------------------------------------------ scanning
    def wait_for_document(self, tries: int = 120, delay: float = 0.25) -> bool:
        """Wait until AutoCAD accepts COM calls (same retry as the base)."""
        return super().wait_for_document(tries=tries, delay=delay)

    def _select_inserts(self) -> list[Any] | None:
        """All top-level INSERT references via an AutoCAD selection set.

        Returns ``None`` when the COM selection-set API is unavailable so the
        caller can fall back to the ModelSpace loop.
        """
        try:
            ssets = self.doc.SelectionSets
        except Exception:
            return None
        try:
            import pythoncom
            import win32com.client
        except Exception:
            return None

        ss = None
        try:
            try:
                old = ssets.Item(SCAN_SELECTION_SET)
                old.Delete()
            except Exception:
                pass
            ss = ssets.Add(SCAN_SELECTION_SET)
            filter_type = win32com.client.VARIANT(
                pythoncom.VT_ARRAY | pythoncom.VT_I2, (0,)
            )
            filter_data = win32com.client.VARIANT(
                pythoncom.VT_ARRAY | pythoncom.VT_VARIANT, ("INSERT",)
            )
            ss.Select(5, None, None, filter_type, filter_data)  # acSelectionSetAll
            return [ss.Item(i) for i in range(ss.Count)]
        except Exception:
            return None
        finally:
            if ss is not None:
                try:
                    ss.Delete()
                except Exception:
                    pass

    def _iter_block_references(self):
        """Yield every top-level block reference with the fewest COM calls."""
        refs = self._select_inserts()
        if refs is not None:
            for obj in refs:
                yield obj
            return

        try:
            msp = self.doc.ModelSpace
            count = int(msp.Count)
        except Exception:
            return
        for i in range(count):
            try:
                obj = self._dispatch(msp.Item(i))
                if obj.ObjectName == "AcDbBlockReference":
                    yield obj
            except Exception:
                continue

    def scan_blocks(self) -> list[dict[str, Any]]:
        """Read the annotation blocks (DES1 + DES2) once and cache them.

        Only block references are visited; leaders, drawn bars, dimensions and
        texts are ignored because this listofer does not check them.
        """
        self.entries = []
        self.block_index = {}
        self.block_counts = {}
        self.rebars = []
        self.wait_for_document()
        for raw in self._iter_block_references():
            try:
                obj = self._dispatch(raw)
                if not obj.HasAttributes:
                    continue
            except Exception:
                continue
            try:
                attrs, ip = self._read_attributes(obj)
                attrs = self._normalise_attrs(attrs)
            except Exception:
                continue
            if "DES1" not in attrs or "DES2" not in attrs:
                continue
            name = self._block_name_of(obj)
            layer = self._block_layer_of(obj)
            try:
                rot = float(obj.Rotation)
            except Exception:
                rot = 0.0
            try:
                handle = str(obj.Handle or "")
            except Exception:
                handle = ""
            try:
                obj_id = int(obj.ObjectID)
            except Exception:
                obj_id = None
            entry = {
                "id": obj_id,
                "name": name,
                "layer": layer,
                "attrs": attrs,
                "ip": ip,
                "rot": rot,
                "handle": handle,
                "object": obj,
            }
            self.entries.append(entry)
            self.block_index.setdefault(name, []).append(entry)
            self.block_counts[name] = self.block_counts.get(name, 0) + 1
        return self.entries

    def entries_for_blocks(
        self, block_names: set[str] | list[str] | tuple[str, ...] | None
    ) -> list[dict[str, Any]]:
        """Cached entries whose block name is in *block_names* (case-insensitive)."""
        if not block_names:
            return list(self.entries)
        wanted = {str(name).strip().lower() for name in block_names}
        return [e for e in self.entries if str(e.get("name", "")).lower() in wanted]

    def block_summary(self) -> list[tuple[str, int]]:
        """``(block_name, count)`` for every valid annotation block type."""
        return sorted(self.block_counts.items(), key=lambda item: (-item[1], item[0]))

    # ------------------------------------------------------------- parsing
    def parse_entries(
        self, entries: list[dict[str, Any]] | None = None
    ) -> list[FastListoferRow]:
        """Parse cached entries without running any drawing checks."""
        source = self.entries if entries is None else entries
        self.leaders = []
        self._leader_for = {}
        self.rebars = []
        for entry in source:
            rd = self._parse_one(entry)
            rd.kind = annotation_kind(
                rd.des1, rd.des3, length_cm=rd.length, diameter=rd.diameter
            )
            # This pass is listofer-only: drop every check/warning produced by
            # the shared parser so nothing is reported or exported as an error.
            rd.errors = []
            rd.warnings = []
            rd.error_warnings = []
            rd.info_warnings = []
            rd.complete = True
            self.rebars.append(rd)
        self.rebars.sort(key=self._sort_key)
        return self.rebars

    @staticmethod
    def _longitudinal_row_values(
        row_no: int,
        rd: LongitudinalRebarDataV2,
        dias: list[int],
    ) -> list[str]:
        values = LongitudinalRebarExtractor._longitudinal_row_values(
            row_no, rd, dias
        )
        if isinstance(rd, FastListoferRow):
            values[1] = rd.pos or "-"
            values[2] = rd.description()
        return values

    def pos_summary(self) -> list[listofer_summary.PosSummaryRow]:
        """POS summary rows (one row per POS, counts added up)."""
        items = listofer_summary.pos_items_from_rebar_data(self.rebars)
        return listofer_summary.summarize_pos_items(items)

    def grouped_rows(self) -> list[LongitudinalRebarDataV2]:
        """Full listofer rows merged by POS, ordered by POS number."""
        from civiltools.building import listofer_grouping as grouping

        rows = grouping.group_longitudinal_rebars_by_pos(self.rebars)
        for row in rows:
            if isinstance(row, FastListoferRow):
                row.kind = annotation_kind(
                    row.des1, row.des3, length_cm=row.length, diameter=row.diameter
                )
        return sorted(
            rows,
            key=lambda rd: (
                pos_sort_key(rd.pos),
                float(rd.length or 0.0),
                str(getattr(rd, "shape_code", "") or ""),
            ),
        )

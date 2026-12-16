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
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from civiltools.building import listofer_summary
from civiltools.building import longitudinal_rebar_from_dwg as _base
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
#: Attribute tag that carries the position number in civilTools blocks.
POS_ATTRIBUTE = "PO"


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



def plan_renumber(
    entries: list[dict[str, Any]],
    start: int = 1,
) -> list[tuple[dict[str, Any], str]]:
    """Return ``(entry, new_pos)`` pairs for renumbering existing positions.

    Blocks sharing the same old POS keep sharing one new number.  Existing
    POS values are numbered in natural order starting at *start*; blocks with
    an empty POS each receive their own new number after them.  Pure helper so
    the numbering rule can be tested without AutoCAD.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    empty: list[dict[str, Any]] = []
    for entry in entries:
        attrs = entry.get("attrs") or {}
        old_pos = str(attrs.get(POS_ATTRIBUTE, "") or "").strip()
        if old_pos:
            groups.setdefault(old_pos, []).append(entry)
        else:
            empty.append(entry)

    pairs: list[tuple[dict[str, Any], str]] = []
    number = int(start)
    for old_pos in sorted(groups, key=pos_sort_key):
        for entry in groups[old_pos]:
            pairs.append((entry, str(number)))
        number += 1
    for entry in empty:
        pairs.append((entry, str(number)))
        number += 1
    return pairs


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

    # --------------------------------------------------------- renumbering
    def apply_renumber(
        self,
        entries: list[dict[str, Any]] | None = None,
        start: int = 1,
    ) -> int:
        """Write new POS numbers into the ``PO`` attributes of the blocks.

        Returns the number of blocks whose attribute was changed.  The cached
        entries and parsed rows are updated too, so exports and tables made
        afterwards use the new numbers.
        """
        source = self.entries if entries is None else entries
        pairs = plan_renumber(source, start)
        updated = 0
        for entry, new_pos in pairs:
            attrs = entry.setdefault("attrs", {})
            old_pos = str(attrs.get(POS_ATTRIBUTE, "") or "").strip()
            attrs[POS_ATTRIBUTE] = new_pos
            if old_pos != new_pos and self._write_pos_attribute(entry, new_pos):
                updated += 1
        pos_by_id = {
            entry.get("id"): str((entry.get("attrs") or {}).get(POS_ATTRIBUTE, ""))
            for entry in source
        }
        for rd in self.rebars:
            block_id = getattr(rd, "block_id", None)
            if block_id in pos_by_id:
                rd.pos = pos_by_id[block_id]
        return updated

    def _write_pos_attribute(self, entry: dict[str, Any], value: str) -> bool:
        """Set the PO attribute of one cached block via its handle/object."""
        block = None
        handle = str(entry.get("handle") or "")
        if handle:
            try:
                block = self.doc.HandleToObject(handle)
            except Exception:
                block = None
        if block is None:
            block = entry.get("object")
        if block is None:
            return False
        try:
            block = self._dispatch(block)
            for att in block.GetAttributes():
                try:
                    tag = str(getattr(att, "TagString", "") or "").strip().upper()
                    if tag == POS_ATTRIBUTE:
                        att.TextString = str(value)
                        return True
                except Exception:
                    continue
        except Exception:
            return False
        return False

    # -------------------------------------------------------------- paths
    def document_stem(self) -> str:
        """Open drawing name without extension (``Drawing1.dwg`` -> ``Drawing1``)."""
        name = str(getattr(self.doc, "Name", "") or "drawing")
        return Path(name).stem or "drawing"

    def default_excel_path(self) -> Path:
        """``<dwg stem>.xlsx`` next to the open drawing."""
        return self._current_doc_dir(self.doc) / f"{self.document_stem()}.xlsx"

    def default_dxf_path(self) -> Path:
        """``<dwg stem>.dxf`` next to the open drawing.

        If the open drawing itself is a DXF, writing the same name would
        overwrite the source drawing, so the output gets a ``_listofer`` suffix.
        """
        dir_path = self._current_doc_dir(self.doc)
        name = str(getattr(self.doc, "Name", "") or "").lower()
        if name.endswith(".dxf"):
            return dir_path / f"{self.document_stem()}_listofer.dxf"
        return dir_path / f"{self.document_stem()}.dxf"

    def _layout_scale(self, scale: float | None = None) -> float:
        """Cell/geometry scale for the drawn or exported tables."""
        if scale is not None:
            return float(scale)
        if self.text_height:
            return max(float(self.text_height) / _base.DEFAULT_LONGITUDINAL_TABLE_TEXT_H, 0.01)
        return 1.0

    def _table_text_height(self, scale: float) -> float:
        return _base.resolve_text_height(
            scale,
            text_height=self.text_height,
            text_height_factor=_base.DEFAULT_LONGITUDINAL_TABLE_TEXT_FACTOR,
            cell_height=_base.DEFAULT_LONGITUDINAL_TABLE_CELL_H,
            min_text_height=_base.DEFAULT_LONGITUDINAL_TABLE_MIN_TEXT_H,
        )

    # ------------------------------------------------------------ Excel out
    def export_excel(
        self,
        path: str | Path | None = None,
        *,
        summary: bool = True,
    ) -> Path:
        """Write ``<dwg stem>.xlsx`` next to the open drawing.

        One sheet holds the full listofer grouped by POS (same layout as the
        other listofers) and a second sheet holds the POS summary table.
        """
        if not self.rebars:
            raise ValueError("No rebar block has been parsed; call parse_entries() first.")
        target = Path(path) if path is not None else self.default_excel_path()
        target = target.expanduser()
        if target.suffix.lower() != ".xlsx":
            target = target.with_suffix(".xlsx")
        target.parent.mkdir(parents=True, exist_ok=True)

        super().export_excel(target, view_mode="grouped")
        pos_rows = self.pos_summary()
        if pos_rows:
            self._append_pos_summary_sheet(target, pos_rows, summary=summary)
        return target

    def _append_pos_summary_sheet(
        self,
        target: Path,
        rows: list[listofer_summary.PosSummaryRow],
        *,
        summary: bool = True,
    ) -> None:
        from openpyxl import load_workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        wb = load_workbook(target)
        ws = wb.create_sheet("POS Summary")
        thin = Side(style="thin")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hdr_fill = PatternFill("solid", fgColor="D9E1F2")
        sum_fill = PatternFill("solid", fgColor="F2F2F2")
        bold = Font(bold=True)

        totals = listofer_summary.pos_summary_totals(rows)
        dias = totals.diameters
        headers = listofer_summary.pos_summary_headers(dias)
        values = listofer_summary.pos_summary_row_values(rows, dias)
        for c, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=c, value=header)
            cell.border, cell.alignment, cell.fill, cell.font = border, center, hdr_fill, bold
        ws.freeze_panes = "A2"
        for r, row_values in enumerate(values, 2):
            for c, value in enumerate(row_values, 1):
                cell = ws.cell(row=r, column=c, value=self._xl_value(value))
                cell.border, cell.alignment = border, center
        if summary and dias:
            fixed = len(listofer_summary.POS_SUMMARY_HEADERS)
            r = len(values) + 2

            def summary_row(label: str, dia_values: list[Any], fmt: str | None = None):
                nonlocal r
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=fixed)
                cell = ws.cell(row=r, column=1, value=label)
                cell.border, cell.alignment, cell.fill, cell.font = border, center, sum_fill, bold
                for c in range(2, fixed + 1):
                    ws.cell(row=r, column=c).border = border
                for j, value in enumerate(dia_values):
                    cell = ws.cell(row=r, column=fixed + 1 + j, value=value)
                    cell.border, cell.alignment, cell.fill = border, center, sum_fill
                    if fmt:
                        cell.number_format = fmt
                r += 1

            summary_row(
                "TOTAL LENGTH (m)",
                [round(totals.length_m.get(d, 0.0), 2) for d in dias],
                "0.00",
            )
            summary_row(
                "TOTAL WEIGHT (Kg)",
                [round(totals.weight_kg.get(d, 0.0), 2) for d in dias],
                "0.00",
            )
            summary_row(
                "PERCENTAGE (%)",
                [round(totals.percent.get(d, 0.0), 0) for d in dias],
                "0%",
            )
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=fixed)
            cell = ws.cell(row=r, column=1, value="GRAND TOTAL (Kg)")
            cell.border, cell.alignment, cell.fill, cell.font = border, center, sum_fill, bold
            ws.merge_cells(
                start_row=r, start_column=fixed + 1, end_row=r, end_column=len(headers)
            )
            cell = ws.cell(row=r, column=fixed + 1,
                           value=round(totals.grand_weight_kg, 2))
            cell.border, cell.alignment, cell.fill = border, center, sum_fill
            cell.number_format = '0.00" Kg."'

        widths = [7, 10, 22, 14, 8, 8, 8] + [9] * len(dias)
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w
        wb.calculation.fullCalcOnLoad = True
        wb.save(str(target))

    # ------------------------------------------------------------- DXF out
    def export_dxf(
        self,
        path: str | Path | None = None,
        *,
        scale: float = 1.0,
        summary: bool = True,
        pos_summary: bool = True,
    ) -> Path:
        """Write ``<dwg stem>.dxf`` next to the open drawing.

        The file contains the full listofer table and, below it, the POS
        summary table; shape cells use the template's shape blocks.
        """
        if not self.rebars:
            raise ValueError("No rebar block has been parsed; call parse_entries() first.")
        try:
            import ezdxf
        except ImportError as exc:  # pragma: no cover - dependency error
            raise ImportError(
                "ezdxf is required for DXF output. Install: pip install ezdxf"
            ) from exc

        readfile = getattr(ezdxf, "readfile", None)
        if readfile is None:
            from ezdxf import filemanagement

            readfile = filemanagement.readfile
        new = getattr(ezdxf, "new", None)
        if new is None:
            from ezdxf import filemanagement

            new = filemanagement.new

        target = Path(path) if path is not None else self.default_dxf_path()
        target = target.expanduser().resolve()
        if target.suffix.lower() != ".dxf":
            target = target.with_suffix(".dxf")
        target.parent.mkdir(parents=True, exist_ok=True)

        if self.template_path and self.template_path.exists():
            shutil.copy2(self.template_path, target)
            dxf_doc = readfile(str(target))
        else:
            dxf_doc = new("R2010")
        msp = dxf_doc.modelspace()

        cell_h = _base.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
        text_h = self._table_text_height(scale)
        dias = self._used_diameters()
        rows = self.grouped_rows()
        headers, fixed = self._longitudinal_table_headers(dias)
        widths = [w * scale for w in _base.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS] + [
            _base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH * scale for _ in dias
        ]
        if not rows:
            raise ValueError("No rebar annotation (DES1 + DES2) was found.")
        y = self._draw_one_longitudinal_table_dxf(
            msp, rows, 0.0, 0.0, widths, cell_h, text_h, dias, fixed, scale,
            title="LISTOFER", headers=headers,
        )
        if pos_summary:
            pos_rows = self.pos_summary()
            if pos_rows:
                y -= cell_h * _base.VIEW_TABLE_GAP_CELLS
                self._draw_pos_summary_dxf(
                    msp, pos_rows, 0.0, y, scale, cell_h, text_h,
                    summary=summary, title="POS SUMMARY",
                )
        dxf_doc.saveas(str(target))
        return target

    def _draw_pos_summary_dxf(
        self,
        msp: Any,
        rows: list[listofer_summary.PosSummaryRow],
        x0: float,
        y_top: float,
        scale: float,
        cell_h: float,
        text_h: float,
        *,
        summary: bool = True,
        title: str = "",
    ) -> float:
        totals = listofer_summary.pos_summary_totals(rows)
        dias = totals.diameters
        headers = listofer_summary.pos_summary_headers(dias)
        fixed_count = len(listofer_summary.POS_SUMMARY_HEADERS)
        base_widths = [
            _base.POS_COL_WIDTH, 14.0, _base.DESCRIPTION_COL_WIDTH,
            _base.SHAPE_COL_WIDTH, 14.0, _base.COUNT_COL_WIDTH, 14.0,
        ] + [_base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH] * len(dias)
        col_widths = [width * scale for width in base_widths]
        y = y_top
        if title:
            self._add_text_center_dxf(
                msp, title, x0 + sum(col_widths) * 0.5, y - cell_h * 0.5, text_h
            )
            y -= cell_h
        x = x0
        for width, header in zip(col_widths, headers):
            self._draw_cell_dxf(msp, x, y, width, cell_h)
            self._add_text_center_dxf(
                msp, header, x + width * 0.5, y - cell_h * 0.5, text_h
            )
            x += width
        y -= cell_h

        values = listofer_summary.pos_summary_row_values(rows, dias)
        for row, cells in zip(rows, values):
            shape_rd = self._pos_shape_row(row) if row.shape else None
            x = x0
            for col_idx, (width, cell) in enumerate(zip(col_widths, cells)):
                self._draw_cell_dxf(msp, x, y, width, cell_h)
                if col_idx == 3 and shape_rd is not None:
                    self._insert_shape_block_dxf(
                        msp, shape_rd, x, y, width, cell_h, scale
                    )
                else:
                    self._add_text_center_dxf(
                        msp, cell, x + width * 0.5, y - cell_h * 0.5, text_h
                    )
                x += width
            y -= cell_h

        label_width = sum(col_widths[:fixed_count])
        dia_widths = col_widths[fixed_count:]
        if summary and dias:
            x = x0
            for width in col_widths[:fixed_count]:
                self._draw_cell_dxf(msp, x, y, width, cell_h)
                x += width
            for width, dia in zip(dia_widths, dias):
                self._draw_cell_dxf(msp, x, y, width, cell_h)
                self._add_text_center_dxf(
                    msp, f"T{dia}", x + width * 0.5, y - cell_h * 0.5, text_h
                )
                x += width
            y -= cell_h

            def summary_row(label: str, dia_values: list[str]) -> None:
                nonlocal y
                self._draw_cell_dxf(msp, x0, y, label_width, cell_h)
                self._add_text_center_dxf(
                    msp, label, x0 + label_width * 0.5, y - cell_h * 0.5, text_h
                )
                x_cell = x0 + label_width
                for width, value in zip(dia_widths, dia_values):
                    self._draw_cell_dxf(msp, x_cell, y, width, cell_h)
                    self._add_text_center_dxf(
                        msp, value, x_cell + width * 0.5, y - cell_h * 0.5, text_h
                    )
                    x_cell += width
                y -= cell_h

            summary_row(
                "TOTAL LENGTH (m)",
                [f"{totals.length_m.get(d, 0.0):.0f}" for d in dias],
            )
            summary_row(
                "TOTAL WEIGHT (Kg)",
                [f"{totals.weight_kg.get(d, 0.0):.0f}" for d in dias],
            )
            summary_row(
                "PERCENTAGE (%)",
                [f"{totals.percent.get(d, 0.0):.0f}%" for d in dias],
            )
            self._draw_cell_dxf(msp, x0, y, label_width, cell_h)
            self._add_text_center_dxf(
                msp, "GRAND TOTAL (Kg)", x0 + label_width * 0.5,
                y - cell_h * 0.5, text_h,
            )
            dia_total_width = sum(dia_widths)
            self._draw_cell_dxf(msp, x0 + label_width, y, dia_total_width, cell_h)
            self._add_text_center_dxf(
                msp, f"{totals.grand_weight_kg:.0f} Kg.",
                x0 + label_width + dia_total_width * 0.5, y - cell_h * 0.5, text_h,
            )
            y -= cell_h
        return y

"""Column rebar listofer: read a column-elevation drawing, check it, export.

What this module does
---------------------
1. scans ModelSpace for the annotation blocks (``DES1`` + ``DES2``), the
   leaders, the drawn lines/polylines and the texts;
2. reads the ``COLUMN Cn`` titles and the ``(N Columns)`` multiplier, so every
   annotation is attributed to its column;
3. parses each annotation into a row: POS, count, diameter, ``L=``, shape;
4. **checks** it instead of trusting it:

   * ``N`` must equal ``DES1 count x (N Columns)``.  The drawing stores the
     total in ``N`` (C1: ``16T20`` with ``N=32`` for 2 columns), so the
     multiplier is a check, never a second multiplication;
   * the leader arrow must land on a drawn bar and that bar's drawn length
     (x the drawing scale) must equal ``L=``;
   * an annotation inserted twice at the same spot is counted once and the
     merge is reported;

5. writes an Excel workbook (one sheet per column + one combined sheet + the
   warnings) and a DXF with the same tables;
6. asks in AutoCAD which annotation blocks to include in the listofer (Enter =
   all), then for an insertion point, and draws a POS summary table there: one
   row per POS with the counts of that POS added together
   (:mod:`civiltools.building.listofer_summary`; ``pos_listofer=False`` skips
   the interactive step).

Drawing model
-------------
See :mod:`civiltools.building.column_rebar_parsing` for the measured rules.
The drawing must be exploded to ModelSpace: rebar blocks nested inside a
column block are not scanned, because the same definition is shared by every
piece of the column and would be counted once per piece.

Two kinds of row
----------------
* **longitudinal** — ``16T20``, leader-attached, length verified against the
  drawn bar;
* **stirrup** — ``T12@12``, no leader, listed with its spacing and its shape.

Units
-----
``unit`` is the drawing unit (``cm``) and ``drawing_scale`` the plot scale
(``50`` for 1:50), so a bar drawn 13.0 units long is reported as 650 cm.
"""

from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from civiltools.building import listofer_summary
from civiltools.building import longitudinal_rebar_from_dwg as _base
from civiltools.building.column_rebar_parsing import (
    DEDUPE_TOL,
    LONGITUDINAL,
    STIRRUP,
    ColumnInfo,
    annotation_kind,
    assign_column,
    dedupe_annotations,
    match_blocks_to_leaders_multi,
    parse_column_titles,
    resolve_leader_arrow,
    spacing_of,
    verify_count,
)
from civiltools.building.listofer_style import VIEW_TABLE_GAP_CELLS
from civiltools.building.longitudinal_rebar_from_dwg import LongitudinalRebarData
from civiltools.building.longitudinal_rebar_sheet_listofer import (
    RED,
    LongitudinalRebarDataV2,
    LongitudinalRebarExtractor,
)
from civiltools.building.rebar_block_parsing import model_to_cm_factor, parse_length

#: Width of the extra ``Column`` cell in the combined table.
COLUMN_COL_WIDTH = 14.0
#: Description cell width: a column row reads ``T12@12 L=300``.
DESCRIPTION_COL_WIDTH = 34.0
#: A block farther than this (drawing units) to the right of its column title
#: probably belongs to a column the drawing does not title.
COLUMN_DRIFT_LIMIT = 9.0
RPC_E_CALL_REJECTED = -2147418111


@dataclass
class ColumnRebarData(LongitudinalRebarDataV2):
    """One column rebar annotation, plus the drawing's own classification."""

    column: str = ""
    column_count: int | None = None      # from "(N Columns)"
    per_column_count: int | None = None  # from the DES1 prefix (16 in 16T20)
    kind: str = LONGITUDINAL             # LONGITUDINAL | STIRRUP
    spacing: str = ""                    # "12" for T12@12

    @property
    def is_stirrup(self) -> bool:
        return self.kind == STIRRUP

    def description(self) -> str:
        """Table text: ``32T20 L=650`` for a bar, ``T12@12 L=300`` for a tie."""
        if self.diameter is None:
            return ""
        length = ""
        if self.length is not None:
            length = f"L={self.length:g}"
        if self.is_stirrup:
            return f"{self.des1.strip()} {length}".strip()
        if self.count is None:
            return f"T{self.diameter} {length}".strip()
        return f"{self.count}T{self.diameter} {length}".strip()


class ColumnRebarExtractor(LongitudinalRebarExtractor):
    """Read the column elevations of the open drawing and build the listofer."""

    data_class = ColumnRebarData
    group_function_name = "group_column_rebars"

    def __init__(
        self,
        doc: Any = None,
        unit: str = "cm",
        drawing_scale: float = 50.0,
        *,
        column_tol: float = 0.5,
        dedupe_tol: float = DEDUPE_TOL,
        text_height: float | None = None,
        **kwargs: Any,
    ) -> None:
        # The annotation text is horizontal while the bars are vertical, so the
        # "parallel to the text" ranking of the shared extractor is meaningless
        # here; the leader already says which bar the row belongs to.
        kwargs.setdefault("parallel_tol_deg", 90.0)
        kwargs.setdefault("leader_tol", 2.0)
        kwargs.setdefault("leader_tol_rel", 0.3)
        # ``0`` means "fit the template block to the cell".  The shared default
        # (0.08) shrinks a 24 unit wide TI/TL block to 2 units inside a 20 unit
        # cell, i.e. a speck instead of a bar shape.
        kwargs.setdefault("block_scale", 0.0)
        super().__init__(doc=doc, unit=unit, drawing_scale=drawing_scale, **kwargs)
        self.column_tol = float(column_tol)
        self.dedupe_tol = float(dedupe_tol)
        # ``None`` keeps the row text proportional to the row height, which is
        # what TEXT_HEIGHT_FACTOR is for.  The shared default (0.2 in an 8 unit
        # row) is 40 times smaller than the row and unreadable on a plot.
        self.text_height = text_height
        self.columns: list[ColumnInfo] = []
        self.scan_notes: list[str] = []
        self.dropped_duplicates: list[tuple[dict, dict]] = []
        self._curves: list[dict[str, Any]] | None = None

    def _text_h(self, scale: float) -> float:
        """Height of one row's text, in drawing units."""
        return _base.resolve_text_height(
            scale,
            text_height=self.text_height,
            text_height_factor=_base.DEFAULT_LONGITUDINAL_TABLE_TEXT_FACTOR,
            cell_height=_base.DEFAULT_LONGITUDINAL_TABLE_CELL_H,
            min_text_height=_base.DEFAULT_LONGITUDINAL_TABLE_MIN_TEXT_H,
        )

    # ------------------------------------------------------------ scanning
    def wait_for_autocad(self, tries: int = 120, delay: float = 0.5) -> bool:
        """Block until AutoCAD accepts COM calls again.

        AutoCAD rejects calls (``RPC_E_CALL_REJECTED``) while it is loading or
        running a command, and the shared scanner swallows such an error per
        entity - which would silently produce a partial listofer.  Waiting for
        the application first is what keeps the result trustworthy.
        """
        for _ in range(tries):
            try:
                _ = self.doc.ModelSpace.Count
                return True
            except Exception as exc:  # noqa: BLE001
                if getattr(exc, "hresult", None) != RPC_E_CALL_REJECTED:
                    raise
                try:
                    import pythoncom

                    pythoncom.PumpWaitingMessages()
                except Exception:
                    pass
                time.sleep(delay)
        self.scan_notes.append(
            "AutoCAD never accepted a COM call; the scan may be incomplete")
        return False

    def scan_document(self) -> None:
        """Scan the drawing, then read the column titles from its texts."""
        self.scan_notes = []
        self.wait_for_autocad()
        super().scan_document()
        self.columns = parse_column_titles(self.text_refs)
        self._curves = None
        if not self.columns:
            self.scan_notes.append(
                "no 'COLUMN Cn' title was found; every annotation was put in "
                "one unnamed group")

    def build_entries(self) -> list[dict[str, Any]]:
        """Rebar blocks with their column, its multiplier and the DES1 count."""
        entries: list[dict[str, Any]] = []
        for name in sorted(self.block_index):
            for block in self.block_index[name]:
                x = float(block["ip"][0])
                y = float(block["ip"][1])
                attrs = self._normalise_attrs(block.get("attrs") or {})
                column = assign_column(x, self.columns, self.column_tol)
                if column is not None and x - column.x > COLUMN_DRIFT_LIMIT:
                    self.scan_notes.append(
                        f"{attrs.get('DES1', '?')} at X={x:.1f} is far "
                        f"right of column {column.name} (X={column.x:.1f})")
                des1_count, _diameter = self._parse_des1(attrs.get("DES1", ""))
                entries.append(
                    {
                        **block,
                        "attrs": attrs,
                        "x": x,
                        "y": y,
                        "pos": str(attrs.get("PO", "")).strip(),
                        "column": column.name if column else "",
                        "column_count": column.count if column else None,
                        "des1_count": des1_count,
                        "duplicates": 0,
                    }
                )
        return entries

    def prepare(self, entries: list[dict[str, Any]] | None = None) -> list[ColumnRebarData]:
        """Full read: scan, drop duplicate annotations, parse and check."""
        if entries is None:
            self.scan_document()
            entries = self.build_entries()

        kept, dropped = dedupe_annotations(entries, self.dedupe_tol)
        for keeper, _twin in dropped:
            keeper["duplicates"] = int(keeper.get("duplicates") or 0) + 1
        self.dropped_duplicates = dropped

        self.parse_blocks(kept)
        self.match_geometry()
        return self.rebars

    # ------------------------------------------------------------- parsing
    def _assign_leaders(self, entries: list[dict[str, Any]]) -> None:
        """Attach longitudinal annotations to leaders (many blocks per leader)."""
        self._leader_for = {}
        if not entries or not self.leaders:
            return
        if self._curves is None:
            self._curves = self._build_curves()
        curves = [(c["pts"], c["bbox"]) for c in self._curves]

        leaders: list[dict[str, Any]] = []
        for info in self.leaders:
            points = [
                (float(info.start_pt[0]), float(info.start_pt[1])),
                (float(info.end_pt[0]), float(info.end_pt[1])),
            ]
            arrow, tail = resolve_leader_arrow(points, curves, self.arrow_tol)
            leaders.append({"pts": points, "arrow": arrow, "tail": tail})

        indices: list[int] = []
        for i, entry in enumerate(entries):
            attrs = entry.get("attrs") or {}
            length = parse_length(attrs.get("DES2"))
            if annotation_kind(
                attrs.get("DES1"), attrs.get("DES3"),
                length_cm=length[0] if length else None,
            ) == LONGITUDINAL:
                indices.append(i)
        blocks = [
            (float(entries[i]["ip"][0]), float(entries[i]["ip"][1]))
            for i in indices
        ]
        matched = match_blocks_to_leaders_multi(
            blocks, leaders,
            tol_abs=self.leader_tol,
            tol_rel=self.leader_tol_rel,
        )
        self._leader_for = {indices[key]: value for key, value in matched.items()}

    def _parse_one(
        self,
        e: dict[str, Any],
        leader: tuple[int, float, tuple[float, float], tuple[float, float]] | None = None,
    ) -> ColumnRebarData:
        rd = super()._parse_one(e, leader)
        rd.column = str(e.get("column") or "")
        rd.column_count = e.get("column_count")
        rd.per_column_count = e.get("des1_count")
        rd.kind = annotation_kind(
            rd.des1, rd.des3, length_cm=rd.length, diameter=rd.diameter)
        rd.spacing = spacing_of(rd.des1)

        # DES1 states the per-column count and N the total, so a difference
        # between them is the column multiplier - not a contradiction.  The
        # shared parser reports it as an error; replace that with the real
        # check, N == DES1 count x (N Columns).
        rd.error_warnings = [
            w for w in rd.error_warnings if not w.startswith("count mismatch")
        ]
        message = verify_count(rd.count, rd.per_column_count, rd.column_count)
        if message:
            rd.error_warnings.append(message)

        duplicates = int(e.get("duplicates") or 0)
        if duplicates:
            rd.info_warnings.append(
                "duplicate insertion at the same place; counted once")

        if not str(rd.pos or "").strip():
            rd.info_warnings.append(
                "the PO attribute is empty, so this row has no POS")

        if rd.kind == STIRRUP:
            # Stirrups are never leader-attached in this drawing.
            rd.info_warnings = [
                w for w in rd.info_warnings if "no leader" not in w
            ]
        return rd

    # ------------------------------------------------------------ geometry
    def _build_curves(self, layers: set[str] | list[str] | None = None) -> list[dict[str, Any]]:
        lay = {layer.lower() for layer in layers} if layers else None
        curves: list[dict[str, Any]] = []
        for obj, oname, layer in self.curve_refs:
            if lay and layer.lower() not in lay:
                continue
            curve = self._curve_data(obj, oname, layer)
            if curve:
                curves.append(curve)
        return curves

    def match_geometry(self, layers: set[str] | list[str] | None = None) -> None:
        """Compare every longitudinal row's ``L=`` with the drawn bar.

        Stirrups are skipped: they are drawn as a closed tie whose perimeter is
        not the cutting length, and they carry no leader to locate them.
        """
        curves = self._build_curves(layers) if layers else (
            self._curves if self._curves is not None else self._build_curves())
        self._curves = curves
        factor = model_to_cm_factor(self.unit, self.drawing_scale)

        for rd in self.rebars:
            if rd.kind == STIRRUP:
                rd.geom_length_cm = None
                continue

            best = None
            found_by_leader = False

            if rd.leader_arrow_xy is not None:
                best = self._best_curve(
                    rd, curves, rd.leader_arrow_xy, self.arrow_tol, factor)
                found_by_leader = best is not None
                if best is None:
                    rd.info_warnings.append(
                        f"no rebar within {self.arrow_tol:g} of the leader arrow; "
                        "searched around the block instead")

            if best is None:
                for step in (1.0, 4.0, 16.0, 64.0):
                    best = self._best_curve(
                        rd, curves, rd.block_xy, self.snap_tol * step, factor)
                    if best is not None:
                        break

            if best is None:
                rd.error_warnings.append(
                    "no rebar geometry found near the annotation "
                    f"(block X={rd.block_xy[0]:.1f}, Y={rd.block_xy[1]:.1f})"
                )
                continue

            key, curve = best
            rd.geom_layer = curve["layer"]
            rd.geom_length_cm = curve["length"] * factor

            if key[1] == 1 and not found_by_leader:
                rd.info_warnings.append(
                    "nearest line is not parallel to the block text")

            if rd.length is not None and key[0] == 1:
                rd.error_warnings.append(
                    f"L={rd.length:g} but drawn rebar = {rd.geom_length_cm:.0f} cm "
                    f"(layer {curve['layer']})"
                )

    # ---------------------------------------------------------- table shape
    def table_headers(
        self, dias: list[int], with_column: bool = False
    ) -> tuple[list[str], int]:
        """Header row and the number of fixed columns before the T.. cells."""
        headers, fixed = self._longitudinal_table_headers(dias)
        if with_column:
            return ["Column", *headers], fixed + 1
        return headers, fixed

    def table_widths(
        self, dias: list[int], scale: float = 1.0, with_column: bool = False
    ) -> list[float]:
        widths = list(_base.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS)
        # Column descriptions are longer than the foundation ones
        # ("T12@12 L=300" instead of "2T25 L=240"), so the cell is wider.
        widths[2] = DESCRIPTION_COL_WIDTH
        if with_column:
            widths.insert(0, COLUMN_COL_WIDTH)
        widths = [width * scale for width in widths]
        widths.extend(
            _base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH * scale for _ in dias)
        return widths

    @staticmethod
    def _longitudinal_row_values(
        row_no: int,
        rd: LongitudinalRebarData,
        dias: list[int],
    ) -> list[str]:
        values = LongitudinalRebarExtractor._longitudinal_row_values(
            row_no, rd, dias)
        if isinstance(rd, ColumnRebarData):
            values[2] = rd.description()
            values[1] = rd.pos or "-"     # some columns carry no PO at all
        return values

    def row_values(
        self,
        row_no: int,
        rd: LongitudinalRebarData,
        dias: list[int],
        with_column: bool = False,
    ) -> list[str]:
        values = self._longitudinal_row_values(row_no, rd, dias)
        if with_column:
            column = getattr(rd, "column", "") or "-"
            return [column, *values]
        return values

    def grouped_rows(self) -> list[LongitudinalRebarData]:
        """Rows merged by column + POS + specification, in drawing order."""
        from civiltools.building import listofer_grouping as grouping

        group_fn = getattr(
            grouping, self.group_function_name, grouping.group_longitudinal_rebars)
        rows = group_fn(self.rebars)
        order = {column.name: index for index, column in enumerate(self.columns)}
        return sorted(rows, key=lambda rd: self._row_sort_key(rd, order))

    @staticmethod
    def _row_sort_key(rd: LongitudinalRebarData, order: dict[str, int]) -> tuple:
        """Column order, then the POS number, then kind and length."""
        match = re.match(r"\s*(\d+)", rd.pos or "")
        return (
            order.get(getattr(rd, "column", ""), len(order)),
            int(match.group(1)) if match else 10 ** 9,
            str(getattr(rd, "kind", "")),
            float(rd.length or 0.0),
        )

    def warning_rows(self) -> list[tuple[LongitudinalRebarData, str, int]]:
        """Warning rows with repeated messages collapsed.

        The same algorithmic note ("generic shape mapping") is produced once per
        annotation, so a 40-storey column would fill the warnings sheet with
        hundreds of identical lines.  Identical column + POS + message + colour
        are reported once with their occurrence count.
        """
        merged: dict[tuple, list] = {}
        for rd, message, colour in super().warning_rows():
            key = (getattr(rd, "column", ""), rd.pos, message, colour)
            if key in merged:
                merged[key][1] += 1
            else:
                merged[key] = [rd, 1]

        rows: list[tuple[LongitudinalRebarData, str, int]] = []
        for (column, _pos, message, colour), (rd, count) in merged.items():
            text = message if count == 1 else f"{message}  (x{count})"
            rows.append((rd, text, colour))
        return rows

    def rows_of(self, column_name: str) -> list[LongitudinalRebarData]:
        return [rd for rd in self.grouped_rows()
                if getattr(rd, "column", "") == column_name]

    # ------------------------------------------------------------- DXF out
    def default_dxf_path(self) -> Path:
        stem = Path(str(getattr(self.doc, "Name", "") or "drawing")).stem
        return self._current_doc_dir(self.doc) / f"{stem}_column_listofer.dxf"

    def export_dxf(
        self,
        path: str | Path | None = None,
        *,
        scale: float = 1.0,
        combined: bool = True,
        open_file: bool = False,
    ) -> Path:
        """Write one table per column plus one combined table into a DXF."""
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

        # Start from the template so the TI/TL/TU/TO/TC shape blocks exist.
        if self.template_path and self.template_path.exists():
            shutil.copy2(self.template_path, target)
            drawing = readfile(str(target))
        else:
            drawing = new("R2010")
        msp = drawing.modelspace()

        dias = self._used_diameters()
        rows = self.grouped_rows()
        cell_h = _base.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
        text_h = self._text_h(scale)
        gap = cell_h * VIEW_TABLE_GAP_CELLS
        headers, fixed = self.table_headers(dias)
        widths = self.table_widths(dias, scale)

        x0 = 0.0
        y = 0.0
        drawn = 0
        for column in self.columns:
            column_rows = [rd for rd in rows if getattr(rd, "column", "") == column.name]
            if not column_rows:
                continue
            title = f"COLUMN {column.name}"
            if column.count:
                title += f"  ({column.count} Columns)"
            y = self._draw_one_longitudinal_table_dxf(
                msp, column_rows, x0, y, widths, cell_h, text_h,
                dias, fixed, scale, title=title, headers=headers)
            y -= gap
            drawn += 1

        if combined and rows:
            headers_c, fixed_c = self.table_headers(dias, with_column=True)
            widths_c = self.table_widths(dias, scale, with_column=True)
            y = self._draw_combined_table_dxf(
                msp, rows, x0, y, widths_c, cell_h, text_h, dias, fixed_c,
                scale, title="ALL COLUMNS", headers=headers_c)
            drawn += 1

        if not drawn:
            raise ValueError(
                "No rebar annotation (DES1 + DES2) was found in ModelSpace.")

        drawing.saveas(str(target))
        if open_file:
            import os

            try:
                os.startfile(str(target))
            except OSError:
                pass
        return target

    def _draw_combined_table_dxf(
        self,
        msp: Any,
        rows: list[LongitudinalRebarData],
        x0: float,
        y0: float,
        widths: list[float],
        cell_h: float,
        text_h: float,
        dias: list[int],
        fixed: int,
        scale: float,
        title: str,
        headers: list[str],
    ) -> float:
        """The all-columns table: same cells, with the column name in front."""
        y = y0
        self._add_text_center_dxf(
            msp, title, x0 + sum(widths) * 0.5, y - cell_h * 0.5, text_h)
        y -= cell_h

        x = x0
        for width, header in zip(widths, headers):
            self._draw_cell_dxf(msp, x, y, width, cell_h)
            self._add_text_center_dxf(
                msp, header, x + width * 0.5, y - cell_h * 0.5, text_h)
            x += width
        y -= cell_h

        for index, rd in enumerate(rows, 1):
            values = self.row_values(index, rd, dias, with_column=True)
            x = x0
            for col_idx, (width, value) in enumerate(zip(widths, values)):
                self._draw_cell_dxf(msp, x, y, width, cell_h)
                if col_idx == 4:          # the shape picture
                    self._insert_shape_block_dxf(msp, rd, x, y, width, cell_h, scale)
                else:
                    self._add_text_center_dxf(
                        msp, value, x + width * 0.5, y - cell_h * 0.5, text_h)
                x += width
            y -= cell_h

        return self._draw_longitudinal_summary_dxf(
            msp, dias, x0, y, widths, cell_h, text_h, fixed, rebars=rows)

    # ----------------------------------------------------------- Excel out
    def default_excel_path(self) -> Path:
        stem = Path(str(getattr(self.doc, "Name", "") or "drawing")).stem
        return self._current_doc_dir(self.doc) / f"{stem}_column_listofer.xlsx"

    def export_excel(
        self,
        path: str | Path | None = None,
        view_mode: str | None = "grouped",
    ) -> Path:
        """Write one sheet per column, one combined sheet and the warnings."""
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        target = Path(path) if path is not None else self.default_excel_path()
        target.parent.mkdir(parents=True, exist_ok=True)

        thin = Side(style="thin")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hdr_fill = PatternFill("solid", fgColor="D9E1F2")
        sum_fill = PatternFill("solid", fgColor="F2F2F2")
        bold = Font(bold=True)

        def put(ws, row, column, value, fill=None, font=None):
            cell = ws.cell(row=row, column=column, value=value)
            cell.border, cell.alignment = border, center
            if fill:
                cell.fill = fill
            if font:
                cell.font = font
            return cell

        wb = Workbook()
        wb.remove(wb.active)
        used: set[str] = set()
        dias = self._used_diameters()
        rows = self.grouped_rows()

        def write_table(ws, table_rows, with_column):
            headers, fixed = self.table_headers(dias, with_column)
            ncol = len(headers)
            for index, header in enumerate(headers, 1):
                put(ws, 1, index, header, hdr_fill, bold)
            ws.freeze_panes = "A2"

            position = {name: i + 1 for i, name in enumerate(headers)}
            cnt_ref = get_column_letter(position["Cnt"])
            len_ref = get_column_letter(position["Len"])
            unit_ref = get_column_letter(position["UnitW"])
            first_data_row = 2
            row_index = 1

            for number, rd in enumerate(table_rows, 1):
                row_index += 1
                values = self.row_values(number, rd, dias, with_column=with_column)
                for index, value in enumerate(values, 1):
                    if index > fixed:
                        if rd.diameter == dias[index - fixed - 1]:
                            cell = put(
                                ws, row_index, index,
                                f"={cnt_ref}{row_index}*{len_ref}{row_index}"
                                f"*{unit_ref}{row_index}/100")
                            cell.number_format = "0.00"
                        else:
                            put(ws, row_index, index, None)
                        continue
                    if index == position["Shape"]:
                        put(ws, row_index, index, self.shape_label(rd))
                        continue
                    put(ws, row_index, index, self._xl_value(value))
            last_data_row = row_index

            length_map, weight_map, grand = self._diameter_summary_maps(
                self.summary_by_size(table_rows))
            has_rows = last_data_row >= first_data_row

            def label_row(text, values, fmt=None):
                nonlocal row_index
                row_index += 1
                ws.merge_cells(
                    start_row=row_index, start_column=1,
                    end_row=row_index, end_column=fixed)
                put(ws, row_index, 1, text, sum_fill, bold)
                for column in range(2, fixed + 1):
                    ws.cell(row=row_index, column=column).border = border
                for offset, value in enumerate(values):
                    cell = put(ws, row_index, fixed + 1 + offset, value, sum_fill)
                    if fmt:
                        cell.number_format = fmt

            if dias:
                dia_columns = [
                    get_column_letter(fixed + 1 + offset)
                    for offset in range(len(dias))
                ]
                label_row(
                    "TOTAL LENGTH (m)",
                    [round(length_map.get(d, 0.0), 2) for d in dias], "0.00")
                label_row(
                    "TOTAL WEIGHT (Kg)",
                    ([f"=SUM({column}{first_data_row}:{column}{last_data_row})"
                      for column in dia_columns] if has_rows
                     else [round(weight_map.get(d, 0.0), 2) for d in dias]),
                    "0.00")
                weight_row = row_index
                grand_row = weight_row + 2
                grand_ref = f"${dia_columns[0]}{grand_row}"
                label_row(
                    "PERCENTAGE (%)",
                    [f"=IFERROR({column}{weight_row}/{grand_ref},0)"
                     for column in dia_columns],
                    "0%")
                row_index += 1
                ws.merge_cells(
                    start_row=row_index, start_column=1,
                    end_row=row_index, end_column=fixed)
                put(ws, row_index, 1, "GRAND TOTAL (Kg)", sum_fill, bold)
                ws.merge_cells(
                    start_row=row_index, start_column=fixed + 1,
                    end_row=row_index, end_column=ncol)
                put(
                    ws, row_index, fixed + 1,
                    (f"=SUM({dia_columns[0]}{weight_row}:"
                     f"{dia_columns[-1]}{weight_row})" if has_rows
                     else round(grand, 2)),
                    sum_fill, bold,
                ).number_format = '0.00" Kg."'

            widths = [6, 8, 26, 16, 8, 12, 12, 9]
            if with_column:
                widths.insert(0, int(COLUMN_COL_WIDTH))
            widths += [9] * len(dias)
            for index, width in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(index)].width = width

        for column in self.columns:
            column_rows = [rd for rd in rows if getattr(rd, "column", "") == column.name]
            if not column_rows:
                continue
            for label, view_rows in self._longitudinal_view_rows(column_rows, view_mode):
                name = column.name
                if view_mode not in (None, "grouped"):
                    name = f"{column.name} {label[:3]}"
                ws = wb.create_sheet(self._safe_sheet_name(name, used))
                write_table(ws, view_rows, with_column=False)

        if rows:
            for label, view_rows in self._longitudinal_view_rows(rows, view_mode):
                name = "ALL" if view_mode in (None, "grouped") else f"ALL {label[:3]}"
                ws = wb.create_sheet(self._safe_sheet_name(name, used))
                write_table(ws, view_rows, with_column=True)

        # --- column summary -------------------------------------------------
        if self.columns:
            ws = wb.create_sheet(self._safe_sheet_name("Columns", used))
            heads = ["Column", "(N Columns)", "Rows", "Bars",
                     "Total length (m)", "Total weight (kg)"]
            for index, head in enumerate(heads, 1):
                put(ws, 1, index, head, hdr_fill, bold)
            for offset, column in enumerate(self.columns, 1):
                column_rows = [rd for rd in rows
                               if getattr(rd, "column", "") == column.name]
                bars = sum(int(rd.count or 0) for rd in column_rows)
                length = sum(
                    float(rd.count or 0) * float(rd.length or 0) / 100.0
                    for rd in column_rows)
                weight = sum(
                    float(rd.count or 0) * float(_base._unit_weight(rd.diameter or 0))
                    * float(rd.length or 0) / 100.0 for rd in column_rows)
                values = [
                    column.name, column.count, len(column_rows), bars,
                    round(length, 2), round(weight, 2),
                ]
                for index, value in enumerate(values, 1):
                    put(ws, offset + 1, index, value)
            for index, width in enumerate([10, 12, 8, 10, 16, 18], 1):
                ws.column_dimensions[get_column_letter(index)].width = width

        # --- warnings -------------------------------------------------------
        warning_rows = self.warning_rows()
        if warning_rows:
            ws = wb.create_sheet(self._safe_sheet_name("Warnings", used))
            heads = ["#", "Severity", "Column", "POS", "DES1", "DES2", "DES3",
                     "X", "Y", "Message"]
            for index, head in enumerate(heads, 1):
                put(ws, 1, index, head, hdr_fill, bold)
            for number, (rd, message, colour) in enumerate(warning_rows, 1):
                values = [
                    number,
                    "ERROR" if colour == RED else "INFO",
                    getattr(rd, "column", "") or "-",
                    self._xl_value(rd.pos),
                    rd.des1, rd.des2, rd.des3,
                    round(rd.block_xy[0], 1), round(rd.block_xy[1], 1),
                    message,
                ]
                for index, value in enumerate(values, 1):
                    cell = put(ws, number + 1, index, value)
                    if colour == RED:
                        cell.font = Font(color="C00000")
            for index, width in enumerate([5, 10, 8, 7, 14, 12, 12, 10, 10, 100], 1):
                ws.column_dimensions[get_column_letter(index)].width = width

        wb.calculation.fullCalcOnLoad = True
        wb.save(str(target))
        return target

    # ------------------------------------------------------------- report
    def report_text(self) -> str:
        """A short console report of what was read and what is wrong."""
        lines: list[str] = []
        lines.append(f"columns found : {len(self.columns)}")
        for column in self.columns:
            count = f"{column.count}" if column.count is not None else "?"
            lines.append(
                f"  {column.name:<6} x{count:<3} title X={column.x:.1f}")
            for note in column.notes:
                lines.append(f"      ! {note}")

        longitudinal = [rd for rd in self.rebars if not rd.is_stirrup]
        stirrups = [rd for rd in self.rebars if rd.is_stirrup]
        lines.append(
            f"annotations   : {len(self.rebars)} "
            f"({len(longitudinal)} longitudinal, {len(stirrups)} stirrup)")
        lines.append(f"duplicates    : {len(self.dropped_duplicates)} dropped")
        rows = self.grouped_rows()
        lines.append(f"table rows    : {len(rows)}")

        red, yellow = self.warning_counts()
        lines.append(f"warnings      : {red} error, {yellow} info")
        for note in self.scan_notes:
            lines.append(f"  [note] {note}")
        for rd, message, colour in self.warning_rows():
            mark = "ERROR" if colour == RED else "info "
            lines.append(
                f"  [{mark}] {getattr(rd, 'column', '') or '-'} "
                f"POS {rd.pos or '-'} {rd.des1}: {message}")
        return "\n".join(lines)


def run(
    doc: Any = None,
    drawing_scale: float = 50.0,
    unit: str = "cm",
    excel_path: str | Path | None = None,
    dxf_path: str | Path | None = None,
    open_dxf: bool = False,
    verbose: bool = True,
    pos_listofer: bool = True,
    pos_scale: float = 1.0,
) -> dict[str, Any]:
    """Read the open drawing and write the Excel workbook and the DXF tables.

    With ``pos_listofer`` the user is asked in AutoCAD to select the rebar
    blocks to include (Enter = all) and to pick the table insertion point
    immediately, before the ModelSpace scan starts; the selection filters the
    listofer and a summary table of the bar positions (one row per POS, counts
    added up) is drawn at that point after the calculations finish.
    """
    extractor = ColumnRebarExtractor(
        doc=doc, unit=unit, drawing_scale=drawing_scale)

    # Ask the user first so the selection and the insertion point appear at
    # once, before the (potentially long) ModelSpace scan and checks.
    selected: set[int] | None = None
    pos_point: tuple[float, float] | None = None
    if pos_listofer:
        selected = extractor.select_blocks_on_screen()
        pos_point = extractor.ask_insertion_point()

    extractor.scan_document()
    entries = extractor.build_entries()
    if pos_listofer and selected is not None:
        known = {int(e["id"]) for e in entries if e.get("id") is not None}
        chosen = selected & known
        if chosen:
            entries = [e for e in entries if e.get("id") in chosen]
        else:
            print("No rebar annotation block was selected; using all blocks.")
    extractor.prepare(entries)
    if not extractor.rebars:
        raise ValueError(
            "No rebar annotation (DES1 + DES2) was found in ModelSpace. "
            "Explode the column block first.")

    excel = extractor.export_excel(excel_path)
    dxf = extractor.export_dxf(dxf_path, open_file=open_dxf)
    red, yellow = extractor.warning_counts()

    pos_rows: list[listofer_summary.PosSummaryRow] = []
    if pos_listofer and pos_point is not None:
        items = listofer_summary.pos_items_from_rebar_data(extractor.rebars)
        pos_rows = listofer_summary.summarize_pos_items(items)
        extractor.draw_pos_summary(pos_rows, pos_point, scale=pos_scale)

    if verbose:
        print(extractor.report_text())
        print(f"excel         : {excel}")
        print(f"dxf           : {dxf}")

    return {
        "excel": excel,
        "dxf": dxf,
        "rows": len(extractor.grouped_rows()),
        "pos_rows": pos_rows,
        "pos_point": pos_point,
        "annotations": len(extractor.rebars),
        "errors": red,
        "infos": yellow,
        "columns": [column.name for column in extractor.columns],
        "extractor": extractor,
    }

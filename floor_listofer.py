"""Standalone script: one rebar listofer (Excel + DXF) per Kk rectangle.

Open the drawing in AutoCAD, then run from the repository root (or any
folder; ``src`` is added to ``sys.path`` automatically)::

    python floor_listofer.py

The script reads every closed rectangle on layer ``Kk``:

* the bottom rectangles that are single (one rectangle per floor) are the
  basement floors, numbered from the bottom (-3, -2, -1 in this project);
* the upper floors are split into blocks: left = A, middle = B, right = C,
  and are numbered from 0 upward (0, 1, 2, ...);
* each rebar block (``DES1`` + ``DES2``) is assigned to the rectangle that
  contains its insertion point;
* everything is written into ONE Excel workbook and ONE DXF file next to the
  drawing: ``<drawing stem>_floor_listofer.xlsx`` and ``.dxf``;
* the Excel workbook opens with a ``Summary`` sheet: one row per region with
  its rebar-block, POS and bar counts, total length (m) and weight (kg) per
  diameter, and a ``TOTAL`` row adding up every region;
* after the summary there is one sheet per region (named
  ``Block_<block>_Floor_<floor>``), each holding the POS Summary table;
* the DXF stacks the full listofer table and the POS SUMMARY table of every
  region vertically, and each table title states the block and floor, e.g.
  ``BLOCK A - FLOOR 0 - LISTOFER`` and ``BLOCK A - FLOOR 0 - POS SUMMARY``.

Basement rectangles use ``ALL`` as the block name because they span all
blocks.  Pass ``--out <folder>`` to write the two files somewhere else.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from civiltools.building import listofer_summary as _summary  # noqa: E402
from civiltools.building import longitudinal_rebar_from_dwg as _base  # noqa: E402
from civiltools.building.fast_listofer import FastListoferExtractor  # noqa: E402
from civiltools.excel_header import save_workbook  # noqa: E402


@dataclass(frozen=True)
class KkRectangle:
    """One closed polyline rectangle on layer ``Kk`` (drawing coordinates)."""

    handle: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def center_x(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def center_y(self) -> float:
        return 0.5 * (self.y0 + self.y1)

    def contains(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1


@dataclass(frozen=True)
class Region:
    """A Kk rectangle labelled with its block and floor names."""

    block: str
    floor: int
    rect: KkRectangle


@dataclass(frozen=True)
class RegionSummary:
    """Rebar totals of one Kk rectangle (the Summary sheet row)."""

    floor: int
    block: str
    block_count: int
    pos_count: int
    bar_count: int
    length_m: dict[int, float]
    weight_kg: dict[int, float]
    grand_weight_kg: float


# ---------------------------------------------------------------- LISP read
_KK_RECTANGLES_LISP = (
    "(progn (vl-load-com)"
    ' (setq f (open "{path}" "w") ss (ssget "_X" (list (cons 8 "{layer}"))) i 0)'
    " (if ss (repeat (sslength ss)"
    "  (setq e (ssname ss i) d (entget e) ty (cdr (assoc 0 d)) pts nil)"
    "  (cond"
    '   ((= ty "LWPOLYLINE")'
    "    (foreach g d (if (= (car g) 10) (setq pts (cons (cdr g) pts)))))"
    '   ((= ty "POLYLINE")'
    "    (setq v (entnext e))"
    '    (while (and v (/= (cdr (assoc 0 (entget v))) "SEQEND"))'
    "     (setq p (cdr (assoc 10 (entget v))))"
    "     (if p (setq pts (cons (list (car p) (cadr p)) pts)))"
    "     (setq v (entnext v)))))"
    "  (if (>= (length pts) 3)"
    "   (progn"
    "    (setq xs (mapcar 'car pts) ys (mapcar 'cadr pts))"
    '    (write-line (strcat (cdr (assoc 5 d)) "|"'
    '     (rtos (apply \'min xs) 2 6) "|" (rtos (apply \'min ys) 2 6) "|"'
    '     (rtos (apply \'max xs) 2 6) "|" (rtos (apply \'max ys) 2 6)) f)))'
    "  (setq i (1+ i))))"
    ' (if f (close f)) (close (open "{marker}" "w")) (princ))'
)


def _fwd(path: Path) -> str:
    """AutoLISP treats a backslash inside a string as an escape."""
    return str(path).replace("\\", "/")


def _wait_for_marker(marker: Path, timeout: float = 60.0, poll: float = 0.05) -> bool:
    deadline = time.monotonic() + max(float(timeout), 0.0)
    while time.monotonic() < deadline and not marker.exists():
        try:
            import pythoncom

            pythoncom.PumpWaitingMessages()
        except Exception:
            pass
        time.sleep(poll)
    return marker.exists()


def read_kk_rectangles(doc: Any, layer: str = "Kk") -> list[KkRectangle]:
    """Read closed LWPOLYLINE/POLYLINE rectangles on *layer* via LISP."""
    send = getattr(doc, "SendCommand", None)
    if send is None:
        raise RuntimeError("AutoCAD SendCommand is not available.")
    folder = Path(tempfile.gettempdir())
    stem = f"civiltools_kk_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    target = folder / f"{stem}.txt"
    marker = folder / f"{stem}.done"
    lisp = _KK_RECTANGLES_LISP.format(
        path=_fwd(target), marker=_fwd(marker), layer=layer
    )
    try:
        try:
            doc.Activate()
        except Exception:
            pass
        send(lisp + "\n")
        if not _wait_for_marker(marker, timeout=60.0):
            raise RuntimeError("AutoCAD did not answer the Kk rectangle scan.")
        rects: list[KkRectangle] = []
        text = target.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if not line.strip():
                continue
            parts = line.split("|")
            if len(parts) < 5:
                continue
            handle = parts[0].strip()
            try:
                x0, y0, x1, y1 = (
                    float(value.replace(",", ".")) for value in parts[1:5]
                )
            except ValueError:
                continue
            if x1 <= x0 or y1 <= y0:
                continue
            rects.append(KkRectangle(handle, x0, y0, x1, y1))
        return rects
    finally:
        for path in (target, marker):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


# ----------------------------------------------------------- classification
def group_into_rows(rects: list[KkRectangle]) -> list[list[KkRectangle]]:
    """Group rectangles into floor rows by their vertical overlap."""
    rows: list[list[KkRectangle]] = []
    for rect in sorted(rects, key=lambda r: (r.y0, r.x0)):
        placed = False
        for row in rows:
            ry0 = min(r.y0 for r in row)
            ry1 = max(r.y1 for r in row)
            overlap = min(rect.y1, ry1) - max(rect.y0, ry0)
            if overlap > 0.5 * min(rect.height, ry1 - ry0):
                row.append(rect)
                placed = True
                break
        if not placed:
            rows.append([rect])
    rows.sort(key=lambda row: sum(r.center_y for r in row) / len(row))
    return rows


def classify_regions(rects: list[KkRectangle]) -> list[Region]:
    """Label every rectangle with its floor number and block letter.

    Floors are numbered bottom-up: the leading single-rectangle rows are
    basement floors (``-N .. -1``), the remaining rows start at ``0``.
    Within a multi-block row, rectangles are ordered left to right as
    ``A, B, C, ...``; a basement rectangle spanning the whole row is
    labelled ``ALL``.
    """
    rows = group_into_rows(rects)
    basement_count = 0
    for row in rows:
        if len(row) == 1:
            basement_count += 1
        else:
            break

    regions: list[Region] = []
    for index, row in enumerate(rows):
        floor = index - basement_count
        ordered = sorted(row, key=lambda r: (r.center_x, r.x0))
        if floor < 0 and len(ordered) == 1:
            regions.append(Region("ALL", floor, ordered[0]))
            continue
        for block_index, rect in enumerate(ordered):
            block = _block_letter(block_index)
            regions.append(Region(block, floor, rect))
    regions.sort(key=lambda reg: (reg.floor, _block_sort_key(reg.block)))
    return regions


def _block_letter(index: int) -> str:
    letters = ""
    n = index
    while True:
        letters = chr(ord("A") + n % 26) + letters
        n = n // 26 - 1
        if n < 0:
            break
    return letters


def _block_sort_key(block: str) -> tuple[int, str]:
    return (0, "") if block == "ALL" else (1, block)


def assign_entries(
    entries: list[dict[str, Any]],
    regions: list[Region],
) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]]]:
    """Put every block in the rectangle containing its insertion point."""
    buckets: list[list[dict[str, Any]]] = [[] for _ in regions]
    outside: list[dict[str, Any]] = []
    for entry in entries:
        x, y = float(entry["ip"][0]), float(entry["ip"][1])
        hits = [
            (reg.rect.width * reg.rect.height, index)
            for index, reg in enumerate(regions)
            if reg.rect.contains(x, y)
        ]
        if not hits:
            outside.append(entry)
            continue
        hits.sort(key=lambda item: item[0])
        buckets[hits[0][1]].append(entry)
    return buckets, outside


# ------------------------------------------------------------------- export
def _region_label(region: Region) -> str:
    return f"Block_{region.block}_Floor_{region.floor}"


def _sheet_name(label: str) -> str:
    invalid = '[]:*?/\\'
    return "".join("_" if ch in invalid else ch for ch in label)[:31] or "Region"


def _dxf_title(region: Region, table: str) -> str:
    return f"BLOCK {region.block} - FLOOR {region.floor} - {table}"


def _new_dxf_document(target: Path, template_path: Any) -> Any:
    import shutil

    import ezdxf

    readfile = getattr(ezdxf, "readfile", None)
    if readfile is None:
        from ezdxf import filemanagement

        readfile = filemanagement.readfile
    new = getattr(ezdxf, "new", None)
    if new is None:
        from ezdxf import filemanagement

        new = filemanagement.new
    if template_path and Path(template_path).exists():
        shutil.copy2(template_path, target)
        return readfile(str(target))
    return new("R2010")


def summarize_region(
    region: Region,
    block_count: int,
    pos_rows: list[_summary.PosSummaryRow],
) -> RegionSummary:
    """Collect the rebar totals of one region for the Summary sheet."""
    totals = _summary.pos_summary_totals(pos_rows)
    bar_count = sum(int(row.count) for row in pos_rows if row.count is not None)
    return RegionSummary(
        floor=region.floor,
        block=region.block,
        block_count=int(block_count),
        pos_count=len(pos_rows),
        bar_count=bar_count,
        length_m={
            int(dia): round(float(totals.length_m.get(dia, 0.0)), 2)
            for dia in totals.diameters
        },
        weight_kg={
            int(dia): round(float(totals.weight_kg.get(dia, 0.0)), 2)
            for dia in totals.diameters
        },
        grand_weight_kg=round(float(totals.grand_weight_kg), 2),
    )


def summary_headers(diameters: list[int]) -> list[str]:
    """Header row of the Summary sheet (one length and weight column per dia)."""
    return [
        "Floor",
        "Block",
        "Rebar Blocks",
        "POS",
        "Total Bars",
        *[f"T{int(d)} (m)" for d in diameters],
        *[f"T{int(d)} (kg)" for d in diameters],
        "TOTAL LENGTH (m)",
        "TOTAL WEIGHT (Kg)",
    ]


def summary_row_values(summary: RegionSummary, diameters: list[int]) -> list[Any]:
    """Cell values of one region row of the Summary sheet."""
    total_length = round(
        sum(float(summary.length_m.get(d, 0.0)) for d in diameters), 2
    )
    return [
        summary.floor,
        summary.block,
        summary.block_count,
        summary.pos_count,
        summary.bar_count,
        *[round(float(summary.length_m.get(d, 0.0)), 2) for d in diameters],
        *[round(float(summary.weight_kg.get(d, 0.0)), 2) for d in diameters],
        total_length,
        round(float(summary.grand_weight_kg), 2),
    ]


def summary_total_values(
    summaries: list[RegionSummary],
    diameters: list[int],
) -> list[Any]:
    """Cell values of the Summary sheet TOTAL row (adds up every region row)."""
    length_values = [
        round(sum(float(s.length_m.get(d, 0.0)) for s in summaries), 2)
        for d in diameters
    ]
    weight_values = [
        round(sum(float(s.weight_kg.get(d, 0.0)) for s in summaries), 2)
        for d in diameters
    ]
    return [
        "TOTAL",
        f"{len(summaries)} regions",
        sum(s.block_count for s in summaries),
        sum(s.pos_count for s in summaries),
        sum(s.bar_count for s in summaries),
        *length_values,
        *weight_values,
        round(sum(length_values), 2),
        round(sum(float(s.grand_weight_kg) for s in summaries), 2),
    ]


def _write_summary_sheet(
    ws: Any,
    summaries: list[RegionSummary],
    diameters: list[int],
) -> None:
    """Write the Summary sheet: one row per region plus a TOTAL row."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    thin = Side(style="thin")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    hdr_fill = PatternFill("solid", fgColor="D9E1F2")
    sum_fill = PatternFill("solid", fgColor="F2F2F2")
    bold = Font(bold=True)

    headers = summary_headers(diameters)
    for column, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=column, value=header)
        cell.border, cell.alignment, cell.fill, cell.font = (
            border, center, hdr_fill, bold
        )
    ws.freeze_panes = "A2"

    fixed = 5
    measure_start = fixed + 1
    for row_index, summary in enumerate(summaries, 2):
        values = summary_row_values(summary, diameters)
        for column, value in enumerate(values, 1):
            cell = ws.cell(row=row_index, column=column, value=value)
            cell.border, cell.alignment = border, center
            if column >= measure_start:
                cell.number_format = "0.00"
            elif column >= 3:
                cell.number_format = "#,##0"

    total_row = len(summaries) + 2
    totals = summary_total_values(summaries, diameters)
    for column, value in enumerate(totals, 1):
        cell = ws.cell(row=total_row, column=column, value=value)
        cell.border, cell.alignment, cell.fill, cell.font = (
            border, center, sum_fill, bold
        )
        if column >= measure_start:
            cell.number_format = "0.00"
        elif column >= 3:
            cell.number_format = "#,##0"

    widths = [7, 7, 13, 7, 11] + [10] * (2 * len(diameters)) + [16, 17]
    for column, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(column)].width = width


def write_combined(
    extractor: FastListoferExtractor,
    regions: list[Region],
    buckets: list[list[dict[str, Any]]],
    excel_path: Path,
    dxf_path: Path,
    *,
    summary: bool = True,
) -> int:
    """Write one Excel workbook (Summary + sheet per region) and one DXF."""
    from openpyxl import Workbook

    excel_path.parent.mkdir(parents=True, exist_ok=True)
    dxf_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.active)

    dxf_doc = _new_dxf_document(dxf_path, extractor.template_path)
    msp = dxf_doc.modelspace()
    scale = extractor._layout_scale()
    cell_h = _base.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
    text_h = extractor._table_text_height(scale)
    y_cursor = 0.0
    written = 0
    region_summaries: list[RegionSummary] = []

    for region, region_entries in zip(regions, buckets):
        if not region_entries:
            print(f"Skipping Floor {region.floor} Block {region.block}: no rebar block.")
            continue
        extractor.parse_entries(region_entries)
        label = _region_label(region)
        pos_rows = extractor.pos_summary()
        region_summaries.append(
            summarize_region(region, len(region_entries), pos_rows)
        )
        ws = wb.create_sheet(_sheet_name(label))
        extractor._write_pos_summary_sheet(ws, pos_rows, summary=summary)

        rows = extractor.grouped_rows()
        if rows:
            dias = extractor._used_diameters()
            headers, fixed = extractor._longitudinal_table_headers(dias)
            widths = [
                width * scale
                for width in _base.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS
            ] + [
                _base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH * scale
                for _ in dias
            ]
            y_cursor = extractor._draw_one_longitudinal_table_dxf(
                msp,
                rows,
                0.0,
                y_cursor,
                widths,
                cell_h,
                text_h,
                dias,
                fixed,
                scale,
                title=_dxf_title(region, "LISTOFER"),
                headers=headers,
            )
            if pos_rows:
                y_cursor -= cell_h * _base.VIEW_TABLE_GAP_CELLS
                y_cursor = extractor._draw_pos_summary_dxf(
                    msp,
                    pos_rows,
                    0.0,
                    y_cursor,
                    scale,
                    cell_h,
                    text_h,
                    summary=summary,
                    title=_dxf_title(region, "POS SUMMARY"),
                )
            y_cursor -= cell_h * max(_base.VIEW_TABLE_GAP_CELLS, 2.0) * 2.0

        written += 1
        print(
            f"[{written}/{len(regions)}] {label}: "
            f"{len(region_entries)} block(s), {len(rows)} listofer row(s), "
            f"{len(pos_rows)} POS row(s)"
        )

    if not wb.sheetnames:
        raise RuntimeError("No rebar block was found inside any Kk rectangle.")
    diameters = sorted(
        {dia for region_summary in region_summaries
         for dia in region_summary.length_m}
    )
    summary_ws = wb.create_sheet("Summary", 0)
    _write_summary_sheet(summary_ws, region_summaries, diameters)
    summary_totals = summary_total_values(region_summaries, diameters)
    print(
        f"Summary: {len(region_summaries)} region(s), "
        f"{summary_totals[4]} bar(s), "
        f"total length {summary_totals[-2]:.2f} m, "
        f"total weight {summary_totals[-1]:.2f} kg"
    )
    wb.calculation.fullCalcOnLoad = True
    save_workbook(wb, excel_path)
    dxf_doc.saveas(str(dxf_path))
    return written


def run(
    *,
    layer: str = "Kk",
    out_dir: str | Path | None = None,
    text_height: float = 0.2,
    unit: str = "cm",
    summary: bool = True,
) -> tuple[Path, Path]:
    """Read the open drawing and write one combined Excel and one DXF file."""
    extractor = FastListoferExtractor(unit=unit, text_height=text_height)
    if not extractor.wait_for_document():
        raise RuntimeError("The active AutoCAD document is not responding.")
    doc = extractor.doc
    drawing_name = str(getattr(doc, "Name", "") or "drawing")
    stem = Path(drawing_name).stem or "drawing"
    print(f"Drawing: {drawing_name}")

    rects = read_kk_rectangles(doc, layer=layer)
    if not rects:
        raise RuntimeError(f"No closed polyline rectangles found on layer {layer!r}.")
    regions = classify_regions(rects)
    print(f"Found {len(rects)} rectangle(s) on layer {layer!r} -> {len(regions)} region(s).")
    for region in regions:
        print(
            f"  Floor {region.floor:>3}  Block {region.block:<3}"
            f"  x=[{region.rect.x0:.1f}, {region.rect.x1:.1f}]"
            f"  y=[{region.rect.y0:.1f}, {region.rect.y1:.1f}]"
        )

    entries = extractor.scan_blocks()
    buckets, outside = assign_entries(entries, regions)
    if outside:
        print(f"Warning: {len(outside)} rebar block(s) are outside every Kk rectangle.")

    if out_dir is not None:
        target_dir = Path(out_dir)
    else:
        full_name = str(getattr(doc, "FullName", "") or "").strip()
        target_dir = Path(full_name).resolve().parent if full_name else Path.cwd()
    target_dir.mkdir(parents=True, exist_ok=True)
    excel_path = target_dir / f"{stem}_floor_listofer.xlsx"
    dxf_path = target_dir / f"{stem}_floor_listofer.dxf"

    written = write_combined(
        extractor, regions, buckets, excel_path, dxf_path, summary=summary
    )
    print(
        f"Done: {written} region(s) -> {excel_path.name} and {dxf_path.name} "
        f"in {target_dir}"
    )
    return excel_path, dxf_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Write one combined Excel workbook (sheet per region) and one DXF "
            "file with per-floor/block listofer tables for layer Kk."
        )
    )
    parser.add_argument(
        "--out",
        default=None,
        help="output folder (default: the open drawing's folder)",
    )
    parser.add_argument("--layer", default="Kk", help="layer with floor/block rectangles")
    parser.add_argument(
        "--text-height", type=float, default=0.2, help="listofer text height"
    )
    parser.add_argument(
        "--unit", default="cm", choices=("cm", "mm"), help="drawing unit"
    )
    args = parser.parse_args(argv)
    excel_path, dxf_path = run(
        layer=args.layer,
        out_dir=args.out,
        text_height=args.text_height,
        unit=args.unit,
    )
    print(f"Excel: {excel_path}")
    print(f"DXF  : {dxf_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

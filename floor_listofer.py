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
* the Excel workbook has one sheet per region (named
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

from civiltools.building import longitudinal_rebar_from_dwg as _base  # noqa: E402
from civiltools.building.fast_listofer import FastListoferExtractor  # noqa: E402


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


def write_combined(
    extractor: FastListoferExtractor,
    regions: list[Region],
    buckets: list[list[dict[str, Any]]],
    excel_path: Path,
    dxf_path: Path,
    *,
    summary: bool = True,
) -> int:
    """Write one Excel workbook (sheet per region) and one DXF (tables stacked)."""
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

    for region, region_entries in zip(regions, buckets):
        if not region_entries:
            print(f"Skipping Floor {region.floor} Block {region.block}: no rebar block.")
            continue
        extractor.parse_entries(region_entries)
        label = _region_label(region)
        pos_rows = extractor.pos_summary()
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
    wb.calculation.fullCalcOnLoad = True
    wb.save(str(excel_path))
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

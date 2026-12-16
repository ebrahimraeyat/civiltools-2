"""Column rebar listofer: read the open AutoCAD drawing, check it, export.

Run it from a terminal with the column drawing open in AutoCAD::

    python column_listofer.py

What it does
------------
1. scans ModelSpace for the rebar annotation blocks (``DES1`` + ``DES2``), the
   leaders, the drawn lines/polylines and the texts;
2. reads the ``COLUMN Cn`` titles and the ``(N Columns)`` multiplier, so every
   annotation is attributed to its column;
3. checks every row instead of trusting it:

   * ``N`` must equal ``DES1 count x (N Columns)`` (the drawing stores the
     total in ``N``: C1 annotates ``16T20`` with ``N=32`` for 2 columns);
   * the leader arrow must land on a drawn bar whose drawn length, times the
     drawing scale, equals ``L=``;
   * an annotation inserted twice at the same place is counted once and the
     merge is reported;

4. writes an Excel workbook (one sheet per column, one combined sheet, the
   column summary and the warnings) and a DXF with the same tables;
5. asks the user in AutoCAD to select the rebar annotation blocks to include
   (Enter uses all of them) and computes a POS summary table: one row per POS
   with the counts in that POS summed (the ``pos_listofer=False`` argument
   skips this step).  Drawing that table into the open drawing is off by
   default because it is slow; pass ``draw_in_file=True`` to draw it.

The drawing must be exploded to ModelSpace: a rebar block nested inside a
column block is shared by every piece of the column and would be counted once
per piece.

The engine lives in :mod:`civiltools.building.column_rebar_listofer`.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from civiltools.building.column_rebar_listofer import run  # noqa: E402


if __name__ == "__main__":
    result = run(drawing_scale=50.0, unit="cm", open_dxf=False)
    print()
    print(
        f"done: {result['rows']} row(s) for {len(result['columns'])} column(s), "
        f"{result['errors']} error(s), {result['infos']} info(s)"
    )

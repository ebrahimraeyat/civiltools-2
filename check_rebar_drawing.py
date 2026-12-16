"""Check the open AutoCAD drawing for listofer mistakes, one rebar type at a time.

Run it from a terminal with the drawing open in AutoCAD::

    python check_rebar_drawing.py

The checkers are per rebar type.  The first two are the U-shaped bar
(``TU``) and the closed stirrup (``TO135,85``):

* the drawn shape's length, times the drawing factor, must equal ``L=``
  (for a stirrup: the strokes equal the first leg, ``L=`` the closed
  perimeter plus hooks);
* the dimension line that crosses that mark, divided by the bar spacing plus
  one, must equal the written count;
* the annotation count (``DES1`` / ``n``) must agree with itself and with the
  drawing.

The rules live in :mod:`civiltools.building.rebar_drawing_checker`; the pure
helpers in :mod:`civiltools.building.listofer_checks` are reusable for the
listofer itself.

Every offending block is circled in the drawing itself — red for an error,
yellow for a note — with a numbered panel on the ``ListoferWarnings`` layer.

After the check the user is asked in AutoCAD to select the rebar annotation
blocks for the listofer (Enter uses all of them); a POS summary table is
computed: one row per POS with the counts of the bars in that POS added
together (see :mod:`civiltools.building.listofer_summary`).  Drawing that
table into the open drawing is off by default because it is slow; pass
``draw_in_file=True`` to pick an insertion point and draw it.  Pass
``pos_listofer=False`` to skip this step.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from civiltools.building.rebar_drawing_checker import run  # noqa: E402


if __name__ == "__main__":
    # The foundation plans are drawn in cm at 1:100: one model unit is 100 cm.
    result = run(drawing_scale=100.0, unit="cm")
    errors = sum(1 for issue in result["issues"] if issue.severity == "error")
    print()
    print(f"done: {len(result['issues'])} issue(s), {errors} error(s)")

"""
Select a frame in ETABS from a result table, and make the change visible.

The FreeCAD original wired ``ResultWidget.row_clicked`` to
``etabs.view.show_frame`` / ``show_frame_with_lable_and_story`` on every click.
Those do three things: clear the selection, select the target, and refresh the
view. The port dropped the refresh and added a "same name as last time" guard,
so only the first click ever showed up in ETABS.

Everything here takes a duck-typed *etabs* so it is testable without COM.
"""

from __future__ import annotations

from collections.abc import Callable

# A cell handler takes the source-model row and column of the clicked cell.
CellHandler = Callable[[int, int], None]


def _sapmodel(etabs):
    return getattr(etabs, "SapModel", None)


def _refresh(etabs) -> None:
    """Repaint the ETABS view; without it a new selection is not visible."""
    sap = _sapmodel(etabs)
    if sap is None:
        return
    try:
        sap.View.RefreshView()
    except Exception:  # noqa: BLE001 — a missing view must not break selection
        pass


def select_frame(etabs, name: str) -> bool:
    """Select the frame called *name* (an ETABS unique name) and repaint."""
    sap = _sapmodel(etabs)
    if sap is None or not name:
        return False
    try:
        sap.SelectObj.ClearSelection()
        sap.FrameObj.SetSelected(str(name), True)
    except Exception:  # noqa: BLE001
        return False
    _refresh(etabs)
    return True


def select_frame_by_label_and_story(etabs, label: str, story: str) -> bool:
    """Select a frame by its label and story, as the original P-M-M table did."""
    sap = _sapmodel(etabs)
    if sap is None or not label or not story:
        return False
    try:
        name = sap.FrameObj.GetNameFromLabel(str(label), str(story))[0]
    except Exception:  # noqa: BLE001
        return False
    return select_frame(etabs, name)


def make_cell_handler(etabs, resolve: Callable[[int, int], str | None]) -> CellHandler:
    """Build a ``(row, col) -> None`` handler that selects what *resolve* returns.

    *resolve* returns an ETABS unique name, or ``None``/``""`` for an empty cell.
    """

    def handler(row: int, col: int) -> None:
        try:
            name = resolve(row, col)
        except Exception:  # noqa: BLE001 — out-of-range click after a refresh
            return
        if name is None or name == "":
            return
        select_frame(etabs, str(name))

    return handler

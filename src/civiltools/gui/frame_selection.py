"""
Select a frame in ETABS from a result table, and make the change visible.

The FreeCAD original wired ``ResultWidget.row_clicked`` to
``etabs.view.show_frame`` / ``show_frame_with_lable_and_story`` on every click.
Those do three things: clear the selection, select the target, and refresh the
view.

``RefreshView`` is the expensive call — on a large model it can stall for a
second. Selecting is cheap, so it happens immediately and the refresh is
coalesced: a burst of clicks produces one repaint after the user stops, instead
of one per click.

Everything here takes a duck-typed *etabs* so it is testable without COM.
"""

from __future__ import annotations

from collections.abc import Callable

# Long enough to swallow a burst of clicks, short enough to feel immediate.
REFRESH_DELAY_MS = 120

# A cell handler takes the source-model row and column of the clicked cell.
CellHandler = Callable[[int, int], None]


def _sapmodel(etabs):
    return getattr(etabs, "SapModel", None)


def refresh_view(etabs) -> bool:
    """Repaint the ETABS view; without it a new selection is not visible."""
    sap = _sapmodel(etabs)
    if sap is None:
        return False
    try:
        sap.View.RefreshView()
    except Exception:  # noqa: BLE001 — a missing view must not break selection
        return False
    return True


class RefreshScheduler:
    """Debounce ``RefreshView`` so rapid clicks cost one repaint.

    The timer is created on first use: importing this module must not require a
    ``QApplication``, and tests replace the scheduler with a synchronous fake.
    """

    def __init__(self, delay_ms: int = REFRESH_DELAY_MS):
        self._delay_ms = delay_ms
        self._timer = None
        self._etabs = None

    def request(self, etabs) -> None:
        """Ask for a repaint; a pending request is replaced, not queued."""
        self._etabs = etabs
        self._timer_object().start(self._delay_ms)

    def flush(self) -> bool:
        """Cancel the pending delay and repaint now. Returns True if one ran."""
        if self._etabs is None:
            return False
        self._timer_object().stop()
        return self._fire()

    def _timer_object(self):
        if self._timer is None:
            from PySide6.QtCore import QTimer

            self._timer = QTimer()
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self._fire)
        return self._timer

    def _fire(self) -> bool:
        etabs, self._etabs = self._etabs, None
        if etabs is None:
            return False
        return refresh_view(etabs)


_scheduler: RefreshScheduler = RefreshScheduler()


def set_refresh_scheduler(scheduler) -> None:
    """Replace the module scheduler (tests use a synchronous stand-in)."""
    global _scheduler
    _scheduler = scheduler


def flush_pending_refresh() -> bool:
    """Repaint now if a refresh is waiting, so it cannot fire mid-command.

    A deferred repaint left over from a click must not land while another
    command is driving COM.
    """
    return _scheduler.flush()


def select_frame(etabs, name: str) -> bool:
    """Select the frame called *name* (an ETABS unique name) and repaint.

    The selection is applied at once; the repaint is scheduled so the click
    handler returns without waiting on ETABS.
    """
    sap = _sapmodel(etabs)
    if sap is None or not name:
        return False
    try:
        sap.SelectObj.ClearSelection()
        sap.FrameObj.SetSelected(str(name), True)
    except Exception:  # noqa: BLE001
        return False
    _scheduler.request(etabs)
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

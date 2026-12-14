"""
Click a result-table cell and show that frame in ETABS.

The selection itself is **not implemented here**: ``etabs.view`` from
``etabs_api`` already owns it (``show_frame``, ``show_frame_with_lable_and_story``
— each clears the selection, selects the frame and refreshes the view). This
module only decides *when* to call it.

``RefreshView`` is the expensive part — on a large model it can stall for a
second. So the call is coalesced: a burst of clicks produces one selection
after the user stops, instead of one per click.

Everything here takes a duck-typed *etabs* so it is testable without COM.
"""

from __future__ import annotations

from collections.abc import Callable

# Long enough to swallow a burst of clicks, short enough to feel immediate.
REFRESH_DELAY_MS = 120

# A cell handler takes the source-model row and column of the clicked cell.
CellHandler = Callable[[int, int], None]


class SelectionScheduler:
    """Coalesce frame selections so rapid clicks cost one ETABS round trip.

    The timer is created on first use: importing this module must not require a
    ``QApplication``, and tests replace the scheduler with a synchronous fake.
    """

    def __init__(self, delay_ms: int = REFRESH_DELAY_MS):
        self._delay_ms = delay_ms
        self._timer = None
        self._pending: tuple[object, Callable[[object], bool]] | None = None

    def request(self, etabs, action: Callable[[object], bool]) -> None:
        """Ask for *action(etabs)*; a pending request is replaced, not queued."""
        self._pending = (etabs, action)
        self._timer_object().start(self._delay_ms)

    def flush(self) -> bool:
        """Cancel the pending delay and run it now. Returns True if one ran."""
        if self._pending is None:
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
        pending, self._pending = self._pending, None
        if pending is None:
            return False
        etabs, action = pending
        try:
            action(etabs)
        except Exception:  # noqa: BLE001 — ETABS busy or model closed
            return False
        view = _view(etabs)
        if view is not None:
            try:
                view.refresh_view()
            except Exception:  # noqa: BLE001
                pass
        return True


_scheduler: SelectionScheduler = SelectionScheduler()


def set_selection_scheduler(scheduler) -> None:
    """Replace the module scheduler (tests use a synchronous stand-in)."""
    global _scheduler
    _scheduler = scheduler


def flush_pending_selection() -> bool:
    """Run a waiting selection now, so it cannot fire mid-command.

    A deferred selection left over from a click must not land while another
    command is driving COM.
    """
    return _scheduler.flush()


def _view(etabs):
    """Return ``etabs.view`` (the etabs_api View facade), or None."""
    return getattr(etabs, "view", None)


def select_frame(etabs, name: str) -> bool:
    """Select the frame called *name* (an ETABS unique name).

    Delegates to ``etabs.view.show_frame`` with ``refresh=False``; the repaint
    is coalesced here so a burst of clicks costs one ``RefreshView``.
    """
    view = _view(etabs)
    if view is None or not name:
        return False
    _scheduler.request(etabs, lambda e: e.view.show_frame(str(name), refresh=False))
    return True


def select_frame_by_label_and_story(etabs, label: str, story: str) -> bool:
    """Select a frame by its label and story, as the original P-M-M table did.

    Delegates to ``etabs.view.show_frame_with_lable_and_story``.
    """
    view = _view(etabs)
    if view is None or not label or not story:
        return False
    _scheduler.request(
        etabs,
        lambda e: e.view.show_frame_with_lable_and_story(
            str(label), str(story), refresh=False
        ),
    )
    return True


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

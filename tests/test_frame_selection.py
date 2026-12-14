"""Tests for clicking a result-table cell to show the frame in ETABS.

The selection itself belongs to ``etabs_api.view`` — this module only decides
when to call ``show_frame`` / ``show_frame_with_lable_and_story``. The fake
below mirrors that facade, so these tests check the contract with the library
(the right method, the right arguments, one call per burst) and never a
re-implementation of it.
"""

from __future__ import annotations

import pandas as pd
import pytest

from civiltools.gui import frame_selection


class _FakeView:
    """Mirror of etabs_api.view.View: show_frame does clear + select + refresh."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.selected: list[str] = []
        self.cleared = 0
        self.refreshed = 0
        self.label_map: dict[tuple[str, str], str] = {}

    def show_frame(self, name, refresh=True):
        self.calls.append(("show_frame", name, refresh))
        self.cleared += 1
        self.selected.append(name)
        if refresh:
            self.refreshed += 1
        return True

    def show_frame_with_lable_and_story(self, label, story, refresh=True):
        self.calls.append(("show_frame_with_lable_and_story", label, story, refresh))
        name = self.label_map.get((label, story))
        if not name:
            return False
        return self.show_frame(name, refresh=refresh)

    def refresh_view(self):
        self.refreshed += 1


class _FakeEtabs:
    def __init__(self):
        self.view = _FakeView()


class _ImmediateScheduler:
    """Stand-in for the coalescing scheduler: run the action as soon as asked."""

    def __init__(self):
        self.requests = 0

    def request(self, etabs, action):
        self.requests += 1
        result = action(etabs)
        view = getattr(etabs, "view", None)
        if view is not None:
            view.refresh_view()
        return result

    def flush(self):
        return False


@pytest.fixture
def etabs():
    return _FakeEtabs()


@pytest.fixture(autouse=True)
def immediate_selection():
    """Keep the click tests synchronous; the coalescing has its own tests."""
    previous = frame_selection._scheduler
    scheduler = _ImmediateScheduler()
    frame_selection.set_selection_scheduler(scheduler)
    yield scheduler
    frame_selection.set_selection_scheduler(previous)


def _names_frame():
    return pd.DataFrame(
        {"C1": ["31", "32"], "C2": ["33", "34"]},
        index=["Story2", "Story1"],
    )


class TestSelectFrame:
    def test_delegates_to_view_show_frame(self, etabs):
        assert frame_selection.select_frame(etabs, "31")
        assert etabs.view.calls == [("show_frame", "31", False)]

    def test_repeated_selection_calls_the_library_every_time(self, etabs):
        # The port used to skip this case, which is why only the first click
        # ever showed up in ETABS.
        frame_selection.select_frame(etabs, "31")
        frame_selection.select_frame(etabs, "31")
        assert etabs.view.calls == [("show_frame", "31", False), ("show_frame", "31", False)]

    def test_empty_name_is_ignored(self, etabs):
        assert not frame_selection.select_frame(etabs, "")
        assert etabs.view.calls == []

    def test_missing_view_is_safe(self):
        assert not frame_selection.select_frame(object(), "31")


class TestSelectByLabelAndStory:
    def test_delegates_to_the_library(self, etabs):
        etabs.view.label_map[("C1", "Story2")] = "31"
        assert frame_selection.select_frame_by_label_and_story(etabs, "C1", "Story2")
        assert etabs.view.calls == [
            ("show_frame_with_lable_and_story", "C1", "Story2", False),
            ("show_frame", "31", False),
        ]

    def test_unknown_label_selects_nothing(self, etabs):
        assert frame_selection.select_frame_by_label_and_story(etabs, "C9", "Story9")
        assert etabs.view.selected == []

    def test_missing_label_or_story_is_ignored(self, etabs):
        assert not frame_selection.select_frame_by_label_and_story(etabs, "", "Story2")
        assert not frame_selection.select_frame_by_label_and_story(etabs, "C1", None)
        assert etabs.view.calls == []


class TestCellHandler:
    def test_selects_the_name_for_the_clicked_cell(self, etabs):
        names = _names_frame()
        handler = frame_selection.make_cell_handler(
            etabs, lambda row, col: names.iat[row, col]
        )
        handler(1, 0)
        assert etabs.view.selected == ["32"]

    def test_each_click_selects_its_own_frame(self, etabs):
        names = _names_frame()
        handler = frame_selection.make_cell_handler(
            etabs, lambda row, col: names.iat[row, col]
        )
        handler(0, 0)
        handler(1, 1)
        handler(0, 0)
        assert etabs.view.selected == ["31", "34", "31"]

    def test_empty_cell_selects_nothing(self, etabs):
        handler = frame_selection.make_cell_handler(etabs, lambda row, col: "")
        handler(0, 0)
        assert etabs.view.calls == []

    def test_none_cell_selects_nothing(self, etabs):
        handler = frame_selection.make_cell_handler(etabs, lambda row, col: None)
        handler(0, 0)
        assert etabs.view.calls == []

    def test_out_of_range_click_is_ignored(self, etabs):
        names = _names_frame()
        handler = frame_selection.make_cell_handler(
            etabs, lambda row, col: names.iat[row, col]
        )
        handler(99, 0)
        assert etabs.view.calls == []


class TestSelectionScheduler:
    """The call is deferred and coalesced; the library still does the work."""

    def test_runs_only_after_the_delay(self, qtbot, etabs):
        scheduler = frame_selection.SelectionScheduler(delay_ms=30)
        frame_selection.set_selection_scheduler(scheduler)
        frame_selection.select_frame(etabs, "31")
        assert etabs.view.calls == []
        qtbot.wait(150)
        assert etabs.view.calls == [("show_frame", "31", False)]

    def test_burst_of_clicks_gives_one_library_call(self, qtbot, etabs):
        scheduler = frame_selection.SelectionScheduler(delay_ms=40)
        frame_selection.set_selection_scheduler(scheduler)
        for name in ("31", "32", "33", "34", "31"):
            frame_selection.select_frame(etabs, name)
        qtbot.wait(200)
        assert etabs.view.calls == [("show_frame", "31", False)]

    def test_latest_target_wins(self, qtbot, etabs):
        other = _FakeEtabs()
        scheduler = frame_selection.SelectionScheduler(delay_ms=30)
        frame_selection.set_selection_scheduler(scheduler)
        frame_selection.select_frame(etabs, "31")
        frame_selection.select_frame(other, "32")
        qtbot.wait(150)
        assert etabs.view.calls == []
        assert other.view.calls == [("show_frame", "32", False)]

    def test_flush_runs_now_and_cancels_the_pending_one(self, qtbot, etabs):
        scheduler = frame_selection.SelectionScheduler(delay_ms=500)
        frame_selection.set_selection_scheduler(scheduler)
        frame_selection.select_frame(etabs, "31")
        assert frame_selection.flush_pending_selection() is True
        assert etabs.view.calls == [("show_frame", "31", False)]
        qtbot.wait(150)
        assert etabs.view.calls == [("show_frame", "31", False)]

    def test_flush_with_nothing_pending(self):
        scheduler = frame_selection.SelectionScheduler(delay_ms=30)
        frame_selection.set_selection_scheduler(scheduler)
        assert frame_selection.flush_pending_selection() is False

    def test_library_error_does_not_escape(self, qtbot):
        class _BrokenView:
            @staticmethod
            def show_frame(name, refresh=True):
                raise RuntimeError("busy")

        class _Broken:
            view = _BrokenView

        scheduler = frame_selection.SelectionScheduler(delay_ms=30)
        frame_selection.set_selection_scheduler(scheduler)
        assert frame_selection.select_frame(_Broken, "31")
        qtbot.wait(150)  # must not raise

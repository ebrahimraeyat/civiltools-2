"""Tests for clicking a result-table cell to select the frame in ETABS.

The FreeCAD original wired every click to ``etabs.view.show_frame`` (clear,
select, refresh). The port dropped the refresh and skipped a repeated click on
the same frame, so only the first click was visible; and the P-M-M table had no
handler at all.
"""

from __future__ import annotations

import pandas as pd
import pytest

from civiltools.gui import frame_selection


class _FakeFrameObj:
    def __init__(self):
        self.selected = []
        self.label_map = {}

    def SetSelected(self, name, state):
        self.selected.append((name, state))

    def GetNameFromLabel(self, label, story):
        return (self.label_map.get((label, story), ""), 0)


class _FakeSelectObj:
    def __init__(self):
        self.cleared = 0

    def ClearSelection(self):
        self.cleared += 1


class _FakeView:
    def __init__(self):
        self.refreshed = 0

    def RefreshView(self):
        self.refreshed += 1


class _FakeSapModel:
    def __init__(self):
        self.FrameObj = _FakeFrameObj()
        self.SelectObj = _FakeSelectObj()
        self.View = _FakeView()


class _FakeEtabs:
    def __init__(self):
        self.SapModel = _FakeSapModel()


@pytest.fixture
def etabs():
    return _FakeEtabs()


class _ImmediateScheduler:
    """Stand-in for the debouncing scheduler: repaint as soon as asked."""

    def __init__(self):
        self.requests = 0

    def request(self, etabs):
        self.requests += 1
        frame_selection.refresh_view(etabs)

    def flush(self):
        return False


@pytest.fixture(autouse=True)
def immediate_refresh():
    """Keep the click tests synchronous; the real debounce has its own tests."""
    previous = frame_selection._scheduler
    scheduler = _ImmediateScheduler()
    frame_selection.set_refresh_scheduler(scheduler)
    yield scheduler
    frame_selection.set_refresh_scheduler(previous)


def _names_frame():
    return pd.DataFrame(
        {"C1": ["31", "32"], "C2": ["33", "34"]},
        index=["Story2", "Story1"],
    )


class TestSelectFrame:
    def test_selects_and_clears(self, etabs):
        assert frame_selection.select_frame(etabs, "31")
        assert etabs.SapModel.SelectObj.cleared == 1
        assert etabs.SapModel.FrameObj.selected == [("31", True)]

    def test_refreshes_the_view_so_the_selection_is_visible(self, etabs):
        frame_selection.select_frame(etabs, "31")
        assert etabs.SapModel.View.refreshed == 1

    def test_repeated_selection_still_selects_and_refreshes(self, etabs):
        # The port used to skip this case, which is why only the first click
        # ever showed up in ETABS.
        frame_selection.select_frame(etabs, "31")
        frame_selection.select_frame(etabs, "31")
        assert etabs.SapModel.FrameObj.selected == [("31", True), ("31", True)]
        assert etabs.SapModel.View.refreshed == 2

    def test_empty_name_is_ignored(self, etabs):
        assert not frame_selection.select_frame(etabs, "")
        assert etabs.SapModel.FrameObj.selected == []

    def test_missing_etabs_is_safe(self):
        assert not frame_selection.select_frame(None, "31")

    def test_com_failure_is_reported_not_raised(self):
        class _Broken:
            class SapModel:
                class SelectObj:
                    @staticmethod
                    def ClearSelection():
                        raise RuntimeError("busy")

                class FrameObj:
                    @staticmethod
                    def SetSelected(name, state):
                        pass

        assert not frame_selection.select_frame(_Broken, "31")

    def test_missing_refresh_does_not_break_selection(self):
        class _NoView:
            class SapModel:
                class SelectObj:
                    @staticmethod
                    def ClearSelection():
                        pass

                class FrameObj:
                    selected = []

                    @classmethod
                    def SetSelected(cls, name, state):
                        cls.selected.append(name)

        assert frame_selection.select_frame(_NoView, "31")
        assert _NoView.SapModel.FrameObj.selected == ["31"]


class TestSelectByLabelAndStory:
    def test_resolves_the_unique_name(self, etabs):
        etabs.SapModel.FrameObj.label_map[("C1", "Story2")] = "31"
        assert frame_selection.select_frame_by_label_and_story(etabs, "C1", "Story2")
        assert etabs.SapModel.FrameObj.selected == [("31", True)]

    def test_unknown_label_selects_nothing(self, etabs):
        assert not frame_selection.select_frame_by_label_and_story(etabs, "C9", "Story9")
        assert etabs.SapModel.FrameObj.selected == []

    def test_missing_label_or_story_is_ignored(self, etabs):
        assert not frame_selection.select_frame_by_label_and_story(etabs, "", "Story2")
        assert not frame_selection.select_frame_by_label_and_story(etabs, "C1", None)


class TestCellHandler:
    def test_selects_the_name_for_the_clicked_cell(self, etabs):
        names = _names_frame()
        handler = frame_selection.make_cell_handler(
            etabs, lambda row, col: names.iat[row, col]
        )
        handler(1, 0)
        assert etabs.SapModel.FrameObj.selected == [("32", True)]

    def test_each_click_selects_its_own_frame(self, etabs):
        names = _names_frame()
        handler = frame_selection.make_cell_handler(
            etabs, lambda row, col: names.iat[row, col]
        )
        handler(0, 0)
        handler(1, 1)
        handler(0, 0)
        assert [n for n, _ in etabs.SapModel.FrameObj.selected] == ["31", "34", "31"]

    def test_empty_cell_selects_nothing(self, etabs):
        handler = frame_selection.make_cell_handler(etabs, lambda row, col: "")
        handler(0, 0)
        assert etabs.SapModel.FrameObj.selected == []

    def test_nan_cell_is_treated_as_empty(self, etabs):
        handler = frame_selection.make_cell_handler(etabs, lambda row, col: None)
        handler(0, 0)
        assert etabs.SapModel.FrameObj.selected == []

    def test_out_of_range_click_is_ignored(self, etabs):
        names = _names_frame()
        handler = frame_selection.make_cell_handler(
            etabs, lambda row, col: names.iat[row, col]
        )
        handler(99, 0)
        assert etabs.SapModel.FrameObj.selected == []


class TestRefreshScheduler:
    """The repaint is deferred and coalesced; selecting itself stays immediate."""

    def test_repaints_only_after_the_delay(self, qtbot, etabs):
        scheduler = frame_selection.RefreshScheduler(delay_ms=30)
        scheduler.request(etabs)
        assert etabs.SapModel.View.refreshed == 0
        qtbot.wait(150)
        assert etabs.SapModel.View.refreshed == 1

    def test_burst_of_clicks_gives_one_repaint(self, qtbot, etabs):
        scheduler = frame_selection.RefreshScheduler(delay_ms=40)
        for _ in range(5):
            scheduler.request(etabs)
        qtbot.wait(200)
        assert etabs.SapModel.View.refreshed == 1

    def test_flush_repaints_now_and_cancels_the_pending_one(self, qtbot, etabs):
        scheduler = frame_selection.RefreshScheduler(delay_ms=500)
        scheduler.request(etabs)
        assert scheduler.flush() is True
        assert etabs.SapModel.View.refreshed == 1
        qtbot.wait(150)
        assert etabs.SapModel.View.refreshed == 1

    def test_flush_with_nothing_pending(self):
        scheduler = frame_selection.RefreshScheduler(delay_ms=30)
        assert scheduler.flush() is False

    def test_latest_target_wins(self, qtbot, etabs):
        other = _FakeEtabs()
        scheduler = frame_selection.RefreshScheduler(delay_ms=30)
        scheduler.request(etabs)
        scheduler.request(other)
        qtbot.wait(150)
        assert etabs.SapModel.View.refreshed == 0
        assert other.SapModel.View.refreshed == 1

    def test_select_frame_applies_selection_before_the_repaint(self, qtbot, etabs):
        scheduler = frame_selection.RefreshScheduler(delay_ms=30)
        frame_selection.set_refresh_scheduler(scheduler)
        frame_selection.select_frame(etabs, "31")
        assert etabs.SapModel.FrameObj.selected == [("31", True)]
        assert etabs.SapModel.View.refreshed == 0
        qtbot.wait(150)
        assert etabs.SapModel.View.refreshed == 1

    def test_module_flush_runs_a_pending_refresh(self, qtbot, etabs):
        frame_selection.set_refresh_scheduler(
            frame_selection.RefreshScheduler(delay_ms=500)
        )
        frame_selection.select_frame(etabs, "31")
        assert etabs.SapModel.View.refreshed == 0
        assert frame_selection.flush_pending_refresh() is True
        assert etabs.SapModel.View.refreshed == 1

    def test_module_flush_is_a_no_op_when_idle(self):
        frame_selection.set_refresh_scheduler(
            frame_selection.RefreshScheduler(delay_ms=500)
        )
        assert frame_selection.flush_pending_refresh() is False

"""Tests for the drift dialog's input resolution and allowable-drift column.

These run headless: the dialog is never instantiated, only the module-level
resolvers and the pure post-processing helpers are exercised. A fake ETABS
object stands in for the COM connection.
"""

from __future__ import annotations

import pandas as pd
import pytest

from civiltools.gui.dialogs.drift_dialog import (
    DriftDialog,
    DriftInputError,
    resolve_cd,
    resolve_story_count,
)


class _FakeStory:
    def __init__(self, nx=10, ny=10, fail=False):
        self._nx = nx
        self._ny = ny
        self._fail = fail

    def get_no_of_stories(self, *args, **kwargs):
        if self._fail:
            raise RuntimeError("COM not available")
        return self._nx, self._ny


class _FakeEtabs:
    def __init__(self, nx=10, fail=False):
        self.story = _FakeStory(nx=nx, fail=fail)


class TestResolveStoryCount:
    def test_reads_setting_when_present(self):
        assert resolve_story_count({"no_of_story_x": 12}) == 12

    def test_falls_back_to_the_model_when_setting_missing(self):
        assert resolve_story_count({}, _FakeEtabs(nx=8)) == 8

    def test_ignores_zero_setting_and_uses_the_model(self):
        assert resolve_story_count({"no_of_story_x": 0}, _FakeEtabs(nx=7)) == 7

    def test_missing_setting_and_no_model_raises(self):
        with pytest.raises(DriftInputError, match="Number of stories is not set"):
            resolve_story_count({})

    def test_model_failure_raises_instead_of_defaulting(self):
        with pytest.raises(DriftInputError, match="Number of stories is not set"):
            resolve_story_count({}, _FakeEtabs(fail=True))

    def test_model_reporting_zero_stories_raises(self):
        with pytest.raises(DriftInputError):
            resolve_story_count({}, _FakeEtabs(nx=0))


class TestResolveCd:
    def test_reads_a_positive_value(self):
        assert resolve_cd({"cdx": 4.5}, "cdx", "Cd (X)") == 4.5

    def test_string_value_accepted(self):
        assert resolve_cd({"cdx": "5"}, "cdx", "Cd (X)") == 5.0

    @pytest.mark.parametrize("settings", [{}, {"cdx": None}, {"cdx": ""}])
    def test_missing_value_raises(self, settings):
        with pytest.raises(DriftInputError, match="Cd \\(X\\) is not set"):
            resolve_cd(settings, "cdx", "Cd (X)")

    def test_zero_raises(self):
        with pytest.raises(DriftInputError, match="must be positive"):
            resolve_cd({"cdx": 0}, "cdx", "Cd (X)")

    def test_non_numeric_raises(self):
        with pytest.raises(DriftInputError, match="must be a number"):
            resolve_cd({"cdx": "abc"}, "cdx", "Cd (X)")


def _drift_frame(allowable="0.0056"):
    return pd.DataFrame(
        {
            "Story": ["Story2", "Story2", "Story1", "Story1"],
            "Item": ["Diaphragm X", "Diaphragm Y", "Diaphragm X", "Diaphragm Y"],
            "OutputCase": ["EXDrift", "EYDrift", "EXDrift", "EYDrift"],
            "Max Drift": [0.0030, 0.0020, 0.0025, 0.0015],
            "Avg Drift": [0.0020, 0.0015, 0.0018, 0.0010],
            "Allowable Drift": [allowable] * 4,
        }
    )


class TestRecomputeAllowableDrift:
    def test_tall_building_gets_0_0044_for_cd_4_5(self):
        df = DriftDialog.recompute_allowable_drift(_drift_frame(), 10, 4.5, 4.5)
        assert set(df["Allowable Drift"]) == {"0.0044"}

    def test_short_building_gets_0_0056_for_cd_4_5(self):
        df = DriftDialog.recompute_allowable_drift(_drift_frame(), 4, 4.5, 4.5)
        assert set(df["Allowable Drift"]) == {"0.0056"}

    def test_overrides_a_stale_value_from_the_library(self):
        # The library returned 0.0056 because it was called with no_story=1.
        df = DriftDialog.recompute_allowable_drift(_drift_frame("0.0056"), 10, 4.5, 4.5)
        assert set(df["Allowable Drift"]) == {"0.0044"}

    def test_direction_picks_its_own_cd(self):
        df = DriftDialog.recompute_allowable_drift(_drift_frame(), 10, 4.5, 5.0)
        by_direction = dict(zip(df["Item"], df["Allowable Drift"], strict=True))
        assert by_direction["Diaphragm X"] == "0.0044"   # 0.02 / 4.5
        assert by_direction["Diaphragm Y"] == "0.0040"   # 0.02 / 5.0

    def test_missing_column_is_left_alone(self):
        df = _drift_frame().drop(columns=["Allowable Drift"])
        out = DriftDialog.recompute_allowable_drift(df, 10, 4.5, 4.5)
        assert "Allowable Drift" not in out.columns

    def test_original_frame_not_mutated(self):
        df = _drift_frame()
        DriftDialog.recompute_allowable_drift(df, 10, 4.5, 4.5)
        assert set(df["Allowable Drift"]) == {"0.0056"}


class TestBuildSummary:
    def test_summary_names_story_count_and_limits(self):
        df = DriftDialog.recompute_allowable_drift(_drift_frame(), 10, 4.5, 4.5)
        summary = DriftDialog.build_summary(df, 10, 4.5, 4.5)
        assert "Stories=10" in summary
        assert "0.020" in summary
        assert "0.0044" in summary

    def test_passing_building_says_ok(self):
        df = DriftDialog.recompute_allowable_drift(_drift_frame(), 10, 4.5, 4.5)
        assert "ALL DRIFTS OK" in DriftDialog.build_summary(df, 10, 4.5, 4.5)

    def test_failing_rows_are_counted(self):
        df = DriftDialog.recompute_allowable_drift(_drift_frame(), 10, 4.5, 4.5)
        df.loc[0, "Max Drift"] = 0.0099
        summary = DriftDialog.build_summary(df, 10, 4.5, 4.5)
        assert "EXCEEDS LIMIT in 1 row" in summary


class TestTwoSystemCd:
    class _System:
        def __init__(self, ru, cd):
            self.Ru = ru
            self.cd = cd

    class _Building:
        def __init__(self, ru1, cd1, ru2, cd2):
            self.x_system = TestTwoSystemCd._System(ru1, cd1)
            self.y_system = TestTwoSystemCd._System(ru1, cd1)
            self.building2 = type(
                "B2", (), {"x_system": TestTwoSystemCd._System(ru2, cd2),
                           "y_system": TestTwoSystemCd._System(ru2, cd2)}
            )()

    def test_single_system_keeps_settings_cd(self):
        out = DriftDialog._apply_two_system_cd({}, 4.5, 5.0, False, None, False)
        assert out == (4.5, 5.0)

    def test_second_system_with_larger_ru_governs(self):
        building = self._Building(ru1=7, cd1=4.5, ru2=10, cd2=6.0)
        cdx, cdy = DriftDialog._apply_two_system_cd(
            {}, 4.5, 4.5, True, building, create_t_file=True
        )
        assert (cdx, cdy) == (6.0, 6.0)

    def test_second_system_with_smaller_ru_does_not_govern(self):
        building = self._Building(ru1=10, cd1=4.5, ru2=7, cd2=6.0)
        cdx, cdy = DriftDialog._apply_two_system_cd(
            {}, 4.5, 4.5, True, building, create_t_file=True
        )
        assert (cdx, cdy) == (4.5, 4.5)

    def test_settings_rux_pair_used_without_t_file(self):
        d = {"Rux": 7, "Rux1": 10, "Ruy": 7, "Ruy1": 10, "cdx1": 6.0, "cdy1": 6.5}
        cdx, cdy = DriftDialog._apply_two_system_cd(d, 4.5, 4.5, True, None, False)
        assert (cdx, cdy) == (6.0, 6.5)

    def test_missing_rux1_does_not_crash(self):
        # The original raised TypeError when Rux1 was absent.
        d = {"Rux": 7, "Ruy": 7}
        out = DriftDialog._apply_two_system_cd(d, 4.5, 4.5, True, None, False)
        assert out == (4.5, 4.5)

"""Tests for the pure drift-limit rules in civiltools.core.seismic."""

from __future__ import annotations

import pytest

from civiltools.core.seismic import (
    DRIFT_LIMIT_SHORT,
    DRIFT_LIMIT_TALL,
    SeismicInputError,
    allowable_drift,
    drift_limit,
)


class TestDriftLimit:
    @pytest.mark.parametrize("stories", [1, 2, 3, 4, 5])
    def test_short_buildings_get_relaxed_limit(self, stories):
        assert drift_limit(stories) == DRIFT_LIMIT_SHORT

    @pytest.mark.parametrize("stories", [6, 10, 20, 40])
    def test_tall_buildings_get_strict_limit(self, stories):
        assert drift_limit(stories) == DRIFT_LIMIT_TALL

    def test_boundary_is_five_stories(self):
        assert drift_limit(5) == 0.025
        assert drift_limit(6) == 0.02

    def test_missing_story_count_is_an_error_not_a_default(self):
        with pytest.raises(SeismicInputError, match="Number of stories is required"):
            drift_limit(None)

    def test_zero_or_negative_stories_rejected(self):
        with pytest.raises(SeismicInputError):
            drift_limit(0)
        with pytest.raises(SeismicInputError):
            drift_limit(-3)

    def test_non_integer_rejected(self):
        with pytest.raises(SeismicInputError):
            drift_limit("many")

    def test_float_valued_integer_accepted(self):
        assert drift_limit(10.0) == DRIFT_LIMIT_TALL


class TestAllowableDrift:
    def test_four_story_building_with_cd_4_5(self):
        # The value users see for short buildings: 0.025 / 4.5
        assert allowable_drift(4, 4.5) == pytest.approx(0.005555, abs=1e-6)

    def test_ten_story_building_with_cd_4_5(self):
        # The value users see for tall buildings: 0.02 / 4.5
        assert allowable_drift(10, 4.5) == pytest.approx(0.004444, abs=1e-6)

    def test_displayed_four_decimals_match_etabs_api(self):
        # etabs_api formats the allowable drift as f'{x:.4f}'
        assert f"{allowable_drift(4, 4.5):.4f}" == "0.0056"
        assert f"{allowable_drift(10, 4.5):.4f}" == "0.0044"

    def test_cd_scales_the_limit(self):
        assert allowable_drift(10, 5.0) == pytest.approx(0.004)
        assert allowable_drift(10, 2.5) == pytest.approx(0.008)

    def test_missing_cd_is_an_error(self):
        with pytest.raises(SeismicInputError, match="Cd is required"):
            allowable_drift(10, None)

    def test_non_positive_cd_rejected(self):
        with pytest.raises(SeismicInputError, match="must be positive"):
            allowable_drift(10, 0)
        with pytest.raises(SeismicInputError):
            allowable_drift(10, -4.5)

    def test_missing_story_count_propagates(self):
        with pytest.raises(SeismicInputError, match="Number of stories is required"):
            allowable_drift(None, 4.5)

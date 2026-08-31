"""Tests for minimum flexural reinforcement (Std. 2800 §9-11-5-1)."""

from __future__ import annotations

import pandas as pd
import pytest

from civiltools.building.slab_rebar_service import (
    SlabRebarService,
    compute_minimum_rebar_area,
)


def test_compute_minimum_rebar_area_default_params():
    # 1.4*bw*d/fy governs over 0.25*sqrt(fc)/fy*bw*d for fc=30, fy=340, bw=12, d=27
    as_min = compute_minimum_rebar_area(fc=30, fy=340, bw=12, d=27)
    assert as_min == pytest.approx(133.4117647, rel=1e-6)


def test_apply_minimum_reinforcement_exception_below_min():
    # 1.33*50 = 66.5 < As_min (~133.4) -> capped at 1.33*As_calc, not As_min
    data = pd.DataFrame({"Area": [50.0]})
    result = SlabRebarService.apply_minimum_reinforcement(data, fc=30, fy=340, bw=12, d=27)
    assert result.loc[0, "Area"] == pytest.approx(66.5, rel=1e-6)


def test_apply_minimum_reinforcement_no_bump_needed():
    # As_calc (200) already exceeds As_min (~133.4) -> unchanged
    data = pd.DataFrame({"Area": [200.0]})
    result = SlabRebarService.apply_minimum_reinforcement(data, fc=30, fy=340, bw=12, d=27)
    assert result.loc[0, "Area"] == pytest.approx(200.0, rel=1e-6)


def test_apply_minimum_reinforcement_mixed_rows():
    data = pd.DataFrame({"Area": [50.0, 200.0, 100.0]})
    result = SlabRebarService.apply_minimum_reinforcement(data, fc=30, fy=340, bw=12, d=27)
    assert result["Area"].tolist() == pytest.approx([66.5, 200.0, 133.0], rel=1e-6)


def test_apply_minimum_reinforcement_empty_data():
    data = pd.DataFrame({"Area": []})
    result = SlabRebarService.apply_minimum_reinforcement(data)
    assert result.empty


def test_apply_minimum_reinforcement_none_data():
    assert SlabRebarService.apply_minimum_reinforcement(None) is None

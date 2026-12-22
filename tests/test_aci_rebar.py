"""Tests for core/aci_rebar.py — ACI 318-19 tension development and hooks (SI)."""

from __future__ import annotations

import math

import pytest

from civiltools.core.aci_rebar import (
    grade_factor,
    hook_tail_length,
    hooked_development_length,
    lap_splice_length,
    tension_development_length,
)


def test_straight_bar_table_25_4_2_3_grade_420_d14_fc30():
    # Table 25.4.2.3, No. 19 and smaller: C = 2.1, psi_t = psi_e = psi_g = 1.0
    expected = 400.0 * 14.0 / (2.1 * math.sqrt(30.0))
    assert tension_development_length(400.0, 30.0, 14.0) == pytest.approx(expected)
    assert tension_development_length(400.0, 30.0, 14.0) == pytest.approx(486.9, abs=0.1)


def test_top_bars_use_psi_t_1_3():
    bottom = tension_development_length(400.0, 30.0, 14.0)
    top = tension_development_length(400.0, 30.0, 14.0, psi_t=1.3)
    assert top == pytest.approx(1.3 * bottom)
    assert top == pytest.approx(632.9, abs=0.1)


def test_large_bars_use_c_1_7_and_small_bars_c_2_1():
    d16 = tension_development_length(400.0, 30.0, 16.0)
    assert d16 == pytest.approx(400.0 * 16.0 / (2.1 * math.sqrt(30.0)))
    d25 = tension_development_length(400.0, 30.0, 25.0)
    assert d25 == pytest.approx(400.0 * 25.0 / (1.7 * math.sqrt(30.0)))
    # other spacing / cover conditions: C = 1.4 for small bars
    d14_other = tension_development_length(400.0, 30.0, 14.0, cover_spacing_ok=False)
    assert d14_other == pytest.approx(400.0 * 14.0 / (1.4 * math.sqrt(30.0)))


def test_minimum_development_length_is_300_mm():
    # Grade 280 d10 in fc 40: the formula gives 211 mm, the 300 mm floor wins
    assert tension_development_length(280.0, 40.0, 10.0) == pytest.approx(300.0)


def test_sqrt_fc_and_psi_t_psi_e_are_limited():
    # sqrt(fc) limited to 8.3 MPa: fc = 100 gives 10 -> capped
    capped = tension_development_length(400.0, 100.0, 14.0)
    at_limit = tension_development_length(400.0, 8.3**2, 14.0)
    assert capped == pytest.approx(at_limit)
    # psi_t * psi_e limited to 1.7
    product = tension_development_length(400.0, 30.0, 14.0, psi_t=1.3, psi_e=1.5)
    capped_product = tension_development_length(
        400.0, 30.0, 14.0, psi_t=1.7 / 1.3, psi_e=1.3
    )
    assert product == pytest.approx(capped_product)
    assert product == pytest.approx(
        tension_development_length(400.0, 30.0, 14.0) * 1.7
    )


def test_grade_factor():
    assert grade_factor(280.0) == 1.0
    assert grade_factor(420.0) == 1.0
    assert grade_factor(400.0) == 1.0
    assert grade_factor(500.0) == pytest.approx(1.15)
    assert grade_factor(550.0) == pytest.approx(1.15)
    assert grade_factor(600.0) == pytest.approx(1.3)


def test_hooked_bar_eq_25_4_3_1a():
    # psi_c = 30/105 + 0.6 = 0.8857; psi_o = 1.25; psi_r = 1.0
    expected = (
        400.0 * 1.25 * (30.0 / 105.0 + 0.6) / (23.0 * math.sqrt(30.0)) * 14.0**1.5
    )
    assert hooked_development_length(400.0, 30.0, 14.0) == pytest.approx(expected)
    assert hooked_development_length(400.0, 30.0, 14.0) == pytest.approx(184.1, abs=0.1)


def test_hooked_bar_factors_and_limits():
    # psi_o = 1.0 with a 6db side cover / column core (d20 so no floor applies)
    loose = hooked_development_length(400.0, 30.0, 20.0)
    confined = hooked_development_length(400.0, 30.0, 20.0, psi_o=1.0)
    assert confined == pytest.approx(loose / 1.25)
    # fc >= 40 MPa -> psi_c = 1.0; the formula gives 147 mm, the 150 mm floor wins
    fc40 = hooked_development_length(400.0, 40.0, 14.0)
    expected = 400.0 * 1.25 * 1.0 / (23.0 * math.sqrt(40.0)) * 14.0**1.5
    assert fc40 == pytest.approx(max(expected, 150.0))
    assert hooked_development_length(400.0, 50.0, 16.0) == pytest.approx(
        400.0 * 1.25 / (23.0 * math.sqrt(50.0)) * 16.0**1.5
    )
    # never less than 8db = 112 mm and 150 mm
    small = hooked_development_length(400.0, 30.0, 10.0, psi_o=1.0)
    assert small == pytest.approx(150.0)
    assert hooked_development_length(400.0, 30.0, 10.0) >= 150.0


def test_hook_tail_is_12_db():
    assert hook_tail_length(14.0) == pytest.approx(168.0)
    assert hook_tail_length(12.0) == pytest.approx(144.0)


def test_invalid_inputs_raise():
    with pytest.raises(ValueError, match="fy"):
        tension_development_length(0.0, 30.0, 14.0)
    with pytest.raises(ValueError, match="fc"):
        tension_development_length(400.0, -1.0, 14.0)
    with pytest.raises(ValueError, match="db"):
        tension_development_length(400.0, 30.0, 0.0)
    with pytest.raises(ValueError, match="psi_t"):
        tension_development_length(400.0, 30.0, 14.0, psi_t=0.0)
    with pytest.raises(ValueError, match="psi_o"):
        hooked_development_length(400.0, 30.0, 14.0, psi_o=-1.0)
    with pytest.raises(ValueError, match="fy"):
        grade_factor(0.0)
    with pytest.raises(ValueError, match="db"):
        hook_tail_length(0.0)


def test_lap_splice_class_b_is_1_3_ld_and_class_a_is_1_0_ld():
    ld_bottom = tension_development_length(400.0, 30.0, 14.0)
    ld_top = tension_development_length(400.0, 30.0, 14.0, psi_t=1.3)
    assert lap_splice_length(400.0, 30.0, 14.0) == pytest.approx(1.3 * ld_bottom)
    assert lap_splice_length(400.0, 30.0, 14.0, splice_class="B") == pytest.approx(632.9, abs=0.1)
    assert lap_splice_length(400.0, 30.0, 14.0, splice_class="A") == pytest.approx(ld_bottom)
    assert lap_splice_length(400.0, 30.0, 14.0, psi_t=1.3) == pytest.approx(1.3 * ld_top)
    assert lap_splice_length(400.0, 30.0, 14.0, psi_t=1.3) == pytest.approx(822.8, abs=0.1)


def test_lap_splice_minimum_is_300_mm():
    # ld hits the 300 mm floor for Grade 280 d10 in fc 40
    assert lap_splice_length(280.0, 40.0, 10.0, splice_class="A") == pytest.approx(300.0)
    assert lap_splice_length(280.0, 40.0, 10.0, splice_class="B") == pytest.approx(390.0)


def test_lap_splice_invalid_class_raises():
    with pytest.raises(ValueError, match="splice_class"):
        lap_splice_length(400.0, 30.0, 14.0, splice_class="C")

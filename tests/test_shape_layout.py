"""Tests for the shape -> L1..Ln rule used by the listofer shape blocks.

The numbers are the drawing's own shape legend (``samples.dwg``), so they pin
the convention the user stated: the total length ``L`` is the sum of the legs,
``TO`` legs are written as ``a,b`` and the rest is split between the two
135-degree hooks, and ``TGM`` repeats ``a,b,c`` twice.
"""

from __future__ import annotations

import pytest

from civiltools.building.rebar_block_parsing import (
    KNOWN_BEND_SHAPES,
    shape_attr_values,
    shape_block_name,
    shape_code_of,
    shape_layout,
)


def _values(code, params, total):
    layout, _warns = shape_layout(code, params, total)
    return {tag: round(value, 6) for tag, value in layout.items()}


# ---------------------------------------------------------------- legend rows
def test_straight_bar_puts_everything_in_l1():
    assert _values("TI", [], 1500) == {"L1": 1500}


def test_l_shape_moves_the_hook_out_of_l1():
    assert _values("TL", [200], 1700) == {"L1": 1500, "L2": 200}


def test_u_and_z_shapes_have_two_legs():
    expected = {"L1": 1500, "L2": 300, "L3": 400}
    assert _values("TU", [300, 400], 2200) == expected
    assert _values("TS", [300, 400], 2200) == expected


def test_closed_tie_has_one_leg():
    assert _values("TC", [150], 700) == {"L1": 400, "L2": 150}


def test_open_tie_splits_the_remainder_between_two_hooks():
    # TO400,600 L=2300: 2300 - 2*(400+600) = 300, halved -> 150 per hook.
    assert _values("TO", [400, 600], 2300) == {"L1": 400, "L2": 600, "L3": 150}


def test_open_tie_short_hooks_from_the_column_drawing():
    assert _values("TO", [70, 70], 300) == {"L1": 70, "L2": 70, "L3": 10}
    assert _values("TO", [60, 60], 260) == {"L1": 60, "L2": 60, "L3": 10}


def test_tgm_repeats_abc_twice():
    # TGM,100,200,300 L=3200 -> 100+200+300 twice = 1200, middle = 2000.
    assert _values("TGM", [100, 200, 300], 3200) == {
        "L1": 100, "L2": 200, "L3": 300, "L4": 2000,
    }


def test_lower_case_code_is_the_same_shape():
    assert _values("tc", [150], 700) == {"L1": 400, "L2": 150}


# ------------------------------------------------------------------ mistakes
def test_leg_longer_than_total_is_clamped_and_reported():
    layout, warns = shape_layout("TO", [400, 600], 1000)
    assert layout["L3"] == 0.0
    assert warns and "clamped" in warns[0]


def test_missing_length_does_not_warn_about_every_leg():
    layout, warns = shape_layout("TL", [200], 0)
    assert layout == {"L1": 0.0, "L2": 200.0}
    assert warns == []


def test_tgm_without_three_numbers_falls_back_to_the_generic_mapping():
    layout, _warns = shape_layout("TGM", [100, 200], 3200)
    assert layout == {"L1": 2900.0, "L2": 100.0, "L3": 200.0}


def test_unknown_code_keeps_the_straight_part_rule():
    layout, _warns = shape_layout("TX", [100], 500)
    assert layout == {"L1": 400.0, "L2": 100.0, "L3": 100.0}


@pytest.mark.parametrize(
    ("code", "params", "total", "expected"),
    [
        ("TI", [], 1500, {"L1": "1500"}),
        ("TO", [400, 600], 2300, {"L1": "400", "L2": "600", "L3": "150"}),
        ("TGM", [100, 200, 300], 3200,
         {"L1": "100", "L2": "200", "L3": "300", "L4": "2000"}),
    ],
)
def test_attr_values_are_formatted_for_autocad(code, params, total, expected):
    assert shape_attr_values(code, params, total) == expected


# ------------------------------------------------------------------- blocks
@pytest.mark.parametrize(
    ("code", "block"),
    [("TI", "TI"), ("TL", "TL"), ("TU", "TU"), ("TS", "TS"),
     ("TC", "TC"), ("TO", "TO"), ("TGM", "TGM")],
)
def test_block_name_is_the_code(code, block):
    assert shape_block_name(code) == block


def test_block_name_accepts_a_bare_shape_type():
    assert shape_block_name("I") == "TI"
    assert shape_block_name("U") == "TU"


def test_every_drawn_shape_is_known():
    for code in ("TI", "TL", "TU", "TS", "TC", "TO", "TGM"):
        assert code in KNOWN_BEND_SHAPES


class _Row:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


def test_shape_code_falls_back_to_shape_type():
    assert shape_code_of(_Row(shape_code="TO", shape_type="TO")) == "TO"
    assert shape_code_of(_Row(shape_code="", shape_type="L")) == "TL"
    assert shape_code_of(_Row(shape_type="I")) == "TI"
    assert shape_code_of(_Row()) == "TI"

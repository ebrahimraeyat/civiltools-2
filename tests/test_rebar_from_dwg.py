"""Tests for the plain-text rebar annotations read by Extract Rebars from DWG.

The text parsing is shared with the listofer annotation blocks
(:mod:`civiltools.building.rebar_block_parsing`); these tests cover the
formats seen in the drawings and the pairing of separate text objects.
"""
from __future__ import annotations

import math

import pytest

from civiltools.building.rebar_block_parsing import parse_rebar_text
from civiltools.building.rebar_from_dwg import RebarFromDwg, RebarTextInfo

STEEL_DENSITY = 7850.0


def _engine(*texts: tuple[str, tuple[float, float], float]) -> RebarFromDwg:
    """A RebarFromDwg with fake text objects (no AutoCAD / COM call)."""
    engine = RebarFromDwg.__new__(RebarFromDwg)
    engine.text_objects = [
        RebarTextInfo(index, text, (x, y, 0.0), 0.0, height)
        for index, (text, (x, y), height) in enumerate(texts, 1)
    ]
    return engine


def test_parse_rebar_text_reads_top_note_without_length():
    parsed = parse_rebar_text("1Ø20(TOP)")
    assert (parsed.count, parsed.diameter, parsed.spacing) == (1, 20, None)
    assert parsed.length_cm is None
    assert parsed.has_rebar and parsed.has_designation
    assert not parsed.has_length


def test_parse_rebar_text_reads_meter_length_as_cm():
    parsed = parse_rebar_text("L=2.8m")
    assert parsed.length_cm == pytest.approx(280.0)
    assert parsed.has_length and not parsed.has_designation and not parsed.has_rebar
    assert parse_rebar_text("L=1200cm").length_cm == pytest.approx(1200.0)
    assert parse_rebar_text("L=2.85m").length_cm == pytest.approx(285.0)


def test_parse_rebar_text_reads_designation_and_length_from_one_text():
    parsed = parse_rebar_text("1Ø20(TOP) L=2.8m")
    assert (parsed.count, parsed.diameter) == (1, 20)
    assert parsed.length_cm == pytest.approx(280.0)


def test_parse_rebar_text_reads_main_designation_and_repeat_prefix():
    main = parse_rebar_text("4∅20@25")
    assert (main.count, main.diameter, main.spacing) == (4, 20, 25.0)
    repeated = parse_rebar_text("2x2T12")
    assert (repeated.count, repeated.diameter) == (4, 12)


def test_two_text_top_note_and_meter_length_make_one_complete_bar():
    engine = _engine(
        ("1Ø20(TOP)", (0.0, 0.0), 2.0),
        ("L=2.8m", (0.0, 3.0), 2.0),
    )
    rebars = engine.parse_rebars()
    assert len(rebars) == 1
    rd = rebars[0]
    assert rd.complete
    assert rd.rebar_type == "additional"
    assert (rd.count, rd.diameter, rd.length) == (1, 20, 280)
    expected_weight = round(
        1 * (math.pi / 4.0 * 0.02**2) * 2.8 * STEEL_DENSITY, 2
    )
    assert rd.weight_kg() == expected_weight


def test_bottom_note_and_meter_length_in_one_text():
    engine = _engine(("1Ø16(BOT) L=1.5m", (0.0, 0.0), 2.0))
    rebars = engine.parse_rebars()
    assert len(rebars) == 1
    rd = rebars[0]
    assert rd.complete and rd.rebar_type == "additional"
    assert (rd.count, rd.diameter, rd.length) == (1, 16, 150)


def test_combined_main_rebar_is_main_with_spacing_and_length():
    engine = _engine(("4∅20@25 L=1200cm", (0.0, 0.0), 2.0))
    rebars = engine.parse_rebars()
    assert len(rebars) == 1
    rd = rebars[0]
    assert rd.complete and rd.rebar_type == "main"
    assert (rd.count, rd.diameter, rd.spacing, rd.length) == (4, 20, 25, 1200)


def test_split_main_designation_is_paired_with_nearest_length():
    engine = _engine(
        ("4∅20@25", (0.0, 0.0), 2.0),
        ("L=1200cm", (0.0, 3.0), 2.0),
    )
    rebars = engine.parse_rebars()
    assert len(rebars) == 1
    rd = rebars[0]
    assert rd.complete and rd.rebar_type == "main"
    assert (rd.count, rd.diameter, rd.spacing, rd.length) == (4, 20, 25, 1200)


def test_spacing_only_stirrup_text_is_not_taken_as_a_longitudinal_bar():
    engine = _engine(("T12@15", (0.0, 0.0), 2.0))
    assert engine.parse_rebars() == []

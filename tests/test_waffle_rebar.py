"""Tests for the waffle-slab rebar skeleton (core/waffle_rebar.py)."""

from __future__ import annotations

import math

import pytest

from civiltools.core.waffle_rebar import (
    Beam,
    FormRect,
    WaffleOptions,
    direction_families,
    extract_rib_axes,
    infer_rib_width,
)

FORM = 480.0
PITCH = 600.0
RIB = PITCH - FORM
HALF = RIB / 2.0


def _panel(
    x0: float = 0.0,
    y0: float = 0.0,
    cols: int = 3,
    rows: int = 3,
    form: float = FORM,
    pitch_x: float = PITCH,
    pitch_y: float = PITCH,
) -> list[FormRect]:
    return [
        FormRect.rectangle(
            (x0 + c * pitch_x + form / 2.0, y0 + r * pitch_y + form / 2.0), form, form
        )
        for c in range(cols)
        for r in range(rows)
    ]


def _rotate_point(point: tuple[float, float], angle_deg: float) -> tuple[float, float]:
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    x, y = point
    return (x * ca - y * sa, x * sa + y * ca)


def _rotate_forms(forms: list[FormRect], angle_deg: float) -> list[FormRect]:
    return [
        FormRect(tuple(_rotate_point(p, angle_deg) for p in form.corners))  # type: ignore[arg-type]
        for form in forms
    ]


def _horizontal(segments):
    return [s for s in segments if s.angle_deg < 45.0 or s.angle_deg > 135.0]


def _vertical(segments):
    return [s for s in segments if 45.0 <= s.angle_deg <= 135.0]


def _span(segment) -> tuple[float, float]:
    """Largest span (longest coordinate range) of a segment."""
    dx = abs(segment.p1[0] - segment.p0[0])
    dy = abs(segment.p1[1] - segment.p0[1])
    return (dx, dy) if dx >= dy else (dy, dx)


# ═══════════════════════════════════════════════════════════════════════════
# Rib width inference
# ═══════════════════════════════════════════════════════════════════════════


def test_infer_rib_width_from_form_grid():
    assert infer_rib_width(_panel()) == pytest.approx(RIB, abs=1e-6)


def test_infer_rib_width_from_rectangular_forms():
    forms = [
        FormRect.rectangle((300.0 + c * 660.0, 200.0 + r * 460.0), 600.0, 400.0)
        for c in range(3)
        for r in range(3)
    ]
    assert infer_rib_width(forms) == pytest.approx(60.0, abs=1e-6)


def test_infer_rib_width_ignores_out_of_step_neighbouring_panels():
    # Two panels whose grids are 50 mm out of step across the rib direction:
    # the distance between their edge lines is 50 / 70 mm, but on every rib
    # line the forms are still 120 mm apart.  Inferring from the edge-line
    # spacing used to return ~50 mm and give every rib a doubled axis.
    forms = _panel(0.0, 0.0) + _panel(10000.0, 50.0)
    assert infer_rib_width(forms) == pytest.approx(RIB, abs=1e-6)
    layout = extract_rib_axes(forms)
    assert layout.rib_width == pytest.approx(RIB)
    # one bar per rib line: 4 horizontal and 4 vertical per panel, no doubled lines
    assert len(_horizontal(layout.bars)) == 8
    assert len(_vertical(layout.bars)) == 8


def test_infer_rib_width_needs_more_than_one_form():
    with pytest.raises(ValueError, match="rib width"):
        infer_rib_width([FormRect.rectangle((240.0, 240.0), FORM, FORM)])


def test_explicit_rib_width_is_respected():
    layout = extract_rib_axes(_panel(), options=WaffleOptions(rib_width=RIB))
    assert layout.rib_width == pytest.approx(RIB)
    with pytest.raises(ValueError, match="rib_width"):
        extract_rib_axes(_panel(), options=WaffleOptions(rib_width=0.0))


# ═══════════════════════════════════════════════════════════════════════════
# Stage 2: forms -> rib axes
# ═══════════════════════════════════════════════════════════════════════════


def test_three_by_three_grid_gives_four_axes_each_way():
    layout = extract_rib_axes(_panel())
    assert layout.rib_width == pytest.approx(RIB)
    assert len(layout.axes) == 8

    horizontal = _horizontal(layout.axes)
    vertical = _vertical(layout.axes)
    assert len(horizontal) == 4
    assert len(vertical) == 4

    # axes sit half a rib outside the forms and on the rib centre-lines
    assert sorted(round(s.p0[1], 3) for s in horizontal) == [-60.0, 540.0, 1140.0, 1740.0]
    for segment in horizontal:
        assert min(segment.p0[0], segment.p1[0]) == pytest.approx(-HALF)
        assert max(segment.p0[0], segment.p1[0]) == pytest.approx(1680.0 + HALF)
        assert segment.length == pytest.approx(1800.0)

    assert sorted(round(s.p0[0], 3) for s in vertical) == [-60.0, 540.0, 1140.0, 1740.0]
    for segment in vertical:
        assert min(segment.p0[1], segment.p1[1]) == pytest.approx(-HALF)
        assert max(segment.p0[1], segment.p1[1]) == pytest.approx(1680.0 + HALF)
        assert segment.length == pytest.approx(1800.0)


def test_rectangular_forms_produce_their_own_rib_lines():
    forms = [
        FormRect.rectangle((300.0 + c * 660.0, 200.0 + r * 460.0), 600.0, 400.0)
        for c in range(3)
        for r in range(3)
    ]
    layout = extract_rib_axes(forms)
    assert layout.rib_width == pytest.approx(60.0)
    horizontal = _horizontal(layout.axes)
    vertical = _vertical(layout.axes)
    assert sorted(round(s.p0[1], 3) for s in horizontal) == [-30.0, 430.0, 890.0, 1350.0]
    assert sorted(round(s.p0[0], 3) for s in vertical) == [-30.0, 630.0, 1290.0, 1950.0]


def test_rotated_grid_keeps_its_local_directions():
    forms = _rotate_forms(_panel(), 30.0)
    layout = extract_rib_axes(forms)
    assert len(layout.axes) == 8
    angles = sorted(round(a, 1) for a in layout.direction_families_deg)
    assert angles == [30.0, 120.0]
    for segment in layout.axes:
        assert segment.length == pytest.approx(1800.0)
        assert round(segment.angle_deg, 1) in (30.0, 120.0)
    assert len(layout.bars) == 8


def test_direction_families_handles_wraparound_at_zero():
    samples = [(179.6, 1.0), (0.2, 1.0), (90.0, 2.0)]
    families = direction_families(samples, 1.0)
    assert len(families) == 2
    families.sort(key=lambda item: item[0])
    assert families[0][0] == pytest.approx(90.0, abs=0.01)
    assert sorted(families[1][1]) == [0, 1]
    assert min(families[1][0], 180.0 - families[1][0]) == pytest.approx(0.1, abs=0.1)


# ═══════════════════════════════════════════════════════════════════════════
# Stage 3-4: cutting at beams and joining across beams
# ═══════════════════════════════════════════════════════════════════════════


def _two_panel_geometry(shift_top: float = 0.0):
    """Two 3x2 form panels separated by a 600 mm beam centred on y = 1500."""
    bottom = _panel(0.0, 0.0, cols=3, rows=2)
    top = _panel(shift_top, 1920.0, cols=3, rows=2)
    beam = Beam((-500.0, 1500.0), (2300.0, 1500.0), width=600.0)
    return bottom, top, beam


def test_ribs_aligned_across_a_beam_become_one_bar():
    bottom, top, beam = _two_panel_geometry()
    layout = extract_rib_axes(bottom + top, [beam])

    horizontal = _horizontal(layout.bars)
    vertical = _vertical(layout.bars)
    assert len(horizontal) == 6  # 3 per panel, parallel to the beam: never joined
    assert len(vertical) == 4  # joined across the beam into one bar
    for segment in horizontal:
        assert segment.length == pytest.approx(1800.0)
    for segment in vertical:
        assert segment.length == pytest.approx(3120.0)
        assert min(segment.p0[1], segment.p1[1]) == pytest.approx(-60.0)
        assert max(segment.p0[1], segment.p1[1]) == pytest.approx(3060.0)


def test_ribs_shifting_across_a_beam_are_not_joined():
    bottom, top, beam = _two_panel_geometry(shift_top=300.0)
    layout = extract_rib_axes(bottom + top, [beam])

    vertical = _vertical(layout.bars)
    assert len(vertical) == 8  # 4 below + 4 above, not collinear -> separate bars
    for segment in vertical:
        assert segment.length == pytest.approx(1200.0)
    assert len(_horizontal(layout.bars)) == 6


def test_bar_join_tolerance_controls_joining_across_a_beam():
    bottom, top, beam = _two_panel_geometry()
    # the top panel is shifted 25 mm sideways: more than the 20 mm line
    # tolerance (so the rib lattice keeps two lines) but within the 30 mm
    # bar-join tolerance
    layout = extract_rib_axes(
        _panel(0.0, 0.0, cols=3, rows=2) + _panel(25.0, 1920.0, cols=3, rows=2),
        [beam],
        options=WaffleOptions(bar_join_tolerance=30.0),
    )
    assert len(_vertical(layout.bars)) == 4
    assert all(s.length == pytest.approx(3120.0) for s in _vertical(layout.bars))

    # with a 10 mm tolerance the 25 mm shift must refuse the join
    layout = extract_rib_axes(
        _panel(0.0, 0.0, cols=3, rows=2) + _panel(25.0, 1920.0, cols=3, rows=2),
        [beam],
        options=WaffleOptions(bar_join_tolerance=10.0),
    )
    vertical = _vertical(layout.bars)
    assert len(vertical) == 8
    assert all(segment.length == pytest.approx(1200.0) for segment in vertical)


def test_aligned_bars_join_across_a_short_gap_without_any_beam():
    # Two panels leaving a 420 mm gap between them: no beam at all, but the
    # bar ends are aligned and within the 1 m gap limit -> one bar
    forms = _panel(0.0, 0.0, cols=2, rows=2) + _panel(0.0, 1620.0, cols=2, rows=2)
    layout = extract_rib_axes(forms)
    vertical = _vertical(layout.bars)
    assert len(vertical) == 3
    for segment in vertical:
        assert segment.length == pytest.approx(2820.0)
    assert len(_horizontal(layout.bars)) == 6


def test_bars_do_not_join_across_an_opening_larger_than_the_gap_limit():
    # Two panels 1800 mm apart: an opening wider than the 1 m gap limit keeps
    # the aligned bars separate
    forms = _panel(0.0, 0.0, cols=2, rows=2) + _panel(0.0, 3000.0, cols=2, rows=2)
    layout = extract_rib_axes(forms)
    vertical = _vertical(layout.bars)
    assert len(vertical) == 6
    assert all(segment.length == pytest.approx(1200.0) for segment in vertical)

    # raising the gap limit joins them
    layout = extract_rib_axes(forms, options=WaffleOptions(bar_join_gap=2000.0))
    vertical = _vertical(layout.bars)
    assert len(vertical) == 3
    assert all(segment.length == pytest.approx(4200.0) for segment in vertical)


def test_bars_off_set_more_than_the_lateral_tolerance_stay_separate():
    # 300 mm sideways step between the two panels -> not the same bar line
    forms = _panel(0.0, 0.0, cols=2, rows=2) + _panel(300.0, 1920.0, cols=2, rows=2)
    layout = extract_rib_axes(forms)
    assert len(_vertical(layout.bars)) == 6
    assert all(segment.length == pytest.approx(1200.0) for segment in _vertical(layout.bars))


def test_rib_lying_inside_a_beam_band_is_removed():
    beam = Beam((540.0, -500.0), (540.0, 2300.0), width=600.0)
    layout = extract_rib_axes(_panel(), [beam])

    vertical = _vertical(layout.bars)
    assert len(vertical) == 3
    assert sorted(round(s.p0[0], 3) for s in vertical) == [-60.0, 1140.0, 1740.0]
    horizontal = _horizontal(layout.bars)
    assert len(horizontal) == 4  # cut at the beam, then joined back across it
    assert all(segment.length == pytest.approx(1800.0) for segment in horizontal)


def test_rotated_two_panel_plan_joins_across_rotated_beam():
    bottom, top, beam = _two_panel_geometry()
    angle = 30.0
    rotated_forms = _rotate_forms(bottom + top, angle)
    rotated_beam = Beam(
        _rotate_point(beam.p0, angle),
        _rotate_point(beam.p1, angle),
        width=beam.width,
    )
    layout = extract_rib_axes(rotated_forms, [rotated_beam])
    assert len(layout.bars) == 10
    joined = [s for s in layout.bars if s.length > 3000.0]
    assert len(joined) == 4
    assert all(s.length == pytest.approx(3120.0) for s in joined)


def test_rib_just_beyond_a_beam_end_is_still_joined_across_the_beam():
    """Beam lines are trimmed at the form edges; the edge rib lies just past the end."""
    forms = _panel(0.0, 0.0, cols=2, rows=2) + _panel(1920.0, 0.0, cols=2, rows=2)
    # vertical beam between the panels, stopped at y = 900: the top horizontal
    # rib (y = 1140) passes 240 mm beyond the beam end, inside half its width
    beam = Beam((1500.0, -500.0), (1500.0, 900.0), width=600.0)
    layout = extract_rib_axes(forms, [beam])

    horizontal = _horizontal(layout.bars)
    vertical = _vertical(layout.bars)
    assert len(horizontal) == 3
    for segment in horizontal:
        assert segment.length == pytest.approx(3120.0)
    assert len(vertical) == 6
    assert all(segment.length == pytest.approx(1200.0) for segment in vertical)


# ═══════════════════════════════════════════════════════════════════════════
# Validation
# ═══════════════════════════════════════════════════════════════════════════


def test_empty_input_and_bad_tolerances_raise():
    with pytest.raises(ValueError, match="No waffle forms"):
        extract_rib_axes([])
    with pytest.raises(ValueError, match="positive"):
        extract_rib_axes(_panel(), options=WaffleOptions(angle_tolerance_deg=0.0))
    with pytest.raises(ValueError, match="positive"):
        extract_rib_axes(_panel(), options=WaffleOptions(line_tolerance=-1.0))
    with pytest.raises(ValueError, match="negative"):
        extract_rib_axes(_panel(), options=WaffleOptions(end_gap_tolerance=-1.0))
    with pytest.raises(ValueError, match="bar_join"):
        extract_rib_axes(_panel(), options=WaffleOptions(bar_join_tolerance=0.0))
    with pytest.raises(ValueError, match="bar_join"):
        extract_rib_axes(_panel(), options=WaffleOptions(bar_join_gap=-1.0))
    with pytest.raises(ValueError, match="width"):
        Beam((0.0, 0.0), (100.0, 0.0), width=0.0)
    with pytest.raises(ValueError, match="four"):
        FormRect(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0)))  # type: ignore[arg-type]

"""Tests for the waffle-slab rebar skeleton (core/waffle_rebar.py)."""

from __future__ import annotations

import math

import pytest

from civiltools.core.waffle_rebar import (
    AnchorageSettings,
    AnchoredBar,
    BarEnd,
    Beam,
    FormRect,
    LapSettings,
    ScheduleRow,
    Segment,
    WaffleOptions,
    anchor_bar_ends,
    bar_cut_length,
    bar_schedule,
    bar_shape_code,
    cut_bars_with_laps,
    direction_families,
    extract_between_rib_bars,
    extract_rib_axes,
    hook_leg_lengths,
    infer_rib_width,
    join_aligned_bar_paths,
    link_centres,
    link_schedule,
    split_bar_with_laps,
    stock_bar_schedule,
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


def _flat(points) -> list[float]:
    """Flatten a sequence of points for pytest.approx (which rejects nesting)."""
    return [coord for point in points for coord in point]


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


def test_auto_bar_join_connects_shifted_pieces_with_a_1to6_slope():
    """Shifted ribs on the two sides of a beam join with a sloping diagonal."""
    bottom = _panel(0.0, 0.0, cols=3, rows=2)
    top = _panel(50.0, 1920.0, cols=3, rows=2)
    beam = Beam((-500.0, 1500.0), (2300.0, 1500.0), width=600.0)
    layout = extract_rib_axes(bottom + top, [beam])

    vertical = _vertical(layout.bars)
    assert len(vertical) == 4
    assert len(layout.bar_paths) == len(layout.bars)
    paths = [path for path in layout.bar_paths if len(path) > 2]
    assert len(paths) == 4
    # each bar runs straight along each piece's own line (x = -60 below the
    # beam, x = -10 above it) and slopes 50 mm over the 720 mm gap between
    # the facing ends (slope 1:14.4, flatter than 1:6)
    first = min(paths, key=lambda path: path[0][0])
    assert _flat(first) == pytest.approx(
        _flat([(-60.0, -60.0), (-60.0, 1140.0), (-10.0, 1860.0), (-10.0, 3060.0)])
    )
    chord = next(s for s in vertical if s.p0[0] == pytest.approx(-60.0))
    assert chord.length == pytest.approx(math.hypot(50.0, 3120.0))
    assert chord.p0 == pytest.approx((-60.0, -60.0))
    assert chord.p1 == pytest.approx((-10.0, 3060.0))

    # an explicit numeric tolerance keeps the old straight-only join, and
    # "auto" is the default
    assert WaffleOptions().bar_join_tolerance == "auto"
    straight_only = extract_rib_axes(
        bottom + top, [beam], options=WaffleOptions(bar_join_tolerance=30.0)
    )
    assert len(_vertical(straight_only.bars)) == 8
    assert all(len(path) == 2 for path in straight_only.bar_paths)


def test_auto_bar_join_requires_a_gap_of_six_times_the_shift():
    beam = Beam((-500.0, 1500.0), (2300.0, 1500.0), width=600.0)
    bottom = _panel(0.0, 0.0, cols=3, rows=2)
    # the 720 mm gap between the facing ends allows a 120 mm shift at 1:6
    joined = extract_rib_axes(bottom + _panel(120.0, 1920.0, cols=3, rows=2), [beam])
    assert len(_vertical(joined.bars)) == 4
    assert sum(1 for path in joined.bar_paths if len(path) > 2) == 4
    separate = extract_rib_axes(bottom + _panel(121.0, 1920.0, cols=3, rows=2), [beam])
    assert len(_vertical(separate.bars)) == 8
    assert all(len(path) == 2 for path in separate.bar_paths)


def test_auto_bar_join_slope_option_allows_steeper_joins():
    """``bar_join_slope`` sets the 1:N limit of the sloping join."""
    beam = Beam((-500.0, 1500.0), (2300.0, 1500.0), width=600.0)
    forms = _panel(0.0, 0.0, cols=3, rows=2) + _panel(200.0, 1920.0, cols=3, rows=2)
    # 720 mm gap, 200 mm shift = 1:3.6: not joined at the default 1:6
    assert WaffleOptions().bar_join_slope == 6.0
    default = extract_rib_axes(forms, [beam])
    assert len(_vertical(default.bars)) == 8
    assert all(len(path) == 2 for path in default.bar_paths)
    # 1:3.6 fits when the limit is 1:3.5 (720 / 3.5 = 205.7 mm)
    steep = extract_rib_axes(forms, [beam], options=WaffleOptions(bar_join_slope=3.5))
    assert len(_vertical(steep.bars)) == 4
    paths = [path for path in steep.bar_paths if len(path) > 2]
    assert len(paths) == 4
    first = min(paths, key=lambda path: path[0][0])
    assert _flat(first) == pytest.approx(
        _flat([(-60.0, -60.0), (-60.0, 1140.0), (140.0, 1860.0), (140.0, 3060.0)])
    )
    # a limit of 1:4 (720 / 4 = 180 mm) still rejects the 200 mm shift
    still_steep = extract_rib_axes(forms, [beam], options=WaffleOptions(bar_join_slope=4.0))
    assert len(_vertical(still_steep.bars)) == 8


def test_auto_bar_join_keeps_aligned_pieces_when_a_slope_could_reach_the_next_rib():
    """An aligned piece must join its own rib, not a neighbour a 1:4 join reaches.

    The 1500 mm beam across the 2900 mm gap gives the sloping join a reach
    wider than the 600 mm rib pitch, so the next rib is a candidate too; the
    tie on the gap is broken by the lateral offset and the straight join wins.
    """
    bottom = _panel(0.0, 0.0, cols=3, rows=2)
    top = _panel(0.0, 4100.0, cols=3, rows=2)
    beam = Beam((-500.0, 2590.0), (2300.0, 2590.0), width=1500.0)
    layout = extract_rib_axes(bottom + top, [beam], options=WaffleOptions(bar_join_slope=4.0))
    vertical = _vertical(layout.bars)
    assert len(vertical) == 4
    assert all(segment.length == pytest.approx(5300.0) for segment in vertical)
    assert all(len(path) == 2 for path in layout.bar_paths)


def test_auto_bar_join_does_not_bridge_an_opening():
    # two panels 1800 mm apart with a 50 mm shift: a 1:6 slope would fit,
    # but the gap is wider than the 1 m gap limit and no beam fills it
    forms = _panel(0.0, 0.0, cols=2, rows=2) + _panel(50.0, 3000.0, cols=2, rows=2)
    layout = extract_rib_axes(forms)
    assert len(_vertical(layout.bars)) == 6
    assert all(len(path) == 2 for path in layout.bar_paths)


def test_auto_bar_join_bridges_a_wide_beam_band_with_a_1to6_slope():
    bottom = _panel(0.0, 0.0, cols=3, rows=2)
    top = _panel(50.0, 2490.0, cols=3, rows=2)
    beam = Beam((-500.0, 1770.0), (2300.0, 1770.0), width=700.0)
    layout = extract_rib_axes(bottom + top, [beam])
    vertical = _vertical(layout.bars)
    assert len(vertical) == 4
    paths = [path for path in layout.bar_paths if len(path) > 2]
    assert len(paths) == 4
    first = min(paths, key=lambda path: path[0][0])
    assert _flat(first) == pytest.approx(
        _flat([(-60.0, -60.0), (-60.0, 1140.0), (-10.0, 2430.0), (-10.0, 3630.0)])
    )


def test_auto_bar_join_chains_two_1to6_slopes():
    forms = (
        _panel(0.0, 0.0, cols=3, rows=2)
        + _panel(50.0, 1920.0, cols=3, rows=2)
        + _panel(100.0, 3840.0, cols=3, rows=2)
    )
    layout = extract_rib_axes(forms)
    assert len(_vertical(layout.bars)) == 4
    first = min((p for p in layout.bar_paths if len(p) > 2), key=lambda p: p[0][0])
    assert _flat(first) == pytest.approx(
        _flat(
            [
                (-60.0, -60.0),
                (-60.0, 1140.0),
                (-10.0, 1860.0),
                (-10.0, 3060.0),
                (40.0, 3780.0),
                (40.0, 4980.0),
            ]
        )
    )


def test_join_aligned_bar_paths_keeps_pieces_and_path():
    pieces = [
        Segment((0.0, 0.0), (1000.0, 0.0)),
        Segment((1600.0, 50.0), (2600.0, 50.0)),
    ]
    [bar, path, members] = join_aligned_bar_paths(pieces)[0]
    assert _flat(path) == pytest.approx(
        _flat([(0.0, 0.0), (1000.0, 0.0), (1600.0, 50.0), (2600.0, 50.0)])
    )
    assert members == pieces
    assert bar.p0 == pytest.approx((0.0, 0.0))
    assert bar.p1 == pytest.approx((2600.0, 50.0))

    # a 250 mm gap with a 50 mm shift is steeper than 1:6 -> not joined
    steep = [pieces[0], Segment((1250.0, 50.0), (2250.0, 50.0))]
    assert len(join_aligned_bar_paths(steep)) == 2


def test_bar_join_option_validation():
    for value in ("wide", 0.0, -5.0, float("nan")):
        with pytest.raises(ValueError, match="bar_join"):
            extract_rib_axes(_panel(), options=WaffleOptions(bar_join_tolerance=value))
    for slope in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="bar_join_slope"):
            extract_rib_axes(_panel(), options=WaffleOptions(bar_join_slope=slope))
    # the string is case-insensitive
    layout = extract_rib_axes(_panel(), options=WaffleOptions(bar_join_tolerance="Auto"))
    assert layout.bars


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


# ═══════════════════════════════════════════════════════════════════════════
# Top-layer bars between two ribs
# ═══════════════════════════════════════════════════════════════════════════


def test_between_rib_bars_default_to_one_line_in_the_middle_of_each_strip():
    # 3x3 panel: ribs at -60, 540, 1140, 1740; one bar midway between each
    # pair of ribs runs on the form centre lines 240 / 840 / 1440
    bars, pieces = extract_between_rib_bars(_panel())
    horizontal = _horizontal(bars)
    vertical = _vertical(bars)
    assert len(horizontal) == 3
    assert len(vertical) == 3
    assert sorted(seg.p0[1] for seg in horizontal) == pytest.approx([240.0, 840.0, 1440.0])
    assert sorted(seg.p0[0] for seg in vertical) == pytest.approx([240.0, 840.0, 1440.0])
    for seg in bars:
        assert seg.length == pytest.approx(1800.0)
    assert len(pieces) == 6
    assert all(len(member) == 1 for member in pieces)


def test_two_between_rib_bars_divide_the_strip_in_thirds():
    bars, _ = extract_between_rib_bars(_panel(), count=2)
    horizontal = _horizontal(bars)
    vertical = _vertical(bars)
    # rib pitch 600 -> bars at the strip centre -100 and centre +100
    thirds = [140.0, 340.0, 740.0, 940.0, 1340.0, 1540.0]
    assert sorted(seg.p0[1] for seg in horizontal) == pytest.approx(thirds)
    assert sorted(seg.p0[0] for seg in vertical) == pytest.approx(thirds)
    assert len(horizontal) == 6
    assert len(vertical) == 6
    assert all(seg.length == pytest.approx(1800.0) for seg in bars)


def test_between_rib_bars_are_cut_at_beams_and_joined_across_them():
    bottom, top, beam = _two_panel_geometry()
    bars, pieces = extract_between_rib_bars(bottom + top, [beam])
    horizontal = _horizontal(bars)
    vertical = _vertical(bars)
    assert len(horizontal) == 4  # two rows per panel, parallel to the beam
    assert all(seg.length == pytest.approx(1800.0) for seg in horizontal)
    assert len(vertical) == 3  # three lines cut at the beam and joined across it
    for seg in vertical:
        assert seg.length == pytest.approx(3120.0)
        assert min(seg.p0[1], seg.p1[1]) == pytest.approx(-60.0)
        assert max(seg.p0[1], seg.p1[1]) == pytest.approx(3060.0)
    for seg, member_pieces in zip(bars, pieces):
        if _vertical([seg]):
            # the pre-merge pieces end half a rib past the last form of each
            # panel (1140 / 1860), like the rib bars of the same fixture
            ys = sorted(y for piece in member_pieces for y in (piece.p0[1], piece.p1[1]))
            assert ys == pytest.approx([-60.0, 1140.0, 1860.0, 3060.0])
        else:
            assert len(member_pieces) == 1


def test_between_rib_bars_follow_a_rotated_grid():
    bars, _ = extract_between_rib_bars(_rotate_forms(_panel(), 30.0))
    assert len(bars) == 6
    for seg in bars:
        assert seg.length == pytest.approx(1800.0)
        assert seg.angle_deg % 90.0 == pytest.approx(30.0, abs=0.2)


def test_between_rib_bars_count_zero_and_validation():
    assert extract_between_rib_bars(_panel(), count=0) == ([], [])
    with pytest.raises(ValueError, match="count"):
        extract_between_rib_bars(_panel(), count=-1)
    with pytest.raises(ValueError, match="No waffle forms"):
        extract_between_rib_bars([])


# ═══════════════════════════════════════════════════════════════════════════
# Stage 5: end anchorage at the first obstacle line
# ═══════════════════════════════════════════════════════════════════════════

# d14, fy 400, fc 30: ld bottom = 486.9, ld top = 632.9, ldh = 184.1, tail = 168
LD_BOTTOM = 486.8644955601477
LD_TOP = 632.9238442281919
LDH = 184.14810072159275
TAIL = 168.0


def _face_line(x: float, y0: float = -1000.0, y1: float = 1000.0) -> Segment:
    """A vertical beam face / edge line at x."""
    return Segment((x, y0), (x, y1))


def test_bar_hooks_40_mm_before_the_first_line_it_meets():
    # the bar ends at x = 1000 and a beam face line is 200 mm ahead; 200 < ld =
    # 487, so the bar runs on to 40 mm before the line and hooks 12 db along it
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    [anchored] = anchor_bar_ends([bar], [_face_line(1200.0)], AnchorageSettings(top_bars=False))
    assert anchored.ends[0].kind == "straight"
    assert anchored.ends[1].kind == "hook"
    assert anchored.ends[1].length == pytest.approx(LDH)
    assert anchored.segment.p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.segment.p1 == pytest.approx((1200.0 - 40.0, 0.0))
    assert len(anchored.hooks) == 1
    hook = anchored.hooks[0]
    assert hook.p0 == pytest.approx(anchored.segment.p1)
    assert hook.length == pytest.approx(TAIL)
    # the leg lies along the obstacle line (vertical), on the side with more room
    assert hook.p1 == pytest.approx((1200.0 - 40.0, TAIL))


def test_bar_extends_straight_ld_when_the_first_line_is_beyond_ld():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    line = _face_line(1800.0)  # 800 mm ahead > ld
    [anchored] = anchor_bar_ends([bar], [line], AnchorageSettings(top_bars=False))
    assert [e.kind for e in anchored.ends] == ["straight", "straight"]
    assert anchored.ends[1].length == pytest.approx(LD_BOTTOM)
    assert anchored.segment.p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.segment.p1 == pytest.approx((1000.0 + LD_BOTTOM, 0.0))
    assert anchored.hooks == ()


def test_top_bar_hooks_where_bottom_bar_reaches_straight():
    # the line is 500 mm ahead: the bottom ld (487) stops 13 mm before it, the
    # top ld (633) would cross it and hooks 40 mm before it
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    line = _face_line(1500.0)
    [bottom] = anchor_bar_ends([bar], [line], AnchorageSettings(top_bars=False))
    assert bottom.ends[1].kind == "straight"
    assert bottom.segment.p1 == pytest.approx((1000.0 + LD_BOTTOM, 0.0))
    assert bottom.hooks == ()

    [top] = anchor_bar_ends([bar], [line], AnchorageSettings(top_bars=True))
    assert top.ends[1].kind == "hook"
    assert top.ends[1].length == pytest.approx(LDH)
    assert top.segment.p1 == pytest.approx((1500.0 - 40.0, 0.0))
    assert top.hooks[0].length == pytest.approx(TAIL)


def test_bar_end_on_a_line_hooks_from_the_end():
    # the rib ends on the edge line: the hook starts at the end itself
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    [anchored] = anchor_bar_ends([bar], [_face_line(1000.0)], AnchorageSettings())
    assert [e.kind for e in anchored.ends] == ["straight", "hook"]
    assert anchored.segment.p1 == pytest.approx((1000.0, 0.0))
    hook = anchored.hooks[0]
    assert hook.p0 == pytest.approx((1000.0, 0.0))
    assert hook.p1 == pytest.approx((1000.0, TAIL))


def test_bar_end_less_than_the_cover_before_a_line_hooks_at_the_end():
    # the line is only 25 mm ahead (< the 40 mm cover): no room to advance
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    [anchored] = anchor_bar_ends([bar], [_face_line(1025.0)], AnchorageSettings())
    assert anchored.ends[1].kind == "hook"
    assert anchored.segment.p1 == pytest.approx((1000.0, 0.0))
    assert anchored.hooks[0].p0 == pytest.approx((1000.0, 0.0))


def test_hook_leg_takes_the_side_with_more_room_along_the_line():
    # the line spans y = -100..300 and is met at y = 0: 300 mm of room upwards
    # against 100 mm downwards -> the leg goes up, whichever way the line is
    # drawn
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    for line in (
        Segment((1200.0, -100.0), (1200.0, 300.0)),
        Segment((1200.0, 300.0), (1200.0, -100.0)),
    ):
        [anchored] = anchor_bar_ends([bar], [line], AnchorageSettings())
        hook = anchored.hooks[0]
        assert hook.p0 == pytest.approx((1200.0 - 40.0, 0.0))
        assert hook.p1 == pytest.approx((1200.0 - 40.0, TAIL))


def test_hook_leg_follows_a_slanted_obstacle_line():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    # a 45-degree line through (1200, 0): from (1000, -200) to (1400, 200)
    line = Segment((1000.0, -200.0), (1400.0, 200.0))
    [anchored] = anchor_bar_ends([bar], [line], AnchorageSettings())
    hook = anchored.hooks[0]
    assert hook.p0 == pytest.approx((1200.0 - 40.0, 0.0))
    diagonal = TAIL / math.sqrt(2.0)
    assert hook.p1 == pytest.approx((1200.0 - 40.0 + diagonal, diagonal))
    assert hook.length == pytest.approx(TAIL)


def test_no_obstacle_extends_both_ends_straight_by_ld():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    [anchored] = anchor_bar_ends([bar], [], AnchorageSettings(top_bars=False))
    assert [e.kind for e in anchored.ends] == ["straight", "straight"]
    assert anchored.ends[1].length == pytest.approx(LD_BOTTOM)
    assert anchored.segment.p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.segment.p1 == pytest.approx((1000.0 + LD_BOTTOM, 0.0))
    assert anchored.hooks == ()


def test_hook_all_mode_hooks_every_end_even_without_an_obstacle():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    [anchored] = anchor_bar_ends([bar], [], AnchorageSettings(mode="hook_all"))
    assert [e.kind for e in anchored.ends] == ["hook", "hook"]
    assert anchored.segment.p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.segment.p1 == pytest.approx((1000.0 + LD_BOTTOM, 0.0))
    assert len(anchored.hooks) == 2
    for hook in anchored.hooks:
        assert hook.length == pytest.approx(TAIL)
        # perpendicular to the bar, to its left: the bar runs along +x
        assert hook.p1[0] == pytest.approx(hook.p0[0])
        assert hook.p1[1] == pytest.approx(hook.p0[1] + TAIL)


def test_hook_all_mode_still_bends_before_an_obstacle_line():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    [anchored] = anchor_bar_ends(
        [bar], [_face_line(1200.0)], AnchorageSettings(mode="hook_all")
    )
    assert anchored.segment.p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.segment.p1 == pytest.approx((1200.0 - 40.0, 0.0))
    # the right hook bends before the line, the left hook (nothing behind the
    # bar) sits at the end of the ld extension
    assert len(anchored.hooks) == 2
    assert anchored.hooks[0].p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.hooks[1].p0 == pytest.approx((1200.0 - 40.0, 0.0))


def test_line_parallel_to_the_bar_is_not_an_obstacle():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    # a beam face running alongside the bar and a collinear line ahead of it
    alongside = Segment((-500.0, 50.0), (2000.0, 50.0))
    collinear = Segment((1500.0, 0.0), (3000.0, 0.0))
    [anchored] = anchor_bar_ends([bar], [alongside, collinear], AnchorageSettings())
    assert [e.kind for e in anchored.ends] == ["straight", "straight"]
    assert anchored.hooks == ()


def test_only_the_nearest_line_ahead_counts():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    near = _face_line(1150.0, -300.0, 300.0)
    far = _face_line(1300.0, -1000.0, 1000.0)
    [anchored] = anchor_bar_ends([bar], [far, near], AnchorageSettings())
    assert anchored.segment.p1 == pytest.approx((1150.0 - 40.0, 0.0))
    assert anchored.hooks[0].p0 == pytest.approx((1150.0 - 40.0, 0.0))


def test_both_ends_are_anchored_at_their_lines():
    bar = Segment((0.0, 0.0), (5000.0, 0.0))
    left = _face_line(-100.0)  # edge line 100 mm behind the left end
    right = _face_line(5200.0)  # edge line 200 mm ahead of the right end
    [anchored] = anchor_bar_ends([bar], [left, right], AnchorageSettings())
    assert [e.kind for e in anchored.ends] == ["hook", "hook"]
    assert anchored.segment.p0 == pytest.approx((-100.0 + 40.0, 0.0))
    assert anchored.segment.p1 == pytest.approx((5200.0 - 40.0, 0.0))
    assert [hook.length for hook in anchored.hooks] == pytest.approx([TAIL, TAIL])
    # the left bar end points to -x, so the left side of the bar is down: the
    # hook at the left edge turns down; the right hook is drawn on the same
    # side (U shape), down too
    assert anchored.hooks[0].p1 == pytest.approx((-60.0, -TAIL))
    assert anchored.hooks[1].p1 == pytest.approx((5160.0, -TAIL))


def test_two_hooks_of_a_bar_are_drawn_on_the_same_side():
    # two vertical beams with their long side opposite at the two ends: left
    # end's more room is up, right end's is down.  The bar is anchored with
    # its bends at the far faces minus cover, then the right leg is mirrored
    # about its bend so both hooks point up (U shape)
    bar = Segment((100.0, 0.0), (900.0, 0.0))
    left = Beam((-300.0, -300.0), (-300.0, 2000.0), width=400.0)
    right = Beam((1300.0, 300.0), (1300.0, -2000.0), width=400.0)
    faces = [
        Segment((-500.0, -1000.0), (-500.0, 3000.0)),
        Segment((-100.0, -1000.0), (-100.0, 3000.0)),
        Segment((1100.0, -1000.0), (1100.0, 3000.0)),
        Segment((1500.0, -1000.0), (1500.0, 3000.0)),
    ]
    [anchored] = anchor_bar_ends([bar], faces, AnchorageSettings(top_bars=False), [left, right])
    assert [e.kind for e in anchored.ends] == ["hook", "hook"]
    left_hook, right_hook = anchored.hooks
    assert left_hook.p0 == pytest.approx((-460.0, 0.0))
    assert left_hook.p1 == pytest.approx((-460.0, TAIL))
    assert right_hook.p0 == pytest.approx((1460.0, 0.0))
    assert right_hook.p1 == pytest.approx((1460.0, TAIL))
    assert [hook.length for hook in anchored.hooks] == pytest.approx([TAIL, TAIL])
    assert bar_shape_code(anchored) == "TU"


def test_anchorage_of_bars_cut_at_a_beam_in_the_lattice():
    # 3x3 panel and the two face lines of a 400 mm beam at x = 1800 / 2200;
    # the four horizontal ribs stop at x = 1740, 60 mm before the near face
    forms = _panel()
    beam = Beam((2000.0, -1000.0), (2000.0, 3000.0), width=400.0)
    faces = [
        Segment((1800.0, -1000.0), (1800.0, 3000.0)),
        Segment((2200.0, -1000.0), (2200.0, 3000.0)),
    ]
    layout = extract_rib_axes(forms, [beam])
    bottom = anchor_bar_ends(layout.bars, faces, AnchorageSettings(top_bars=False))
    top = anchor_bar_ends(layout.bars, faces, AnchorageSettings(top_bars=True))
    bottom_hooks = [b for b in bottom if b.hooks]
    top_hooks = [b for b in top if b.hooks]
    assert len(bottom_hooks) == 4  # the four horizontal ribs meet the beam face
    assert len(top_hooks) == 4
    for anchored in bottom_hooks + top_hooks:
        # bend 40 mm before the near face line, hook along the face line
        assert anchored.segment.p1[0] == pytest.approx(1800.0 - 40.0)
        assert anchored.ends[1].kind == "hook"
        assert anchored.hooks[0].p0 == pytest.approx(anchored.segment.p1)
        assert anchored.hooks[0].length == pytest.approx(TAIL)
        # the hook leg runs along the beam face line (in y)
        assert anchored.hooks[0].p1[0] == pytest.approx(anchored.segment.p1[0])
    # the four vertical ribs run along the face lines, never across them:
    # they extend straight ld at both ends
    straight_bars = [b for b in bottom if not b.hooks]
    assert len(straight_bars) == 4
    for anchored in straight_bars:
        assert [e.kind for e in anchored.ends] == ["straight", "straight"]


def test_bars_join_across_a_beam_wider_than_the_join_limit():
    # 700 mm beam at y = 1770 (faces 1420 / 2120); the rib pieces stop 280 mm
    # below the near face and 310 mm above the far face.  The 1290 mm gap is
    # wider than the 1 m join limit, but it is the beam band plus the form
    # strip beside its faces: the rib runs into the beam from both sides.
    bottom = _panel(0.0, 0.0, cols=3, rows=2)  # top rib end y = 1140
    top = _panel(0.0, 2490.0, cols=3, rows=2)  # bottom rib end y = 2430
    beam = Beam((-500.0, 1770.0), (2300.0, 1770.0), width=700.0)
    assert 2430.0 - 1140.0 > WaffleOptions().bar_join_gap

    layout = extract_rib_axes(bottom + top, [beam])
    vertical = _vertical(layout.bars)
    assert len(vertical) == 4
    for segment in vertical:
        assert segment.length == pytest.approx(3690.0)
        assert min(segment.p0[1], segment.p1[1]) == pytest.approx(-60.0)
        assert max(segment.p0[1], segment.p1[1]) == pytest.approx(3630.0)

    # without the beam the same 1290 mm gap stays open
    assert len(_vertical(extract_rib_axes(bottom + top).bars)) == 8


def test_bars_do_not_join_when_the_pieces_stop_more_than_a_beam_width_away():
    # same 700 mm beam, but the upper rib ends 720 mm past its far face: more
    # than a beam width of strip on one side, so the gap is not the beam
    bottom = _panel(0.0, 0.0, cols=3, rows=2)
    top = _panel(0.0, 2900.0, cols=3, rows=2)  # bottom rib end y = 2840
    beam = Beam((-500.0, 1770.0), (2300.0, 1770.0), width=700.0)

    layout = extract_rib_axes(bottom + top, [beam])
    vertical = _vertical(layout.bars)
    assert len(vertical) == 8
    assert all(segment.length == pytest.approx(1200.0) for segment in vertical)


def test_a_beam_running_along_the_bar_does_not_bridge_a_gap():
    # pieces 1200 mm apart on the same line, with a beam lying along that line
    # between them: only a beam the bar crosses fills the gap
    from civiltools.core.waffle_rebar import join_aligned_bars

    pieces = [Segment((0.0, 0.0), (1000.0, 0.0)), Segment((2200.0, 0.0), (3200.0, 0.0))]
    along = Beam((1000.0, 0.0), (2200.0, 0.0), width=600.0)
    assert len(join_aligned_bars(pieces, None, [along])) == 2

    across = Beam((1600.0, -1000.0), (1600.0, 1000.0), width=600.0)
    joined = join_aligned_bars(pieces, None, [across])
    assert len(joined) == 1
    assert joined[0][0].length == pytest.approx(3200.0)
    assert len(joined[0][1]) == 2


def _beam_in_x(x_near: float, x_far: float) -> tuple[Beam, list[Segment]]:
    """A vertical beam (axis along y) with faces at x_near / x_far and their lines."""
    width = x_far - x_near
    centre = 0.5 * (x_near + x_far)
    beam = Beam((centre, -1000.0), (centre, 1000.0), width=width)
    faces = [_face_line(x_near), _face_line(x_far)]
    return beam, faces


def test_bar_enters_a_wide_beam_straight_for_ld():
    # faces 1250 / 1950 (700 mm beam): ld = 487 fits before the far face minus
    # the 40 mm cover (660 mm), so the bar goes straight into the beam
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    beam, faces = _beam_in_x(1250.0, 1950.0)
    [anchored] = anchor_bar_ends(
        [bar], faces, AnchorageSettings(top_bars=False), [beam]
    )
    assert [e.kind for e in anchored.ends] == ["straight", "straight"]
    assert anchored.ends[1].length == pytest.approx(LD_BOTTOM)
    assert anchored.segment.p1 == pytest.approx((1250.0 + LD_BOTTOM, 0.0))
    assert anchored.hooks == ()


def test_bar_hooks_inside_a_narrow_beam_at_the_far_face():
    # faces 1250 / 1650 (400 mm beam): 400 - 40 = 360 < ld, the bar runs to the
    # far face minus the cover and bends 90 degrees along the beam
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    beam, faces = _beam_in_x(1250.0, 1650.0)
    [anchored] = anchor_bar_ends(
        [bar], faces, AnchorageSettings(top_bars=False), [beam]
    )
    assert [e.kind for e in anchored.ends] == ["straight", "hook"]
    assert anchored.ends[1].length == pytest.approx(LDH)
    assert anchored.segment.p1 == pytest.approx((1650.0 - 40.0, 0.0))
    [hook] = anchored.hooks
    assert hook.p0 == pytest.approx((1610.0, 0.0))
    # the leg follows the beam axis (y), on the side with more beam left
    assert hook.p1 == pytest.approx((1610.0, TAIL))
    assert hook.length == pytest.approx(TAIL)


def test_bottom_bar_reaches_straight_in_a_600_beam_while_the_top_bar_hooks():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    beam, faces = _beam_in_x(1250.0, 1850.0)  # 600 - 40 = 560 mm of beam
    [bottom] = anchor_bar_ends([bar], faces, AnchorageSettings(top_bars=False), [beam])
    assert bottom.ends[1].kind == "straight"
    assert bottom.segment.p1 == pytest.approx((1250.0 + LD_BOTTOM, 0.0))
    assert bottom.hooks == ()

    [top] = anchor_bar_ends([bar], faces, AnchorageSettings(top_bars=True), [beam])
    assert top.ends[1].kind == "hook"
    assert top.segment.p1 == pytest.approx((1850.0 - 40.0, 0.0))
    assert top.hooks[0].p1 == pytest.approx((1810.0, TAIL))


def test_a_line_in_front_of_the_beam_still_hooks_the_bar_before_it():
    # an opening outline 100 mm before the beam's near face: the first line
    # the bar meets is not the beam face, so the bar stops 40 mm before it
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    beam, faces = _beam_in_x(1250.0, 1950.0)
    edge = _face_line(1150.0)
    [anchored] = anchor_bar_ends(
        [bar], [edge, *faces], AnchorageSettings(top_bars=False), [beam]
    )
    assert anchored.ends[1].kind == "hook"
    assert anchored.segment.p1 == pytest.approx((1150.0 - 40.0, 0.0))
    assert anchored.hooks[0].p1 == pytest.approx((1110.0, TAIL))


def test_beam_face_within_tolerance_of_the_raw_line_is_still_entered():
    # the raw face line sits 20 mm before the averaged beam band: the end
    # still enters the beam rather than hooking before the line
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    beam, _ = _beam_in_x(1250.0, 1950.0)
    face = _face_line(1230.0)
    [anchored] = anchor_bar_ends(
        [bar], [face], AnchorageSettings(top_bars=False), [beam]
    )
    assert anchored.ends[1].kind == "straight"
    assert anchored.segment.p1 == pytest.approx((1250.0 + LD_BOTTOM, 0.0))


def test_hook_all_mode_adds_a_leg_after_the_straight_ld_in_a_beam():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    beam, faces = _beam_in_x(1250.0, 1950.0)
    [anchored] = anchor_bar_ends(
        [bar],
        faces,
        AnchorageSettings(top_bars=False, mode="hook_all"),
        [beam],
    )
    assert [e.kind for e in anchored.ends] == ["hook", "hook"]
    assert anchored.segment.p1 == pytest.approx((1250.0 + LD_BOTTOM, 0.0))
    assert len(anchored.hooks) == 2
    # the left end has nothing in its way: ld then the usual left-of-bar leg;
    # the right end has reached into the beam: the leg follows the beam axis
    assert anchored.hooks[0].p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.hooks[0].p1 == pytest.approx((-LD_BOTTOM, TAIL))
    assert anchored.hooks[1].p0 == pytest.approx((1250.0 + LD_BOTTOM, 0.0))
    assert anchored.hooks[1].p1 == pytest.approx((1250.0 + LD_BOTTOM, TAIL))


def test_anchorage_settings_validation_and_lengths():
    settings = AnchorageSettings(top_bars=False)
    assert settings.development_length() == pytest.approx(LD_BOTTOM)
    assert AnchorageSettings(top_bars=True).development_length() == pytest.approx(LD_TOP)
    assert settings.hooked_development_length() == pytest.approx(LDH)
    assert settings.hook_tail == pytest.approx(TAIL)
    assert settings.mode == "auto"
    assert settings.cover == pytest.approx(40.0)
    assert AnchorageSettings(mode="hook_all").mode == "hook_all"
    with pytest.raises(ValueError, match="fy and fc"):
        AnchorageSettings(fy=0.0)
    with pytest.raises(ValueError, match="bar_diameter"):
        AnchorageSettings(bar_diameter=-1.0)
    with pytest.raises(ValueError, match="cover"):
        AnchorageSettings(cover=-1.0)
    with pytest.raises(ValueError, match="mode"):
        AnchorageSettings(mode="free")
    with pytest.raises(ValueError, match="psi_e"):
        AnchorageSettings(psi_e=0.0)


# ═══════════════════════════════════════════════════════════════════════════
# Stage 6: stock bars and lap splices
# ═══════════════════════════════════════════════════════════════════════════

LAP_BOTTOM = 1.3 * LD_BOTTOM  # 632.9 mm, Class B
LAP_TOP = 1.3 * LD_TOP  # 822.8 mm, Class B


def _s_along(bar: Segment, point: tuple[float, float]) -> float:
    length = bar.length
    ux = (bar.p1[0] - bar.p0[0]) / length
    uy = (bar.p1[1] - bar.p0[1]) / length
    return (point[0] - bar.p0[0]) * ux + (point[1] - bar.p0[1]) * uy


def test_short_bar_is_one_stock_bar_without_laps():
    bar = Segment((0.0, 0.0), (3120.0, 0.0))
    lapped = split_bar_with_laps(bar, [bar], AnchorageSettings(top_bars=True))
    assert lapped.splices == ()
    assert len(lapped.stock_bars) == 1
    stock = lapped.stock_bars[0]
    assert stock.segment == bar
    assert stock.polyline == (bar.p0, bar.p1)
    assert stock.length == pytest.approx(3120.0)


def test_top_bar_laps_at_midspan_and_bottom_bar_at_one_third():
    bar = Segment((0.0, 0.0), (13000.0, 0.0))
    top = split_bar_with_laps(bar, [bar], AnchorageSettings(top_bars=True))
    assert len(top.splices) == 1
    [splice] = top.splices
    assert _s_along(bar, splice.p0) == pytest.approx(6500.0 - LAP_TOP / 2.0)
    assert _s_along(bar, splice.p1) == pytest.approx(6500.0 + LAP_TOP / 2.0)
    assert splice.length == pytest.approx(LAP_TOP)
    assert len(top.stock_bars) == 2
    assert top.stock_bars[0].length == pytest.approx(6500.0 + LAP_TOP / 2.0)
    assert top.stock_bars[1].length == pytest.approx(13000.0 - (6500.0 - LAP_TOP / 2.0))

    bottom = split_bar_with_laps(bar, [bar], AnchorageSettings(top_bars=False))
    assert len(bottom.splices) == 1
    [splice] = bottom.splices
    # 1/3 point = 4333 is picked?  stock 12 m allows up to 11683 -> 2/3 point 8667 wins
    centre = 0.5 * (_s_along(bar, splice.p0) + _s_along(bar, splice.p1))
    assert centre == pytest.approx(2.0 * 13000.0 / 3.0)
    assert splice.length == pytest.approx(LAP_BOTTOM)
    for stock in bottom.stock_bars:
        assert stock.length <= 12000.0 + 1e-6
        assert stock.length <= 12000.0 + LAP_BOTTOM


def test_lapped_bar_is_drawn_offset_over_the_lap_then_jogs_back():
    bar = Segment((0.0, 0.0), (13000.0, 0.0))
    lapped = split_bar_with_laps(
        bar, [bar], AnchorageSettings(top_bars=True), LapSettings(draw_offset=50.0)
    )
    first, second = lapped.stock_bars
    lane = 6500.0 - LAP_TOP / 2.0
    end = 6500.0 + LAP_TOP / 2.0
    assert first.polyline == (pytest.approx((0.0, 0.0)), pytest.approx((end, 0.0)))
    assert second.polyline == (
        pytest.approx((lane, 50.0)),
        pytest.approx((end, 50.0)),
        pytest.approx((end + 50.0, 0.0)),
        pytest.approx((13000.0, 0.0)),
    )
    # the physical stock bar stays on the rib line
    assert second.segment.p0 == pytest.approx((lane, 0.0))
    assert second.segment.p1 == pytest.approx((13000.0, 0.0))


def test_splices_use_the_piece_ends_of_multiple_spans():
    # three 8 m spans (rib pieces) with 0.6 m beams between them
    pieces = [
        Segment((0.0, 0.0), (8000.0, 0.0)),
        Segment((8600.0, 0.0), (16600.0, 0.0)),
        Segment((17200.0, 0.0), (25200.0, 0.0)),
    ]
    bar = Segment((0.0, 0.0), (25200.0, 0.0))

    top = split_bar_with_laps(bar, pieces, AnchorageSettings(top_bars=True))
    centres = [
        0.5 * (_s_along(bar, z.p0) + _s_along(bar, z.p1)) for z in top.splices
    ]
    assert centres == pytest.approx([4000.0, 12600.0, 21200.0])
    assert [round(b.length) for b in top.stock_bars] == [4411, 9423, 9423, 4411]
    assert all(b.length <= 12000.0 for b in top.stock_bars)
    # each stock bar overlaps the next one by the lap length
    for left, right in zip(top.stock_bars, top.stock_bars[1:]):
        assert left.segment.p1[0] - right.segment.p0[0] == pytest.approx(LAP_TOP)
        assert left.segment.p1[1] == pytest.approx(right.segment.p0[1])

    bottom = split_bar_with_laps(bar, pieces, AnchorageSettings(top_bars=False))
    centres = [
        0.5 * (_s_along(bar, z.p0) + _s_along(bar, z.p1)) for z in bottom.splices
    ]
    # third points: 2667, 5333 | 11267, 13933 | 19867, 22533; the first stock
    # bar reaches 11267 (1/3 of span 2), the second reaches 22533 (2/3 of span 3)
    assert centres == pytest.approx(
        [8600.0 + 8000.0 / 3.0, 17200.0 + 2.0 * 8000.0 / 3.0]
    )
    assert [round(b.length) for b in bottom.stock_bars] == [11583, 11900, 2983]
    assert all(b.length <= 12000.0 for b in bottom.stock_bars)


def test_manual_lap_length_and_splice_class_change_the_overlap():
    bar = Segment((0.0, 0.0), (13000.0, 0.0))
    manual = split_bar_with_laps(
        bar, [bar], AnchorageSettings(top_bars=False), LapSettings(lap_length=1000.0)
    )
    assert manual.splices[0].length == pytest.approx(1000.0)
    class_a = split_bar_with_laps(
        bar, [bar], AnchorageSettings(top_bars=False), LapSettings(splice_class="A")
    )
    assert class_a.splices[0].length == pytest.approx(LD_BOTTOM)
    # position offset shifts the splice centre along the bar
    shifted = split_bar_with_laps(
        bar,
        [bar],
        AnchorageSettings(top_bars=True),
        LapSettings(position_offset=-500.0),
    )
    centre = 0.5 * (_s_along(bar, shifted.splices[0].p0) + _s_along(bar, shifted.splices[0].p1))
    assert centre == pytest.approx(6500.0 - 500.0)


def test_manual_splice_centres_replace_the_automatic_placement():
    bar = Segment((0.0, 0.0), (13000.0, 0.0))
    lapped = split_bar_with_laps(
        bar,
        [bar],
        AnchorageSettings(top_bars=True),
        LapSettings(),
        manual_centres=[5000.0],
    )
    assert len(lapped.splices) == 1
    assert _s_along(bar, lapped.splices[0].p0) == pytest.approx(5000.0 - LAP_TOP / 2.0)
    assert [round(b.length) for b in lapped.stock_bars] == [5411, 8411]
    # a manual centre that leaves a stock bar longer than 12 m is refused
    with pytest.raises(ValueError, match="exceeds the stock length"):
        split_bar_with_laps(
            bar, [bar], AnchorageSettings(top_bars=True), manual_centres=[1000.0]
        )
    with pytest.raises(ValueError, match="more than a lap apart"):
        split_bar_with_laps(
            bar,
            [bar],
            AnchorageSettings(top_bars=True),
            manual_centres=[4000.0, 4300.0],
        )
    with pytest.raises(ValueError, match="outside the bar"):
        split_bar_with_laps(
            bar, [bar], AnchorageSettings(top_bars=True), manual_centres=[13500.0]
        )


def test_span_without_supports_is_cut_at_the_stock_length():
    # a 26 m bar with no span boundaries (no pieces): there is no preferred
    # splice position, so the cuts are made at the stock length
    bar = Segment((0.0, 0.0), (26000.0, 0.0))
    lapped = split_bar_with_laps(bar, [], AnchorageSettings(top_bars=False))
    assert [round(b.length) for b in lapped.stock_bars] == [12000, 12000, 3266]
    assert all(b.length <= 12000.0 + 1e-6 for b in lapped.stock_bars)
    centres = [0.5 * (_s_along(bar, z.p0) + _s_along(bar, z.p1)) for z in lapped.splices]
    assert centres == pytest.approx([12000.0 - LAP_BOTTOM / 2.0, 24000.0 - 1.5 * LAP_BOTTOM])


def test_cut_bars_with_laps_uses_the_pre_merge_pieces_of_each_bar():
    forms = _panel(0.0, 0.0, cols=21, rows=2)
    layout = extract_rib_axes(forms)
    assert len(layout.bar_pieces) == len(layout.bars)
    for bar, pieces in zip(layout.bars, layout.bar_pieces):
        assert pieces
        assert all(p.length <= bar.length + 1e-6 for p in pieces)

    top = cut_bars_with_laps(
        layout.bars, layout.bar_pieces, AnchorageSettings(top_bars=True)
    )
    bottom = cut_bars_with_laps(
        layout.bars, layout.bar_pieces, AnchorageSettings(top_bars=False)
    )
    # the 3 horizontal ribs are 12.6 m long and need one lap each
    top_long = [lb for lb in top if lb.bar.length > 12000.0]
    bottom_long = [lb for lb in bottom if lb.bar.length > 12000.0]
    assert len(top_long) == 3
    assert len(bottom_long) == 3
    for lb in top_long:
        assert len(lb.splices) == 1
        assert lb.splices[0].length == pytest.approx(LAP_TOP)
        assert len(lb.stock_bars) == 2
        assert all(b.length <= 12000.0 for b in lb.stock_bars)
        # mid-span of a 12.6 m rib
        centre = 0.5 * (
            _s_along(lb.bar, lb.splices[0].p0) + _s_along(lb.bar, lb.splices[0].p1)
        )
        assert centre == pytest.approx(6300.0)
    for lb in bottom_long:
        assert lb.splices[0].length == pytest.approx(LAP_BOTTOM)
    # the short vertical ribs are not spliced
    assert all(lb.splices == () for lb in top if lb.bar.length <= 12000.0)

    with pytest.raises(ValueError, match="same length"):
        cut_bars_with_laps(layout.bars, layout.bar_pieces[:-1])


def test_lap_settings_validation():
    with pytest.raises(ValueError, match="stock_length"):
        LapSettings(stock_length=0.0)
    with pytest.raises(ValueError, match="splice_class"):
        LapSettings(splice_class="C")
    with pytest.raises(ValueError, match="lap_length"):
        LapSettings(lap_length=-1.0)
    with pytest.raises(ValueError, match="draw_offset"):
        LapSettings(draw_offset=-1.0)
    # stock length not larger than the lap
    with pytest.raises(ValueError, match="greater than the lap"):
        split_bar_with_laps(
            Segment((0.0, 0.0), (25000.0, 0.0)),
            [],
            AnchorageSettings(),
            LapSettings(stock_length=500.0),
        )


# ═══════════════════════════════════════════════════════════════════════════
# Stage 7: rib links (سنجاقی)
# ═══════════════════════════════════════════════════════════════════════════


def test_link_centres_are_evenly_spaced_half_a_spacing_from_each_end():
    centres = link_centres([Segment((0.0, 0.0), (1800.0, 0.0))], spacing=150.0)
    assert len(centres) == 12  # floor(1800 / 150)
    xs = [c[0] for c in centres]
    assert xs == pytest.approx([75.0 + 150.0 * k for k in range(12)])
    assert all(c[1] == pytest.approx(0.0) for c in centres)
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    assert gaps == pytest.approx([150.0] * 11)


def test_link_centres_follow_every_rib_piece_and_skip_short_ones():
    pieces = [
        Segment((0.0, 0.0), (0.0, 600.0)),
        Segment((100.0, 0.0), (180.0, 0.0)),  # shorter than the spacing
        Segment((0.0, 0.0), (300.0, 400.0)),  # 500 mm long, along the 3-4-5 direction
    ]
    centres = link_centres(pieces, spacing=150.0)
    assert len(centres) == 4 + 0 + 3
    assert [c[1] for c in centres[:4]] == pytest.approx([75.0, 225.0, 375.0, 525.0])
    # the diagonal piece has unit direction (0.6, 0.8)
    for (x, y), s in zip(centres[4:], (75.0, 225.0, 375.0)):
        assert (x, y) == pytest.approx((0.6 * s, 0.8 * s))


def test_link_centres_validation():
    with pytest.raises(ValueError, match="spacing"):
        link_centres([Segment((0.0, 0.0), (1000.0, 0.0))], spacing=0.0)
    assert link_centres([], spacing=150.0) == []
    assert link_centres([Segment((0.0, 0.0), (100.0, 0.0))], spacing=150.0) == []


# ═══════════════════════════════════════════════════════════════════════════
# Stage 8: listofer (bar schedule) rows
# ═══════════════════════════════════════════════════════════════════════════


def _anchored(
    p0: tuple[float, float],
    p1: tuple[float, float],
    hooks: tuple[tuple[tuple[float, float], tuple[float, float]], ...] = (),
) -> AnchoredBar:
    """An anchored bar with 90-degree hook legs given as ``(p0, p1)`` pairs."""
    kinds = ["straight", "straight"]
    if len(hooks) == 1:
        kinds[1 if p1[0] >= p0[0] else 0] = "hook"
    elif len(hooks) == 2:
        kinds = ["hook", "hook"]
    return AnchoredBar(
        segment=Segment(p0, p1),
        ends=(BarEnd(kinds[0]), BarEnd(kinds[1])),
        hooks=tuple(Segment(a, b) for a, b in hooks),
    )


def test_schedule_shape_codes_follow_the_hook_legs():
    straight = _anchored((0.0, 0.0), (1000.0, 0.0))
    assert bar_shape_code(straight) == "TI"
    assert bar_cut_length(straight) == pytest.approx(1000.0)

    one_hook = _anchored((0.0, 0.0), (1000.0, 0.0), (((1000.0, 0.0), (1000.0, 168.0)),))
    assert bar_shape_code(one_hook) == "TL"
    assert bar_cut_length(one_hook) == pytest.approx(1168.0)

    same_side = _anchored(
        (0.0, 0.0),
        (1000.0, 0.0),
        (((0.0, 0.0), (0.0, 168.0)), ((1000.0, 0.0), (1000.0, 168.0))),
    )
    assert bar_shape_code(same_side) == "TU"
    assert bar_cut_length(same_side) == pytest.approx(1336.0)

    opposite = _anchored(
        (0.0, 0.0),
        (1000.0, 0.0),
        (((0.0, 0.0), (0.0, -168.0)), ((1000.0, 0.0), (1000.0, 168.0))),
    )
    # two hooks are always drawn on one side in the listofer (U, never S)
    assert bar_shape_code(opposite) == "TU"

    # a bar drawn the other way round has the same shape class
    reversed_bar = _anchored(
        (1000.0, 0.0),
        (0.0, 0.0),
        (((0.0, 0.0), (0.0, 168.0)), ((1000.0, 0.0), (1000.0, 168.0))),
    )
    assert bar_shape_code(reversed_bar) == "TU"
    # same diameter, length and hook length: U and Z hooks fall into one row
    rows = bar_schedule([(14.0, [same_side, opposite])])
    assert [(r.shape, r.count) for r in rows] == [("TU", 2)]


def test_bar_schedule_groups_by_diameter_shape_and_rounded_length():
    bars = [
        _anchored((0.0, 0.0), (1000.0, 0.0)),
        _anchored((0.0, 100.0), (1002.0, 100.0)),
        _anchored((0.0, 200.0), (1004.0, 200.0)),
        _anchored((0.0, 300.0), (500.0, 300.0)),
        _anchored((0.0, 400.0), (1000.0, 400.0), (((1000.0, 400.0), (1000.0, 568.0)),)),
    ]
    rows = bar_schedule([(14.0, bars)])
    # 500, 1000, and 1002/1004 -> 1010 (rounded up to 1 cm), same shape;
    # the hooked bar is a different shape even with the same straight length
    assert [(r.shape, round(r.length), r.count) for r in rows] == [
        ("TI", 500, 1),
        ("TI", 1000, 1),
        ("TI", 1010, 2),
        ("TL", 1170, 1),
    ]


def test_bar_schedule_rows_are_ordered_and_totals_add_up():
    straight_14 = _anchored((0.0, 0.0), (1000.0, 0.0))
    hook_14 = _anchored((0.0, 0.0), (2000.0, 0.0), (((2000.0, 0.0), (2000.0, 168.0)),))
    straight_8 = _anchored((0.0, 0.0), (1000.0, 0.0))
    rows = bar_schedule([(14.0, [straight_14, hook_14]), (8.0, [straight_8])])
    assert [(r.diameter, r.shape) for r in rows] == [
        (8.0, "TI"),
        (14.0, "TI"),
        (14.0, "TL"),
    ]
    tl = rows[2]
    assert tl.length == pytest.approx(2170.0)
    assert tl.bend == pytest.approx(168.0)
    assert tl.count == 1
    assert tl.total_length == pytest.approx(2170.0)
    assert isinstance(tl, ScheduleRow)


def test_stock_bar_schedule_lists_the_drawn_stock_bars():
    # a 25 m straight bar is cut into three stock bars; the listofer lists
    # those three pieces (each within the 12 m stock), not the 25 m bar
    anchorage = AnchorageSettings(top_bars=False)
    lap = anchorage.lap_splice_length("B")
    bar = Segment((0.0, 0.0), (25000.0, 0.0))
    lapped = split_bar_with_laps(bar, [], anchorage)
    assert len(lapped.stock_bars) == 3
    anchored = _anchored((0.0, 0.0), (25000.0, 0.0))
    rows = stock_bar_schedule([(14.0, [(anchored, lapped)])])
    assert [r.shape for r in rows] == ["TI", "TI"]
    assert [r.count for r in rows] == [1, 2]
    # the two full stock bars and the remainder 25 m - 2 * 12 m + 2 * lap
    assert rows[0].length == pytest.approx(math.ceil((1000.0 + 2.0 * lap) / 10.0 - 1e-9) * 10.0)
    assert rows[1].length == pytest.approx(12000.0)
    assert max(r.length for r in rows) <= 12000.0
    assert sum(r.count for r in rows) == 3


def test_stock_bar_schedule_puts_the_end_hooks_on_the_end_pieces():
    anchorage = AnchorageSettings(top_bars=False)
    bar = Segment((0.0, 0.0), (25000.0, 0.0))
    lapped = split_bar_with_laps(bar, [], anchorage, hook_lengths=(168.0, 168.0))
    anchored = _anchored(
        (0.0, 0.0),
        (25000.0, 0.0),
        (((0.0, 0.0), (0.0, 168.0)), ((25000.0, 0.0), (25000.0, 168.0))),
    )
    assert hook_leg_lengths(anchored) == pytest.approx((168.0, 168.0))
    assert hook_leg_lengths(_anchored((0.0, 0.0), (1000.0, 0.0))) == (0.0, 0.0)
    rows = stock_bar_schedule([(14.0, [(anchored, lapped)])])
    last_cut = lapped.stock_bars[-1].length + 168.0
    last_row = math.ceil(last_cut / 10.0 - 1e-9) * 10.0
    # first piece: hook at p0 only; middle piece: straight; last piece: hook at p1
    assert sorted((r.shape, int(round(r.length)), r.count) for r in rows) == [
        ("TI", 12000, 1),
        ("TL", int(round(last_row)), 1),
        ("TL", 12000, 1),
    ]
    assert all(r.length <= 12000.0 for r in rows)
    assert all(r.bend == pytest.approx(168.0) for r in rows if r.shape == "TL")


def test_stock_bars_stay_within_the_stock_length_including_the_end_hooks():
    # 11900 mm straight + a 168 mm hook exceeds the 12 m stock: it is cut so
    # both pieces (with their hooks) fit the stock
    anchorage = AnchorageSettings(top_bars=False)
    bar = Segment((0.0, 0.0), (11900.0, 0.0))
    lapped = split_bar_with_laps(bar, [], anchorage, hook_lengths=(168.0, 0.0))
    assert len(lapped.stock_bars) == 2
    assert lapped.stock_bars[0].length + 168.0 == pytest.approx(12000.0)
    lap = anchorage.lap_splice_length("B")
    # the second bar starts half a lap before the overlap, so it reaches the
    # bar end with a lap of overlap: 11900 - (12000 - 168 - lap)
    assert lapped.stock_bars[1].length == pytest.approx(11900.0 - (12000.0 - 168.0 - lap))
    # without hooks the same bar is not cut
    assert len(split_bar_with_laps(bar, [], anchorage).stock_bars) == 1
    # manual splice positions are checked against stock + end hooks
    with pytest.raises(ValueError, match="exceeds the stock"):
        split_bar_with_laps(
            bar,
            [],
            anchorage,
            manual_centres=[11900.0 - 633.0 / 2.0 - 10.0],
            hook_lengths=(168.0, 0.0),
        )


def test_jogged_bar_is_drawn_with_its_slope_and_listed_as_straight():
    path = ((0.0, 0.0), (1000.0, 0.0), (1500.0, 50.0), (2500.0, 50.0))
    chord = Segment(path[0], path[-1])
    [anchored] = anchor_bar_ends(
        [chord], [], AnchorageSettings(top_bars=False), paths=[path]
    )
    # the ends are anchored along the line of the first and last piece
    assert anchored.segment.p0 == pytest.approx((-LD_BOTTOM, 0.0))
    assert anchored.segment.p1 == pytest.approx((2500.0 + LD_BOTTOM, 50.0))
    assert _flat(anchored.polyline) == pytest.approx(
        _flat([(-LD_BOTTOM, 0.0), (1000.0, 0.0), (1500.0, 50.0), (2500.0 + LD_BOTTOM, 50.0)])
    )
    assert anchored.hooks == ()
    assert anchored.lines == (anchored.segment,)

    # the listofer shape is still the straight bar; the cut length follows
    # the centre line including the slope
    assert bar_shape_code(anchored) == "TI"
    expected = 1000.0 + LD_BOTTOM + math.hypot(500.0, 50.0) + 1000.0 + LD_BOTTOM
    assert bar_cut_length(anchored) == pytest.approx(expected)

    pieces = [
        Segment((0.0, 0.0), (1000.0, 0.0)),
        Segment((1500.0, 50.0), (2500.0, 50.0)),
    ]
    lapped = split_bar_with_laps(
        anchored.segment, pieces, AnchorageSettings(top_bars=False), path=anchored.polyline
    )
    assert len(lapped.stock_bars) == 1
    assert _flat(lapped.stock_bars[0].polyline) == pytest.approx(_flat(anchored.polyline))
    assert lapped.stock_bars[0].length == pytest.approx(expected)
    rows = stock_bar_schedule([(14.0, [(anchored, lapped)])])
    assert [(row.shape, row.count) for row in rows] == [("TI", 1)]
    assert rows[0].length == pytest.approx(math.ceil(expected / 10.0 - 1e-9) * 10.0)


def test_stock_bars_keep_their_1to6_slope_when_cut_at_laps():
    # 20 m bar with two 700 mm / 100 mm slopes, cut into stock bars at the laps
    path = (
        (0.0, 0.0),
        (6000.0, 0.0),
        (6700.0, 100.0),
        (13000.0, 100.0),
        (13700.0, 200.0),
        (20000.0, 200.0),
    )
    bar = Segment(path[0], path[-1])
    pieces = [
        Segment(path[0], path[1]),
        Segment(path[2], path[3]),
        Segment(path[4], path[5]),
    ]
    settings = AnchorageSettings(top_bars=False)
    lapped = split_bar_with_laps(bar, pieces, settings, path=path)
    lap = settings.lap_splice_length("B")
    total_path = sum(math.dist(a, b) for a, b in zip(path, path[1:]))
    assert len(lapped.stock_bars) == 2
    first, second = lapped.stock_bars
    for stock in lapped.stock_bars:
        assert stock.length <= 12000.0 + 1e-6
        # both stock bars contain one of the slopes
        assert stock.path is not None and len(stock.path) > 2
    assert sum(stock.length for stock in lapped.stock_bars) == pytest.approx(total_path + lap)
    assert lapped.stock_bars[0].polyline[0] == pytest.approx(path[0])
    assert lapped.stock_bars[-1].polyline[-1] == pytest.approx(path[-1])
    assert _flat(first.path[1:3]) == pytest.approx(_flat([(6000.0, 0.0), (6700.0, 100.0)]))
    assert first.path[3][1] == pytest.approx(100.0)
    assert 6700.0 < first.path[3][0] < 13000.0
    assert _flat(second.path[1:]) == pytest.approx(
        _flat([(13000.0, 100.0), (13700.0, 200.0), (20000.0, 200.0)])
    )
    assert second.path[0][1] == pytest.approx(100.0)

    # the listofer rows come from the stock pieces, listed as straight bars
    anchored = AnchoredBar(segment=bar, ends=(BarEnd("straight"), BarEnd("straight")))
    rows = stock_bar_schedule([(14.0, [(anchored, lapped)])])
    assert all(row.shape == "TI" for row in rows)
    assert sum(row.count for row in rows) == 2
    assert all(row.length % 10.0 == 0.0 for row in rows)

    # cut_bars_with_laps passes the path through by index
    cut = cut_bars_with_laps([bar], [pieces], settings, paths=[path])
    assert [stock.length for stock in cut[0].stock_bars] == pytest.approx(
        [stock.length for stock in lapped.stock_bars]
    )


def test_path_must_follow_the_bar_ends_for_laps():
    bar = Segment((0.0, 0.0), (1000.0, 0.0))
    with pytest.raises(ValueError, match="path"):
        split_bar_with_laps(bar, [], path=[(10.0, 0.0), (1000.0, 0.0)])
    with pytest.raises(ValueError, match="same length"):
        cut_bars_with_laps([bar], [[]], paths=[])
    with pytest.raises(ValueError, match="same length"):
        anchor_bar_ends([bar], [], paths=[])


def test_bar_schedule_counts_a_lattice_of_bars_by_shape():
    forms = _panel()
    beam = Beam((2000.0, -1000.0), (2000.0, 3000.0), width=400.0)
    faces = [
        Segment((1800.0, -1000.0), (1800.0, 3000.0)),
        Segment((2200.0, -1000.0), (2200.0, 3000.0)),
    ]
    layout = extract_rib_axes(forms, [beam])
    anchored = anchor_bar_ends(layout.bars, faces, AnchorageSettings(top_bars=False), [beam])
    rows = bar_schedule([(14.0, anchored)])
    assert sum(row.count for row in rows) == len(anchored)
    for row in rows:
        assert row.length >= 0.0 and row.length % 10.0 == 0.0
    # the four horizontal ribs have hooks on the beam side, the four vertical
    # ribs run along the beam faces and are straight
    assert any(row.shape != "TI" for row in rows)
    assert any(row.shape == "TI" for row in rows)


def test_bar_schedule_validation():
    with pytest.raises(ValueError, match="length_step"):
        bar_schedule([(14.0, [])], length_step=0.0)
    with pytest.raises(ValueError, match="diameter"):
        bar_schedule([(0.0, [_anchored((0.0, 0.0), (1000.0, 0.0))])])
    assert bar_schedule([]) == []


def test_link_schedule_row_is_the_closed_tie_of_all_links():
    rows = link_schedule(100, 12.0, 470.0)
    assert len(rows) == 1
    row = rows[0]
    assert row.diameter == pytest.approx(12.0)
    assert row.shape == "TC"
    # the link bar length is given (default 47 cm = 470 mm)
    assert row.length == pytest.approx(470.0)
    assert row.bend == pytest.approx(0.0)
    assert row.count == 100
    assert row.total_length == pytest.approx(47000.0)
    assert link_schedule(0, 12.0, 470.0) == []
    # the length is rounded up to the length step
    assert link_schedule(1, 12.0, 471.0)[0].length == pytest.approx(480.0)


def test_link_schedule_validation():
    with pytest.raises(ValueError, match="count"):
        link_schedule(-1, 12.0, 470.0)
    with pytest.raises(ValueError, match="diameter"):
        link_schedule(1, 0.0, 470.0)
    with pytest.raises(ValueError, match="link_length"):
        link_schedule(1, 12.0, 0.0)
    with pytest.raises(ValueError, match="length_step"):
        link_schedule(1, 12.0, 470.0, length_step=0.0)
    with pytest.raises(NotImplementedError, match="auto"):
        link_schedule(1, 12.0, None)

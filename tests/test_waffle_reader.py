"""Tests for dxf/waffle_reader.py — reading waffle forms and beam faces from DXF."""

from __future__ import annotations

import math

import ezdxf
import pytest

from civiltools.core.waffle_rebar import WaffleOptions, extract_rib_axes
from civiltools.dxf.waffle_reader import (
    WaffleReadOptions,
    read_waffle_document,
    read_waffle_geometry,
)


def _new_doc() -> ezdxf.document.Drawing:
    doc = ezdxf.new("R2018", setup=True)
    doc.layers.add("3", color=3)  # green, like the source drawing
    doc.layers.add("COLS", color=2)
    return doc


def _add_form_block(doc, name: str = "FORM"):
    block = doc.blocks.new(name)
    block.add_lwpolyline(
        [(-0.24, -0.24), (0.24, -0.24), (0.24, 0.24), (-0.24, 0.24)],
        close=True,
        dxfattribs={"layer": "3", "color": 1},
    )
    return block


def _add_form_array_block(doc, name: str, cols: int, rows: int):
    block = doc.blocks.new(name)
    for c in range(cols):
        for r in range(rows):
            block.add_blockref("FORM", (c * 0.6, r * 0.6))
    return block


def _build_form_drawing() -> ezdxf.document.Drawing:
    doc = _new_doc()
    _add_form_block(doc)
    _add_form_array_block(doc, "*U1", 3, 2)
    msp = doc.modelspace()
    # anonymous array block (*U...) holding 6 inserts of the form block
    msp.add_blockref("*U1", (10.0, 20.0))
    # a plain insert
    msp.add_blockref("FORM", (20.0, 20.0))
    # a MINSERT array (2 x 2)
    msp.add_blockref(
        "FORM",
        (25.0, 20.0),
        dxfattribs={
            "row_count": 2,
            "column_count": 2,
            "row_spacing": 0.6,
            "column_spacing": 0.6,
        },
    )
    # a form drawn directly in model space
    msp.add_lwpolyline(
        [(30.0, 20.0), (30.48, 20.0), (30.48, 20.48), (30.0, 20.48)],
        close=True,
        dxfattribs={"layer": "3", "color": 1},
    )
    # distractor: a column on another layer
    msp.add_lwpolyline(
        [(0.0, 0.0), (0.4, 0.0), (0.4, 0.4), (0.0, 0.4)],
        close=True,
        dxfattribs={"layer": "COLS", "color": 2},
    )
    return doc


# ═══════════════════════════════════════════════════════════════════════════
# Forms
# ═══════════════════════════════════════════════════════════════════════════


def test_reads_forms_through_array_blocks_minsert_and_model_space():
    doc = _build_form_drawing()
    options = WaffleReadOptions(unit="m", form_layer="3", form_color=1)
    geo = read_waffle_document(doc, options)

    assert len(geo.forms) == 6 + 1 + 4 + 1
    for form in geo.forms:
        width, height = form.width_height()
        assert width == pytest.approx(480.0, abs=0.1)
        assert height == pytest.approx(480.0, abs=0.1)

    centers = {(round(f.center[0], 1), round(f.center[1], 1)) for f in geo.forms}
    # array block: insert at (10 m, 20 m), 0.6 m pitch
    assert (10000.0, 20000.0) in centers
    assert (11200.0, 20600.0) in centers
    # plain insert at (20 m, 20 m)
    assert (20000.0, 20000.0) in centers
    # MINSERT cells at 25.0 and 25.6 m in x, 20.0 and 20.6 m in y
    assert (25600.0, 20600.0) in centers
    # top-level form: corners 30.0..30.48 m, centre at (30.24, 20.24) m
    assert (30240.0, 20240.0) in centers


def test_form_selectors_are_independent():
    doc = _build_form_drawing()
    by_color = read_waffle_document(doc, WaffleReadOptions(unit="m", form_color=1))
    assert len(by_color.forms) == 12

    # "FORM" is the block holding the outline; the top-level polyline has no
    # owner block, so it is not selected by form_block
    by_block = read_waffle_document(doc, WaffleReadOptions(unit="m", form_block="FORM"))
    assert len(by_block.forms) == 11

    by_both = read_waffle_document(
        doc, WaffleReadOptions(unit="m", form_layer="3", form_block="F*")
    )
    assert len(by_both.forms) == 11

    none_matched = read_waffle_document(
        doc, WaffleReadOptions(unit="m", form_layer="COLS", form_color=1)
    )
    assert none_matched.forms == []


def test_form_options_must_be_explicit():
    doc = _build_form_drawing()
    with pytest.raises(ValueError, match="form_layer"):
        read_waffle_document(doc, WaffleReadOptions(unit="m"))
    with pytest.raises(ValueError, match="drawing unit"):
        read_waffle_document(doc, WaffleReadOptions(unit="ft", form_layer="3"))
    with pytest.raises(ValueError, match="beam_width"):
        read_waffle_document(
            doc,
            WaffleReadOptions(unit="m", form_layer="3", beam_mode="centerline"),
        )


def test_mirrored_and_rotated_array_blocks_place_forms_like_autocad():
    """Parent INSERTs with extrusion (0,0,-1) mirror their nested array."""
    doc = _new_doc()
    _add_form_block(doc)
    array = doc.blocks.new("HORIZ3")
    for c in range(3):
        array.add_blockref("FORM", (0.6 * c, 0.0))
    msp = doc.modelspace()
    # mirrored parent: block x grows towards WCS -x (insert point is OCS -10 m)
    msp.add_blockref("HORIZ3", (-10.0, 0.0), dxfattribs={"extrusion": (0.0, 0.0, -1.0)})
    # rotated parent (90 deg): block x grows towards WCS +y
    msp.add_blockref("HORIZ3", (20.0, 5.0), dxfattribs={"rotation": 90.0})

    options = WaffleReadOptions(unit="m", form_block="FORM")
    geo = read_waffle_document(doc, options)
    assert len(geo.forms) == 6

    mirrored = sorted(f.center[0] for f in geo.forms if f.center[0] < 15000.0)
    assert mirrored == pytest.approx([8800.0, 9400.0, 10000.0], abs=0.5)
    assert all(
        f.center[1] == pytest.approx(0.0, abs=0.5)
        for f in geo.forms
        if f.center[0] < 15000.0
    )

    rotated = sorted(f.center[1] for f in geo.forms if f.center[0] > 15000.0)
    assert rotated == pytest.approx([5000.0, 5600.0, 6200.0], abs=0.5)
    assert all(
        f.center[0] == pytest.approx(20000.0, abs=0.5)
        for f in geo.forms
        if f.center[0] > 15000.0
    )


# ═══════════════════════════════════════════════════════════════════════════
# Beams
# ═══════════════════════════════════════════════════════════════════════════


def test_pairs_parallel_beam_faces_and_expands_mlines():
    doc = _new_doc()
    msp = doc.modelspace()
    # vertical beam: two face lines 0.6 m apart, colour ByLayer (green)
    msp.add_line((12.4, 19.4), (12.4, 22.0), dxfattribs={"layer": "3"})
    msp.add_line((13.0, 19.4), (13.0, 22.0), dxfattribs={"layer": "3"})
    # horizontal beam drawn as a two-line MLINE
    msp.add_mline(
        [(10.4, 21.5), (14.0, 21.5)],
        dxfattribs={"layer": "3", "color": 3, "scale_factor": 0.6},
    )
    # a red line (wrong colour) and a closed polyline on the beam layer (an
    # opening outline): the outline's four edges are kept as obstacle lines
    # for the end anchorage, but the two beams are unchanged
    msp.add_line((0.0, 0.0), (5.0, 0.0), dxfattribs={"layer": "3", "color": 1})
    msp.add_lwpolyline(
        [(5.0, 5.0), (6.0, 5.0), (6.0, 6.0), (5.0, 6.0)],
        close=True,
        dxfattribs={"layer": "3"},
    )
    options = WaffleReadOptions(
        unit="m", form_layer="3", beam_layers=("3",), beam_color=3
    )
    geo = read_waffle_document(doc, options)

    assert len(geo.beams) == 2
    for beam in geo.beams:
        assert beam.width == pytest.approx(600.0, abs=1.0)

    # the raw lines of the beam layer/colour are kept for the end anchorage,
    # paired into beams or not: 2 face lines + 2 MLINE element lines + the
    # 4 edges of the closed opening outline
    assert len(geo.beam_lines) == 8

    vertical = [b for b in geo.beams if abs(b.p1[0] - b.p0[0]) < 1.0]
    assert len(vertical) == 1
    assert vertical[0].p0[0] == pytest.approx(12700.0, abs=1.0)
    assert vertical[0].p1[0] == pytest.approx(12700.0, abs=1.0)
    assert min(vertical[0].p0[1], vertical[0].p1[1]) == pytest.approx(19400.0, abs=1.0)
    assert max(vertical[0].p0[1], vertical[0].p1[1]) == pytest.approx(22000.0, abs=1.0)

    horizontal = [b for b in geo.beams if abs(b.p1[1] - b.p0[1]) < 1.0]
    assert len(horizontal) == 1
    assert horizontal[0].p0[1] == pytest.approx(21200.0, abs=1.0)
    assert horizontal[0].p1[1] == pytest.approx(21200.0, abs=1.0)


def test_face_pairing_prefers_the_long_overlap_over_a_nearer_stray_line():
    doc = _new_doc()
    msp = doc.modelspace()
    # the real beam: two faces 0.6 m apart running 10 m
    msp.add_line((0.0, 1.0), (10.0, 1.0), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((0.0, 1.6), (10.0, 1.6), dxfattribs={"layer": "3", "color": 3})
    # a stray edge line only 0.1 m from one face over 1 m: narrower, but short
    msp.add_line((0.0, 0.9), (1.0, 0.9), dxfattribs={"layer": "3", "color": 3})
    options = WaffleReadOptions(unit="m", form_layer="3", beam_layers=("3",), beam_color=3)
    geo = read_waffle_document(doc, options)

    assert len(geo.beams) == 1
    beam = geo.beams[0]
    assert beam.width == pytest.approx(600.0, abs=1.0)
    assert beam.length == pytest.approx(10000.0, abs=1.0)


def test_line_left_on_layer_zero_is_read_by_its_colour():
    """A green slab-edge line drafted on layer 0 is a beam-layer line too."""
    doc = _new_doc()
    msp = doc.modelspace()
    msp.add_line((12.4, 19.4), (12.4, 22.0), dxfattribs={"layer": "3"})
    msp.add_line((13.0, 19.4), (13.0, 22.0), dxfattribs={"layer": "3"})
    # the slab edge: layer 0, drawn in the beam colour (green)
    msp.add_line((10.0, 19.0), (10.0, 23.0), dxfattribs={"layer": "0", "color": 3})
    # distractors on layer 0: another colour, and ByLayer (white on layer 0)
    msp.add_line((9.0, 19.0), (9.0, 23.0), dxfattribs={"layer": "0", "color": 1})
    msp.add_line((8.0, 19.0), (8.0, 23.0), dxfattribs={"layer": "0"})
    options = WaffleReadOptions(
        unit="m", form_layer="3", beam_layers=("3",), beam_color=3
    )
    geo = read_waffle_document(doc, options)

    xs = sorted(round(line.p0[0], 1) for line in geo.beam_lines)
    assert xs == [10000.0, 12400.0, 13000.0]
    # the edge line is a single line, not a pair: only the beam is detected
    assert len(geo.beams) == 1


def test_beam_band_that_covers_forms_is_discarded():
    doc = _new_doc()
    msp = doc.modelspace()
    # 3 x 2 waffle forms at 0.6 m pitch
    for c in range(3):
        for r in range(2):
            cx = 240.0 + c * 600.0
            cy = 240.0 + r * 600.0
            msp.add_lwpolyline(
                [
                    ((cx - 240.0) / 1000.0, (cy - 240.0) / 1000.0),
                    ((cx + 240.0) / 1000.0, (cy - 240.0) / 1000.0),
                    ((cx + 240.0) / 1000.0, (cy + 240.0) / 1000.0),
                    ((cx - 240.0) / 1000.0, (cy + 240.0) / 1000.0),
                ],
                close=True,
                dxfattribs={"layer": "3", "color": 1},
            )
    # two lines 1.4 m apart straddling the whole strip: an opening, not a beam
    msp.add_line((-0.2, -0.1), (2.2, -0.1), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((-0.2, 1.3), (2.2, 1.3), dxfattribs={"layer": "3", "color": 3})
    # a real beam beside the strip: faces 0.6 m apart, clear of every form
    msp.add_line((2.4, -0.1), (2.4, 1.3), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((3.0, -0.1), (3.0, 1.3), dxfattribs={"layer": "3", "color": 3})
    options = WaffleReadOptions(
        unit="m", form_layer="3", form_color=1, beam_layers=("3",), beam_color=3
    )
    geo = read_waffle_document(doc, options)

    assert len(geo.forms) == 6
    assert all(beam.width < 1000.0 for beam in geo.beams)
    assert any(
        beam.width == pytest.approx(600.0, abs=1.0)
        and abs(beam.p0[0] - 2700.0) < 1.0
        for beam in geo.beams
    )


def test_beam_band_whose_end_extension_reaches_a_form_is_discarded():
    """A short opening outline pairs into a band reaching the forms beside it."""
    doc = _new_doc()
    msp = doc.modelspace()
    # 3 x 2 waffle forms at 0.6 m pitch, centres (0.24 / 0.84 / 1.44, 0.24 / 0.84)
    for c in range(3):
        for r in range(2):
            cx = 240.0 + c * 600.0
            cy = 240.0 + r * 600.0
            msp.add_lwpolyline(
                [
                    ((cx - 240.0) / 1000.0, (cy - 240.0) / 1000.0),
                    ((cx + 240.0) / 1000.0, (cy - 240.0) / 1000.0),
                    ((cx + 240.0) / 1000.0, (cy + 240.0) / 1000.0),
                    ((cx - 240.0) / 1000.0, (cy + 240.0) / 1000.0),
                ],
                close=True,
                dxfattribs={"layer": "3", "color": 1},
            )
    # two 0.2 m lines 0.6 m apart: a small opening, not a beam.  The band
    # itself (y -0.1..0.1) covers no form centre, but extended half its width
    # (y -0.4..0.4) it reaches the centre of the form at (0.84, 0.24).
    msp.add_line((0.54, -0.1), (0.54, 0.1), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((1.14, -0.1), (1.14, 0.1), dxfattribs={"layer": "3", "color": 3})
    options = WaffleReadOptions(
        unit="m", form_layer="3", form_color=1, beam_layers=("3",), beam_color=3
    )
    geo = read_waffle_document(doc, options)

    assert len(geo.forms) == 6
    assert geo.beams == []
    # the lines stay as raw obstacles for the end anchorage
    assert len(geo.beam_lines) == 2


def test_beam_width_filter_rejects_other_pairs():
    doc = _new_doc()
    msp = doc.modelspace()
    msp.add_line((12.4, 19.4), (12.4, 22.0), dxfattribs={"layer": "3"})
    msp.add_line((13.0, 19.4), (13.0, 22.0), dxfattribs={"layer": "3"})
    options = WaffleReadOptions(
        unit="m", form_layer="3", beam_layers=("3",), beam_width=500.0
    )
    assert read_waffle_document(doc, options).beams == []


def test_centerline_mode_uses_the_given_beam_width():
    doc = _new_doc()
    msp = doc.modelspace()
    msp.add_line((0.0, 1.0), (5.0, 1.0), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((5.0, 1.0), (9.0, 1.0), dxfattribs={"layer": "3", "color": 3})
    options = WaffleReadOptions(
        unit="m",
        form_layer="3",
        beam_layers=("3",),
        beam_color=3,
        beam_mode="centerline",
        beam_width=600.0,
    )
    geo = read_waffle_document(doc, options)
    assert len(geo.beams) == 1
    assert geo.beams[0].width == pytest.approx(600.0)
    assert geo.beams[0].length == pytest.approx(9000.0)


# ═══════════════════════════════════════════════════════════════════════════
# End to end: DXF -> forms + beams -> bars
# ═══════════════════════════════════════════════════════════════════════════


def _build_two_panel_drawing(shift_top: float = 0.0) -> ezdxf.document.Drawing:
    """Two 3x2 waffle panels separated by a 0.6 m wide beam (metres).

    *shift_top* moves the upper panel sideways by that many metres.
    """
    doc = _new_doc()
    form = _add_form_block(doc)

    def panel_block(name: str, y_origin: float):
        block = doc.blocks.new(name)
        for c in range(3):
            for r in range(2):
                block.add_blockref(
                    "FORM",
                    (0.24 + c * 0.6, y_origin + 0.24 + r * 0.6),
                )
        return block

    panel_block("BOTTOM", 0.0)
    panel_block("TOP", 1.92)
    msp = doc.modelspace()
    msp.add_blockref("BOTTOM", (0.0, 0.0))
    msp.add_blockref("TOP", (shift_top, 0.0))
    # beam centre-line y = 1.5 m, width 0.6 m -> faces at y = 1.2 and 1.8 m
    for y in (1.2, 1.8):
        msp.add_line((-0.5, y), (2.5 + shift_top, y), dxfattribs={"layer": "3", "color": 3})
    assert form is not None
    return doc


def test_end_to_end_dxf_to_continuous_bars(tmp_path):
    doc = _build_two_panel_drawing()
    path = tmp_path / "waffle_plan.dxf"
    doc.saveas(path)

    options = WaffleReadOptions(
        unit="m",
        form_layer="3",
        form_color=1,
        beam_layers=("3",),
        beam_color=3,
    )
    geo = read_waffle_geometry(path, options)
    assert len(geo.forms) == 12
    assert len(geo.beams) == 1
    assert geo.beams[0].width == pytest.approx(600.0, abs=1.0)

    layout = extract_rib_axes(geo.forms, geo.beams)
    assert layout.rib_width == pytest.approx(120.0, abs=0.5)
    assert len(layout.bars) == 10
    long_bars = [s for s in layout.bars if s.length > 3000.0]
    assert len(long_bars) == 4
    assert all(s.length == pytest.approx(3120.0, abs=0.5) for s in long_bars)
    short_bars = [s for s in layout.bars if s.length <= 3000.0]
    assert len(short_bars) == 6
    assert all(s.length == pytest.approx(1800.0, abs=0.5) for s in short_bars)


def test_try_script_writes_bars_onto_the_plan(tmp_path, capsys):
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try

    source = tmp_path / "plan.dxf"
    _build_two_panel_drawing().saveas(source)
    out = tmp_path / "bars.dxf"
    rc = waffle_rebar_try.main(
        [
            str(source),
            "--unit",
            "m",
            "--form-layer",
            "3",
            "--form-color",
            "1",
            "--beam-layer",
            "3",
            "--beam-color",
            "3",
            "--out",
            str(out),
        ]
    )
    assert rc == 0
    output = capsys.readouterr().out
    assert "Bars: 10" in output

    doc = ezdxf.readfile(out)
    # the beam face lines run along the horizontal bars and cross the vertical
    # ones in mid-span only: no bar end meets a line within ld, so every end
    # is extended straight by ld (487 bottom, 633 top) and no hook is drawn.
    # Each layer holds 10 straight lines: 4 vertical 3.12 m and 6 horizontal
    # 1.8 m, each extended by ld at both ends.
    ld_bottom = 486.8644955601477
    ld_top = 632.9238442281919
    for layer, ld in (
        (waffle_rebar_try.BOTTOM_LAYER, ld_bottom),
        (waffle_rebar_try.TOP_LAYER, ld_top),
    ):
        bars = [
            e for e in doc.modelspace().query("LINE") if e.dxf.layer == layer
        ]
        assert len(bars) == 10
        # the output keeps the drawing unit (metres)
        lengths = sorted((e.dxf.end - e.dxf.start).magnitude for e in bars)
        assert lengths[:6] == pytest.approx([(1800.0 + 2 * ld) / 1000.0] * 6, abs=0.0005)
        assert lengths[6:] == pytest.approx([(3120.0 + 2 * ld) / 1000.0] * 4, abs=0.0005)
    assert "Anchorage (ACI 318-19, mode=auto" in output
    assert "bottom: ld=487 mm" in output
    assert "top:    ld=633 mm" in output
    assert "ends: straight 20, hook 0" in output
    # the bars are shorter than 12 m, so no lap splice is placed
    assert "Laps (stock 12000 mm" in output
    assert "bottom: lap=633 mm" in output
    assert "top:    lap=823 mm" in output
    polyline_laps = list(doc.modelspace().query("LWPOLYLINE[layer=='WAFFLE_BARS_TOP']"))
    assert polyline_laps == []

    # small d8 top bars between the ribs (default: one per strip, through the
    # form centres), extended straight by the d8 top ld (362 mm) at both ends:
    # 3 vertical bars at x = 240 / 840 / 1440 and 4 horizontal rows
    ld_d8 = 361.6707681303954
    extra_bars = [
        e
        for e in doc.modelspace().query("LINE")
        if e.dxf.layer == waffle_rebar_try.TOP_EXTRA_LAYER
    ]
    assert len(extra_bars) == 7
    extra_lengths = sorted((e.dxf.end - e.dxf.start).magnitude for e in extra_bars)
    assert extra_lengths[:4] == pytest.approx([(1800.0 + 2 * ld_d8) / 1000.0] * 4, abs=0.0005)
    assert extra_lengths[4:] == pytest.approx([(3120.0 + 2 * ld_d8) / 1000.0] * 3, abs=0.0005)
    assert "Extra top bars between ribs (db=8 mm, 1 per strip)" in output
    assert "  bars 7" in output
    assert "ld=362 mm, ldh=150 mm, tail=96 mm | ends: straight 14, hook 0" in output

    # separate links plan: small circles along every rib piece every 150 mm
    # (4 vertical rib bars x 2 pieces of 1200 mm -> 8 links each, 6 horizontal
    # rib bars of 1800 mm -> 12 links each)
    links_doc = ezdxf.readfile(tmp_path / "plan_waffle_links.dxf")
    circles = list(links_doc.modelspace().query("CIRCLE[layer=='WAFFLE_LINKS']"))
    assert len(circles) == 4 * 2 * 8 + 6 * 12
    assert {round(c.dxf.radius, 6) for c in circles} == {0.025}  # 50 mm circle
    assert "Links (d12 @ 150 mm, circle d=50 mm, length 47 cm): 136 links" in output
    on_vertical_rib = sorted(
        c.dxf.center.y for c in circles if abs(c.dxf.center.x - (-0.06)) < 1e-6
    )
    expected_y = [
        (y + (k + 0.5) * 150.0) / 1000.0 for y in (-60.0, 1860.0) for k in range(8)
    ]
    assert on_vertical_rib == pytest.approx(expected_y, abs=1e-4)

    # separate bottom and top plans: the original drawing with only that
    # layer's bars; the top plan also holds the between-rib d8 bars
    bottom_doc = ezdxf.readfile(tmp_path / "plan_waffle_bottom.dxf")
    bottom_layers = {e.dxf.layer for e in bottom_doc.modelspace().query("LINE LWPOLYLINE")}
    assert waffle_rebar_try.BOTTOM_LAYER in bottom_layers
    assert waffle_rebar_try.TOP_LAYER not in bottom_layers
    assert waffle_rebar_try.TOP_EXTRA_LAYER not in bottom_layers
    assert len(bottom_doc.modelspace().query("LINE[layer=='WAFFLE_BARS_BOT']")) == 10
    assert len(bottom_doc.modelspace().query("LINE[layer=='3']")) == 2  # beams kept

    top_doc = ezdxf.readfile(tmp_path / "plan_waffle_top.dxf")
    top_layers = {e.dxf.layer for e in top_doc.modelspace().query("LINE LWPOLYLINE")}
    assert waffle_rebar_try.TOP_LAYER in top_layers
    assert waffle_rebar_try.TOP_EXTRA_LAYER in top_layers
    assert waffle_rebar_try.BOTTOM_LAYER not in top_layers
    assert len(top_doc.modelspace().query("LINE[layer=='WAFFLE_BARS_TOP']")) == 10
    assert len(top_doc.modelspace().query("LINE[layer=='WAFFLE_BARS_TOP_EXTRA']")) == 7
    assert "Output bottom plan:" in output
    assert "Output top plan:" in output

    # --bottom-out / --top-out / --links-out choose other file names
    names = tmp_path / "named"
    names.mkdir()
    rc = waffle_rebar_try.main(
        [
            str(source),
            "--unit",
            "m",
            "--form-layer",
            "3",
            "--form-color",
            "1",
            "--beam-layer",
            "3",
            "--beam-color",
            "3",
            "--out",
            str(names / "all.dxf"),
            "--bottom-out",
            str(names / "bot.dxf"),
            "--top-out",
            str(names / "top.dxf"),
            "--links-out",
            str(names / "links.dxf"),
        ]
    )
    assert rc == 0
    assert sorted(p.name for p in names.glob("*.dxf")) == [
        "all.dxf",
        "bot.dxf",
        "links.dxf",
        "top.dxf",
    ]

    # two d10 bars per strip: 6 vertical + 8 horizontal lines, no drawing
    rc = waffle_rebar_try.main(
        [
            str(source),
            "--unit",
            "m",
            "--form-layer",
            "3",
            "--form-color",
            "1",
            "--beam-layer",
            "3",
            "--beam-color",
            "3",
            "--top-extra-count",
            "2",
            "--top-extra-diameter",
            "10",
            "--no-draw",
        ]
    )
    assert rc == 0
    extra_output = capsys.readouterr().out
    assert "Extra top bars between ribs (db=10 mm, 2 per strip)" in extra_output
    assert "  bars 14" in extra_output

    # hook-all mode hooks every end: each of the 10 bars gets two 12db hook
    # legs, so the top layer holds its 10 bar lines plus 20 hooks of 168 mm
    out_hook = tmp_path / "bars_hook_all.dxf"
    rc = waffle_rebar_try.main(
        [
            str(source),
            "--unit",
            "m",
            "--form-layer",
            "3",
            "--form-color",
            "1",
            "--beam-layer",
            "3",
            "--beam-color",
            "3",
            "--anchor-mode",
            "hook-all",
            "--out",
            str(out_hook),
        ]
    )
    assert rc == 0
    hook_output = capsys.readouterr().out
    assert "Anchorage (ACI 318-19, mode=hook_all" in hook_output
    assert "ends: straight 0, hook 20" in hook_output
    hook_doc = ezdxf.readfile(out_hook)
    top_lines = [
        e
        for e in hook_doc.modelspace().query("LINE")
        if e.dxf.layer == waffle_rebar_try.TOP_LAYER
    ]
    assert len(top_lines) == 30
    hook_lengths = [round((e.dxf.end - e.dxf.start).magnitude, 3) for e in top_lines]
    assert hook_lengths.count(0.168) == 20


def test_try_script_writes_the_three_plans_sheet(tmp_path, capsys):
    """One DXF: bottom, top and links plans side by side, a listofer below each."""
    import sys
    from pathlib import Path

    from ezdxf import bbox

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try

    source = tmp_path / "plan.dxf"
    _build_two_panel_drawing().saveas(source)
    out = tmp_path / "plans.dxf"
    rc = waffle_rebar_try.main(
        [
            str(source),
            "--unit",
            "m",
            "--form-layer",
            "3",
            "--form-color",
            "1",
            "--beam-layer",
            "3",
            "--beam-color",
            "3",
            "--out",
            str(tmp_path / "all.dxf"),
            "--plans-out",
            str(out),
        ]
    )
    assert rc == 0
    output = capsys.readouterr().out
    assert "Output plans sheet:" in output

    doc = ezdxf.readfile(out)
    msp = doc.modelspace()

    def layer_extents(layer: str):
        entities = [e for e in msp if e.dxf.layer == layer]
        assert entities, f"no entity on {layer}"
        return bbox.extents(entities)

    def texts() -> list[str]:
        return [e.dxf.text for e in msp.query("TEXT")]

    # three copies of the original drawing (2 beam lines each)
    beam_lines = msp.query("LINE[layer=='3']")
    assert len(beam_lines) == 6

    # plan titles and listofer titles, one per panel
    assert texts().count("BOTTOM BARS PLAN") == 1
    assert texts().count("TOP BARS PLAN") == 1
    assert texts().count("LINKS (SENJAGHI) PLAN") == 1
    assert texts().count("BOTTOM BARS LISTOFER") == 1
    assert texts().count("TOP BARS LISTOFER") == 1
    assert texts().count("LINKS LISTOFER") == 1
    assert texts().count("Row") == 3  # one table per panel

    # the bars of each layer sit in their own panel: the x ranges do not overlap
    bottom = layer_extents(waffle_rebar_try.BOTTOM_LAYER)
    top = layer_extents(waffle_rebar_try.TOP_LAYER)
    extra = layer_extents(waffle_rebar_try.TOP_EXTRA_LAYER)
    links = layer_extents(waffle_rebar_try.LINK_LAYER)
    assert bottom.extmax.x < top.extmin.x
    assert top.extmax.x < links.extmin.x
    assert top.extmin.x <= extra.extmin.x and extra.extmax.x <= top.extmax.x
    assert links.extmax.x - links.extmin.x < top.extmax.x - top.extmin.x
    assert len(msp.query(f"CIRCLE[layer=='{waffle_rebar_try.LINK_LAYER}']")) == 136
    assert len(msp.query(f"LINE[layer=='{waffle_rebar_try.BOTTOM_LAYER}']")) == 10
    assert len(msp.query(f"LINE[layer=='{waffle_rebar_try.TOP_LAYER}']")) == 10
    assert len(msp.query(f"LINE[layer=='{waffle_rebar_try.TOP_EXTRA_LAYER}']")) == 7

    # the listofer tables are below the plans, one row per group: a straight
    # bar is listed once with its full anchored length in cm (rounded up)
    plan_bottom_y = min(bottom.extmin.y, top.extmin.y, links.extmin.y)
    table_texts = [
        e for e in msp.query("TEXT") if e.dxf.layer == "0" and e.dxf.text == "Row"
    ]
    assert len(table_texts) == 3
    assert all(e.dxf.align_point.y < plan_bottom_y for e in table_texts)
    row_xs = sorted(e.dxf.align_point.x for e in table_texts)
    assert row_xs[0] < bottom.extmax.x < row_xs[1] < top.extmax.x < row_xs[2] < links.extmax.x
    descriptions = set(texts())
    assert {
        "6T14 L=278",  # 6 bottom horizontal bars: 1800 + 2 * 486.9 = 2773.7 mm
        "4T14 L=410",  # 4 bottom vertical bars: 3120 + 2 * 486.9 = 4093.7 mm
        "6T14 L=307",  # 6 top horizontal bars: 1800 + 2 * 632.9 = 3065.8 mm
        "4T14 L=439",  # 4 top vertical bars: 3120 + 2 * 632.9 = 4385.8 mm
        "4T8 L=253",  # 4 between-rib horizontal bars: 1800 + 2 * 361.7 = 2523.3 mm
        "3T8 L=385",  # 3 between-rib vertical bars: 3120 + 2 * 361.7 = 3843.3 mm
        "136T12 L=47",  # 136 links, default link bar length 47 cm
    } <= descriptions

    # the listofer shape blocks are inserted: TI straight and TC closed tie
    shape_names = [e.dxf.name for e in msp.query("INSERT")]
    assert shape_names.count("TI") == 6
    assert shape_names.count("TC") == 1
    # two diameter columns in the top table (d8 and d14), one each elsewhere
    assert texts().count("T8") == 1
    assert texts().count("T14") == 2
    assert texts().count("T12") == 1
    # summary rows of the existing listofer: total length, weight, percentage
    assert texts().count("TOTAL LENGTH (m)") == 3
    assert texts().count("GRAND TOTAL (Kg)") == 3

    # POS numbering runs on through the three tables: bottom rows 1-2,
    # top rows 3-4-5-6 (d8 rows first, then d14), links row 7
    pos_headers = [e for e in msp.query("TEXT") if e.dxf.text == "POS"]
    assert len(pos_headers) == 3
    pos_values = []
    for header in pos_headers:
        hx = header.dxf.align_point.x
        hy = header.dxf.align_point.y
        cells = [
            (e.dxf.align_point.y, e.dxf.text)
            for e in msp.query("TEXT")
            if abs(e.dxf.align_point.x - hx) < 1e-6 and e.dxf.align_point.y < hy - 1e-6
        ]
        cells.sort(reverse=True)
        pos_values.append([text for _, text in cells])
    assert pos_values == [["1", "2"], ["3", "4", "5", "6"], ["7"]]


def _run_try_script(source, tmp_path, *extra_args):
    """Run the try script on *source* into *tmp_path*; return (out, plans, stdout)."""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try

    out = tmp_path / "all.dxf"
    plans = tmp_path / "plans.dxf"
    rc = waffle_rebar_try.main(
        [
            str(source),
            "--unit",
            "m",
            "--form-layer",
            "3",
            "--form-color",
            "1",
            "--beam-layer",
            "3",
            "--beam-color",
            "3",
            "--out",
            str(out),
            "--plans-out",
            str(plans),
            *extra_args,
        ]
    )
    assert rc == 0
    return out, plans


def test_shifted_panels_join_with_a_1to6_slope_and_stay_straight_in_the_listofer(
    tmp_path, capsys
):
    """--bar-join-tolerance defaults to auto: a 50 mm shifted rib joins across
    the beam with a sloping diagonal, drawn as a 4-vertex polyline, and the
    listofer still lists the bars as straight (TI)."""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try

    # top panel shifted 50 mm: the facing ends of the vertical ribs are
    # 720 mm apart, so a 1:14.4 slope (flatter than 1:6) is allowed
    source = tmp_path / "shifted.dxf"
    _build_two_panel_drawing(shift_top=0.05).saveas(source)
    out, plans = _run_try_script(source, tmp_path)
    output = capsys.readouterr().out
    assert "1:6 sloping joins: 4 in 4 bars" in output
    assert "Bars: 10" in output

    doc = ezdxf.readfile(out)
    msp = doc.modelspace()
    for layer in (waffle_rebar_try.BOTTOM_LAYER, waffle_rebar_try.TOP_LAYER):
        # 6 horizontal bars stay lines, the 4 vertical bars become polylines
        assert len(msp.query(f"LINE[layer=='{layer}']")) == 6
        polys = list(msp.query(f"LWPOLYLINE[layer=='{layer}']"))
        assert len(polys) == 4
        assert all(len(list(p.get_points("xy"))) == 4 for p in polys)
    # the between-rib vertical top bars join with the same 1:6 slope
    assert len(msp.query(f"LINE[layer=='{waffle_rebar_try.TOP_EXTRA_LAYER}']")) == 4
    extra_polys = list(
        msp.query(f"LWPOLYLINE[layer=='{waffle_rebar_try.TOP_EXTRA_LAYER}']")
    )
    assert len(extra_polys) == 3
    assert all(len(list(p.get_points("xy"))) == 4 for p in extra_polys)

    # one vertical bottom bar: straight up the lower rib, 50 mm sideways over
    # the 720 mm gap between the facing ends, straight up the upper rib
    poly = min(extra_polys, key=lambda p: min(x for x, _ in p.get_points("xy")))
    points = [(x, y) for x, y in poly.get_points("xy")]
    assert points[0][0] == pytest.approx(points[1][0])
    assert points[2][0] == pytest.approx(points[3][0])
    assert points[2][0] - points[1][0] == pytest.approx(0.05)
    assert points[2][1] - points[1][1] == pytest.approx(0.72)

    # the listofer lists every bar as straight (TI); the lengths follow the
    # path including the slope (rounded up to 1 cm)
    pdoc = ezdxf.readfile(plans)
    texts = [e.dxf.text for e in pdoc.modelspace().query("TEXT")]
    assert {"6T14 L=278", "4T14 L=410", "6T14 L=307", "4T14 L=439", "4T8 L=253",
            "3T8 L=385", "136T12 L=47"} <= set(texts)
    shapes = [e.dxf.name for e in pdoc.modelspace().query("INSERT")]
    assert shapes.count("TI") == 6
    assert shapes.count("TC") == 1
    assert shapes.count("TL") == 0 and shapes.count("TU") == 0

    # an explicit 30 mm tolerance keeps the old straight join: the shifted
    # ribs stay separate (no polyline), the upper pieces get hooks
    tight_source = tmp_path / "shifted_tight.dxf"
    _build_two_panel_drawing(shift_top=0.05).saveas(tight_source)
    tight_out, tight_plans = _run_try_script(
        tight_source, tmp_path, "--bar-join-tolerance", "30"
    )
    tight_output = capsys.readouterr().out
    assert "1:6 sloping joins: 0 in 0 bars" in tight_output
    tight_doc = ezdxf.readfile(tight_out)
    for layer in (
        waffle_rebar_try.BOTTOM_LAYER,
        waffle_rebar_try.TOP_LAYER,
        waffle_rebar_try.TOP_EXTRA_LAYER,
    ):
        assert list(tight_doc.modelspace().query(f"LWPOLYLINE[layer=='{layer}']")) == []
    tight_texts = [e.dxf.text for e in ezdxf.readfile(tight_plans).modelspace().query("TEXT")]
    assert "8T14 L=224" in tight_texts


def test_staggered_panels_join_with_the_bar_join_slope_option():
    """Shifted ribs across the beam need a steeper slope than the default 1:6.

    The upper panel is shifted 200 mm: the facing rib ends are 1030 mm apart
    and 200 mm sideways (1:5.15).  The default slope leaves them separate;
    ``bar_join_slope=5`` (1:5) joins them with a diagonal inside the beam.
    """
    doc = _build_split_face_beam_drawing(shift_top=0.2)
    options = WaffleReadOptions(
        unit="m", form_layer="3", form_color=1, beam_layers=("3",), beam_color=3
    )
    geo = read_waffle_document(doc, options)
    assert len(geo.beams) == 2

    def straight_vertical(layout):
        return [s for s in layout.bars if abs(s.p0[0] - s.p1[0]) < 1.0]

    default = extract_rib_axes(geo.forms, geo.beams)
    assert len(straight_vertical(default)) == 8
    assert all(len(path) == 2 for path in default.bar_paths)

    steep = extract_rib_axes(geo.forms, geo.beams, WaffleOptions(bar_join_slope=5.0))
    assert straight_vertical(steep) == []
    paths = sorted((p for p in steep.bar_paths if len(p) == 4), key=lambda p: p[0][0])
    assert len(paths) == 4
    assert [(round(x), round(y)) for x, y in paths[0]] == [
        (-60, -60),
        (-60, 1140),
        (140, 2170),
        (140, 3370),
    ]


def test_bar_join_slope_option_defaults_to_1to6_and_takes_a_ratio():
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try

    parser = waffle_rebar_try.build_parser()
    assert parser.parse_args(["plan.dxf"]).bar_join_slope == 6.0
    assert parser.parse_args(["plan.dxf", "--bar-join-slope", "4"]).bar_join_slope == 4.0
    with pytest.raises(SystemExit):
        parser.parse_args(["plan.dxf", "--bar-join-slope", "steep"])


def test_bar_join_tolerance_option_defaults_to_auto():
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try

    parser = waffle_rebar_try.build_parser()
    default_args = parser.parse_args(["plan.dxf"])
    assert default_args.bar_join_tolerance == "auto"
    auto_args = parser.parse_args(["plan.dxf", "--bar-join-tolerance", "auto"])
    assert auto_args.bar_join_tolerance == "auto"
    numeric_args = parser.parse_args(["plan.dxf", "--bar-join-tolerance", "45"])
    assert numeric_args.bar_join_tolerance == 45.0
    with pytest.raises(SystemExit):
        parser.parse_args(["plan.dxf", "--bar-join-tolerance", "wide"])


def test_listofer_shape_legs_are_rounded_up_whole_centimetres():
    """The numbers written on the listofer shape sketches have no decimals."""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try
    from civiltools.building.longitudinal_rebar_from_dwg import LongitudinalRebarFromDwg
    from civiltools.core.waffle_rebar import ScheduleRow

    rows = [
        ScheduleRow(14.0, "TL", 1410.0, 168.0, 1),  # 140.8 cm + hook 16.8 cm
        ScheduleRow(14.0, "TU", 1410.0, 168.0, 1),
        ScheduleRow(14.0, "TS", 1410.0, 168.0, 1),
        ScheduleRow(14.0, "TI", 1410.0, 0.0, 1),
        ScheduleRow(12.0, "TC", 160.0, 0.0, 1),
    ]
    rebars = waffle_rebar_try._schedule_to_listofer_rows(rows)
    attrs = [LongitudinalRebarFromDwg._shape_attr_values(rd) for rd in rebars]
    # every leg is rounded up to a whole cm and the legs still add up to L
    assert attrs[0] == {"L1": "124", "L2": "17"}
    assert attrs[1] == {"L1": "107", "L2": "17", "L3": "17"}
    assert attrs[2] == {"L1": "107", "L2": "17", "L3": "17"}
    # a row still coded TS is drawn as the U shape, never the S shape
    assert LongitudinalRebarFromDwg._shape_block_name(rebars[2]) == "TU"
    assert attrs[3] == {"L1": "141"}
    assert attrs[4] == {"L1": "16"}
    for values in attrs:
        for tag, text in values.items():
            assert "." not in text, f"{tag}={text} has a decimal"
    # the Bend column shows the same whole-centimetre value as the sketch
    drawer = waffle_rebar_try._make_waffle_listofer_class()
    bend_cells = [
        drawer._longitudinal_row_values(i + 1, rd, [14, 12])[6]
        for i, rd in enumerate(rebars)
    ]
    assert bend_cells == ["17", "17", "17", "0", "0"]
    # POS numbers the groups from pos_start, one number per row
    assert [rd.pos for rd in rebars] == ["1", "2", "3", "4", "5"]
    shifted = waffle_rebar_try._schedule_to_listofer_rows(rows[:2], pos_start=8)
    assert [rd.pos for rd in shifted] == ["8", "9"]


def test_try_script_link_length_is_centimetres_with_auto_placeholder(tmp_path, capsys):
    """--link-length takes cm (default 47); 'auto' is accepted but not implemented."""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import waffle_rebar_try

    source = tmp_path / "plan.dxf"
    _build_two_panel_drawing().saveas(source)
    assert waffle_rebar_try.build_parser().parse_args([str(source)]).link_length == (
        pytest.approx(470.0)
    )
    base_args = [
        str(source),
        "--unit",
        "m",
        "--form-layer",
        "3",
        "--form-color",
        "1",
        "--beam-layer",
        "3",
        "--beam-color",
        "3",
        "--no-draw",
    ]
    assert waffle_rebar_try.main([*base_args, "--link-length", "40"]) == 0
    assert "length 40 cm" in capsys.readouterr().out
    assert waffle_rebar_try.main([*base_args, "--link-length", "auto"]) == 1
    assert "auto link length is not implemented" in capsys.readouterr().out


def test_closed_opening_outline_stops_the_bar_ends():
    """An elevator shaft drawn as a closed polyline on the beam layer is an obstacle."""
    from civiltools.core.waffle_rebar import AnchorageSettings, Segment, anchor_bar_ends

    doc = _new_doc()
    msp = doc.modelspace()
    # elevator shaft outline: closed 4-corner polyline 2 m x 2 m, by layer colour
    msp.add_lwpolyline(
        [(2.0, -1.0), (4.0, -1.0), (4.0, 1.0), (2.0, 1.0)],
        close=True,
        dxfattribs={"layer": "3"},
    )
    options = WaffleReadOptions(unit="m", form_layer="3", beam_layers=("3",), beam_color=3)
    geo = read_waffle_document(doc, options)
    assert len(geo.beam_lines) == 4

    # a bar end 300 mm before the outline (less than ld) stops 40 mm before it
    # and hooks along it
    [anchored] = anchor_bar_ends(
        [Segment((700.0, 0.0), (1700.0, 0.0))], geo.beam_lines, AnchorageSettings()
    )
    assert anchored.ends[1].kind == "hook"
    assert anchored.segment.p1 == pytest.approx((2000.0 - 40.0, 0.0))
    assert anchored.hooks[0].p1 == pytest.approx((2000.0 - 40.0, 168.0))


def test_beam_faces_on_several_layers_are_read_together():
    """--beam-layer can name several layers, e.g. 3 and BEAM, of the beam colour."""
    doc = _new_doc()
    doc.layers.add("BEAM", color=3)
    msp = doc.modelspace()
    # one vertical beam on layer 3, another on layer BEAM (both ByLayer green)
    msp.add_line((12.4, 19.4), (12.4, 22.0), dxfattribs={"layer": "3"})
    msp.add_line((13.0, 19.4), (13.0, 22.0), dxfattribs={"layer": "3"})
    msp.add_line((15.0, 19.4), (15.0, 22.0), dxfattribs={"layer": "BEAM"})
    msp.add_line((15.6, 19.4), (15.6, 22.0), dxfattribs={"layer": "BEAM"})
    options = WaffleReadOptions(
        unit="m", form_layer="3", beam_layers=("3", "BEAM"), beam_color=3
    )
    geo = read_waffle_document(doc, options)
    assert len(geo.beams) == 2
    assert sorted(round(beam.p0[0]) for beam in geo.beams) == [12700, 15300]
    # with only layer 3, the BEAM-layer pair is not read
    only_3 = WaffleReadOptions(
        unit="m", form_layer="3", beam_layers=("3",), beam_color=3
    )
    assert len(read_waffle_document(doc, only_3).beams) == 1


def test_tilted_family_pairs_the_nearer_faces_not_the_long_stray_line():
    """A skewed line in the family must not let a far stray line steal a beam face.

    Projecting two parallel faces into a family frame tilted by a fraction of
    a degree shortens their overlap by width * sin(theta).  A long line 1.65 m
    below the beam that overlaps the lower face fully then has the nominally
    longer overlap; the true pair is within the projection drift of that
    length, so the narrower gap (0.6 m) is paired first.
    """
    doc = _new_doc()
    msp = doc.modelspace()
    # the beam: two faces 0.6 m apart running 10 m
    msp.add_line((0.0, 0.0), (10.0, 0.0), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((0.0, 0.6), (10.0, 0.6), dxfattribs={"layer": "3", "color": 3})
    # a long line 1.65 m below the beam, covering the whole lower face in s
    msp.add_line((-0.5, -1.65), (12.0, -1.65), dxfattribs={"layer": "3", "color": 3})
    # a skewed line in the same direction family tilts the projection frame
    skew = 10.0 * math.tan(math.radians(0.9))
    msp.add_line((0.0, 50.0), (10.0, 50.0 + skew), dxfattribs={"layer": "3", "color": 3})
    options = WaffleReadOptions(unit="m", form_layer="3", beam_layers=("3",), beam_color=3)
    geo = read_waffle_document(doc, options)

    assert len(geo.beams) == 1
    beam = geo.beams[0]
    assert beam.width == pytest.approx(600.0, abs=1.0)
    assert beam.length == pytest.approx(9997.7, abs=2.0)
    assert 0.5 * (beam.p0[1] + beam.p1[1]) == pytest.approx(300.0, abs=2.0)


def test_sloping_beam_face_split_into_pieces_pairs_along_the_whole_bay():
    """A slightly sloping beam whose lower face is drawn in pieces still reads fully.

    The upper face is one sloped line; the lower face is split into two pieces
    whose mean lateral positions differ by more than ``line_tolerance``, so
    they become two face lines.  The upper face used to pair only once, over
    the longer piece, and the beam was missing over the other piece.
    """
    doc = _new_doc()
    msp = doc.modelspace()
    # upper face: one sloped line y 1.94 .. 1.982 (0.8 deg)
    msp.add_line((-0.5, 1.94), (2.5, 1.982), dxfattribs={"layer": "3", "color": 3})
    # lower face in two pieces: mean y 1.330 and 1.366 (36 mm apart)
    msp.add_line((-0.5, 1.33), (0.9, 1.33), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((0.9, 1.365), (2.5, 1.367), dxfattribs={"layer": "3", "color": 3})
    options = WaffleReadOptions(
        unit="m", form_layer="3", beam_layers=("3",), beam_color=3
    )
    geo = read_waffle_document(doc, options)
    assert len(geo.beams) == 2
    x0 = sorted(min(beam.p0[0], beam.p1[0]) for beam in geo.beams)
    x1 = sorted(max(beam.p0[0], beam.p1[0]) for beam in geo.beams)
    assert x0[0] <= -490.0
    assert x1[1] >= 2490.0
    assert sum(beam.length for beam in geo.beams) == pytest.approx(2995.0, abs=10.0)
    assert sorted(beam.width for beam in geo.beams) == pytest.approx([600.0, 625.0], abs=3.0)


def _build_split_face_beam_drawing(shift_top: float = 0.0) -> ezdxf.document.Drawing:
    """Two waffle panels 1.15 m apart under a 0.6 m beam whose lower face is split.

    The beam faces are slightly sloping and the lower face is drawn in two
    pieces (its mean lateral positions differ by 36 mm), like the real plan
    where the gap between the forms was 1.15 m (> the 1 m bar-join gap).
    *shift_top* moves the upper panel sideways by that many metres.
    """
    doc = _new_doc()
    form = _add_form_block(doc)

    def panel_block(name: str, y_origin: float, x_shift: float = 0.0):
        block = doc.blocks.new(name)
        for c in range(3):
            for r in range(2):
                block.add_blockref(
                    "FORM", (x_shift + 0.24 + c * 0.6, y_origin + 0.24 + r * 0.6)
                )
        return block

    panel_block("BOTTOM", 0.0)
    panel_block("TOP", 2.23, shift_top)
    msp = doc.modelspace()
    msp.add_blockref("BOTTOM", (0.0, 0.0))
    msp.add_blockref("TOP", (0.0, 0.0))
    msp.add_line((-0.5, 1.33), (0.9, 1.33), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((0.9, 1.365), (2.5, 1.367), dxfattribs={"layer": "3", "color": 3})
    msp.add_line((-0.5, 1.94), (2.5, 1.982), dxfattribs={"layer": "3", "color": 3})
    assert form is not None
    return doc


def test_bars_join_across_a_gap_over_one_metre_when_the_beam_face_is_split():
    """Ribs on both sides of a 1.15 m gap join across the beam, also over the split face.

    Without the beam the vertical bars stop at both form rows; the beam fills
    the gap (its faces lie inside it, within a beam width of each row) even
    over the piece of the lower face that used to stay unpaired.
    """
    doc = _build_split_face_beam_drawing()
    options = WaffleReadOptions(
        unit="m", form_layer="3", form_color=1, beam_layers=("3",), beam_color=3
    )
    geo = read_waffle_document(doc, options)
    assert len(geo.forms) == 12
    assert len(geo.beams) == 2

    # the gap between the form rows is 2.23 - 1.08 = 1.15 m > bar_join_gap (1 m)
    unbridged = extract_rib_axes(geo.forms, [])
    vertical_unbridged = [s for s in unbridged.bars if s.angle_deg == pytest.approx(90.0)]
    assert sorted(round(s.length) for s in vertical_unbridged) == [1200] * 8

    layout = extract_rib_axes(geo.forms, geo.beams)
    vertical = sorted(
        (s for s in layout.bars if s.angle_deg == pytest.approx(90.0)), key=lambda s: s.p0[0]
    )
    assert len(vertical) == 4
    assert all(s.length == pytest.approx(3430.0, abs=0.5) for s in vertical)


def test_beam_layer_option_accepts_several_layers():
    import waffle_rebar_try

    parser = waffle_rebar_try.build_parser()
    # several names after one option, the option repeated, or comma-separated
    assert parser.parse_args(["plan.dxf", "--beam-layer", "3", "BEAM"]).beam_layer == [
        "3",
        "BEAM",
    ]
    assert parser.parse_args(
        ["plan.dxf", "--beam-layer", "3", "--beam-layer", "BEAM"]
    ).beam_layer == ["3", "BEAM"]
    comma = parser.parse_args(["plan.dxf", "--beam-layer", "3,BEAM"]).beam_layer
    assert waffle_rebar_try._split_layer_names(comma) == ("3", "BEAM")
    assert waffle_rebar_try._split_layer_names(["3", "BEAM", "3"]) == ("3", "BEAM")
    # other options after the layer list still parse
    args = parser.parse_args(
        ["plan.dxf", "--beam-layer", "3", "BEAM", "--beam-color", "3"]
    )
    assert args.beam_color == 3

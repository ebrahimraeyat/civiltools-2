"""Try the waffle-slab rebar skeleton (stages 1-7) on a DXF plan.

Usage, from the repository root::

    python waffle_rebar_try.py plan.dxf --unit m --form-layer 3 --form-color 1 \\
        --beam-layer 3 BEAM --beam-color 3

``--beam-layer`` takes one or more layer names (``--beam-layer 3 BEAM``,
``--beam-layer 3,BEAM`` or the option repeated), so beam faces may live on
several layers of the same colour.

What it does:

* reads the waffle forms (array blocks ``*U...``, MINSERT, direct polylines)
  and the beam faces from the DXF using the selectors you pass;
* builds the rib centre-line grid, cuts it at the beam bands
  (:mod:`civiltools.core.waffle_rebar`) and joins the aligned bar pieces
  into continuous bars (``--bar-join-tolerance auto`` by default: lateral
  tolerance 30 mm, plus a sloping join — a straight diagonal between the
  facing ends — when the pieces are shifted sideways by more than 30 mm but
  the gap between the ends is at least N times the shift, ``--bar-join-slope``
  N, default 6 = 1:6; gap limit 1 m or a beam bridging the gap).  A bar with
  such a join is drawn along each piece's own line with the slope between
  them and is still listed as a straight bar;
* adds the small top-layer bars between two ribs (default one d8 bar per
  strip, through the form centres; ``--top-extra-count`` and
  ``--top-extra-diameter``), anchored and lapped like the top bars;
* anchors every free bar end (ACI 318-19): the bar extends straight ``ld``
  from its end; when it runs into a beam it enters the beam and goes
  straight ``ld`` inside it or bends 90 degrees at the far face minus the
  cover (``12 db`` tail); when it meets a slab edge or an opening outline
  that is not a beam it stops 40 mm before it and bends along it;
  ``--anchor-mode hook-all`` hooks every end;
* cuts bars longer than the stock length (12 m) into stock bars with tension
  lap splices, again per layer: top bars lap at midspan, bottom bars at the
  third points of the span; over a lap the second bar is drawn parallel beside
  the first and jogs back to the rib line after the overlap;
* places the rib links (سنجاقی) every ``--link-spacing`` mm along every rib
  piece (default 150 mm, bar d12, bar length 47 cm) and draws them as small
  circles in a separate plan, ``<plan>_waffle_links.dxf``, on layer
  ``WAFFLE_LINKS``; ``--link-length`` takes the link bar length in cm (default
  47) or ``auto`` (length from the geometry, not implemented yet);
* prints a summary (forms, beams, rib width, axes, bars, length histogram,
  anchorage lengths and end counts, lap lengths and counts, link count);
* writes ``<plan>_waffle_rebar.dxf`` next to the input, with the bottom bars
  as yellow lines on layer ``WAFFLE_BARS_BOT``, the top bars as magenta lines
  on ``WAFFLE_BARS_TOP`` and the between-rib top bars as cyan lines on
  ``WAFFLE_BARS_TOP_EXTRA`` over the original plan (open it in AutoCAD to
  check the result); plus separate plans for the layers:
  ``<plan>_waffle_bottom.dxf`` (bottom bars only),
  ``<plan>_waffle_top.dxf`` (top bars and between-rib top bars only) and
  ``<plan>_waffle_links.dxf`` (link circles only);
* writes ``<plan>_waffle_plans.dxf``: the three plans (bottom, top and links)
  side by side in one drawing, spaced so they never overlap, each with its
  listofer table below it.  The tables use the app's listofer drawer
  (:class:`civiltools.building.longitudinal_rebar_from_dwg.LongitudinalRebarFromDwg`):
  bars are grouped by diameter, shape (straight / one hook / U) and cut
  length rounded up to 1 cm, with counts summed; the listofer is taken from
  the stock bars actually drawn (a lapped bar is listed as its pieces, each
  within the 12 m stock, with the hooks of a bar end on its end piece and the
  pieces between laps straight), and the links are listed as one group of
  closed ties (``TC``) whose length is ``--link-length`` (default 47 cm).
  Pass ``--out``, ``--bottom-out``, ``--top-out``, ``--links-out`` or
  ``--plans-out`` to choose other files, or ``--no-draw`` to skip the output
  drawings.

Not sure which layer / colour to pass?  Run ``--inspect`` first: it lists the
model-space layers with their entity counts and the blocks that contain closed
four-corner polylines (the candidate form blocks).
"""

from __future__ import annotations

import argparse
import math
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import ezdxf  # noqa: E402
from ezdxf import bbox  # noqa: E402

from civiltools.core.waffle_rebar import (  # noqa: E402
    AnchorageSettings,
    AnchoredBar,
    LappedBar,
    LapSettings,
    ScheduleRow,
    WaffleOptions,
    WaffleRebarLayout,
    anchor_bar_ends,
    cut_bars_with_laps,
    extract_between_rib_bars,
    extract_rib_axes,
    hook_leg_lengths,
    link_centres,
    link_schedule,
    stock_bar_schedule,
)
from civiltools.dxf.waffle_reader import (  # noqa: E402
    WaffleReadOptions,
    read_waffle_geometry,
)

BOTTOM_LAYER = "WAFFLE_BARS_BOT"
TOP_LAYER = "WAFFLE_BARS_TOP"
TOP_EXTRA_LAYER = "WAFFLE_BARS_TOP_EXTRA"
LINK_LAYER = "WAFFLE_LINKS"
AXIS_LAYER = "WAFFLE_AXES"
TITLE_LAYER = "WAFFLE_TITLE"
LAYER_COLORS = {
    BOTTOM_LAYER: 2,  # yellow
    TOP_LAYER: 6,  # magenta
    TOP_EXTRA_LAYER: 4,  # cyan
    LINK_LAYER: 5,  # blue
    AXIS_LAYER: 8,  # grey
    TITLE_LAYER: 7,  # white / black
}


def _ensure_layer(doc, name: str) -> None:
    if not doc.layers.has_entry(name):
        doc.layers.add(name, color=LAYER_COLORS[name])


def inspect_dxf(path: str | Path) -> None:
    """Print layers and candidate form blocks so the selectors can be chosen."""
    doc = ezdxf.readfile(str(path))
    counts = Counter((e.dxf.layer, e.dxftype()) for e in doc.modelspace())
    print("Model-space entities (layer, type, count):")
    for (layer, kind), count in sorted(counts.items()):
        print(f"  {layer:24s} {kind:12s} {count}")
    print("Blocks with closed 4-corner polylines (candidate form blocks):")
    for block in doc.blocks:
        if block.name.startswith("*Model_Space") or block.name.startswith("*Paper_Space"):
            continue
        for entity in block:
            if (
                entity.dxftype() == "LWPOLYLINE"
                and entity.closed
                and len(list(entity.get_points("xy"))) == 4
            ):
                print(
                    f"  block {block.name:16s} layer={entity.dxf.layer!r} "
                    f"color={entity.dxf.color}"
                )
                break


def _add_bars(
    msp,
    layer: str,
    pairs: list[tuple[AnchoredBar, LappedBar]],
    unit_scale: float,
    offset: float = 0.0,
) -> None:
    """Draw the stock bars, lap jogs and hook legs of *pairs* on *layer*.

    *offset* shifts everything along x, in drawing units (used to place the
    same bars in a panel of the combined plan sheet).
    """
    for anchored, lapped in pairs:
        for bar in lapped.stock_bars:
            points = [
                (p[0] / unit_scale + offset, p[1] / unit_scale) for p in bar.polyline
            ]
            if len(points) == 2:
                msp.add_line(points[0], points[1], dxfattribs={"layer": layer})
            else:
                msp.add_lwpolyline(points, dxfattribs={"layer": layer})
        for hook in anchored.hooks:
            msp.add_line(
                (hook.p0[0] / unit_scale + offset, hook.p0[1] / unit_scale),
                (hook.p1[0] / unit_scale + offset, hook.p1[1] / unit_scale),
                dxfattribs={"layer": layer},
            )


def _add_axes(msp, axes, unit_scale: float, offset: float = 0.0) -> None:
    """Draw the rib axes on the axis layer, shifted along x by *offset*."""
    for axis in axes:
        msp.add_line(
            (axis.p0[0] / unit_scale + offset, axis.p0[1] / unit_scale),
            (axis.p1[0] / unit_scale + offset, axis.p1[1] / unit_scale),
            dxfattribs={"layer": AXIS_LAYER},
        )


def _add_links(
    msp,
    centres: list[tuple[float, float]],
    circle_diameter: float,
    unit_scale: float,
    offset: float = 0.0,
) -> None:
    """Draw one small circle per link, shifted along x by *offset*."""
    radius = 0.5 * circle_diameter / unit_scale
    for centre in centres:
        msp.add_circle(
            (centre[0] / unit_scale + offset, centre[1] / unit_scale),
            radius,
            dxfattribs={"layer": LINK_LAYER},
        )


def _write_output(
    source_path: str | Path,
    out_path: str | Path,
    layout: WaffleRebarLayout,
    layers: dict[str, list[tuple[AnchoredBar, LappedBar]]],
    unit_scale: float,
    show_axes: bool,
) -> None:
    """Write a plan: the original drawing plus the bars of *layers*.

    Only the layers in *layers* (and the axes when *show_axes*) are created,
    so the same function writes the combined drawing and the separate top
    and bottom plans.
    """
    doc = ezdxf.readfile(str(source_path))
    msp = doc.modelspace()
    for name in layers:
        _ensure_layer(doc, name)
    for layer, pairs in layers.items():
        _add_bars(msp, layer, pairs, unit_scale)
    if show_axes:
        _ensure_layer(doc, AXIS_LAYER)
        _add_axes(msp, layout.axes, unit_scale)
    doc.saveas(str(out_path))


def _write_links_output(
    source_path: str | Path,
    out_path: str | Path,
    centres: list[tuple[float, float]],
    circle_diameter: float,
    unit_scale: float,
) -> None:
    """Write the separate links (سنجاقی) plan: one small circle per link."""
    doc = ezdxf.readfile(str(source_path))
    _ensure_layer(doc, LINK_LAYER)
    _add_links(doc.modelspace(), centres, circle_diameter, unit_scale)
    doc.saveas(str(out_path))


def _import_schedule_blocks(doc) -> None:
    """Copy the listofer shape blocks (TI/TL/TU/TS/TC...) into *doc*."""
    from ezdxf.addons import Importer

    from civiltools.building.listofer_style import DEFAULT_LISTOFER_TEMPLATE
    from civiltools.building.longitudinal_rebar_from_dwg import LongitudinalRebarFromDwg

    path = Path(DEFAULT_LISTOFER_TEMPLATE)
    if not path.exists():
        return
    template = ezdxf.readfile(str(path))
    missing = [
        name
        for name in LongitudinalRebarFromDwg.TEMPLATE_BLOCK_NAMES
        if LongitudinalRebarFromDwg._dxf_block_name(doc, name) is None
    ]
    if not missing:
        return
    importer = Importer(template, doc)
    for name in missing:
        real = LongitudinalRebarFromDwg._dxf_block_name(template, name)
        if real is not None:
            importer.import_block(real)
    importer.finalize()


def _schedule_to_listofer_rows(rows: list[ScheduleRow], *, pos_start: int = 1) -> list:
    """Convert schedule rows to the listofer's ``LongitudinalRebarData`` rows.

    The listofer works in centimetres: the length and the hook tail of each
    row are passed in cm.  Two-hook rows keep their shape code ``TU`` and
    leg lengths explicitly, drawn with both hooks on one side (U shape, not
    the S shape); ``TC`` is the closed-tie (link) shape.  The leg
    lengths written on the shape sketch have no decimal digits: every leg is
    rounded up to a whole centimetre, and the straight leg is the row length
    minus the rounded legs, so the leg numbers still add up to the listed
    length.  The POS column numbers the groups of the sheet from *pos_start*,
    one number per row.
    """
    from civiltools.building.longitudinal_rebar_from_dwg import LongitudinalRebarData

    shape_types = {"TI": "I", "TL": "L", "TU": "U", "TS": "U", "TC": "I"}
    result = []
    for index, row in enumerate(rows):
        length_cm = row.length / 10.0
        bend_cm = row.bend / 10.0
        leg_cm = float(math.ceil(bend_cm - 1e-9)) if bend_cm > 0.0 else 0.0
        rebar = LongitudinalRebarData(
            count=int(row.count),
            diameter=int(round(row.diameter)),
            length=length_cm,
            shape_type=shape_types.get(row.shape, "I"),
            bend_length=leg_cm,
            pos=str(pos_start + index),
        )
        if row.shape == "TL":
            rebar.shape_code = "TL"
            rebar.shape_params = [leg_cm]
        elif row.shape in ("TU", "TS"):
            # two hooks are always drawn on one side (U shape, never S)
            rebar.shape_code = "TU"
            rebar.shape_params = [leg_cm, leg_cm]
        elif row.shape == "TC":
            rebar.shape_code = "TC"
        result.append(rebar)
    return result


def _make_waffle_listofer_class():
    """Return the listofer drawer subclass for the waffle tables.

    The shared drawer formats the Bend column with one decimal (``16.8``);
    the waffle listofer writes the hook legs as whole centimetres rounded up
    (:func:`_schedule_to_listofer_rows`), so that column shows the same
    integer as the shape sketch.
    """
    from civiltools.building.longitudinal_rebar_from_dwg import LongitudinalRebarFromDwg

    class WaffleListofer(LongitudinalRebarFromDwg):
        @staticmethod
        def _longitudinal_row_values(row_no, rd, dias):
            values = LongitudinalRebarFromDwg._longitudinal_row_values(row_no, rd, dias)
            if rd.bend_length:
                values[6] = str(int(round(rd.bend_length)))
            return values

    return WaffleListofer


def _draw_schedule_table(
    msp,
    rows: list[ScheduleRow],
    x0: float,
    y_top: float,
    scale: float,
    cell_h: float,
    text_h: float,
    title: str,
    pos_start: int = 1,
) -> float:
    """Draw one listofer table with the existing longitudinal listofer drawer.

    Returns the y of the bottom of the table.  *scale* scales the listofer's
    column widths and row height (its ``scale`` parameter); *cell_h* and
    *text_h* are already in drawing units.  *pos_start* is the POS number of
    the first row.
    """
    from civiltools.building import longitudinal_rebar_from_dwg as listofer

    rebars = _schedule_to_listofer_rows(rows, pos_start=pos_start)
    if not rebars:
        return y_top
    drawer = _make_waffle_listofer_class()(doc=msp.doc, block_scale=0.0)
    dias = drawer._used_diameters(rebars)
    _headers, fixed = drawer._longitudinal_table_headers(dias)
    widths = [
        width * scale for width in listofer.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS
    ] + [listofer.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH * scale for _ in dias]
    return drawer._draw_one_longitudinal_table_dxf(
        msp,
        rebars,
        x0,
        y_top,
        widths,
        cell_h,
        text_h,
        dias,
        fixed,
        scale,
        title=title,
    )


def _pairs_bounds(
    pairs: list[tuple[AnchoredBar, LappedBar]],
    unit_scale: float,
) -> tuple[float, float, float, float] | None:
    """Bounds ``(xmin, ymin, xmax, ymax)`` of the drawn bars and hooks."""
    xs: list[float] = []
    ys: list[float] = []
    for anchored, lapped in pairs:
        for bar in lapped.stock_bars:
            for point in bar.polyline:
                xs.append(point[0] / unit_scale)
                ys.append(point[1] / unit_scale)
        for hook in anchored.hooks:
            xs.extend((hook.p0[0] / unit_scale, hook.p1[0] / unit_scale))
            ys.extend((hook.p0[1] / unit_scale, hook.p1[1] / unit_scale))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _write_plans_sheet(
    source_path: str | Path,
    out_path: str | Path,
    layout: WaffleRebarLayout,
    layers: dict[str, list[tuple[AnchoredBar, LappedBar]]],
    centres: list[tuple[float, float]],
    *,
    unit_scale: float,
    bottom_diameter: float,
    top_diameter: float,
    extra_diameter: float,
    link_diameter: float,
    link_circle_diameter: float,
    link_length: float | None = 470.0,
    show_axes: bool,
) -> None:
    """Write the bottom, top and links plans side by side in one DXF.

    The three panels are copies of the original drawing placed left to right
    with a gap between their bounding boxes, so they never overlap; each
    carries its own bars (bottom bars, top + between-rib top bars, link
    circles) with the same layers and colours as the separate plans.  Below
    each plan its listofer table is drawn with the existing listofer drawer
    (:class:`LongitudinalRebarFromDwg`): one row per group of bars with the
    same diameter, shape and length (cut length rounded up to 1 cm), counts
    summed.  The rows come from the stock bars actually drawn (each within
    the stock length; a lapped bar is listed as its stock pieces with the
    hooks of a bar end on its end piece).
    """
    from civiltools.building import longitudinal_rebar_from_dwg as listofer

    doc = ezdxf.readfile(str(source_path))
    msp = doc.modelspace()
    original = list(msp)
    ext = bbox.extents(original)
    if not ext.has_data:
        raise ValueError("The source drawing has no entities to lay out.")
    xmin, ymin = float(ext.extmin.x), float(ext.extmin.y)
    xmax, ymax = float(ext.extmax.x), float(ext.extmax.y)
    width, height = xmax - xmin, ymax - ymin
    size = max(width, height)
    if size <= 0.0:
        raise ValueError("The source drawing has zero width and height.")

    # the table scale: the widest table (top plan: two diameters) takes 45 %
    # of the larger plan dimension; cell and text heights follow from it
    base_table_width = (
        sum(listofer.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS)
        + 2 * listofer.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH
    )
    scale = 0.45 * size / base_table_width
    cell_h = listofer.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
    text_h = listofer.resolve_text_height(
        scale,
        None,
        listofer.DEFAULT_LONGITUDINAL_TABLE_TEXT_FACTOR,
        listofer.DEFAULT_LONGITUDINAL_TABLE_CELL_H,
        0.0,
    )
    # each panel's footprint along x: the source drawing, its own bars and its
    # listofer table (at most 45 % of the larger plan dimension wide), so the
    # panels are spaced by their real extents and never overlap
    table_width = 0.45 * size
    radius_du = 0.5 * link_circle_diameter / unit_scale
    link_xs = [centre[0] / unit_scale for centre in centres]
    link_ys = [centre[1] / unit_scale for centre in centres]
    link_bounds = (
        (
            min(link_xs) - radius_du,
            min(link_ys) - radius_du,
            max(link_xs) + radius_du,
            max(link_ys) + radius_du,
        )
        if link_xs
        else None
    )
    panel_bounds = (
        _pairs_bounds(layers[BOTTOM_LAYER], unit_scale),
        _pairs_bounds(layers[TOP_LAYER] + layers[TOP_EXTRA_LAYER], unit_scale),
        link_bounds,
    )
    footprints: list[tuple[float, float]] = []
    for bounds in panel_bounds:
        lo, hi = xmin, xmax
        if bounds is not None:
            lo, hi = min(lo, bounds[0]), max(hi, bounds[2])
        footprints.append((lo, max(hi, xmin + table_width)))
    gap = 0.06 * size
    offsets: list[float] = []
    cursor = footprints[0][0]
    for lo, hi in footprints:
        offsets.append(cursor - lo)
        cursor += (hi - lo) + gap
    for offset in offsets[1:]:
        for entity in original:
            clone = entity.copy()
            clone.translate(offset, 0.0, 0.0)
            msp.add_entity(clone)

    _import_schedule_blocks(doc)
    for name in (BOTTOM_LAYER, TOP_LAYER, TOP_EXTRA_LAYER, LINK_LAYER, TITLE_LAYER):
        _ensure_layer(doc, name)
    _add_bars(msp, BOTTOM_LAYER, layers[BOTTOM_LAYER], unit_scale, offsets[0])
    _add_bars(msp, TOP_LAYER, layers[TOP_LAYER], unit_scale, offsets[1])
    _add_bars(msp, TOP_EXTRA_LAYER, layers[TOP_EXTRA_LAYER], unit_scale, offsets[1])
    _add_links(msp, centres, link_circle_diameter, unit_scale, offsets[2])
    if show_axes:
        _ensure_layer(doc, AXIS_LAYER)
        _add_axes(msp, layout.axes, unit_scale, offsets[0])
        _add_axes(msp, layout.axes, unit_scale, offsets[1])

    bottom_rows = stock_bar_schedule([(bottom_diameter, layers[BOTTOM_LAYER])])
    top_rows = stock_bar_schedule(
        [
            (top_diameter, layers[TOP_LAYER]),
            (extra_diameter, layers[TOP_EXTRA_LAYER]),
        ]
    )
    link_rows = link_schedule(len(centres), link_diameter, link_length)

    # POS numbers run on through the three tables (bottom, top, links), so
    # every bar group of the sheet has its own POS
    top_start = 1 + len(bottom_rows)
    link_start = top_start + len(top_rows)
    panels = (
        ("BOTTOM BARS PLAN", "BOTTOM BARS LISTOFER", bottom_rows, 1),
        ("TOP BARS PLAN", "TOP BARS LISTOFER", top_rows, top_start),
        ("LINKS (SENJAGHI) PLAN", "LINKS LISTOFER", link_rows, link_start),
    )
    title_h = 2.0 * text_h
    content_ymin, content_ymax = ymin, ymax
    for bounds in panel_bounds:
        if bounds is not None:
            content_ymin = min(content_ymin, bounds[1])
            content_ymax = max(content_ymax, bounds[3])
    title_y = content_ymax + 2.0 * text_h
    table_top = content_ymin - 2.0 * cell_h
    for index, (plan_title, table_title, rows, pos_start) in enumerate(panels):
        x0 = xmin + offsets[index]
        text = msp.add_text(
            plan_title, dxfattribs={"layer": TITLE_LAYER, "height": title_h}
        )
        text.set_placement((x0, title_y))
        _draw_schedule_table(
            msp, rows, x0, table_top, scale, cell_h, text_h, table_title, pos_start
        )

    doc.saveas(str(out_path))


def _end_summary(settings: AnchorageSettings, bars: list[AnchoredBar]) -> str:
    counts = Counter(end.kind for bar in bars for end in bar.ends)
    return (
        f"ld={settings.development_length():.0f} mm, "
        f"ldh={settings.hooked_development_length():.0f} mm, "
        f"tail={settings.hook_tail:.0f} mm | ends: "
        f"straight {counts['straight']}, hook {counts['hook']}"
    )


def _lap_summary(
    settings: AnchorageSettings, laps: LapSettings, lapped: list[LappedBar]
) -> str:
    lap = laps.resolved_lap_length(settings)
    spliced = sum(1 for item in lapped if item.splices)
    stock_bars = [bar for item in lapped for bar in item.stock_bars]
    splice_count = sum(len(item.splices) for item in lapped)
    longest = max((bar.length for bar in stock_bars), default=0.0)
    return (
        f"lap={lap:.0f} mm (class {laps.splice_class}) | spliced bars {spliced}"
        f"/{len(lapped)}, stock bars {len(stock_bars)}, laps {splice_count}, "
        f"longest stock bar {longest:.0f} mm"
    )


def run(
    source_path: str | Path,
    read_options: WaffleReadOptions,
    waffle_options: WaffleOptions,
    out_path: str | Path | None = None,
    *,
    show_axes: bool = False,
    anchorage: AnchorageSettings | None = None,
    laps: LapSettings | None = None,
    extra_count: int = 1,
    extra_diameter: float = 8.0,
    link_spacing: float = 150.0,
    link_diameter: float = 12.0,
    link_circle_diameter: float = 50.0,
    link_length: float | None = 470.0,
    links_out_path: str | Path | None = None,
    bottom_out_path: str | Path | None = None,
    top_out_path: str | Path | None = None,
    plans_out_path: str | Path | None = None,
) -> dict:
    """Read the plan, build the bars, print the summary and optionally draw them."""
    geometry = read_waffle_geometry(source_path, read_options)
    layout = extract_rib_axes(geometry.forms, geometry.beams, waffle_options)
    bar_paths = layout.bar_paths if len(layout.bar_paths) == len(layout.bars) else None

    base = anchorage or AnchorageSettings()
    lap_settings = laps or LapSettings()
    bottom_settings = replace(base, top_bars=False)
    top_settings = replace(base, top_bars=True)
    extra_settings = replace(base, top_bars=True, bar_diameter=extra_diameter)
    anchored = {
        BOTTOM_LAYER: anchor_bar_ends(
            layout.bars, geometry.beam_lines, bottom_settings, geometry.beams, paths=bar_paths
        ),
        TOP_LAYER: anchor_bar_ends(
            layout.bars, geometry.beam_lines, top_settings, geometry.beams, paths=bar_paths
        ),
    }
    layer_settings = {BOTTOM_LAYER: bottom_settings, TOP_LAYER: top_settings}
    layers: dict[str, list[tuple[AnchoredBar, LappedBar]]] = {}
    for layer, bars in anchored.items():
        lapped = cut_bars_with_laps(
            [bar.segment for bar in bars],
            layout.bar_pieces,
            layer_settings[layer],
            lap_settings,
            hook_lengths=[hook_leg_lengths(bar) for bar in bars],
            paths=[bar.path for bar in bars],
        )
        layers[layer] = list(zip(bars, lapped))

    # small top-layer bars between every pair of ribs, with their own diameter
    extra_bars, extra_paths, extra_pieces = extract_between_rib_bars(
        geometry.forms,
        geometry.beams,
        waffle_options,
        count=extra_count,
        rib_width=layout.rib_width,
        with_paths=True,
    )
    anchored_extra = anchor_bar_ends(
        extra_bars, geometry.beam_lines, extra_settings, geometry.beams, paths=extra_paths
    )
    lapped_extra = cut_bars_with_laps(
        [bar.segment for bar in anchored_extra],
        extra_pieces,
        extra_settings,
        lap_settings,
        hook_lengths=[hook_leg_lengths(bar) for bar in anchored_extra],
        paths=[bar.path for bar in anchored_extra],
    )
    layers[TOP_EXTRA_LAYER] = list(zip(anchored_extra, lapped_extra))

    print(f"Forms: {len(geometry.forms)}")
    print(f"Beams: {len(geometry.beams)}")
    if geometry.beams:
        widths = Counter(round(beam.width) for beam in geometry.beams)
        print("  beam widths (mm): " + ", ".join(f"{w} x {c}" for w, c in widths.most_common()))
    print(f"Rib width (mm): {layout.rib_width:.1f}")
    print(f"Rib axes: {len(layout.axes)}")
    bar_lengths = [
        sum(math.dist(a, b) for a, b in zip(path, path[1:]))
        for path in layout.bar_paths
    ] or [bar.length for bar in layout.bars]
    total_m = sum(bar_lengths) / 1000.0
    print(f"Bars: {len(layout.bars)}   total length: {total_m:.1f} m")
    jogged = sum(1 for path in layout.bar_paths if len(path) > 2)
    jogs = sum(len(path) - 3 for path in layout.bar_paths if len(path) > 2)
    print(f"1:{waffle_options.bar_join_slope:g} sloping joins: {jogs} in {jogged} bars")
    lengths = Counter(round(length / 1000.0, 2) for length in bar_lengths)
    print("Bar lengths (m) x count:")
    for length, count in sorted(lengths.items()):
        print(f"  {length:8.2f}  x {count}")

    print(
        f"Anchorage (ACI 318-19, mode={base.mode}, fy={base.fy:g} MPa, "
        f"fc={base.fc:g} MPa, db={base.bar_diameter:g} mm, cover={base.cover:g} mm):"
    )
    print(f"  bottom: {_end_summary(bottom_settings, anchored[BOTTOM_LAYER])}")
    print(f"  top:    {_end_summary(top_settings, anchored[TOP_LAYER])}")
    print(
        f"Laps (stock {lap_settings.stock_length:g} mm, class {lap_settings.splice_class}, "
        f"draw offset {lap_settings.draw_offset:g} mm):"
    )
    for layer in (BOTTOM_LAYER, TOP_LAYER):
        lapped = [item[1] for item in layers[layer]]
        name = "bottom" if layer == BOTTOM_LAYER else "top"
        print(f"  {name + ':':7s} {_lap_summary(layer_settings[layer], lap_settings, lapped)}")

    extra_total_m = sum(bar.length for bar in extra_bars) / 1000.0
    print(
        f"Extra top bars between ribs (db={extra_diameter:g} mm, "
        f"{extra_count} per strip):"
    )
    print(f"  bars {len(extra_bars)}   total length: {extra_total_m:.1f} m")
    print(f"  {_end_summary(extra_settings, anchored_extra)}")
    print(f"  {_lap_summary(extra_settings, lap_settings, lapped_extra)}")

    if link_diameter <= 0:
        raise ValueError("link_diameter must be positive.")
    if link_circle_diameter <= 0:
        raise ValueError("link_circle_diameter must be positive.")
    if link_length is None:
        raise NotImplementedError(
            "auto link length is not implemented yet; pass --link-length <cm>."
        )
    if link_length <= 0:
        raise ValueError("link_length must be positive.")
    rib_pieces = [piece for member_pieces in layout.bar_pieces for piece in member_pieces]
    centres = link_centres(rib_pieces, link_spacing)
    print(
        f"Links (d{link_diameter:g} @ {link_spacing:g} mm, "
        f"circle d={link_circle_diameter:g} mm, length {link_length / 10.0:g} cm): "
        f"{len(centres)} links"
    )

    if out_path is not None:
        _write_output(source_path, out_path, layout, layers, geometry.unit_scale, show_axes)
        print(
            f"Output drawing: {out_path}  "
            f"(bars on layers {BOTTOM_LAYER}, {TOP_LAYER}, {TOP_EXTRA_LAYER})"
        )
    if out_path is not None and bottom_out_path is not None:
        # separate bottom plan: only the bottom bars over the original drawing
        _write_output(
            source_path,
            bottom_out_path,
            layout,
            {BOTTOM_LAYER: layers[BOTTOM_LAYER]},
            geometry.unit_scale,
            False,
        )
        print(f"Output bottom plan: {bottom_out_path}  (bars on layer {BOTTOM_LAYER})")
    if out_path is not None and top_out_path is not None:
        # separate top plan: the top bars and the between-rib top bars
        _write_output(
            source_path,
            top_out_path,
            layout,
            {TOP_LAYER: layers[TOP_LAYER], TOP_EXTRA_LAYER: layers[TOP_EXTRA_LAYER]},
            geometry.unit_scale,
            False,
        )
        print(
            f"Output top plan: {top_out_path}  "
            f"(bars on layers {TOP_LAYER}, {TOP_EXTRA_LAYER})"
        )
    if out_path is not None and links_out_path is not None:
        _write_links_output(
            source_path, links_out_path, centres, link_circle_diameter, geometry.unit_scale
        )
        print(f"Output links drawing: {links_out_path}  (links on layer {LINK_LAYER})")
    if out_path is not None and plans_out_path is not None:
        _write_plans_sheet(
            source_path,
            plans_out_path,
            layout,
            layers,
            centres,
            unit_scale=geometry.unit_scale,
            bottom_diameter=bottom_settings.bar_diameter,
            top_diameter=top_settings.bar_diameter,
            extra_diameter=extra_settings.bar_diameter,
            link_diameter=link_diameter,
            link_circle_diameter=link_circle_diameter,
            link_length=link_length,
            show_axes=show_axes,
        )
        print(
            f"Output plans sheet: {plans_out_path}  (bottom, top and links plans "
            "side by side with listofer tables)"
        )
    return {
        "forms": len(geometry.forms),
        "beams": len(geometry.beams),
        "rib_width": layout.rib_width,
        "axes": layout.axes,
        "bars": layout.bars,
        "bottom_bars": anchored[BOTTOM_LAYER],
        "top_bars": anchored[TOP_LAYER],
        "bottom_laps": [item[1] for item in layers[BOTTOM_LAYER]],
        "top_laps": [item[1] for item in layers[TOP_LAYER]],
        "top_extra_bars": anchored_extra,
        "top_extra_lines": extra_bars,
        "top_extra_laps": lapped_extra,
        "link_centres": centres,
        "link_spacing": link_spacing,
        "link_diameter": link_diameter,
        "link_length": link_length,
    }


def _parse_bar_join_tolerance(value: str) -> float | str:
    """Parse ``--bar-join-tolerance``: a length in mm, or ``auto`` (returns it)."""
    text = str(value).strip()
    if text.lower() == "auto":
        return "auto"
    try:
        return float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid bar join tolerance {value!r}: give millimetres (e.g. 30) or 'auto'"
        ) from exc


def _parse_link_length_cm(value: str) -> float | None:
    """Parse ``--link-length``: a length in cm, or ``auto`` (returns ``None``).

    ``auto`` is accepted as an option but not implemented yet: ``run`` raises
    a clear error when it is selected.
    """
    text = str(value).strip()
    if text.lower() == "auto":
        return None
    try:
        return float(text) * 10.0
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid link length {value!r}: give centimetres (e.g. 47) or 'auto'"
        ) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build waffle-slab rebar lines (stages 1-8) from a DXF plan."
    )
    parser.add_argument("dxf", help="Path to the DXF plan")
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="List layers and candidate form blocks, then exit",
    )
    parser.add_argument("--unit", choices=("m", "cm", "mm"), default="m", help="Drawing unit")
    parser.add_argument("--form-layer", help="Layer of the form outline polyline")
    parser.add_argument("--form-color", type=int, help="AutoCAD colour index of the form outline")
    parser.add_argument("--form-block", help="Block name (fnmatch wildcards) holding the outline")
    parser.add_argument(
        "--beam-layer",
        action="extend",
        nargs="+",
        default=[],
        metavar="LAYER",
        help="Beam layer(s): several names after the option (--beam-layer 3 BEAM), "
        "comma-separated (--beam-layer 3,BEAM) or the option repeated",
    )
    parser.add_argument("--beam-color", type=int, help="AutoCAD colour index of the beam entities")
    parser.add_argument(
        "--beam-mode",
        choices=("faces", "centerline"),
        default="faces",
        help="faces = pairs of parallel face lines; centerline = single lines + --beam-width",
    )
    parser.add_argument("--beam-width", type=float, help="Beam width in mm (centerline mode)")
    parser.add_argument("--rib-width", type=float, help="Rib width in mm (inferred when omitted)")
    parser.add_argument("--angle-tolerance", type=float, default=1.0, help="Degrees")
    parser.add_argument("--line-tolerance", type=float, default=20.0, help="mm")
    parser.add_argument(
        "--bar-join-tolerance",
        type=_parse_bar_join_tolerance,
        default="auto",
        metavar="MM|auto",
        help="Lateral tolerance in mm for two bar ends to count as the same bar line, "
        "or 'auto' (default): 30 mm, plus joining ends shifted sideways by more than "
        "that with a 1:N slope (--bar-join-slope, default 1:6) when the gap between "
        "them is at least N times the shift",
    )
    parser.add_argument(
        "--bar-join-gap",
        type=float,
        default=1000.0,
        help="Longest end-to-end gap in mm bridged between two aligned bar ends",
    )
    parser.add_argument(
        "--bar-join-slope",
        type=float,
        default=6.0,
        metavar="N",
        help="Steepest slope 1:N of the automatic sloping join: the gap between two "
        "shifted facing ends must be at least N times their lateral shift "
        "(default 6 = 1:6; e.g. 4 allows a 1:4 join such as staggered panels "
        "across a beam)",
    )
    parser.add_argument("--fy", type=float, default=400.0, help="Yield strength, MPa")
    parser.add_argument("--fc", type=float, default=30.0, help="Concrete strength, MPa")
    parser.add_argument(
        "--bar-diameter", type=float, default=14.0, help="Bar diameter, mm (default 14)"
    )
    parser.add_argument(
        "--cover",
        type=float,
        default=40.0,
        help="Cover inside a beam (bend at the far face minus cover) and distance kept "
        "before a slab edge or opening line at a hook bend, mm",
    )
    parser.add_argument(
        "--anchor-mode",
        choices=("auto", "hook-all"),
        default="auto",
        help="auto = extend ld straight, hook when a beam-layer line is met within ld; "
        "hook-all = hook every bar end (ld straight then 12db when nothing is in the way)",
    )
    parser.add_argument(
        "--top-extra-count",
        type=int,
        default=1,
        help="Small top-layer bars placed between each pair of ribs (default 1; 0 = none)",
    )
    parser.add_argument(
        "--top-extra-diameter",
        type=float,
        default=8.0,
        help="Diameter of the between-rib top bars, mm (default 8)",
    )
    parser.add_argument(
        "--link-spacing",
        type=float,
        default=150.0,
        help="Spacing of the rib links (سنجاقی) along the ribs, mm (default 150)",
    )
    parser.add_argument(
        "--link-diameter",
        type=float,
        default=12.0,
        help="Bar diameter of the rib links, mm (default 12)",
    )
    parser.add_argument(
        "--link-circle-diameter",
        type=float,
        default=50.0,
        help="Diameter of the circle drawn for a link in the links plan, mm (default 50)",
    )
    parser.add_argument(
        "--link-length",
        type=_parse_link_length_cm,
        default=470.0,
        metavar="CM|auto",
        help="Length of one rib link (سنجاقی) bar, cm, or 'auto' "
        "(not implemented yet) (default 47)",
    )
    parser.add_argument(
        "--stock-length", type=float, default=12000.0, help="Stock bar length, mm"
    )
    parser.add_argument(
        "--lap-class", choices=("A", "B"), default="B", help="ACI tension lap splice class"
    )
    parser.add_argument(
        "--lap-length",
        type=float,
        help="Manual lap length in mm (default: the ACI 318-19 lap of each layer)",
    )
    parser.add_argument(
        "--lap-position-offset",
        type=float,
        default=0.0,
        help="Manual shift of every automatic splice centre along the bar, mm",
    )
    parser.add_argument(
        "--lap-draw-offset",
        type=float,
        default=50.0,
        help="Perpendicular offset (mm) at which the lapped bar is drawn over a lap",
    )
    parser.add_argument("--out", help="Output DXF (default: <plan>_waffle_rebar.dxf)")
    parser.add_argument(
        "--links-out", help="Links plan DXF (default: <plan>_waffle_links.dxf)"
    )
    parser.add_argument(
        "--bottom-out",
        help="Separate bottom-bar plan DXF (default: <plan>_waffle_bottom.dxf)",
    )
    parser.add_argument(
        "--top-out",
        help="Separate top-bar plan DXF (default: <plan>_waffle_top.dxf)",
    )
    parser.add_argument(
        "--plans-out",
        help="Single DXF holding the bottom, top and links plans side by side, "
        "each with its listofer table below it (default: <plan>_waffle_plans.dxf)",
    )
    parser.add_argument("--show-axes", action="store_true", help="Also draw rib axes")
    parser.add_argument(
        "--no-draw", action="store_true", help="Do not write the output drawings"
    )
    return parser


def _split_layer_names(values: list[str]) -> tuple[str, ...]:
    """Split ``--beam-layer`` values on commas; keep order and drop duplicates."""
    names: list[str] = []
    for value in values:
        for part in str(value).split(","):
            name = part.strip()
            if name and name not in names:
                names.append(name)
    return tuple(names)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.inspect:
        inspect_dxf(args.dxf)
        return 0
    read_options = WaffleReadOptions(
        unit=args.unit,
        form_layer=args.form_layer,
        form_color=args.form_color,
        form_block=args.form_block,
        beam_layers=_split_layer_names(args.beam_layer),
        beam_color=args.beam_color,
        beam_mode=args.beam_mode,
        beam_width=args.beam_width,
        angle_tolerance_deg=args.angle_tolerance,
        line_tolerance=args.line_tolerance,
    )
    waffle_options = WaffleOptions(
        rib_width=args.rib_width,
        angle_tolerance_deg=args.angle_tolerance,
        line_tolerance=args.line_tolerance,
        bar_join_tolerance=args.bar_join_tolerance,
        bar_join_gap=args.bar_join_gap,
        bar_join_slope=args.bar_join_slope,
    )
    source = Path(args.dxf)
    out_path: Path | None = None
    links_out_path: Path | None = None
    bottom_out_path: Path | None = None
    top_out_path: Path | None = None
    plans_out_path: Path | None = None
    if not args.no_draw:
        out_path = (
            Path(args.out)
            if args.out
            else source.with_name(source.stem + "_waffle_rebar.dxf")
        )
        links_out_path = (
            Path(args.links_out)
            if args.links_out
            else source.with_name(source.stem + "_waffle_links.dxf")
        )
        bottom_out_path = (
            Path(args.bottom_out)
            if args.bottom_out
            else source.with_name(source.stem + "_waffle_bottom.dxf")
        )
        top_out_path = (
            Path(args.top_out)
            if args.top_out
            else source.with_name(source.stem + "_waffle_top.dxf")
        )
        plans_out_path = (
            Path(args.plans_out)
            if args.plans_out
            else source.with_name(source.stem + "_waffle_plans.dxf")
        )
    anchorage = AnchorageSettings(
        fy=args.fy,
        fc=args.fc,
        bar_diameter=args.bar_diameter,
        cover=args.cover,
        mode=args.anchor_mode.replace("-", "_"),
    )
    laps = LapSettings(
        stock_length=args.stock_length,
        splice_class=args.lap_class,
        lap_length=args.lap_length,
        position_offset=args.lap_position_offset,
        draw_offset=args.lap_draw_offset,
    )
    try:
        run(
            source,
            read_options,
            waffle_options,
            out_path,
            show_axes=args.show_axes,
            anchorage=anchorage,
            laps=laps,
            extra_count=args.top_extra_count,
            extra_diameter=args.top_extra_diameter,
            link_spacing=args.link_spacing,
            link_diameter=args.link_diameter,
            link_circle_diameter=args.link_circle_diameter,
            link_length=args.link_length,
            links_out_path=links_out_path,
            bottom_out_path=bottom_out_path,
            top_out_path=top_out_path,
            plans_out_path=plans_out_path,
        )
    except Exception as exc:
        print(f"error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

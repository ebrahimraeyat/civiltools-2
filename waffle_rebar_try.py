"""Try the waffle-slab rebar skeleton (stages 1-4) on a DXF plan.

Usage, from the repository root::

    python waffle_rebar_try.py plan.dxf --unit m --form-layer 3 --form-color 1 \\
        --beam-layer 3 --beam-color 3

What it does:

* reads the waffle forms (array blocks ``*U...``, MINSERT, direct polylines)
  and the beam faces from the DXF using the selectors you pass;
* builds the rib centre-line grid, cuts it at the beam bands
  (:mod:`civiltools.core.waffle_rebar`) and joins the aligned bar pieces
  into continuous bars (lateral tolerance 30 mm, gap limit 1 m);
* prints a summary (forms, beams, rib width, axes, bars, length histogram);
* writes ``<plan>_waffle_rebar.dxf`` next to the input, with the bars drawn as
  yellow lines on layer ``WAFFLE_BARS`` over the original plan (open it in
  AutoCAD to check the result).  Pass ``--out`` to choose another file or
  ``--no-draw`` to skip the output drawing.

Not sure which layer / colour to pass?  Run ``--inspect`` first: it lists the
model-space layers with their entity counts and the blocks that contain closed
four-corner polylines (the candidate form blocks).
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_SRC = _ROOT / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import ezdxf  # noqa: E402

from civiltools.core.waffle_rebar import (  # noqa: E402
    WaffleOptions,
    WaffleRebarLayout,
    extract_rib_axes,
)
from civiltools.dxf.waffle_reader import (  # noqa: E402
    WaffleReadOptions,
    read_waffle_geometry,
)

BAR_LAYER = "WAFFLE_BARS"
AXIS_LAYER = "WAFFLE_AXES"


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


def _write_output(
    source_path: str | Path,
    out_path: str | Path,
    layout: WaffleRebarLayout,
    unit_scale: float,
    show_axes: bool,
) -> None:
    doc = ezdxf.readfile(str(source_path))
    msp = doc.modelspace()
    for name, color in ((BAR_LAYER, 2), (AXIS_LAYER, 8)):
        if not doc.layers.has_entry(name):
            doc.layers.add(name, color=color)
    for bar in layout.bars:
        msp.add_line(
            (bar.p0[0] / unit_scale, bar.p0[1] / unit_scale),
            (bar.p1[0] / unit_scale, bar.p1[1] / unit_scale),
            dxfattribs={"layer": BAR_LAYER},
        )
    if show_axes:
        for axis in layout.axes:
            msp.add_line(
                (axis.p0[0] / unit_scale, axis.p0[1] / unit_scale),
                (axis.p1[0] / unit_scale, axis.p1[1] / unit_scale),
                dxfattribs={"layer": AXIS_LAYER},
            )
    doc.saveas(str(out_path))


def run(
    source_path: str | Path,
    read_options: WaffleReadOptions,
    waffle_options: WaffleOptions,
    out_path: str | Path | None = None,
    *,
    show_axes: bool = False,
) -> dict:
    """Read the plan, build the bars, print the summary and optionally draw them."""
    geometry = read_waffle_geometry(source_path, read_options)
    layout = extract_rib_axes(geometry.forms, geometry.beams, waffle_options)

    print(f"Forms: {len(geometry.forms)}")
    print(f"Beams: {len(geometry.beams)}")
    if geometry.beams:
        widths = Counter(round(beam.width) for beam in geometry.beams)
        print("  beam widths (mm): " + ", ".join(f"{w} x {c}" for w, c in widths.most_common()))
    print(f"Rib width (mm): {layout.rib_width:.1f}")
    print(f"Rib axes: {len(layout.axes)}")
    total_m = sum(bar.length for bar in layout.bars) / 1000.0
    print(f"Bars: {len(layout.bars)}   total length: {total_m:.1f} m")
    lengths = Counter(round(bar.length / 1000.0, 2) for bar in layout.bars)
    print("Bar lengths (m) x count:")
    for length, count in sorted(lengths.items()):
        print(f"  {length:8.2f}  x {count}")

    if out_path is not None:
        _write_output(source_path, out_path, layout, geometry.unit_scale, show_axes)
        print(f"Output drawing: {out_path}  (bars on layer {BAR_LAYER})")
    return {
        "forms": len(geometry.forms),
        "beams": len(geometry.beams),
        "rib_width": layout.rib_width,
        "axes": layout.axes,
        "bars": layout.bars,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build waffle-slab rebar lines (stages 1-4) from a DXF plan."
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
        action="append",
        default=[],
        help="Beam layer (repeat the option for several layers)",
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
        type=float,
        default=30.0,
        help="Lateral tolerance in mm for two bar ends to count as the same bar line",
    )
    parser.add_argument(
        "--bar-join-gap",
        type=float,
        default=1000.0,
        help="Longest end-to-end gap in mm bridged between two aligned bar ends",
    )
    parser.add_argument("--out", help="Output DXF (default: <plan>_waffle_rebar.dxf)")
    parser.add_argument("--show-axes", action="store_true", help="Also draw rib axes")
    parser.add_argument("--no-draw", action="store_true", help="Do not write an output DXF")
    return parser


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
        beam_layers=tuple(args.beam_layer),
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
    )
    source = Path(args.dxf)
    out_path: Path | None = None
    if not args.no_draw:
        out_path = (
            Path(args.out)
            if args.out
            else source.with_name(source.stem + "_waffle_rebar.dxf")
        )
    try:
        run(source, read_options, waffle_options, out_path, show_axes=args.show_axes)
    except Exception as exc:
        print(f"error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

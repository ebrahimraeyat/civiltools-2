"""Find drawing mistakes in the open AutoCAD drawing, one checker per rebar type.

The listofer reads annotation blocks (``DES1``/``DES2``/``Des3``/``n``) and
trusts them.  This module reads what the drawing actually shows - the drawn
rebar shapes, the dimension lines that measure them - and reports where the two
disagree.  A row that passes here is a row the listofer can use as it is.

The rules are pure and live in :mod:`civiltools.building.listofer_checks`;
this module only collects the geometry through COM:

* a U-shaped bar (``TU``) is drawn as a bracket mark on a ``U TOP``/``U BOT``
  layer, so the mark and the annotation block are paired by position;
* a closed stirrup (``TO135,85``) is drawn on the ``KHAMOT`` layer as a
  bundle of short parallel strokes whose length is the first leg (``135``),
  so the strokes are clustered into one mark before pairing;
* the dimension that crosses that mark gives the length the bars span, and
  ``count = dimension / spacing + 1`` is what the drawing implies;
* the drawn mark's path length, times the drawing factor, is the bar length to
  compare with ``L=`` (for a stirrup, ``L=`` is checked against the closed
  perimeter ``2 * (a + b)`` and the strokes against the first leg).
"""

from __future__ import annotations

import math
from typing import Any

from civiltools.building import listofer_checks, listofer_summary
from civiltools.building import longitudinal_rebar_from_dwg as _base
from civiltools.building.longitudinal_rebar_sheet_listofer import (
    RED,
    WARNING_LAYER,
    YELLOW,
    LongitudinalRebarExtractor,
)
from civiltools.building.rebar_block_parsing import (
    model_to_cm_factor,
    parse_length,
    parse_shape,
)

U_SHAPE = listofer_checks.U_SHAPE
TO_SHAPE = listofer_checks.TO_SHAPE
SEVERITY_ERROR = listofer_checks.SEVERITY_ERROR
Mark = listofer_checks.Mark
RebarIssue = listofer_checks.RebarIssue
StirrupRow = listofer_checks.StirrupRow
UBarRow = listofer_checks.UBarRow

#: ``IntersectWith`` option: do not extend either entity.
ACAD_EXTEND_NONE = 0

#: Layers that carry the drawn U-shaped bar marks ("U TOP & BOT X" / "... Y").
U_MARK_LAYERS = ("U TOP", "U BOT")
#: Layer that carries the drawn closed-stirrup marks (a bundle of short
#: parallel strokes, one per stirrup group).
TO_MARK_LAYERS = ("KHAMOT",)

#: A mark's annotation block sits on the same row (drawing units).
ROW_TOL = 4.0
#: A dimension belongs to a block only when its text is this close (units).
#: Annotation blocks sit about 4 units apart, so 5 still keeps a dimension
#: from reaching the next foundation along.
DIM_TEXT_TOL = 5.0


class RebarDrawingChecker(LongitudinalRebarExtractor):
    """Scan the open drawing and check it, one rebar type at a time."""

    row_tol = ROW_TOL
    dim_text_tol = DIM_TEXT_TOL
    u_mark_layers = U_MARK_LAYERS
    to_mark_layers = TO_MARK_LAYERS

    def __init__(
        self,
        doc: Any = None,
        unit: str = "cm",
        drawing_scale: float = 100.0,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("block_scale", 0.0)
        super().__init__(doc=doc, unit=unit, drawing_scale=drawing_scale, **kwargs)
        # Drawn model units -> real centimetres.
        self.factor = model_to_cm_factor(unit, drawing_scale)
        self._dims: list[dict[str, Any]] = []
        self.issues: list[RebarIssue] = []

    # ------------------------------------------------------------ scanning
    def scan_document(self) -> None:
        """Scan the drawing, then cache the linear dimensions once."""
        super().scan_document()
        self._cache_dimensions()

    def _cache_dimensions(self) -> None:
        """Read every dimension's length and text position once.

        ``IntersectWith`` is a COM call per candidate, so the dimensions are
        pre-filtered by their text position instead of being tested one by one.
        """
        self._dims = []
        for obj in self.dim_refs:
            try:
                measurement = float(obj.Measurement)
                rotation = math.degrees(float(obj.Rotation))
                tp = obj.TextPosition
                text_xy = (float(tp[0]), float(tp[1]))
            except Exception:
                continue
            direction = self._dim_direction(obj, rotation)
            try:
                mn, mx = obj.GetBoundingBox()
                bbox = (float(mn[0]), float(mn[1]), float(mx[0]), float(mx[1]))
            except Exception:
                bbox = None
            self._dims.append(
                {"object": obj, "measurement": measurement,
                 "rotation": rotation, "direction": direction,
                 "bbox": bbox, "text_xy": text_xy})

    @staticmethod
    def _dim_direction(obj: Any, rotation: float) -> float:
        """Angle of the dimension line: 0 for a horizontal dim, 90 for vertical.

        ``Rotation`` is not reliable on these drawings (it reads 0 for vertical
        dimensions too), so the bounding box decides: the box's long side runs
        along the dimension line.
        """
        try:
            mn, mx = obj.GetBoundingBox()
            width, height = float(mx[0]) - float(mn[0]), float(mx[1]) - float(mn[1])
        except Exception:
            return 90.0 if abs(rotation - 90.0) <= 5.0 else 0.0
        if width == 0.0 and height == 0.0:
            return 90.0 if abs(rotation - 90.0) <= 5.0 else 0.0
        return 0.0 if width >= height else 90.0

    # --------------------------------------------------------------- marks
    def _is_u_mark(self, layer: str) -> bool:
        upper = str(layer or "").upper()
        return any(upper.startswith(prefix) for prefix in self.u_mark_layers)

    def u_marks(self) -> list[tuple[Mark, Any]]:
        """The drawn U-shaped bar marks with their COM objects."""
        marks: list[tuple[Mark, Any]] = []
        for obj, oname, layer in self.curve_refs:
            if not self._is_u_mark(layer):
                continue
            data = self._curve_data(obj, oname, layer)
            if not data:
                continue
            x0, y0, x1, y1 = data["bbox"]
            marks.append(
                (Mark(cx=(x0 + x1) / 2.0, cy=(y0 + y1) / 2.0,
                      length_cm=data["length"] * self.factor,
                      layer=layer, bbox=data["bbox"]),
                 obj)
            )
        return marks

    def _is_to_mark(self, layer: str) -> bool:
        upper = str(layer or "").upper()
        return any(upper.startswith(prefix) for prefix in self.to_mark_layers)

    def to_marks(self) -> list[tuple[Mark, list[Any]]]:
        """The drawn closed-stirrup marks, one per bundle of parallel strokes.

        A stirrup (``TO135,85``) is drawn on the ``KHAMOT`` layer as a bundle
        of short parallel strokes: the strokes of one stirrup share their
        length and their span along the stroke, and sit a few centimetres
        apart.  They are clustered back into one :class:`Mark` whose bounding
        box covers the bundle and whose ``length_cm`` is the strokes' length
        (the first leg of ``Des3``).
        """
        segments: list[dict[str, Any]] = []
        for obj, oname, layer in self.curve_refs:
            if not self._is_to_mark(layer):
                continue
            data = self._curve_data(obj, oname, layer)
            if not data or data["length"] <= 0.0:
                continue
            segments.append({"obj": obj, "data": data, "layer": layer})

        groups = self._cluster_strokes(segments)
        marks: list[tuple[Mark, list[Any]]] = []
        for group in groups:
            boxes = [seg["data"]["bbox"] for seg in group]
            bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes))
            length_model = sum(seg["data"]["length"] for seg in group) / len(group)
            marks.append(
                (Mark(cx=(bbox[0] + bbox[2]) / 2.0,
                      cy=(bbox[1] + bbox[3]) / 2.0,
                      length_cm=length_model * self.factor,
                      layer=group[0]["layer"], bbox=bbox),
                 [seg["obj"] for seg in group])
            )
        return marks

    @staticmethod
    def _cluster_strokes(segments: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """Group the KHAMOT strokes that belong to one stirrup (see rules)."""
        index_groups = listofer_checks.cluster_strokes(
            [(seg["data"]["bbox"], float(seg["data"]["length"])) for seg in segments]
        )
        return [[segments[i] for i in group] for group in index_groups]

    # -------------------------------------------------------------- blocks
    def _shape_blocks(self, codes: set[str] | tuple[str, ...]) -> list[dict[str, Any]]:
        """Annotation blocks whose ``Des3`` shape code is one of *codes*."""
        blocks: list[dict[str, Any]] = []
        for items in self.block_index.values():
            for item in items:
                attrs = item.get("attrs") or {}
                code, params = parse_shape(attrs.get("DES3", ""))
                if code not in codes:
                    continue
                ip = item.get("ip") or (0.0, 0.0)
                length = parse_length(attrs.get("DES2"))
                blocks.append(
                    {
                        "pos": str(attrs.get("PO", "") or ""),
                        "x": float(ip[0]),
                        "y": float(ip[1]),
                        "count": _base._parse_int_attr(attrs.get("N")),
                        "designation": listofer_checks.parse_bar_designation(
                            attrs.get("DES1", "")),
                        "des1": str(attrs.get("DES1", "") or ""),
                        "des2": str(attrs.get("DES2", "") or ""),
                        "des3": str(attrs.get("DES3", "") or ""),
                        "params": list(params),
                        "length_cm": length[0] if length else None,
                        "shape_code": code,
                        "id": item.get("id"),
                    }
                )
        return blocks

    def u_blocks(self) -> list[dict[str, Any]]:
        """Annotation blocks whose ``Des3`` is a U shape."""
        return self._shape_blocks((U_SHAPE,))

    def to_blocks(self) -> list[dict[str, Any]]:
        """Annotation blocks whose ``Des3`` is a closed stirrup (``TOa,b``)."""
        return self._shape_blocks((TO_SHAPE,))

    # ---------------------------------------------------------- dimensions
    @staticmethod
    def _row_direction(mark: Mark) -> float:
        """Direction of the dimension that measures the mark's row.

        The mark is the U bar itself, drawn across the row (a vertical bracket
        for a horizontal row), so the row runs perpendicular to its long side.
        A vertical mark therefore means a horizontal (0) dimension.
        """
        box = mark.bbox
        if not box:
            return 0.0
        width, height = box[2] - box[0], box[3] - box[1]
        return 0.0 if height >= width else 90.0

    def _measures_the_row(self, dim: dict[str, Any], mark: Mark) -> bool:
        """A row's dimension runs along the row, so its direction must match."""
        rotation = float(dim.get("direction", dim.get("rotation") or 0.0))
        delta = (rotation - self._row_direction(mark) + 90.0) % 180.0 - 90.0
        return abs(delta) <= 5.0

    def dimension_for(self, mark: Mark, mark_obj: Any,
                      block_xy: tuple[float, float] | None,
                      expected_cm: float | None = None,
                      ) -> float | None:
        """Length of the dimension that measures the bar row of *mark_obj*.

        A row's dimension line runs along the row and its measured span
        contains the mark.  Several dimensions can satisfy that (the row's own,
        a sub-dimension of one part such as the U's leg, a dimension spanning
        several rows), so when the expected row span is known
        (``(n - 1) * spacing``) the closest one wins; otherwise the one whose
        text sits by the annotation block.
        """
        candidates = [
            dim for dim in self._dims
            if self._dim_spans_mark(dim, mark, dim["direction"])
            and self._dim_near_mark(dim, mark, dim["direction"])
        ]
        if not candidates:
            # No dimension lines up with the mark's span: keep the ones whose
            # direction matches the row and that sit by the block.
            candidates = [
                dim for dim in self._dims
                if self._measures_the_row(dim, mark)
                and (block_xy is None
                     or math.dist(dim["text_xy"], block_xy) <= self.dim_text_tol)
            ]
        if not candidates:
            # Nothing lines up by span: fall back to whatever really crosses.
            candidates = self._crossers(
                mark_obj, [d for d in self._dims if d["object"]])
        if not candidates:
            return None
        if expected_cm:
            # ``Measurement`` already carries the dimension style's factor, so
            # it is in the same cm as ``L=`` and the bar spacing.
            best = min(candidates,
                       key=lambda d: (abs(d["measurement"] - expected_cm),
                                      self._text_distance(d, block_xy)))
        elif block_xy is not None:
            best = min(candidates, key=lambda d: self._text_distance(d, block_xy))
        else:
            best = max(candidates, key=lambda d: d["measurement"])
        return float(best["measurement"])

    @staticmethod
    def _text_distance(dim: dict[str, Any],
                       block_xy: tuple[float, float] | None) -> float:
        if block_xy is None:
            return 0.0
        return math.dist(dim["text_xy"], block_xy)

    @staticmethod
    def _dim_spans_mark(dim: dict[str, Any], mark: Mark, direction: float,
                        tol: float = 0.25) -> bool:
        """Is the mark inside the dimension's measured span?

        The span runs between the two outermost bars, and a mark may be drawn
        just outside it, hence the quarter-unit (25 cm at 1:100) slack.
        """
        box = dim.get("bbox")
        if not box:
            return True
        if abs(direction - 90.0) <= 5.0:
            return box[1] - tol <= mark.cy <= box[3] + tol
        return box[0] - tol <= mark.cx <= box[2] + tol

    @staticmethod
    def _dim_near_mark(dim: dict[str, Any], mark: Mark, direction: float,
                       tol: float = 2.5) -> bool:
        """Is the dimension line alongside the mark, not at a neighbour?

        The dimension line is drawn a little outside the bars, so the check is
        a gap, not an overlap.  ``2.5`` units (2.5 m at 1:100) still keeps two
        foundations apart.
        """
        box = dim.get("bbox")
        if not box or not mark.bbox:
            return True
        x0, y0, x1, y1 = mark.bbox
        if abs(direction - 90.0) <= 5.0:
            gap = max(box[0] - x1, x0 - box[2], 0.0)
        else:
            gap = max(box[1] - y1, y0 - box[3], 0.0)
        return gap <= tol

    @staticmethod
    def _crossers(mark_obj: Any, dims: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Dimensions that really intersect the mark.

        *mark_obj* is one COM object (a U mark) or a list of them (the strokes
        of one stirrup); intersecting any of them counts.
        """
        objs = list(mark_obj) if isinstance(mark_obj, (list, tuple)) else [mark_obj]
        crossers = []
        for dim in dims:
            for obj in objs:
                try:
                    points = obj.IntersectWith(dim["object"], ACAD_EXTEND_NONE)
                except Exception:
                    continue
                if points:
                    crossers.append(dim)
                    break
        return crossers

    # ----------------------------------------------------------------- rows
    def _row(self, block: dict[str, Any] | None, mark: Mark | None,
             dim_cm: float | None) -> UBarRow:
        design = block["designation"] if block else None
        return UBarRow(
            pos=str(block["pos"]) if block else "",
            count=block["count"] if block else None,
            stated_count=design.total_count if design else None,
            diameter=design.diameter if design else None,
            spacing_cm=design.spacing if design else None,
            length_cm=block["length_cm"] if block else None,
            drawn_cm=mark.length_cm if mark else None,
            dim_cm=dim_cm,
            shape_code=(block["shape_code"] if block else U_SHAPE),
            block_xy=(block["x"], block["y"]) if block else None,
            shape_text=(block["des3"] if block else ""),
            block_id=(block.get("id") if block else None),
            repeat=(design.repeat if design else 1),
        )

    def u_rows(self) -> list[UBarRow]:
        """Every U-shaped bar group: its annotation block and its drawn mark."""
        marks = self.u_marks()
        blocks = self.u_blocks()
        pairs = listofer_checks.pair_marks_with_blocks(
            [mark for mark, _obj in marks],
            [(block["x"], block["y"]) for block in blocks],
            row_tol=self.row_tol,
        )
        rows: list[UBarRow] = []
        used_blocks: set[int] = set()
        for mi, bi in pairs:
            mark, mark_obj = marks[mi]
            block = blocks[bi] if bi is not None else None
            if bi is not None:
                used_blocks.add(bi)
            block_xy = (block["x"], block["y"]) if block else None
            expected_cm = None
            designation = block.get("designation") if block else None
            if designation and designation.count and designation.spacing:
                expected_cm = (designation.count - 1) * designation.spacing
            dim_cm = self.dimension_for(mark, mark_obj, block_xy, expected_cm)
            rows.append(self._row(block, mark, dim_cm))

        # An annotation without a drawn mark is a finding of its own.
        for bi, block in enumerate(blocks):
            if bi in used_blocks:
                continue
            rows.append(self._row(block, None, None))
        return rows

    def _to_row(self, block: dict[str, Any] | None, mark: Mark | None,
                dim_cm: float | None) -> StirrupRow:
        design = block["designation"] if block else None
        return StirrupRow(
            pos=str(block["pos"]) if block else "",
            count=block["count"] if block else None,
            stated_count=design.total_count if design else None,
            diameter=design.diameter if design else None,
            spacing_cm=design.spacing if design else None,
            length_cm=block["length_cm"] if block else None,
            drawn_cm=mark.length_cm if mark else None,
            legs_cm=tuple(block.get("params") or ()) if block else (),
            dim_cm=dim_cm,
            shape_code=(block["shape_code"] if block else TO_SHAPE),
            block_xy=(block["x"], block["y"]) if block else None,
            shape_text=(block["des3"] if block else ""),
            block_id=(block.get("id") if block else None),
            repeat=(design.repeat if design else 1),
        )

    def to_rows(self) -> list[StirrupRow]:
        """Every closed-stirrup group: its annotation block and its drawn mark."""
        marks = self.to_marks()
        blocks = self.to_blocks()
        pairs = listofer_checks.pair_marks_with_blocks(
            [mark for mark, _objs in marks],
            [(block["x"], block["y"]) for block in blocks],
            row_tol=self.row_tol,
        )
        rows: list[StirrupRow] = []
        used_blocks: set[int] = set()
        for mi, bi in pairs:
            mark, mark_objs = marks[mi]
            block = blocks[bi] if bi is not None else None
            if bi is not None:
                used_blocks.add(bi)
            block_xy = (block["x"], block["y"]) if block else None
            expected_cm = None
            designation = block.get("designation") if block else None
            if designation and designation.count and designation.spacing:
                expected_cm = (designation.count - 1) * designation.spacing
            dim_cm = self.dimension_for(mark, mark_objs, block_xy, expected_cm)
            rows.append(self._to_row(block, mark, dim_cm))

        for bi, block in enumerate(blocks):
            if bi in used_blocks:
                continue
            rows.append(self._to_row(block, None, None))
        return rows

    # --------------------------------------------------------------- checks
    def check_u(self) -> list[RebarIssue]:
        """The U-shaped bar check (``TU``)."""
        return listofer_checks.check_u_shapes(self.u_rows())

    def check_to(self) -> list[RebarIssue]:
        """The closed-stirrup check (``TO``)."""
        return listofer_checks.check_to_stirrups(self.to_rows())

    def check(self) -> list[RebarIssue]:
        """Every checker this module knows; more types are added here."""
        self.issues = self.check_u() + self.check_to()
        return self.issues

    def pos_summary_items(
        self,
        rows: list[UBarRow],
        to_rows: list[StirrupRow],
        block_ids: set[int] | None = None,
    ) -> list[listofer_summary.PosItem]:
        """Summary items for the POS listofer, optionally limited to *block_ids*."""
        items = (listofer_summary.pos_items_from_u_rows(rows)
                 + listofer_summary.pos_items_from_stirrup_rows(to_rows))
        if block_ids is not None:
            items = [item for item in items if item.block_id in block_ids]
        return items

    # --------------------------------------------------------------- report
    def report_text(self) -> str:
        rows = listofer_checks.issues_table(self.issues, with_xy=True)
        if len(rows) <= 1:
            return "No drawing mistake found."
        errors = sum(1 for issue in self.issues if issue.severity == "error")
        warnings = len(self.issues) - errors
        lines = [f"{len(self.issues)} issue(s): {errors} error(s), {warnings} note(s)",
                 ""]
        for row in rows:
            lines.append(" | ".join(str(cell) for cell in row))
        return "\n".join(lines)

    def draw_issue_circles(
            self,
            scale: float | None = None,
            radius_factor: float = 0.012,
            layer: str = WARNING_LAYER,
            verbose: bool = True) -> int:
        """Mark every offending block in the drawing with a numbered circle.

        Same convention as the listofer's own warning pass: a red circle for a
        real error, a yellow one for an advisory note, and a panel on the same
        layer listing each number with its message.  The warning layer is
        cleared first, so re-running does not stack circles.

        Returns the number of circles drawn (one per offending block).
        """
        scale = self.drawing_scale if scale is None else scale
        groups = self._issues_by_block()
        if not groups:
            return 0

        self.clear_warning_layer(layer)
        try:
            layers = self.doc.Layers
            if layer not in {layers.Item(i).Name for i in range(layers.Count)}:
                layers.Add(layer)
        except Exception:
            pass

        radius = max(radius_factor * float(scale), 1e-6)
        text_h = radius * 0.9

        drawn = 0
        for number, (_xy, issues) in enumerate(groups, 1):
            bx, by = issues[0].block_xy or (0.0, 0.0)
            colour = RED if any(i.severity == SEVERITY_ERROR for i in issues) \
                else YELLOW
            try:
                circle = self.doc.ModelSpace.AddCircle(
                    _base._spoint3(bx, by, 0.0), radius)
                circle.Layer = layer
                circle.Color = colour
                drawn += 1
                self._add_text_left(str(number), bx + radius * 1.1,
                                    by + radius * 1.1, text_h, colour, layer)
            except Exception:
                pass

        # The panel sits to the right of everything drawn on the sheet.
        coords = [xy for xy in (i.block_xy for i in self.issues) if xy]
        panel_x = max((x for x, _y in coords), default=0.0) + 50.0 * scale
        panel_y = max((y for _x, y in coords), default=0.0)
        errors = sum(1 for i in self.issues if i.severity == SEVERITY_ERROR)
        notes = len(self.issues) - errors
        try:
            header = self.doc.ModelSpace.AddText(
                f"DRAWING CHECK ({len(groups)} block(s): {errors} error, "
                f"{notes} note)", _base._spoint3(panel_x, panel_y, 0.0),
                text_h * 1.5)
            header.Layer = layer
            header.Color = RED if errors else YELLOW
        except Exception:
            pass
        panel_y -= text_h * 2.5
        for number, (_xy, issues) in enumerate(groups, 1):
            colour = RED if any(i.severity == SEVERITY_ERROR for i in issues) \
                else YELLOW
            bx, by = issues[0].block_xy or (0.0, 0.0)
            for issue in issues:
                self._add_text_left(
                    f"[{number}] POS {issue.pos or '-'} at X={bx:.1f},"
                    f"Y={by:.1f}: {issue.message}",
                    panel_x, panel_y, text_h, colour, layer)
                panel_y -= text_h * 1.8

        if verbose:
            print(f"[check] Drew {drawn} circle(s) and a panel at "
                  f"X={panel_x:.1f}, Y={panel_y:.1f}")
        return drawn

    def _issues_by_block(self) -> list[tuple[tuple[float, float], list[RebarIssue]]]:
        """Issues grouped per annotated block, in reading order."""
        groups: dict[tuple[float, float], list[RebarIssue]] = {}
        for issue in self.issues:
            if not issue.block_xy:
                continue
            key = (round(float(issue.block_xy[0]), 2),
                   round(float(issue.block_xy[1]), 2))
            groups.setdefault(key, []).append(issue)
        return sorted(groups.items(), key=lambda item: (-item[0][1], item[0][0]))


def run(
    doc: Any = None,
    drawing_scale: float = 100.0,
    unit: str = "cm",
    verbose: bool = True,
    mark: bool = True,
    pos_listofer: bool = True,
    pos_scale: float = 1.0,
    draw_in_file: bool = False,
) -> dict[str, Any]:
    """Check the open drawing and return every issue found.

    With ``mark`` the offending blocks are circled in the drawing itself: red
    for an error, yellow for a note (same as the listofer's warning pass).

    With ``pos_listofer`` the user is asked in AutoCAD first thing to select
    the rebar blocks for the listofer (Enter = all selected blocks) and, only
    with ``draw_in_file``, to pick the table insertion point; the check and
    the POS summary (one row per POS, counts added up) are done afterwards.
    Drawing the POS table into the open drawing is off by default because it
    is slow; pass ``draw_in_file=True`` to draw it at the chosen point.
    """
    checker = RebarDrawingChecker(
        doc=doc, unit=unit, drawing_scale=drawing_scale)

    # Ask the user first so the selection and the insertion point appear at
    # once, before the (potentially long) ModelSpace scan and checks.
    selected: set[int] | None = None
    pos_point: tuple[float, float] | None = None
    if pos_listofer:
        selected = checker.select_blocks_on_screen()
        if draw_in_file:
            pos_point = checker.ask_insertion_point()

    checker.wait_for_document()
    checker.scan_document()
    issues = checker.check()
    rows = checker.u_rows()
    to_rows = checker.to_rows()
    if verbose:
        print(checker.report_text())
    circles = checker.draw_issue_circles(verbose=verbose) if mark else 0

    pos_rows: list[listofer_summary.PosSummaryRow] = []
    if pos_listofer:
        items = checker.pos_summary_items(rows, to_rows, selected)
        if not items:
            print("No rebar annotation block was selected; the POS table was not drawn.")
        else:
            pos_rows = listofer_summary.summarize_pos_items(items)
            if draw_in_file and pos_point is not None:
                checker.draw_pos_summary(pos_rows, pos_point, scale=pos_scale)

    return {
        "issues": issues,
        "rows": rows,
        "to_rows": to_rows,
        "pos_rows": pos_rows,
        "pos_point": pos_point,
        "factor": checker.factor,
        "checker": checker,
        "circles": circles,
    }


__all__ = [
    "RebarDrawingChecker",
    "run",
]

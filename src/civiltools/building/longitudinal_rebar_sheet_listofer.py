"""Longitudinal rebar listofer v2 (subclass of the original extractor).

What is new compared with ``LongitudinalRebarFromDwg``:

* every block reference that has the tags DES1 + DES2 is a candidate
  (any block name / layer), grouped by name for the UI;
* the AutoCAD *pick-first* selection (selected before opening the UI) is read;
* Des3 codes are parsed completely (TI, TL40, TU300,400, TC12, TGM,100,200,300 ...);
  the hook length is read from the Des3 text, not computed;
* ``L=440~840`` -> mean length is used, ``440~840`` is shown in the table;
* no leader is needed: the rebar is the nearest *parallel* Line/Polyline to the
  block insertion point; its drawn length (x scale) is compared with ``L=``
  and only a WARNING is produced;
* warnings are drawn next to the table (with block X,Y and a numbered red
  circle at the block) and written to an Excel sheet;
* Excel export with the same columns/summary as the AutoCAD table.

Sheet export: one listofer per selected sheet block reference, based on the
sheet's WCS bounding rectangle. Attribute tags are case-insensitive.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from civiltools.building import longitudinal_rebar_from_dwg as _base
from civiltools.building.longitudinal_rebar_from_dwg import (
    LongitudinalRebarData,
    LongitudinalRebarFromDwg,
)
from civiltools.building.rebar_block_parsing import (
    KNOWN_BEND_SHAPES,
    axial_diff,
    model_to_cm_factor,
    nearest_on_path,
    parse_length,
    parse_shape,
    path_length,
    shape_bends,
    shape_type_from_code,
)

CURVE_TYPES = ("AcDbLine", "AcDbPolyline", "AcDb2dPolyline")
WARNING_LAYER = "ListoferWarnings"
RED = 1
YELLOW = 2


@dataclass
class LongitudinalRebarDataV2(LongitudinalRebarData):
    shape_code: str = "TI"
    shape_raw: str = ""                       # Des3 text as written
    shape_params: list[float] = field(default_factory=list)   # effective bends (cm)
    length_min: float | None = None
    length_max: float | None = None
    length_text: str = ""
    geom_length_cm: float | None = None
    geom_layer: str = ""
    block_name: str = ""
    block_layer: str = ""
    block_xy: tuple[float, float] = (0.0, 0.0)
    rotation: float = 0.0

    def check_completeness(self) -> bool:      # leader is no longer required
        errs = [n for n, v in (("count", self.count),
                               ("diameter", self.diameter),
                               ("length", self.length)) if v is None]
        self.errors = errs
        self.complete = not errs
        return self.complete


class LongitudinalRebarExtractor(LongitudinalRebarFromDwg):
    def __init__(
        self,
        doc: Any = None,
        unit: str = "cm",                  # drawing unit: 'cm' | 'mm'
        drawing_scale: float = 100.0,      # 1:100
        snap_tol: float = 0.5,             # model units: block point -> rebar
        length_tol_cm: float = 15.0,
        length_tol_rel: float = 0.03,
        parallel_tol_deg: float = 20.0,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("block_name", None)
        super().__init__(doc=doc, **kwargs)
        self.unit = unit
        self.drawing_scale = float(drawing_scale)
        self.snap_tol = float(snap_tol)
        self.length_tol_cm = float(length_tol_cm)
        self.length_tol_rel = float(length_tol_rel)
        self.parallel_tol = math.radians(parallel_tol_deg)
        self.block_index: dict[str, list[dict[str, Any]]] = {}
        self.curve_refs: list[tuple[Any, str, str]] = []
        self.all_layers: list[str] = []
        self._doc_blocks: dict[str, str] = {}     # lower name -> real block name
        self._sheet_refs: list[dict[str, Any]] = []

    # ------------------------------------------------------------ scanning
    @staticmethod
    def _normalise_attrs(attrs: dict[str, Any]) -> dict[str, str]:
        """Normalize attribute tags (DES1, des1, DeS1, ...) to uppercase."""
        normalized: dict[str, str] = {}
        for key, value in (attrs or {}).items():
            tag = str(key).strip().upper()
            if tag:
                normalized[tag] = str(value).strip() if value is not None else ""
        return normalized

    def scan_document(self) -> None:
        """Scan ModelSpace for sheet block references, rebar blocks and curves.

        Sheet blocks are ordinary top-level block references. Rebar blocks are
        ordinary (non-nested) block references carrying DES1 and DES2 attributes.
        """
        self.block_index = {}
        self.curve_refs = []
        self._sheet_refs = []
        msp = self.doc.ModelSpace
        for i in range(msp.Count):
            try:
                obj = msp.Item(i)
                oname = obj.ObjectName
            except Exception:
                continue
            if oname == "AcDbBlockReference":
                try:
                    name = self._block_name_of(obj)
                    layer = self._block_layer_of(obj)
                    self._sheet_refs.append({
                        "id": obj.ObjectID, "name": name, "layer": layer,
                        "object": obj,
                    })
                except Exception:
                    name = ""
                    layer = ""
                try:
                    if not obj.HasAttributes:
                        continue
                except Exception:
                    continue
                try:
                    attrs, ip = self._read_attributes(obj)
                    attrs = self._normalise_attrs(attrs)
                except Exception:
                    continue
                if "DES1" not in attrs or "DES2" not in attrs:
                    continue
                try:
                    rot = float(obj.Rotation)
                except Exception:
                    rot = 0.0
                if not name:
                    name = self._block_name_of(obj)
                if not layer:
                    layer = self._block_layer_of(obj)
                self.block_index.setdefault(name, []).append({
                    "id": obj.ObjectID, "name": name, "layer": layer,
                    "attrs": attrs, "ip": ip, "rot": rot, "object": obj,
                })
            elif oname in CURVE_TYPES:
                try:
                    self.curve_refs.append((obj, oname, str(obj.Layer)))
                except Exception:
                    pass
        try:
            layers = self.doc.Layers
            self.all_layers = sorted(layers.Item(i).Name for i in range(layers.Count))
        except Exception:
            self.all_layers = sorted({c[2] for c in self.curve_refs})

    def read_pickfirst(self) -> tuple[set[int], set[str]]:
        """Return (selected block ObjectIDs, layers of selected lines/polylines)."""
        ids: set[int] = set()
        layers: set[str] = set()
        try:
            ss = self.doc.PickfirstSelectionSet
            n = ss.Count
        except Exception:
            return ids, layers
        for i in range(n):
            try:
                obj = ss.Item(i)
                oname = obj.ObjectName
                if oname == "AcDbBlockReference":
                    ids.add(obj.ObjectID)
                elif oname in CURVE_TYPES:
                    layers.add(str(obj.Layer))
            except Exception:
                continue
        return ids, layers

    def focus_autocad(self) -> None:
        try:
            import ctypes
            ctypes.windll.user32.SetForegroundWindow(self.acad.HWND)
        except Exception:
            pass

    def pick_point(self) -> tuple[float, float] | None:
        """Ask for the table insertion point in AutoCAD (None on cancel)."""
        self.focus_autocad()
        try:
            self.doc.Utility.Prompt("\nSpecify insertion point of the listofer: ")
            p = self.doc.Utility.GetPoint()
            return float(p[0]), float(p[1])
        except Exception:
            return None

    # ------------------------------------------------------------- parsing
    @staticmethod
    def _sort_key(rd: LongitudinalRebarDataV2):
        m = re.match(r"\s*(\d+)", rd.pos or "")
        return (int(m.group(1)) if m else 10 ** 9, rd.block_xy[0], rd.block_xy[1])

    def parse_blocks(self, entries: list[dict[str, Any]]) -> list[LongitudinalRebarDataV2]:
        self.rebars = [self._parse_one(e) for e in entries]
        self.rebars.sort(key=self._sort_key)
        return self.rebars

    def _parse_one(self, e: dict[str, Any]) -> LongitudinalRebarDataV2:
        attrs = e["attrs"]
        ip = e["ip"]
        rd = LongitudinalRebarDataV2(block_id=e["id"])
        rd.block_name, rd.block_layer = e["name"], e["layer"]
        rd.block_xy = (float(ip[0]), float(ip[1]))
        rd.anchor_point = (ip[0], ip[1], ip[2] if len(ip) > 2 else 0.0)
        rd.rotation = e["rot"]
        rd.raw_texts = [f"{k}={v}" for k, v in attrs.items()]
        rd.des1, rd.des2 = attrs.get("DES1", ""), attrs.get("DES2", "")
        rd.des3 = attrs.get("DES3", "")
        rd.pos = attrs.get("PO", "")
        rd.n = _base._parse_int_attr(attrs.get("N"))
        rd.tn = _base._parse_int_attr(attrs.get("TN"))

        des1_count, rd.diameter = self._parse_des1(rd.des1)   # '@20' etc. is ignored

        # count: TN > n > DES1 prefix
        cands = {"TN": rd.tn, "n": rd.n, "DES1": des1_count}
        used = None
        for k in ("TN", "n", "DES1"):
            if cands[k] is not None:
                rd.count, used = cands[k], k
                break
        diff = [f"{k}={v}" for k, v in cands.items() if v is not None and v != rd.count]
        if diff:
            rd.warnings.append(f"count mismatch ({', '.join(diff)} vs {used}={rd.count}); used {used}")

        # length (cm); ranges -> mean
        ln = parse_length(rd.des2)
        if ln:
            rd.length, rd.length_min, rd.length_max, rd.length_text = ln

        # shape
        rd.shape_raw = rd.des3.strip()
        if not rd.shape_raw:
            rd.warnings.append("Des3 empty; TI assumed")
        code, params = parse_shape(rd.des3)
        rd.shape_code = code
        rd.shape_type = shape_type_from_code(code)
        bends = shape_bends(code, params)
        if not bends and code in ("TL", "TU", "TC") and rd.diameter:
            b, warns = _base._bend_length_cm(rd.diameter, self.hook_type)
            bends = [b] * (1 if code == "TL" else 2)
            rd.warnings.append(f"no bend length in Des3 ({code}); standard hook {b} cm used")
            rd.warnings.extend(warns)
        rd.shape_params = bends
        rd.bend_length = bends[0] if bends else 0.0
        if code not in KNOWN_BEND_SHAPES:
            rd.warnings.append(f"shape {code}: generic L1/L2.. mapping, check the drawing")

        rd.check_completeness()
        return rd

    # ------------------------------------------------------------ geometry
    def _curve_data(self, obj: Any, oname: str, layer: str):
        try:
            if oname == "AcDbLine":
                s, e = obj.StartPoint, obj.EndPoint
                pts = [(s[0], s[1]), (e[0], e[1])]
            elif oname == "AcDbPolyline":
                c = obj.Coordinates
                pts = [(c[i], c[i + 1]) for i in range(0, len(c) - 1, 2)]
            else:
                c = obj.Coordinates
                pts = [(c[i], c[i + 1]) for i in range(0, len(c) - 2, 3)]
            if len(pts) < 2:
                return None
            try:
                length = float(obj.Length)
            except Exception:
                length = path_length(pts)
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            return {"id": obj.ObjectID, "layer": layer, "pts": pts, "length": length,
                    "bbox": (min(xs), min(ys), max(xs), max(ys))}
        except Exception:
            return None

    def match_geometry(self, layers: set[str] | list[str] | None = None) -> None:
        """Find the drawn rebar of every block and compare its length with L=."""
        lay = {l.lower() for l in layers} if layers else None
        curves = []
        for obj, oname, layer in self.curve_refs:
            if lay and layer.lower() not in lay:
                continue
            c = self._curve_data(obj, oname, layer)
            if c:
                curves.append(c)

        factor = model_to_cm_factor(self.unit, self.drawing_scale)
        tol = self.snap_tol
        for rd in self.rebars:
            p = rd.block_xy
            best = None
            for c in curves:
                x0, y0, x1, y1 = c["bbox"]
                if p[0] < x0 - tol or p[0] > x1 + tol or p[1] < y0 - tol or p[1] > y1 + tol:
                    continue
                d, ang = nearest_on_path(p, c["pts"])
                if d > tol:
                    continue
                parallel = axial_diff(ang, rd.rotation) <= self.parallel_tol
                key = (0 if parallel else 1, d, -c["length"])
                if best is None or key < best[0]:
                    best = (key, c)
            if best is None:
                rd.warnings.append(f"no rebar geometry within {tol:g} units of the block")
                continue
            key, c = best
            rd.geom_layer = c["layer"]
            rd.geom_length_cm = c["length"] * factor
            if key[0] == 1:
                rd.warnings.append("nearest line is not parallel to the block text")
            if rd.length is None:
                continue
            lo, hi = rd.length_min or rd.length, rd.length_max or rd.length
            t = max(self.length_tol_cm, self.length_tol_rel * hi)
            if rd.geom_length_cm < lo - t or rd.geom_length_cm > hi + t:
                rd.warnings.append(
                    f"L={rd.length_text} but drawn rebar = {rd.geom_length_cm:.0f} cm "
                    f"(layer {c['layer']})")

    # ------------------------------------------------------------ warnings
    def warning_rows(self) -> list[tuple[LongitudinalRebarDataV2, str]]:
        rows = []
        for rd in self.rebars:
            msgs = ([f"missing {', '.join(rd.errors)}"] if rd.errors else []) + list(rd.warnings)
            if msgs:
                rows.append((rd, "; ".join(msgs)))
        return rows

    # ------------------------------------------------- shape block handling
    @staticmethod
    def _shape_block_name(rd: LongitudinalRebarData) -> str:
        st = rd.shape_type
        return "T" + st if st in ("I", "L", "U") else st

    def _ensure_shape_blocks(self, names: set[str]) -> None:
        """Make sure shape blocks exist in the drawing."""

        blocks = self._com_retry(lambda: self.doc.Blocks)

        self._doc_blocks = {}

        count = self._com_retry(lambda: blocks.Count)

        for i in range(count):
            blk = self._com_retry(lambda i=i: blocks.Item(i))
            nm = self._com_retry(lambda blk=blk: blk.Name)

            self._doc_blocks[nm.lower()] = nm

        missing = [
            n for n in names
            if n.lower() not in self._doc_blocks
        ]

        if not missing or not self.template_path or not self.template_path.exists():
            return

        ezdxf = self._get_ezdxf()
        readfile = getattr(ezdxf, "readfile", None)

        if readfile is None:
            from ezdxf import filemanagement
            readfile = filemanagement.readfile

        tdoc = readfile(str(self.template_path))
        tmap = {b.name.lower(): b.name for b in tdoc.blocks}

        for n in missing:
            real = tmap.get(n.lower())

            if not real:
                continue

            try:
                blk = self._com_retry(
                    lambda real=real: self.doc.Blocks.Add(
                        _base._spoint3(0.0, 0.0, 0.0),
                        real
                    )
                )
            except Exception:
                continue

            for ent in tdoc.blocks.get(real):
                try:
                    self._copy_template_entity_to_block(blk, ent)
                except Exception:
                    continue

            self._doc_blocks[real.lower()] = real
    def prepare_shapes(self) -> None:
        names = {"TI", "TL", "TU"} | {self._shape_block_name(r) for r in self.rebars}
        self._ensure_shape_blocks(names)
        for rd in self.rebars:
            if self._shape_block_name(rd).lower() not in self._doc_blocks:
                rd.warnings.append(
                    f"shape block {self._shape_block_name(rd)} not found; TI drawn instead")

    def _load_shape_block_metrics(self) -> dict[str, tuple[float, float, float, float]]:
        """Template metrics for every shape block (keys are lower-case)."""
        metrics: dict[str, tuple[float, float, float, float]] = {}
        if not self.template_path or not self.template_path.exists():
            return metrics
        try:
            ezdxf = self._get_ezdxf()
            readfile = getattr(ezdxf, "readfile", None)
            if readfile is None:
                from ezdxf import filemanagement
                readfile = filemanagement.readfile
            template = readfile(str(self.template_path))
        except Exception:
            return metrics
        for blk in template.blocks:
            pts: list[tuple[float, float]] = []
            for ent in blk:
                pts.extend(self._collect_entity_points(ent))
            if not pts:
                continue
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            if w > 0 and h > 0:
                metrics[blk.name.lower()] = (w, h, (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        return metrics

    def _shape_block_metrics_for(self, block_name: str):
        if self._shape_block_metrics is None:
            self._shape_block_metrics = self._load_shape_block_metrics()
        return self._shape_block_metrics.get(block_name.lower())

    @staticmethod
    def _shape_attr_values(rd: LongitudinalRebarData) -> dict[str, str]:
        total = float(rd.length or 0.0)
        bends = list(getattr(rd, "shape_params", None) or [])
        if not bends and rd.bend_length:       # objects created by the grouping step
            bends = [rd.bend_length] * (1 if rd.shape_type == "L" else 2)
        if rd.shape_type == "I" or not bends:
            return {"L1": str(int(round(max(total, 0.0))))}
        vals = {"L1": str(int(round(max(total - sum(bends), 0.0))))}
        for i, b in enumerate(bends):
            vals[f"L{i + 2}"] = str(int(round(b)))
        if len(bends) == 1:
            vals["L3"] = vals["L2"]
        return vals

    def _insert_template_shape_block(self, rd, x, y_top, width, height, scale=1.0) -> bool:
        bname = (self._doc_blocks.get(self._shape_block_name(rd).lower())
                 or self._doc_blocks.get("ti"))
        if not bname:
            return False
        ins_x, ins_y, bs = self._shape_placement_for_cell(bname, x, y_top, width, height)
        try:
            bref = self.doc.ModelSpace.InsertBlock(
                _base._spoint3(ins_x, ins_y, 0.0), bname, bs, bs, bs, 0.0)
            try:
                bref.Layer = self.layer
            except Exception:
                pass
            self._set_block_attributes(bref, self._shape_attr_values(rd))
            return True
        except Exception:
            return False

    # -------------------------------------------------- table value tweaks
    @staticmethod
    def _longitudinal_row_values(row_no, rd, dias):
        v = LongitudinalRebarFromDwg._longitudinal_row_values(row_no, rd, dias)
        text = getattr(rd, "length_text", "")
        if text and rd.count is not None and rd.diameter is not None:
            v[2] = f"{rd.count}T{rd.diameter} L={text}"
            v[5] = text
        bends = getattr(rd, "shape_params", None)
        if bends:
            v[6] = "/".join(dict.fromkeys(f"{b:g}" for b in bends))
        return v

    @staticmethod
    def shape_label(rd) -> str:
        raw = getattr(rd, "shape_raw", "")
        if raw:
            return raw
        st = rd.shape_type
        return "T" + st if st in ("I", "L", "U") else st

    # --------------------------------------------------------- AutoCAD out
    def _table_width(self, scale: float) -> float:
        dias = self._used_diameters()
        return (sum(_base.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS)
                + len(dias) * _base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH) * scale

    def _text_h(self, scale: float) -> float:
        return _base.resolve_text_height(
            scale,
            text_height=_base.DEFAULT_LONGITUDINAL_TABLE_TEXT_H,
            text_height_factor=_base.DEFAULT_LONGITUDINAL_TABLE_TEXT_FACTOR,
            cell_height=_base.DEFAULT_LONGITUDINAL_TABLE_CELL_H,
            min_text_height=_base.DEFAULT_LONGITUDINAL_TABLE_MIN_TEXT_H,
        )

    def _add_text_left(self, text: str, x: float, y: float, h: float,
                       color: int | None = None, layer: str | None = None) -> None:
        try:
            t = self.doc.ModelSpace.AddText(text, _base._spoint3(x, y, 0.0), h)
            t.Layer = layer or self.layer
            if color is not None:
                t.Color = color
        except Exception:
            pass

    def draw_listofer(self, insert_point: tuple[float, float], scale: float = 1.0,
                      view_mode: str | None = None, show_warnings: bool = True) -> int:
        self.prepare_shapes()
        n = self.draw_rebar_shapes(insert_point, scale, view_mode=view_mode)
        if show_warnings:
            self.draw_warnings(insert_point, scale)
        return n

    def draw_warnings(self, insert_point: tuple[float, float], scale: float = 1.0) -> int:
        rows = self.warning_rows()
        if not rows:
            return 0
        try:
            layers = self.doc.Layers
            if WARNING_LAYER not in {layers.Item(i).Name for i in range(layers.Count)}:
                layers.Add(WARNING_LAYER)
        except Exception:
            pass
        cell_h = _base.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
        text_h = self._text_h(scale)
        x = insert_point[0] + self._table_width(scale) + 2.0 * cell_h
        y = insert_point[1]
        self._add_text_left(f"WARNINGS ({len(rows)})", x, y - cell_h * 0.5,
                            text_h * 1.4, RED, WARNING_LAYER)
        y -= cell_h * 1.2
        radius = 0.012 * self.drawing_scale
        for k, (rd, msg) in enumerate(rows, 1):
            bx, by = rd.block_xy
            self._add_text_left(
                f"[{k}] POS {rd.pos or '-'} ({rd.block_name}) at X={bx:.1f}, Y={by:.1f}: {msg}",
                x, y, text_h, RED, WARNING_LAYER)
            y -= text_h * 1.9
            try:   # numbered red circle at the block so it is easy to find
                c = self.doc.ModelSpace.AddCircle(_base._spoint3(bx, by, 0.0), radius)
                c.Layer = WARNING_LAYER
                c.Color = RED
                self._add_text_left(str(k), bx + radius * 1.1, by + radius * 1.1,
                                    radius * 0.9, RED, WARNING_LAYER)
            except Exception:
                pass
        return len(rows)

    def draw_warning_circles_in_drawing(
        self,
        scale: float = 1.0,
        radius_factor: float = 0.012,
        layer: str = WARNING_LAYER,
        text_height_factor: float = 0.9,
        offset_factor: float = 1.6,
        verbose: bool = True,
    ) -> int:
        """Draw numbered red circles + warning text at offending blocks.

        Every warning is written as text on ``layer`` next to its circle, so the
        full message is visible inside the source DWG (not only in the DXF panel
        / Excel sheet).

        Parameters
        ----------
        scale : float
            Drawing scale (e.g. 100 for 1:100). Controls circle radius and text.
        radius_factor : float
            Circle radius = ``radius_factor * scale`` (model units).
        layer : str
            Layer name for circles and text (created if missing, coloured yellow).
        text_height_factor : float
            Text height = ``radius * text_height_factor``.
        offset_factor : float
            Distance from circle center to the text anchor, in multiples of radius.
        verbose : bool
            Print a per-warning report to the console.

        Returns
        -------
        int
            Number of circles drawn (= number of blocks with warnings).
        """
        rows = self.warning_rows()
        if verbose:
            print(f"[warn] warning_rows = {len(rows)}")
            try:
                print(f"[warn] target doc = {self.doc.Name!r} "
                    f"({getattr(self.doc, 'FullName', 'n/a')})")
            except Exception as e:
                print(f"[warn] doc access error: {e}")
        if not rows:
            return 0

        # make sure the target document is the active one
        try:
            self.doc.Activate()
        except Exception:
            pass

        # layer + colour
        try:
            layers = self.doc.Layers
            names = {layers.Item(i).Name for i in range(layers.Count)}
            if layer not in names:
                lay = layers.Add(layer)
            else:
                lay = None
                for i in range(layers.Count):
                    if layers.Item(i).Name == layer:
                        lay = layers.Item(i)
                        break
            if lay is not None:
                try:
                    lay.color = YELLOW
                except Exception:
                    pass
        except Exception as e:
            if verbose:
                print(f"[warn] layer setup error: {e}")

        radius = max(radius_factor * float(scale), 1e-6)
        text_h = radius * float(text_height_factor)
        offset = radius * float(offset_factor)

        count = 0
        for k, (rd, msg) in enumerate(rows, 1):
            bx, by = rd.block_xy
            pos = getattr(rd, "pos", "") or "-"
            bname = getattr(rd, "block_name", "") or ""

            # ── circle ────────────────────────────────────────────
            try:
                c = self.doc.ModelSpace.AddCircle(
                    _base._spoint3(bx, by, 0.0), radius
                )
                c.Layer = layer
                try:
                    c.Color = YELLOW
                except Exception:
                    pass
                count += 1
                if verbose:
                    print(f"[warn] [{k}] circle at ({bx:.1f}, {by:.1f}) OK")
            except Exception as e:
                if verbose:
                    print(f"[warn] [{k}] AddCircle FAILED at "
                        f"({bx:.1f}, {by:.1f}): {e}")
                continue

            # ── index number next to the circle ───────────────────
            try:
                t_num = self.doc.ModelSpace.AddText(
                    str(k),
                    _base._spoint3(bx + radius * 1.1, by + radius * 1.1, 0.0),
                    text_h,
                )
                t_num.Layer = layer
                try:
                    t_num.Color = YELLOW
                except Exception:
                    pass
            except Exception as e:
                if verbose:
                    print(f"[warn] [{k}] number text FAILED: {e}")

            # ── warning message text ──────────────────────────────
            # Multi-line: first line = header, second = full message.
            header = f"[{k}] POS {pos} ({bname})"
            body = msg or ""
            try:
                t_hdr = self.doc.ModelSpace.AddText(
                    header,
                    _base._spoint3(bx + offset, by + offset, 0.0),
                    text_h * 0.2,
                )
                t_hdr.Layer = layer
                try:
                    t_hdr.Color = YELLOW
                except Exception:
                    pass
            except Exception as e:
                if verbose:
                    print(f"[warn] [{k}] header text FAILED: {e}")

            if body:
                try:
                    t_body = self.doc.ModelSpace.AddText(
                        body,
                        _base._spoint3(bx + offset, by + offset - text_h * 1.5, 0.0),
                        text_h * 0.2,
                    )
                    t_body.Layer = layer
                    try:
                        t_body.Color = YELLOW
                    except Exception:
                        pass
                except Exception as e:
                    if verbose:
                        print(f"[warn] [{k}] body text FAILED: {e}")

        if verbose:
            print(f"[warn] done: {count} circle(s) drawn on layer {layer!r}")
        return count

    def clear_warning_layer(self, layer: str = WARNING_LAYER) -> int:
        """Delete all entities (circles, text, ...) on the warning layer."""
        removed = 0
        try:
            msp = self.doc.ModelSpace
            to_delete = []
            for i in range(msp.Count):
                obj = msp.Item(i)
                try:
                    if str(obj.Layer) == layer:
                        to_delete.append(obj)
                except Exception:
                    pass
            for obj in to_delete:
                try:
                    obj.Delete()
                    removed += 1
                except Exception:
                    pass
        except Exception:
            pass
        return removed
    
    # ------------------------------------------------------ standalone DXF out
    @staticmethod
    def _block_extents_xy(block_ref: Any) -> tuple[float, float, float, float]:
        """Return the WCS XY extents of a block reference (rotation included)."""
        lo, hi = block_ref.GetBoundingBox()
        return float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])

    @staticmethod
    def _inside_xy(point: tuple[float, float], bounds: tuple[float, float, float, float], tol: float = 1e-7) -> bool:
        x, y = float(point[0]), float(point[1])
        x0, y0, x1, y1 = bounds
        return x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol

    def export_listofers_dxf(
        self,
        path: str | Path,
        sheet_block_names: list[str] | tuple[str, ...] | set[str] | None = None,
        *,
        use_pickfirst: bool = False,
        scale: float = 1.0,
        view_mode: str | None = None,
        show_warnings: bool = False,
    ) -> Path:
        """Export one listofer per selected sheet block reference to one DXF.

        ``sheet_block_names`` filters by the sheet block's definition name. Every
        matching insertion/instance is processed separately. Rebar blocks and
        their associated line/polyline geometry are restricted to that sheet's
        WCS bounding rectangle. No source drawing entities are copied.
        """
        path = Path(path).expanduser().resolve()
        if path.suffix.lower() != ".dxf":
            path = path.with_suffix(".dxf")
        path.parent.mkdir(parents=True, exist_ok=True)

        source_doc = self.doc
        source_acad = getattr(self, "acad", None)
        if source_acad is None:
            raise RuntimeError("AutoCAD application handle is unavailable; cannot create a separate drawing.")

        self.scan_document()
        selected_ids: set[int] = set()
        if use_pickfirst:
            selected_ids, _ = self.read_pickfirst()
            if not selected_ids:
                raise ValueError("No block references found in AutoCAD's pick-first selection.")

        wanted = {str(n).strip().casefold() for n in (sheet_block_names or []) if str(n).strip()}
        if not wanted and not use_pickfirst:
            raise ValueError(
                "Specify at least one sheet block name, or set use_pickfirst=True "
                "after selecting the sheet block references in AutoCAD."
            )
        sheets: list[dict[str, Any]] = []
        for sheet in self._sheet_refs:
            if wanted and str(sheet["name"]).casefold() not in wanted:
                continue
            if selected_ids and int(sheet["id"]) not in selected_ids:
                continue
            try:
                sheet["bounds"] = self._block_extents_xy(sheet["object"])
            except Exception as exc:
                raise RuntimeError(
                    f"Could not determine extents for sheet block '{sheet['name']}' "
                    f"(ObjectID={sheet['id']})."
                ) from exc
            sheets.append(sheet)

        if not sheets:
            requested = ", ".join(sorted(sheet_block_names or [])) or "(pick-first selection)"
            raise ValueError(f"No sheet block references matched {requested}.")

        # Keep the source scan intact; derive a separate data set for each sheet.
        all_rebars = [entry for group in self.block_index.values() for entry in group]
        all_curves = list(self.curve_refs)
        prepared: list[tuple[LongitudinalRebarDataV2, tuple[float, float]]] = []
        sheet_reports: list[tuple[str, int]] = []

        for sheet in sheets:
            bounds = sheet["bounds"]
            sheet_rebars = [
                entry for entry in all_rebars
                if self._inside_xy((entry["ip"][0], entry["ip"][1]), bounds)
            ]
            if not sheet_rebars:
                sheet_reports.append((sheet["name"], 0))
                continue

            # Only geometry whose bounding-box centre lies in this sheet is
            # available for matching, preventing cross-sheet line matches.
            sheet_curves = []
            x0, y0, x1, y1 = bounds
            for obj, oname, layer in all_curves:
                curve = self._curve_data(obj, oname, layer)
                if not curve:
                    continue
                cx = (curve["bbox"][0] + curve["bbox"][2]) / 2.0
                cy = (curve["bbox"][1] + curve["bbox"][3]) / 2.0
                if self._inside_xy((cx, cy), bounds):
                    sheet_curves.append((obj, oname, layer))

            self.curve_refs = sheet_curves
            self.parse_blocks(sheet_rebars)
            self.match_geometry()
            top_right = (bounds[2], bounds[3])
            prepared.extend((rd, top_right) for rd in self.rebars)
            sheet_reports.append((sheet["name"], len(sheet_rebars)))

        if not prepared:
            raise ValueError("The selected sheet blocks contain no rebar blocks with DES1 and DES2 attributes.")
        # return path
        # Create a clean drawing. Only listofer output is drawn into it.
        output_doc = None
        original_rebars = self.rebars
        original_block_index = self.block_index
        original_curve_refs = self.curve_refs
        original_doc_blocks = self._doc_blocks
        original_sheet_refs = self._sheet_refs
        saved_successfully = False
        try:
            # ایجاد یک نقشه جدید
            self._com_retry(
                lambda: source_acad.Documents.Add()
            )

            # دریافت سندی که اکنون در AutoCAD فعال است
            output_doc = self._com_retry(
                lambda: source_acad.ActiveDocument
            )

            # بررسی صحت سند
            if not output_doc:
                raise RuntimeError("وارد کردن سند جدید با خطا مواجه شد. لطفاً ارتباط AutoCAD را بررسی کنید.")
            print("Output document:", output_doc.Name)
            # print("Object type:", output_doc.ObjectName)
            print("Blocks count:", output_doc.Blocks.Count)

            self._com_retry(lambda: output_doc.Activate())

            self.doc = output_doc
            self.block_index = {}
            self.curve_refs = []
            self._sheet_refs = []
            self._doc_blocks = {}

            # نام فایل مبدأ
            try:
                source_filename = Path(str(source_doc.FullName)).name
            except Exception:
                source_filename = str(source_doc.Name)

            for rd, top_right in prepared:
                self.rebars = [rd]

                # درج نام فایل بالای لیستوفر
                text_h = self._text_h(scale)

                self._add_text_left(
                    f"SOURCE DRAWING: {source_filename}",
                    top_right[0],
                    top_right[1] + text_h * 2.0,
                    text_h * 1.2,
                )

                self.draw_listofer(
                    top_right,
                    scale=scale,
                    view_mode=view_mode,
                    show_warnings=show_warnings,
                )

            # AutoCAD ac2013_dxf format.
            output_doc.SaveAs(str(path), 61)
            saved_successfully = True
        finally:
            self.doc = source_doc
            self.rebars = original_rebars
            self.block_index = original_block_index
            self.curve_refs = original_curve_refs
            self._doc_blocks = original_doc_blocks
            self._sheet_refs = original_sheet_refs

            if output_doc is not None:
                if saved_successfully:
                    # فایل DXF ذخیره‌شده باز می‌ماند
                    try:
                        output_doc.Activate()
                    except Exception:
                        pass
                else:
                    # فقط در صورت شکست عملیات، سند موقت بسته شود
                    try:
                        output_doc.Close(False)
                    except Exception:
                        pass
        return path

    # ------------------------------------------------------------ Excel out
    @staticmethod
    def _xl_value(v: Any) -> Any:
        if isinstance(v, str):
            s = v.strip()
            try:
                f = float(s)
                return int(f) if f.is_integer() and "." not in s else f
            except ValueError:
                return v
        return v

    @staticmethod
    def _safe_sheet_name(name: str, used: set[str]) -> str:
        base = re.sub(r"[\[\]:*?/\\]", "-", name).strip()[:31] or "Sheet"
        out, i = base, 2
        while out in used:
            out = f"{base[:28]}_{i}"
            i += 1
        used.add(out)
        return out

    def export_excel(self, path: str | Path, view_mode: str | None = None) -> Path:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        thin = Side(style="thin")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hdr_fill = PatternFill("solid", fgColor="D9E1F2")
        sum_fill = PatternFill("solid", fgColor="F2F2F2")
        bold = Font(bold=True)

        wb = Workbook()
        wb.remove(wb.active)
        used: set[str] = set()
        dias = self._used_diameters()
        headers, fixed = self._longitudinal_table_headers(dias)
        ncol = len(headers)

        def put(ws, r, c, value, fill=None, font=None):
            cell = ws.cell(row=r, column=c, value=value)
            cell.border, cell.alignment = border, center
            if fill:
                cell.fill = fill
            if font:
                cell.font = font
            return cell

        for label, rebars in self._longitudinal_view_rows(self.rebars, view_mode):
            ws = wb.create_sheet(self._safe_sheet_name(label, used))
            r = 1
            for c, h in enumerate(headers, 1):
                put(ws, r, c, h, hdr_fill, bold)
            ws.freeze_panes = "A2"
            for i, rd in enumerate(rebars, 1):
                r += 1
                for c, v in enumerate(self._longitudinal_row_values(i, rd, dias), 1):
                    if c == 4:
                        v = self.shape_label(rd)
                    put(ws, r, c, self._xl_value(v))

            length_map, weight_map, grand = self._diameter_summary_maps(self.summary_by_size(rebars))

            def label_row(text, values, fmt=None):
                nonlocal r
                r += 1
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=fixed)
                put(ws, r, 1, text, sum_fill, bold)
                for c in range(2, fixed + 1):
                    ws.cell(row=r, column=c).border = border
                for j, v in enumerate(values):
                    cell = put(ws, r, fixed + 1 + j, v, sum_fill)
                    if fmt:
                        cell.number_format = fmt

            if dias:
                label_row("TOTAL LENGTH (m)", [round(length_map.get(d, 0.0), 2) for d in dias], "0.00")
                label_row("TOTAL WEIGHT (Kg)", [round(weight_map.get(d, 0.0), 2) for d in dias], "0.00")
                label_row("PERCENTAGE (%)",
                          [(weight_map.get(d, 0.0) / grand) if grand else 0 for d in dias], "0%")
                r += 1
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=fixed)
                put(ws, r, 1, "GRAND TOTAL (Kg)", sum_fill, bold)
                ws.merge_cells(start_row=r, start_column=fixed + 1, end_row=r, end_column=ncol)
                put(ws, r, fixed + 1, round(grand, 2), sum_fill, bold).number_format = '0.00" Kg."'

            widths = [6, 8, 22, 16, 8, 12, 10, 9] + [9] * len(dias)
            for c, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(c)].width = w

        rows = self.warning_rows()
        if rows:
            ws = wb.create_sheet(self._safe_sheet_name("Warnings", used))
            for c, h in enumerate(["#", "POS", "Block", "Layer", "X", "Y", "Message"], 1):
                put(ws, 1, c, h, hdr_fill, bold)
            for k, (rd, msg) in enumerate(rows, 1):
                vals = [k, self._xl_value(rd.pos), rd.block_name, rd.block_layer,
                        round(rd.block_xy[0], 1), round(rd.block_xy[1], 1), msg]
                for c, v in enumerate(vals, 1):
                    put(ws, k + 1, c, v)
            for c, w in enumerate([5, 7, 14, 14, 10, 10, 90], 1):
                ws.column_dimensions[get_column_letter(c)].width = w

        wb.save(str(path))
        return path

    def default_excel_path(self) -> Path:
        stem = Path(str(getattr(self.doc, "Name", "") or "drawing")).stem
        return self._current_doc_dir(self.doc) / f"{stem}_longitudinal_listofer.xlsx"

    @staticmethod
    def _com_retry(func, retries=20, delay=0.25):
        """
        Retry AutoCAD COM calls when AutoCAD temporarily rejects them.
        """
        for attempt in range(retries):
            try:
                return func()

            except Exception as exc:
                hresult = getattr(exc, "hresult", None)

                # RPC_E_CALL_REJECTED
                if hresult != -2147418111:
                    raise

                try:
                    import pythoncom
                    pythoncom.PumpWaitingMessages()
                except Exception:
                    pass

                if attempt == retries - 1:
                    raise

                time.sleep(delay)

"""Longitudinal rebar listofer v2 (subclass of the original extractor).

What is new compared with ``LongitudinalRebarFromDwg``:

* every block reference that has the tags DES1 + DES2 is a candidate
  (any block name / layer), grouped by name for the UI;
* the AutoCAD *pick-first* selection (selected before opening the UI) is read;
* Des3 codes are parsed completely (TI, TL40, TU300,400, TC12, TGM,100,200,300 ...);
  the hook length is read from the Des3 text, not computed;
* ``L=440~840`` -> the mean length (640) is used everywhere (table included);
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
    match_blocks_to_leaders,
    model_to_cm_factor,
    nearest_on_path,
    parse_length,
    parse_shape,
    path_length,
    shape_bends,
    shape_layout,
    shape_type_from_code,
    split_warnings,
)

CURVE_TYPES = ("AcDbLine", "AcDbPolyline", "AcDb2dPolyline")
# Linear dimensions: the drawing checks read their Measurement as the length
# a bar row spans.
DIM_TYPES = ("AcDbRotatedDimension", "AcDbAlignedDimension")
LEADER_TYPES = ("AcDbLeader", "AcDbMLeader")
WARNING_LAYER = "ListoferWarnings"
RED = 1
YELLOW = 2

_RPC_E_CALL_REJECTED = -2147418111
_RPC_E_SERVERCALL_RETRYLATER = -2147417846


def _win32_foreground(hwnd: Any) -> None:
    """Bring *hwnd* to the foreground from a background process.

    ``SetForegroundWindow`` alone is often refused when another process owns
    the foreground, which left the AutoCAD prompt behind our window. Attach
    to the current foreground thread for the switch, then detach.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    current = user32.GetForegroundWindow()
    if current == hwnd:
        return
    fg_thread = user32.GetWindowThreadProcessId(current, None) if current else 0
    my_thread = kernel32.GetCurrentThreadId()
    attached = False
    if fg_thread and fg_thread != my_thread:
        attached = bool(user32.AttachThreadInput(my_thread, fg_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(my_thread, fg_thread, False)


def _is_transient_com_error(exc: Exception) -> bool:
    """COM "call rejected / retry later" errors are safe to retry."""
    if isinstance(exc, AttributeError):
        return True
    hresult = getattr(exc, "hresult", None)
    if hresult is None and getattr(exc, "args", None) and isinstance(exc.args[0], int):
        hresult = exc.args[0]
    return hresult in (_RPC_E_CALL_REJECTED, _RPC_E_SERVERCALL_RETRYLATER)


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
    # ---- leader (primary source for the physical rebar location) --------
    leader_type: str = ""                                # 'LEADER' | 'MLEADER'
    leader_layer: str = ""
    leader_tail_xy: tuple[float, float] | None = None      # touches the block
    leader_arrow_xy: tuple[float, float] | None = None     # points at the rebar
    leader_dist: float | None = None                       # block -> tail
    info_warnings: list[str] = field(default_factory=list)   # هشدارهای زرد (الگوریتمی)
    error_warnings: list[str] = field(default_factory=list)  # هشدارهای قرمز (مغایرت واقعی)

    def check_completeness(self) -> bool:      # leader is no longer required
        errs = [n for n, v in (("count", self.count),
                               ("diameter", self.diameter),
                               ("length", self.length)) if v is None]
        self.errors = errs
        self.complete = not errs
        return self.complete

    @property
    def has_leader(self) -> bool:
        """True when a leader is attached to this annotation block."""
        return self.leader_id is not None


class LongitudinalRebarExtractor(LongitudinalRebarFromDwg):
    #: Row class built by :meth:`_parse_one`.  A subclass that needs extra
    #: fields (the column listofer adds the column name and the drawing's own
    #: column multiplier) replaces this instead of re-implementing the parser.
    data_class = LongitudinalRebarDataV2

    def __init__(
        self,
        doc: Any = None,
        unit: str = "cm",                  # drawing unit: 'cm' | 'mm'
        drawing_scale: float = 100.0,      # 1:100
        snap_tol: float = 0.5,             # model units: block point -> rebar
        length_tol_cm: float = 15.0,
        length_tol_rel: float = 0.03,
        parallel_tol_deg: float = 20.0,
        # --- leader matching --------------------------------------------
        require_leader: bool = False,   # True: list only blocks with a leader
        leader_tol: float = 5.0,        # drawing units: block -> leader tail
        leader_tol_rel: float = 0.25,   # + this fraction of the leader length
        arrow_tol: float = 2.0,         # drawing units: arrow tip -> rebar line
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
        self.require_leader = bool(require_leader)
        self.leader_tol = float(leader_tol)
        self.leader_tol_rel = float(leader_tol_rel)
        self.arrow_tol = float(arrow_tol)
        self.block_index: dict[str, list[dict[str, Any]]] = {}
        self.curve_refs: list[tuple[Any, str, str]] = []
        #: ``(text, x, y)`` of every Text/MText in ModelSpace.  The column
        #: listofer reads the ``COLUMN Cn`` titles and the ``(N Columns)``
        #: multiplier from here; the sheet listofer ignores it.
        self.text_refs: list[tuple[str, float, float]] = []
        self.all_layers: list[str] = []
        self.leader_layer_of: dict[int, str] = {}   # leader ObjectID -> layer
        self.skipped_no_leader: list[LongitudinalRebarDataV2] = []
        self._leader_for: dict[
            int, tuple[int, float, tuple[float, float], tuple[float, float]]
        ] = {}
        self._doc_blocks: dict[str, str] = {}     # lower name -> real block name
        self._sheet_refs: list[dict[str, Any]] = []

    # ------------------------------------------------------------ scanning
    @staticmethod
    def _dispatch(obj: Any) -> Any:
        """Late-bound view of one COM entity.

        ``win32com`` hands back *typed* wrappers once a generated type-library
        cache exists (any tool that called ``EnsureDispatch`` creates one).
        Those wrappers expose only the base ``IAcadEntity`` members, so
        ``GetAttributes`` and ``InsertionPoint`` are missing and every rebar
        block would be skipped without a word.  A dynamic wrapper always
        exposes the members the entity really has.
        """
        try:
            from win32com.client import dynamic

            return dynamic.Dispatch(obj)
        except Exception:
            return obj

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
        Linear dimensions are kept too: they are what the drawing checks compare
        a bar row's count against.
        """
        self.block_index = {}
        self.curve_refs = []
        self.text_refs = []
        self.dim_refs = []
        self._sheet_refs = []
        # scan_document() runs again on every 'Re-read selection' and once per
        # exported sheet, so the leader cache must not accumulate duplicates.
        self.leaders = []
        self.leader_layer_of = {}
        msp = self.doc.ModelSpace
        for i in range(msp.Count):
            try:
                obj = self._dispatch(msp.Item(i))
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

            elif oname in DIM_TYPES:
                try:
                    self.dim_refs.append(obj)
                except Exception:
                    pass

            elif oname in LEADER_TYPES:
                info = (self._read_leader(obj) if oname == "AcDbLeader"
                        else self._read_mleader(obj))
                if info is not None:
                    try:
                        self.leader_layer_of[info.obj_id] = str(obj.Layer)
                    except Exception:
                        pass
                    self.leaders.append(info)

            elif oname in ("AcDbText", "AcDbMText"):
                try:
                    raw = obj.TextString
                    text = (_base.clean_mtext(raw)
                            if oname == "AcDbMText" else str(raw))
                    ip = obj.InsertionPoint
                    self.text_refs.append(
                        (text, float(ip[0]), float(ip[1])))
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
                obj = self._dispatch(ss.Item(i))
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
            doc = getattr(self, "doc", None)
            if doc is not None:
                doc.Activate()
        except Exception:
            pass
        try:
            hwnd = getattr(getattr(self, "acad", None), "HWND", None)
            if hwnd:
                _win32_foreground(hwnd)
        except Exception:
            pass

    def pick_point(self, attempts: int = 2) -> tuple[float, float] | None:
        """Ask for the table insertion point in AutoCAD (None on cancel).

        Waits for AutoCAD to accept COM calls and retries once when the
        call is merely rejected as busy; a real Enter/Esc cancel returns
        immediately so the dialog can come back.
        """
        self.wait_for_document()
        for attempt in range(attempts):
            self.focus_autocad()
            try:
                self.doc.Utility.Prompt("\nSpecify insertion point of the listofer: ")
                p = self.doc.Utility.GetPoint()
            except Exception as exc:
                if attempt + 1 < attempts and _is_transient_com_error(exc):
                    time.sleep(0.2)
                    continue
                return None
            if p is None:
                return None
            try:
                return float(p[0]), float(p[1])
            except (TypeError, ValueError, IndexError):
                return None
        return None

    # ------------------------------------------------------------- parsing
    @staticmethod
    def _sort_key(rd: LongitudinalRebarDataV2):
        m = re.match(r"\s*(\d+)", rd.pos or "")
        return (int(m.group(1)) if m else 10 ** 9, rd.block_xy[0], rd.block_xy[1])

    def _assign_leaders(self, entries: list[dict[str, Any]]) -> None:
        """Attach at most one leader to each block, before any other method.

        This is the primary matching step: the leader arrow tip is the real
        rebar location, so it is resolved first and stored on the block.
        Only blocks that get no leader fall back to the geometric search in
        :meth:`match_geometry`.
        """
        self._leader_for = {}
        if not entries or not self.leaders:
            return
        blocks = [(float(e["ip"][0]), float(e["ip"][1])) for e in entries]
        leaders = [(ld.start_pt, ld.end_pt) for ld in self.leaders]
        self._leader_for = match_blocks_to_leaders(
            blocks, leaders,
            tol_abs=self.leader_tol,
            tol_rel=self.leader_tol_rel,
        )

    def parse_blocks(self, entries: list[dict[str, Any]]) -> list[LongitudinalRebarDataV2]:
        """Parse *entries*: leaders first, then the geometric fallback."""
        self._assign_leaders(entries)
        self.skipped_no_leader = []
        parsed: list[LongitudinalRebarDataV2] = []
        for index, entry in enumerate(entries):
            rd = self._parse_one(entry, self._leader_for.get(index))
            if self.require_leader and rd.leader_id is None:
                self.skipped_no_leader.append(rd)
                continue
            parsed.append(rd)
        self.rebars = parsed
        self.rebars.sort(key=self._sort_key)
        return self.rebars

    def _parse_one(
        self,
        e: dict[str, Any],
        leader: tuple[int, float, tuple[float, float], tuple[float, float]] | None = None,
    ) -> LongitudinalRebarDataV2:
        attrs = self._normalise_attrs(e.get("attrs") or {})
        ip = e["ip"]
        rd = self.data_class(block_id=e["id"])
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
            # Two different counts stated for the same bar is a real
            # contradiction, so report it as an error (red), not a note.
            rd.error_warnings.append(
                f"count mismatch ({', '.join(diff)} vs {used}={rd.count}); used {used}")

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
        else:
            # A leg that does not fit inside L is a real contradiction.
            _layout, layout_warns = shape_layout(code, bends, rd.length or 0.0)
            rd.error_warnings.extend(layout_warns)
        # ---- leader first: its arrow tip is the true rebar location --------
        if leader is not None:
            leader_index, dist, tail, arrow = leader
            info = self.leaders[leader_index]
            rd.leader_id = info.obj_id
            rd.leader_type = info.entity_type
            rd.leader_layer = self.leader_layer_of.get(info.obj_id, "")
            rd.leader_tail_xy = tail
            rd.leader_arrow_xy = arrow
            rd.leader_dist = dist
            rd.anchor_point = (arrow[0], arrow[1], 0.0)
            dx, dy = arrow[0] - tail[0], arrow[1] - tail[1]
            norm = math.hypot(dx, dy)
            if norm > 1e-9:
                rd.direction = (dx / norm, dy / norm, 0.0)
        else:
            rd.info_warnings.append(
                "no leader attached to this block; used the block insertion point"
            )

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

    def _best_curve(
        self,
        rd: LongitudinalRebarDataV2,
        curves: list[dict[str, Any]],
        point: tuple[float, float],
        tol: float,
        factor: float,
    ):
        """Best curve near *point* within *tol* (length match first)."""
        px, py = float(point[0]), float(point[1])
        best = None
        for c in curves:
            x0, y0, x1, y1 = c["bbox"]
            if px < x0 - tol or px > x1 + tol or py < y0 - tol or py > y1 + tol:
                continue
            d, ang = nearest_on_path((px, py), c["pts"])
            if d > tol:
                continue
            len_match = 0
            if rd.length is not None:
                curve_len_cm = c["length"] * factor
                lo = rd.length_min if rd.length_min is not None else rd.length
                hi = rd.length_max if rd.length_max is not None else rd.length
                t = max(self.length_tol_cm, self.length_tol_rel * hi)
                len_match = 0 if lo - t <= curve_len_cm <= hi + t else 1
            parallel = axial_diff(ang, rd.rotation) <= self.parallel_tol
            key = (len_match, 0 if parallel else 1, d, -c["length"])
            if best is None or key < best[0]:
                best = (key, c)
        return best

    def match_geometry(self, layers: set[str] | list[str] | None = None) -> None:
        """Find the drawn rebar of every block and compare its length with L=.

        The leader arrow tip is tried first because it sits exactly on the
        rebar.  When that fails, the search falls back to widening radii
        around the block insertion point (the behaviour for blocks without a
        leader), so no row is silently lost.
        """
        lay = {layer.lower() for layer in layers} if layers else None
        curves = []
        for obj, oname, layer in self.curve_refs:
            if lay and layer.lower() not in lay:
                continue
            c = self._curve_data(obj, oname, layer)
            if c:
                curves.append(c)

        factor = model_to_cm_factor(self.unit, self.drawing_scale)

        for rd in self.rebars:
            best = None
            found_by_leader = False

            # 1) leader first: the arrow tip is where the rebar actually is.
            if rd.leader_arrow_xy is not None:
                best = self._best_curve(
                    rd, curves, rd.leader_arrow_xy, self.arrow_tol, factor)
                found_by_leader = best is not None
                if best is None:
                    rd.info_warnings.append(
                        f"no rebar within {self.arrow_tol:g} of the leader arrow; "
                        "searched around the block instead"
                    )

            # 2) fallback: widening radii around the block insertion point.
            if best is None:
                for step in (1.0, 4.0, 16.0, 64.0):
                    best = self._best_curve(
                        rd, curves, rd.block_xy, self.snap_tol * step, factor)
                    if best is not None:
                        break

            if best is None:
                rd.error_warnings.append(
                    "no rebar geometry found near the annotation "
                    f"(block X={rd.block_xy[0]:.1f}, Y={rd.block_xy[1]:.1f})"
                )
                continue

            key, c = best
            rd.geom_layer = c["layer"]
            rd.geom_length_cm = c["length"] * factor

            # A leader already tells us which bar this is, so the text
            # rotation is irrelevant; only complain on the block fallback.
            if key[1] == 1 and not found_by_leader:
                rd.info_warnings.append("nearest line is not parallel to the block text")

            if rd.length is not None and key[0] == 1:
                rd.error_warnings.append(
                    f"L={rd.length:g} but drawn rebar = {rd.geom_length_cm:.0f} cm "
                    f"(layer {c['layer']})"
                )

    # ------------------------------------------------------------ warnings
    def warning_rows(self) -> list[tuple[LongitudinalRebarDataV2, str, int]]:
        """``(rebar, message, AutoCAD colour)`` for every block with a warning.

        Red (:data:`RED`) marks a real contradiction that has to be fixed in
        the drawing: a missing attribute, a count stated twice with two
        different values, ``L=`` disagreeing with the drawn bar, or no rebar
        found at all.  Yellow (:data:`YELLOW`) marks advisory notes produced
        by the algorithm: no leader attached, a non-parallel line found by
        the block fallback, an assumed shape.
        """
        rows: list[tuple[LongitudinalRebarDataV2, str, int]] = []
        for rd in list(self.rebars) + list(self.skipped_no_leader):
            red, yellow = split_warnings(
                errors=rd.errors,
                warnings=rd.warnings,
                error_warnings=rd.error_warnings,
                info_warnings=rd.info_warnings,
            )
            if any(rd is s for s in self.skipped_no_leader):
                red = ["skipped: require_leader is on and no leader is attached",
                       *red]
            if not red and not yellow:
                continue
            rows.append((rd, "; ".join(red + yellow), RED if red else YELLOW))
        return rows

    def warning_counts(self) -> tuple[int, int]:
        """Return ``(red_count, yellow_count)`` for the summary headers."""
        rows = self.warning_rows()
        red = sum(1 for _rd, _msg, colour in rows if colour == RED)
        return red, len(rows) - red

    # ------------------------------------------------- shape block handling
    def _ensure_shape_blocks(self, names: set[str]) -> None:
        """Make sure shape blocks exist in the drawing."""

        self._block_name_cache = None
        self._drawing_block_names()

        missing = [
            n for n in names
            if n.lower() not in (self._block_name_cache or {})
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

            self._block_name_cache[real.lower()] = real
            self._block_name_cache.setdefault(n.lower(), real)

    def prepare_shapes(self) -> None:
        names = {"TI", "TL", "TU"} | {self._shape_block_name(r) for r in self.rebars}
        self._ensure_shape_blocks(names)
        for rd in self.rebars:
            if self._resolve_block_name(self._shape_block_name(rd)) is None:
                rd.warnings.append(
                    f"shape block {self._shape_block_name(rd)} not found; TI drawn instead")

    # -------------------------------------------------- table value tweaks
    @staticmethod
    def _longitudinal_row_values(row_no, rd, dias):
        v = LongitudinalRebarFromDwg._longitudinal_row_values(row_no, rd, dias)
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
        n_red, n_yellow = self.warning_counts()
        self._add_text_left(
            f"WARNINGS ({len(rows)}: {n_red} error, {n_yellow} info)",
            x, y - cell_h * 0.5, text_h * 1.4, RED, WARNING_LAYER)
        y -= cell_h * 1.2
        radius = 0.012 * self.drawing_scale
        for k, (rd, msg, colour) in enumerate(rows, 1):
            bx, by = rd.block_xy
            self._add_text_left(
                f"[{k}] POS {rd.pos or '-'} ({rd.block_name}) at X={bx:.1f}, Y={by:.1f}: {msg}",
                x, y, text_h, colour, WARNING_LAYER)
            y -= text_h * 1.9
            try:   # numbered circle at the block so it is easy to find
                c = self.doc.ModelSpace.AddCircle(_base._spoint3(bx, by, 0.0), radius)
                c.Layer = WARNING_LAYER
                c.Color = colour
                self._add_text_left(str(k), bx + radius * 1.1, by + radius * 1.1,
                                    radius * 0.9, colour, WARNING_LAYER)
            except Exception:
                pass
        return len(rows)

    def draw_warning_circles_in_drawing(
            self,
            scale: float = 1.0,
            radius_factor: float = 0.012,
            layer: str = WARNING_LAYER,
            verbose: bool = True
        ) -> int:
        """Draw numbered circles plus a warning panel for offending blocks.

        Circles are red for real errors and yellow for advisory notes, and the
        matching panel line uses the same colour, so the severity is visible
        inside the source DWG (not only in the DXF panel / Excel sheet).

        Parameters
        ----------
        scale : float
            Drawing scale (e.g. 100 for 1:100). Controls circle radius and text.
        radius_factor : float
            Circle radius = ``radius_factor * scale`` (model units).
        layer : str
            Layer name for circles and text (created if missing).
        verbose : bool
            Print a short report to the console.

        Returns
        -------
        int
            Number of circles drawn (= number of blocks with warnings).
        """
        rows = self.warning_rows()
        if not rows:
            return 0

        try:
            self.doc.Activate()
        except Exception:
            pass

        try:
            layers = self.doc.Layers
            if layer not in {layers.Item(i).Name for i in range(layers.Count)}:
                layers.Add(layer)
        except Exception:
            pass

        radius = max(radius_factor * float(scale), 1e-6)
        text_h = radius * 0.9

        # panel origin: right of the right-most annotated block
        all_blocks = list(self.rebars) + list(self.skipped_no_leader)
        max_x = max((rd.block_xy[0] for rd in all_blocks), default=0.0)
        max_y = max((rd.block_xy[1] for rd in all_blocks), default=0.0)

        panel_x = max_x + (50 * scale)
        panel_y = max_y

        n_red, n_yellow = self.warning_counts()
        try:
            hdr = self.doc.ModelSpace.AddText(
                f"WARNINGS ({len(rows)}: {n_red} error, {n_yellow} info)",
                _base._spoint3(panel_x, panel_y, 0.0), text_h * 1.5)
            hdr.Layer = layer
            hdr.Color = RED if n_red else YELLOW
        except Exception:
            pass

        panel_y -= text_h * 2.5
        count = 0

        for k, (rd, msg, colour) in enumerate(rows, 1):
            bx, by = rd.block_xy

            # 1) numbered circle around the offending block
            try:
                c = self.doc.ModelSpace.AddCircle(_base._spoint3(bx, by, 0.0), radius)
                c.Layer = layer
                c.Color = colour
                count += 1
            except Exception:
                pass

            # 2) message line in the panel, same colour as the circle
            pos = getattr(rd, "pos", "") or "-"
            bname = getattr(rd, "block_name", "") or ""
            line_text = f"[{k}] POS {pos} ({bname}) at X={bx:.1f},Y={by:.1f}: {msg}"

            try:
                t = self.doc.ModelSpace.AddText(
                    line_text, _base._spoint3(panel_x, panel_y, 0.0), text_h)
                t.Layer = layer
                t.Color = colour
            except Exception:
                pass

            panel_y -= text_h * 1.8

        if verbose:
            print(f"[warn] Drew {count} circle(s) and warning panel at X={panel_x:.1f}")
        return count

    def clear_warning_layer(self, layer: str = WARNING_LAYER) -> int:
        """Delete every entity on the warning layer (circles, panel text, ...).

        Call this before :meth:`draw_warning_circles_in_drawing` so repeated
        runs on the same drawing do not stack duplicate circles.

        Parameters
        ----------
        layer : str
            Layer whose entities are removed.  Defaults to
            :data:`WARNING_LAYER` (``"ListoferWarnings"``).

        Returns
        -------
        int
            Number of entities deleted.
        """
        removed = 0
        try:
            msp = self.doc.ModelSpace
            to_delete = []
            # Collect first: deleting while iterating would shift the indices.
            for i in range(msp.Count):
                try:
                    obj = msp.Item(i)
                    if str(obj.Layer) == layer:
                        to_delete.append(obj)
                except Exception:
                    continue
            for obj in to_delete:
                try:
                    obj.Delete()
                    removed += 1
                except Exception:
                    continue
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
        all_leaders = list(self.leaders)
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
            # Leaders must belong to this sheet too, otherwise a block could
            # pick up the arrow of a neighbouring sheet.
            self.leaders = [
                ld for ld in all_leaders
                if self._inside_xy(ld.start_pt, bounds)
                or self._inside_xy(ld.end_pt, bounds)
            ]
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
        original_leaders = list(self.leaders)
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
            self.leaders = original_leaders
            self.skipped_no_leader = []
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
            # Column letters used by the weight formulas below.
            cnt_ref = get_column_letter(5)      # Cnt
            len_ref = get_column_letter(6)      # Len
            unit_ref = get_column_letter(8)     # UnitW
            first_data_row = 2

            for i, rd in enumerate(rebars, 1):
                r += 1
                for c, v in enumerate(self._longitudinal_row_values(i, rd, dias), 1):
                    if c == 4:
                        put(ws, r, c, self.shape_label(rd))
                        continue
                    if c > fixed:
                        # Live formula (Cnt*Len*UnitW/100) so the sheet
                        # recalculates when a quantity is edited.
                        if rd.diameter == dias[c - fixed - 1]:
                            cell = put(
                                ws, r, c,
                                f"={cnt_ref}{r}*{len_ref}{r}*{unit_ref}{r}/100")
                            cell.number_format = "0.00"
                        else:
                            put(ws, r, c, None)
                        continue
                    put(ws, r, c, self._xl_value(v))
            last_data_row = r

            length_map, weight_map, grand = self._diameter_summary_maps(
                self.summary_by_size(rebars))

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
                dia_cols = [get_column_letter(fixed + 1 + j)
                            for j in range(len(dias))]
                has_rows = last_data_row >= first_data_row

                # TOTAL LENGTH cannot be derived from the sheet (there is
                # no per-diameter length column), so it stays generated.
                label_row("TOTAL LENGTH (m)",
                          [round(length_map.get(d, 0.0), 2) for d in dias], "0.00")

                label_row(
                    "TOTAL WEIGHT (Kg)",
                    ([f"=SUM({col}{first_data_row}:{col}{last_data_row})"
                      for col in dia_cols] if has_rows
                     else [round(weight_map.get(d, 0.0), 2) for d in dias]),
                    "0.00")
                weight_row = r

                grand_row = weight_row + 2
                grand_ref = f"${dia_cols[0]}{grand_row}"
                label_row(
                    "PERCENTAGE (%)",
                    [f"=IFERROR({col}{weight_row}/{grand_ref},0)" for col in dia_cols],
                    "0%")

                r += 1
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=fixed)
                put(ws, r, 1, "GRAND TOTAL (Kg)", sum_fill, bold)
                ws.merge_cells(start_row=r, start_column=fixed + 1, end_row=r, end_column=ncol)
                put(
                    ws, r, fixed + 1,
                    (f"=SUM({dia_cols[0]}{weight_row}:{dia_cols[-1]}{weight_row})"
                     if has_rows else round(grand, 2)),
                    sum_fill, bold,
                ).number_format = '0.00" Kg."'

            widths = [6, 8, 22, 16, 8, 12, 10, 9] + [9] * len(dias)
            for c, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(c)].width = w

        rows = self.warning_rows()
        if rows:
            ws = wb.create_sheet(self._safe_sheet_name("Warnings", used))
            heads = ["#", "Severity", "POS", "Block", "Layer", "X", "Y", "Message"]
            for c, h in enumerate(heads, 1):
                put(ws, 1, c, h, hdr_fill, bold)
            for k, (rd, msg, colour) in enumerate(rows, 1):
                vals = [k, "ERROR" if colour == RED else "INFO", self._xl_value(rd.pos),
                        rd.block_name, rd.block_layer,
                        round(rd.block_xy[0], 1), round(rd.block_xy[1], 1), msg]
                for c, v in enumerate(vals, 1):
                    cell = put(ws, k + 1, c, v)
                    if colour == RED:
                        cell.font = Font(color="C00000")
            for c, w in enumerate([5, 10, 7, 14, 14, 10, 10, 90], 1):
                ws.column_dimensions[get_column_letter(c)].width = w

        # One row per annotation that owns (or should own) a leader.
        lead_rows = [rd for rd in self.rebars if rd.leader_id is not None]
        if lead_rows or self.skipped_no_leader:
            ws = wb.create_sheet(self._safe_sheet_name("LeaderCheck", used))
            heads = ["#", "POS", "Block", "Leader Type", "Leader Layer",
                     "Tail X", "Tail Y", "Arrow X", "Arrow Y", "Block-Tail",
                     "L= (cm)", "Drawn (cm)", "Status"]
            for c, h in enumerate(heads, 1):
                put(ws, 1, c, h, hdr_fill, bold)
            for k, rd in enumerate(list(lead_rows) + list(self.skipped_no_leader), 1):
                tail = rd.leader_tail_xy or (None, None)
                arrow = rd.leader_arrow_xy or (None, None)
                if rd.leader_id is None:
                    status = "NO LEADER"
                elif rd.geom_length_cm is None:
                    status = "NO REBAR FOUND"
                elif rd.error_warnings:
                    status = "CHECK"
                else:
                    status = "OK"
                vals = [
                    k, self._xl_value(rd.pos), rd.block_name,
                    rd.leader_type or "-", rd.leader_layer or "-",
                    None if tail[0] is None else round(tail[0], 2),
                    None if tail[1] is None else round(tail[1], 2),
                    None if arrow[0] is None else round(arrow[0], 2),
                    None if arrow[1] is None else round(arrow[1], 2),
                    None if rd.leader_dist is None else round(rd.leader_dist, 2),
                    None if rd.length is None else round(rd.length, 1),
                    None if rd.geom_length_cm is None else round(rd.geom_length_cm, 1),
                    status,
                ]
                for c, v in enumerate(vals, 1):
                    cell = put(ws, k + 1, c, v)
                    if status != "OK":
                        cell.font = Font(color="C00000")
            for c, w in enumerate([5, 7, 14, 12, 14, 10, 10, 10, 10, 11, 10, 11, 15], 1):
                ws.column_dimensions[get_column_letter(c)].width = w

        # openpyxl stores no cached results, so ask Excel to recalculate
        # every formula as soon as the workbook is opened.
        wb.calculation.fullCalcOnLoad = True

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

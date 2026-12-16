"""Fast listofer-only pass over the civilTools rebar annotation blocks.

This is an *additive* path next to the checking listofers: it reads the same
annotation blocks (``DES1`` / ``DES2`` / ``DES3`` / ``PO`` attributes) but does
**not** verify the drawn rebar, leaders, counts or anything else.  Every row is
taken from the block attributes only, like the old VBA listofer dialog.

Speed comes from doing much less work than the checking pass:

* only ``INSERT`` block references are visited (an AutoCAD selection-set
  filter when available, otherwise a ModelSpace pass that ignores every other
  entity type);
* attributes are read once and cached in memory so the dialog can switch
  block names or renumber without scanning the drawing again;
* no leaders, curves, dimensions or column titles are collected, and no
  geometric matching is run.

The parsing of a row and the table layout are reused from the existing
listofer modules so the output stays consistent with the rest of civilTools.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from civiltools.building import listofer_summary
from civiltools.building import longitudinal_rebar_from_dwg as _base
from civiltools.building.column_rebar_parsing import (
    LONGITUDINAL,
    STIRRUP,
    annotation_kind,
)
from civiltools.building.longitudinal_rebar_sheet_listofer import (
    LongitudinalRebarDataV2,
    LongitudinalRebarExtractor,
    _is_transient_com_error,
)
from civiltools.building.rebar_block_parsing import (
    parse_bar_designation,
    parse_length,
    parse_shape,
    shape_bends,
    shape_block_name,
)

#: Temporary selection-set name used while scanning block references.
SCAN_SELECTION_SET = "CIVILTOOLS_FAST_LISTOFER_SCAN"
#: Attribute tag that carries the position number in civilTools blocks.
POS_ATTRIBUTE = "PO"
#: Seconds to wait for AutoCAD's LISP scan to answer.
SCAN_TIMEOUT = 60.0
#: Seconds to wait for the insertion-point pick (user may take a while).
PICK_TIMEOUT = 300.0
#: Polling interval while waiting for a LISP marker file.
LISP_POLL = 0.05
#: Seconds to wait for a document property / drawing call after AutoCAD
#: rejects a COM call while busy (e.g. right after drawing the table).
DOC_RETRY_TIMEOUT = 30.0
DOC_RETRY_POLL = 0.15

#: LISP that writes every valid annotation block and its attributes.
#: ``B|handle|name|layer|x|y|z|rotation`` starts a block;
#: ``A|handle|TAG|value`` lines follow for its attributes.
_BLOCK_SCAN_LISP = (
    "(progn (vl-load-com)"
    ' (setq ss (ssget "_X" (list (cons 0 "INSERT")))'
    ' f (open "{path}" "w") i 0)'
    " (if ss (repeat (sslength ss)"
    "  (setq e (ssname ss i))"
    "  (vl-catch-all-apply '(lambda ()"
    "   (setq d (entget e) a (if (assoc 66 d) (entnext e) nil) al nil)"
    '   (while (and a (/= (cdr (assoc 0 (entget a))) "SEQEND"))'
    "    (setq ad (entget a))"
    "    (if (and (assoc 2 ad) (assoc 1 ad))"
    "     (setq al (cons (cons (strcase (cdr (assoc 2 ad))) (cdr (assoc 1 ad))) al)))"
    "    (setq a (entnext a)))"
    '   (if (and (assoc "DES1" al) (assoc "DES2" al))'
    "    (progn"
    "     (setq h (cdr (assoc 5 d)) nm (cdr (assoc 2 d)) ly (cdr (assoc 8 d))"
    "           pt (cdr (assoc 10 d)) rt (cdr (assoc 50 d)))"
    '     (write-line (strcat "B|" h "|" nm "|" ly "|"'
    '       (rtos (car pt) 2 8) "|" (rtos (cadr pt) 2 8) "|"'
    '       (rtos (caddr pt) 2 8) "|" (rtos (if rt rt 0.0) 2 8)) f)'
    "     (foreach kv al"
    '      (write-line (strcat "A|" h "|" (car kv) "|" (cdr kv)) f))))))'
    "  (setq i (1+ i))))"
    ' (if f (close f)) (close (open "{marker}" "w")) (princ))'
)

#: LISP that lets the user select rebar blocks in AutoCAD and writes their
#: handles (one per line).  Pressing Enter returns nil and writes an empty
#: file, which means "use every block of the chosen types".
_SELECT_BLOCKS_LISP = (
    "(progn (vl-load-com)"
    " (vl-catch-all-apply '(lambda ()"
    '  (prompt "\\nSelect the rebar blocks for the listofer (Enter to use all): ")'
    "  (setq ss (ssget '((0 . \"INSERT\"))) f (open \"{path}\" \"w\") i 0)"
    "  (if ss (repeat (sslength ss)"
    "   (setq e (ssname ss i))"
    "   (write-line (cdr (assoc 5 (entget e))) f)"
    "   (setq i (1+ i))))"
    "  (if f (close f))))"
    ' (if f (close f)) (close (open "{marker}" "w")) (princ))'
)

#: LISP that creates every entity of a data file (one DXF list per line).
#: ``entmake`` is native AutoCAD code, so thousands of table lines and texts
#: are drawn in one call instead of one slow COM round-trip per entity.
_DRAW_ENTITIES_LISP = (
    "(progn (setq f (open \"{path}\" \"r\"))"
    " (while (setq ln (read-line f)) (entmake (read ln)))"
    " (close f) (close (open \"{marker}\" \"w\")) (princ))"
)

#: LISP that rewrites the ``PO`` attribute of the blocks listed as
#: ``handle|newPOS`` lines in the data file.
_UPDATE_POS_LISP = (
    "(progn (vl-load-com)"
    ' (setq f (open "{path}" "r"))'
    " (while (setq ln (read-line f))"
    '  (setq p (vl-string-search "|" ln)'
    "        h (substr ln 1 p) v (substr ln (+ p 2)))"
    "  (vl-catch-all-apply '(lambda ()"
    "   (setq e (handent h))"
    "   (if e"
    "    (progn"
    '     (setq d (entget e) a (if (assoc 66 d) (entnext e) nil))'
    '     (while (and a (/= (cdr (assoc 0 (entget a))) "SEQEND"))'
    "      (setq ad (entget a))"
    '      (if (= (strcase (cdr (assoc 2 ad))) "PO")'
    "       (progn (entmod (subst (cons 1 v) (assoc 1 ad) ad)) (entupd a)))"
    "      (setq a (entnext a))))))))"
    ' (close f) (close (open "{marker}" "w")) (princ))'
)

#: LISP that asks for a point with AutoCAD's own getpoint prompt and writes
#: ``OK|x|y`` or ``CANCELLED`` before closing the marker file.
_PICK_POINT_LISP = (
    "(progn (vl-load-com)"
    ' (setq p (getpoint {prompt}) f (open "{path}" "w"))'
    ' (if p'
    '  (write-line (strcat "OK|" (rtos (car p) 2 8) "|" (rtos (cadr p) 2 8)) f)'
    '  (write-line "CANCELLED" f))'
    ' (if f (close f))'
    ' (close (open "{marker}" "w"))'
    " (princ))"
)


def _lisp_string(text: str) -> str:
    """Quote *text* as an AutoLISP string literal."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _fwd(path: Path) -> str:
    """AutoLISP reads a backslash inside a string as an escape."""
    return str(path).replace("\\", "/")


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _parse_float(text: str) -> float:
    return float(str(text).strip().replace(",", "."))


def _read_pick_result(path: Path) -> tuple[float, float] | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text.startswith("OK|"):
        return None
    parts = text.split("|")
    if len(parts) < 3:
        return None
    try:
        return _parse_float(parts[1]), _parse_float(parts[2])
    except ValueError:
        return None


def _wait_for_marker(marker: Path, timeout: float, poll: float) -> bool:
    deadline = time.monotonic() + max(float(timeout), 0.0)
    while time.monotonic() < deadline and not marker.exists():
        try:
            import pythoncom

            pythoncom.PumpWaitingMessages()
        except Exception:
            pass
        time.sleep(poll)
    return marker.exists()


def _read_scan_file(path: Path) -> list[dict[str, Any]]:
    """Parse the lines written by :data:`_BLOCK_SCAN_LISP` into entries."""
    entries: list[dict[str, Any]] = []
    by_handle: dict[str, dict[str, Any]] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        if line.startswith("B|"):
            parts = line.split("|", 7)
            if len(parts) < 8:
                continue
            _, handle, name, layer, x, y, z, rot = parts
            try:
                ip = (_parse_float(x), _parse_float(y), _parse_float(z))
            except ValueError:
                continue
            entry = {
                "id": None,
                "name": name,
                "layer": layer,
                "attrs": {},
                "ip": ip,
                "rot": _parse_float(rot) if rot.strip() else 0.0,
                "handle": handle,
                "object": None,
            }
            entries.append(entry)
            by_handle[handle] = entry
        elif line.startswith("A|"):
            parts = line.split("|", 3)
            if len(parts) < 4:
                continue
            _, handle, tag, value = parts
            entry = by_handle.get(handle)
            if entry is not None and tag.strip():
                entry["attrs"][tag.strip().upper()] = value.strip()
    return [
        entry for entry in entries
        if "DES1" in entry["attrs"] and "DES2" in entry["attrs"]
    ]


@dataclass
class FastListoferRow(LongitudinalRebarDataV2):
    """One bar parsed from block attributes, without any drawing checks."""

    kind: str = LONGITUDINAL

    def description(self) -> str:
        """Table text: ``32T20 L=650`` for a bar, ``T12@12 L=300`` for a tie."""
        if self.diameter is None:
            return ""
        length = f"L={self.length:g}" if self.length is not None else ""
        if self.kind == STIRRUP:
            return f"{self.des1.strip()} {length}".strip()
        if self.count is None:
            return f"T{self.diameter} {length}".strip()
        return f"{self.count}T{self.diameter} {length}".strip()


def pos_sort_key(pos: str | None) -> tuple[int, float, str]:
    """Sort POS numbers numerically (``2`` before ``10``), then by text."""
    text = str(pos or "").strip()
    match = re.match(r"\s*(-?\d+(?:\.\d+)?)", text)
    if match:
        return (0, float(match.group(1)), text)
    return (1, 0.0, text)



def _entry_size_key(
    entry: dict[str, Any],
) -> tuple[float, float, str, tuple[float, ...]] | None:
    """Grouping key of one cached block: diameter, length and shape.

    A straight bar and a bent bar of the same diameter and total length
    (e.g. ``TI`` 1200 cm vs ``TL40`` = 40 + 1160 cm) are different rebar
    shapes and must not share a POS, so the shape code and its bend/leg
    lengths are part of the key.
    """
    attrs = entry.get("attrs") or {}
    designation = parse_bar_designation(str(attrs.get("DES1", "") or ""))
    diameter = designation.diameter
    length = parse_length(str(attrs.get("DES2", "") or ""))
    length_cm = length[0] if length else None
    if diameter is None or length_cm is None:
        return None
    code, params = parse_shape(str(attrs.get("DES3", "") or ""))
    bends = tuple(round(float(bend), 3) for bend in shape_bends(code, params))
    return (
        float(diameter),
        round(float(length_cm), 3),
        shape_block_name(code),
        bends,
    )


def plan_renumber(
    entries: list[dict[str, Any]],
    start: int = 1,
) -> list[tuple[dict[str, Any], str]]:
    """Group the selected blocks by diameter, length and shape and number them.

    Existing ``PO`` values are ignored: every block whose ``DES1`` diameter,
    ``DES2`` length and ``DES3`` shape agree gets the same new number.
    Groups are numbered from *start* ordered by diameter, length, then
    shape; blocks without a readable diameter or length each receive their
    own number after the groups.  Pure helper so the numbering rule can be
    tested without AutoCAD.
    """
    groups: dict[tuple[float, float, str, tuple[float, ...]], list[dict[str, Any]]] = {}
    unreadable: list[dict[str, Any]] = []
    for entry in entries:
        key = _entry_size_key(entry)
        if key is None:
            unreadable.append(entry)
        else:
            groups.setdefault(key, []).append(entry)

    pairs: list[tuple[dict[str, Any], str]] = []
    number = int(start)
    for key in sorted(groups):
        for entry in groups[key]:
            pairs.append((entry, str(number)))
        number += 1
    for entry in unreadable:
        pairs.append((entry, str(number)))
        number += 1
    return pairs

class FastListoferExtractor(LongitudinalRebarExtractor):
    """Scan, parse and summarise annotation blocks without checking them."""

    data_class = FastListoferRow
    group_function_name = "group_longitudinal_rebars_by_pos"

    def __init__(
        self,
        doc: Any = None,
        unit: str = "cm",
        drawing_scale: float = 1.0,
        text_height: float | None = None,
        **kwargs: Any,
    ) -> None:
        kwargs.setdefault("block_scale", 0.0)
        super().__init__(
            doc=doc,
            unit=unit,
            drawing_scale=drawing_scale,
            **kwargs,
        )
        self.text_height = text_height
        # Cached blocks from the last scan: the dialog filters these instead
        # of going back to AutoCAD on every click.
        self.entries: list[dict[str, Any]] = []
        self.block_counts: dict[str, int] = {}

    # ------------------------------------------------------------ scanning
    def wait_for_document(self, tries: int = 120, delay: float = 0.25) -> bool:
        """Wait until AutoCAD accepts COM calls (same retry as the base)."""
        return super().wait_for_document(tries=tries, delay=delay)

    @staticmethod
    def _pump_com() -> None:
        try:
            import pythoncom

            pythoncom.PumpWaitingMessages()
        except Exception:
            pass

    def _rebind_document(self) -> None:
        try:
            acad = getattr(self, "acad", None)
            if acad is not None:
                self.doc = acad.ActiveDocument
        except Exception:
            pass

    def _with_com_retry(
        self, action: Callable[[], Any], timeout: float = DOC_RETRY_TIMEOUT
    ) -> Any:
        """Run *action*, waiting out transient AutoCAD COM rejections.

        AutoCAD briefly rejects COM calls (``RPC_E_CALL_REJECTED``) while it
        processes a batch of new entities.  Pump the COM queue, re-bind the
        document and retry until it answers or *timeout* expires.
        """
        deadline = time.monotonic() + float(timeout)
        while True:
            try:
                return action()
            except Exception as exc:
                if not _is_transient_com_error(exc) or time.monotonic() >= deadline:
                    raise
                self._pump_com()
                time.sleep(DOC_RETRY_POLL)
                self._rebind_document()

    def _doc_property(self, name: str, default: str = "") -> str:
        """Read an open-drawing property, retrying a busy AutoCAD.

        ``getattr(self.doc, "Name", "")`` failed with "Call was rejected by
        callee" right after the table entities were added, which aborted the
        Excel export.
        """
        deadline = time.monotonic() + DOC_RETRY_TIMEOUT
        while True:
            try:
                value = getattr(self.doc, name)
                return str(value) if value is not None else default
            except AttributeError:
                # A plain fake object lacks the property; a real COM wrapper
                # raising AttributeError is the transient "<unknown>.X" case.
                if not hasattr(self.doc, "_oleobj_") or time.monotonic() >= deadline:
                    return default
                self._pump_com()
                time.sleep(DOC_RETRY_POLL)
                self._rebind_document()
            except Exception as exc:
                if not _is_transient_com_error(exc) or time.monotonic() >= deadline:
                    raise
                self._pump_com()
                time.sleep(DOC_RETRY_POLL)
                self._rebind_document()

    def _select_inserts(self) -> list[Any] | None:
        """All top-level INSERT references via an AutoCAD selection set.

        Returns ``None`` when the COM selection-set API is unavailable so the
        caller can fall back to the ModelSpace loop.
        """
        try:
            ssets = self.doc.SelectionSets
        except Exception:
            return None
        try:
            import pythoncom
            import win32com.client
        except Exception:
            return None

        ss = None
        try:
            try:
                old = ssets.Item(SCAN_SELECTION_SET)
                old.Delete()
            except Exception:
                pass
            ss = ssets.Add(SCAN_SELECTION_SET)
            filter_type = win32com.client.VARIANT(
                pythoncom.VT_ARRAY | pythoncom.VT_I2, (0,)
            )
            filter_data = win32com.client.VARIANT(
                pythoncom.VT_ARRAY | pythoncom.VT_VARIANT, ("INSERT",)
            )
            ss.Select(5, None, None, filter_type, filter_data)  # acSelectionSetAll
            return [ss.Item(i) for i in range(ss.Count)]
        except Exception:
            return None
        finally:
            if ss is not None:
                try:
                    ss.Delete()
                except Exception:
                    pass

    def _iter_block_references(self):
        """Yield every top-level block reference with the fewest COM calls."""
        refs = self._select_inserts()
        if refs is not None:
            for obj in refs:
                yield obj
            return

        try:
            msp = self.doc.ModelSpace
            count = int(msp.Count)
        except Exception:
            return
        for i in range(count):
            try:
                obj = self._dispatch(msp.Item(i))
                if obj.ObjectName == "AcDbBlockReference":
                    yield obj
            except Exception:
                continue

    def scan_blocks(self, use_lisp: bool = True) -> list[dict[str, Any]]:
        """Read the annotation blocks (DES1 + DES2) once and cache them.

        The primary path runs inside AutoCAD's LISP engine (fast even for
        thousands of blocks); if that is unavailable the COM selection-set
        scan is used instead.  Leaders, drawn bars, dimensions and texts are
        never read because this listofer does not check them.
        """
        self.rebars = []
        self.wait_for_document()
        entries: list[dict[str, Any]] | None = None
        if use_lisp:
            entries = self._scan_blocks_lisp()
        if entries is None:
            entries = self._scan_blocks_com()
        return self._store_entries(entries)

    def _store_entries(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.entries = []
        self.block_index = {}
        self.block_counts = {}
        for entry in entries:
            name = str(entry.get("name", "") or "")
            self.entries.append(entry)
            self.block_index.setdefault(name, []).append(entry)
            self.block_counts[name] = self.block_counts.get(name, 0) + 1
        return self.entries

    def _scan_blocks_lisp(
        self,
        timeout: float = SCAN_TIMEOUT,
        poll: float = LISP_POLL,
    ) -> list[dict[str, Any]] | None:
        """Scan the drawing from AutoLISP; ``None`` means fall back to COM."""
        send = getattr(self.doc, "SendCommand", None)
        if send is None:
            return None
        folder = Path(tempfile.gettempdir())
        stem = f"civiltools_scan_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        target = folder / f"{stem}.txt"
        marker = folder / f"{stem}.done"
        lisp = _BLOCK_SCAN_LISP.format(path=_fwd(target), marker=_fwd(marker))
        try:
            try:
                self.doc.Activate()
            except Exception:
                pass
            send(lisp + "\n")
        except Exception:
            _unlink_quietly(target)
            _unlink_quietly(marker)
            return None
        try:
            if not _wait_for_marker(marker, timeout, poll):
                return None
            return _read_scan_file(target)
        finally:
            _unlink_quietly(target)
            _unlink_quietly(marker)

    def _scan_blocks_com(self) -> list[dict[str, Any]]:
        """COM fallback: selection-set filtered INSERT references."""
        entries: list[dict[str, Any]] = []
        for raw in self._iter_block_references():
            try:
                obj = self._dispatch(raw)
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
            name = self._block_name_of(obj)
            layer = self._block_layer_of(obj)
            try:
                rot = float(obj.Rotation)
            except Exception:
                rot = 0.0
            try:
                handle = str(obj.Handle or "")
            except Exception:
                handle = ""
            try:
                obj_id = int(obj.ObjectID)
            except Exception:
                obj_id = None
            entries.append({
                "id": obj_id,
                "name": name,
                "layer": layer,
                "attrs": attrs,
                "ip": ip,
                "rot": rot,
                "handle": handle,
                "object": obj,
            })
        return entries

    def select_blocks_lisp(
        self,
        timeout: float = PICK_TIMEOUT,
        poll: float = LISP_POLL,
    ) -> set[str] | None:
        """Let the user select rebar blocks in AutoCAD with LISP ``ssget``.

        Returns the selected block handles, an empty set when the user just
        presses Enter (use all of the types chosen in the dialog), or
        ``None`` when the selection could not be completed.
        """
        if not self.wait_for_document():
            return None
        send = getattr(self.doc, "SendCommand", None)
        if send is None:
            return set()
        folder = Path(tempfile.gettempdir())
        stem = f"civiltools_sel_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        target = folder / f"{stem}.txt"
        marker = folder / f"{stem}.done"
        lisp = _SELECT_BLOCKS_LISP.format(path=_fwd(target), marker=_fwd(marker))
        sent = False
        for attempt in range(2):
            try:
                self.focus_autocad()
                send(lisp + "\n")
                sent = True
                break
            except Exception:
                if attempt == 0:
                    self.wait_for_document(tries=4, delay=0.1)
        if not sent:
            _unlink_quietly(target)
            _unlink_quietly(marker)
            return None
        try:
            if not _wait_for_marker(marker, timeout, poll):
                return None
            try:
                text = target.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            return {
                line.strip().upper()
                for line in text.splitlines()
                if line.strip()
            }
        finally:
            _unlink_quietly(target)
            _unlink_quietly(marker)

    def pick_point(
        self,
        timeout: float = PICK_TIMEOUT,
        poll: float = LISP_POLL,
    ) -> tuple[float, float] | None:
        """Ask for the table insertion point using AutoCAD's own LISP getpoint.

        ``getpoint`` runs inside AutoCAD's command loop, so it does not fight
        with COM input state and cancels immediately on Enter/Esc (returning
        ``None``) instead of leaving the dialog waiting on a rejected COM call.
        """
        if not self.wait_for_document():
            return None
        send = getattr(self.doc, "SendCommand", None)
        if send is None:
            return None
        folder = Path(tempfile.gettempdir())
        stem = f"civiltools_pick_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        target = folder / f"{stem}.txt"
        marker = folder / f"{stem}.done"
        lisp = _PICK_POINT_LISP.format(
            prompt=_lisp_string("Specify insertion point of the listofer: "),
            path=_fwd(target),
            marker=_fwd(marker),
        )
        sent = False
        for attempt in range(2):
            try:
                self.focus_autocad()
                send(lisp + "\n")
                sent = True
                break
            except Exception:
                if attempt == 0:
                    self.wait_for_document(tries=4, delay=0.1)
        if not sent:
            _unlink_quietly(target)
            _unlink_quietly(marker)
            return None
        try:
            if not _wait_for_marker(marker, timeout, poll):
                return None
            return _read_pick_result(target)
        finally:
            _unlink_quietly(target)
            _unlink_quietly(marker)

    def entries_for_blocks(
        self, block_names: set[str] | list[str] | tuple[str, ...] | None
    ) -> list[dict[str, Any]]:
        """Cached entries whose block name is in *block_names* (case-insensitive)."""
        if not block_names:
            return list(self.entries)
        wanted = {str(name).strip().lower() for name in block_names}
        return [e for e in self.entries if str(e.get("name", "")).lower() in wanted]

    def block_summary(self) -> list[tuple[str, int]]:
        """``(block_name, count)`` for every valid annotation block type."""
        return sorted(self.block_counts.items(), key=lambda item: (-item[1], item[0]))

    # ------------------------------------------------------------- parsing
    def parse_entries(
        self, entries: list[dict[str, Any]] | None = None
    ) -> list[FastListoferRow]:
        """Parse cached entries without running any drawing checks."""
        source = self.entries if entries is None else entries
        self.leaders = []
        self._leader_for = {}
        self.rebars = []
        for entry in source:
            rd = self._parse_one(entry)
            rd.block_handle = str(entry.get("handle") or "")
            rd.kind = annotation_kind(
                rd.des1, rd.des3, length_cm=rd.length, diameter=rd.diameter
            )
            # This pass is listofer-only: drop every check/warning produced by
            # the shared parser so nothing is reported or exported as an error.
            rd.errors = []
            rd.warnings = []
            rd.error_warnings = []
            rd.info_warnings = []
            rd.complete = True
            self.rebars.append(rd)
        self.rebars.sort(key=self._sort_key)
        return self.rebars

    @staticmethod
    def _longitudinal_row_values(
        row_no: int,
        rd: LongitudinalRebarDataV2,
        dias: list[int],
    ) -> list[str]:
        values = LongitudinalRebarExtractor._longitudinal_row_values(
            row_no, rd, dias
        )
        if isinstance(rd, FastListoferRow):
            values[1] = rd.pos or "-"
            values[2] = rd.description()
        return values

    def pos_summary(self) -> list[listofer_summary.PosSummaryRow]:
        """POS summary rows (one row per POS, counts added up)."""
        items = listofer_summary.pos_items_from_rebar_data(self.rebars)
        return listofer_summary.summarize_pos_items(items)

    def grouped_rows(self) -> list[LongitudinalRebarDataV2]:
        """Full listofer rows merged by POS, ordered by POS number."""
        from civiltools.building import listofer_grouping as grouping

        rows = grouping.group_longitudinal_rebars_by_pos(self.rebars)
        for row in rows:
            if isinstance(row, FastListoferRow):
                row.kind = annotation_kind(
                    row.des1, row.des3, length_cm=row.length, diameter=row.diameter
                )
        return sorted(
            rows,
            key=lambda rd: (
                pos_sort_key(rd.pos),
                float(rd.length or 0.0),
                str(getattr(rd, "shape_code", "") or ""),
            ),
        )

    # --------------------------------------------------------- renumbering
    def apply_renumber(
        self,
        entries: list[dict[str, Any]] | None = None,
        start: int = 1,
    ) -> int:
        """Number the selected blocks by diameter and length in their ``PO``.

        Only *entries* (the selected blocks) are touched; other blocks in the
        drawing are left alone.  Blocks sharing diameter and length get the
        same new POS.  Returns the number of blocks whose attribute changed;
        the cached entries and parsed rows are updated too.
        """
        source = self.entries if entries is None else entries
        pairs = plan_renumber(source, start)
        changed: list[tuple[dict[str, Any], str]] = []
        for entry, new_pos in pairs:
            attrs = entry.setdefault("attrs", {})
            old_pos = str(attrs.get(POS_ATTRIBUTE, "") or "").strip()
            attrs[POS_ATTRIBUTE] = new_pos
            if old_pos != new_pos:
                changed.append((entry, new_pos))
        updated = self._write_pos_attributes(changed)
        pos_by_id: dict[Any, str] = {}
        pos_by_handle: dict[str, str] = {}
        for entry in source:
            pos = str((entry.get("attrs") or {}).get(POS_ATTRIBUTE, ""))
            if entry.get("id") is not None:
                pos_by_id[entry["id"]] = pos
            handle = str(entry.get("handle") or "")
            if handle:
                pos_by_handle[handle] = pos
        for rd in self.rebars:
            handle = str(getattr(rd, "block_handle", "") or "")
            block_id = getattr(rd, "block_id", None)
            if handle and handle in pos_by_handle:
                rd.pos = pos_by_handle[handle]
            elif block_id is not None and block_id in pos_by_id:
                rd.pos = pos_by_id[block_id]
        return updated

    def _write_pos_attributes(
        self, changed: list[tuple[dict[str, Any], str]]
    ) -> int:
        """Write all changed ``PO`` values, using one LISP batch if possible."""
        with_handle = [
            (entry, str(entry.get("handle") or ""), pos)
            for entry, pos in changed
        ]
        batch = [(handle, pos) for _entry, handle, pos in with_handle if handle]
        if batch and self._update_pos_lisp(batch):
            touched = len(batch)
        else:
            touched = 0
            for entry, _handle, pos in with_handle:
                if self._write_pos_attribute(entry, pos):
                    touched += 1
        return touched

    def _update_pos_lisp(self, batch: list[tuple[str, str]]) -> bool:
        """Update PO attributes of *batch* ``(handle, POS)`` pairs by LISP."""
        send = getattr(self.doc, "SendCommand", None)
        if send is None or not batch:
            return False
        folder = Path(tempfile.gettempdir())
        stem = f"civiltools_pos_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        target = folder / f"{stem}.txt"
        marker = folder / f"{stem}.done"
        lisp = _UPDATE_POS_LISP.format(path=_fwd(target), marker=_fwd(marker))
        try:
            target.write_text(
                "\n".join(f"{handle}|{pos}" for handle, pos in batch) + "\n",
                encoding="utf-8",
            )
            self.focus_autocad()
            send(lisp + "\n")
            return _wait_for_marker(marker, 30.0, LISP_POLL)
        except Exception:
            return False
        finally:
            _unlink_quietly(target)
            _unlink_quietly(marker)

    def _write_pos_attribute(self, entry: dict[str, Any], value: str) -> bool:
        """Set the PO attribute of one cached block via its handle/object."""
        block = None
        handle = str(entry.get("handle") or "")
        if handle:
            try:
                block = self.doc.HandleToObject(handle)
            except Exception:
                block = None
        if block is None:
            block = entry.get("object")
        if block is None:
            return False
        try:
            block = self._dispatch(block)
            for att in block.GetAttributes():
                try:
                    tag = str(getattr(att, "TagString", "") or "").strip().upper()
                    if tag == POS_ATTRIBUTE:
                        att.TextString = str(value)
                        return True
                except Exception:
                    continue
        except Exception:
            return False
        return False

    # -------------------------------------------------------------- paths
    def _current_doc_dir(self, doc: Any = None) -> Path:
        """Directory of the open drawing, with the same busy retry."""
        full_name = self._doc_property("FullName", "").strip()
        if full_name:
            return Path(full_name).resolve().parent
        return Path.cwd().resolve()

    def document_stem(self) -> str:
        """Open drawing name without extension (``Drawing1.dwg`` -> ``Drawing1``)."""
        name = self._doc_property("Name", "") or "drawing"
        return Path(name).stem or "drawing"

    def default_excel_path(self) -> Path:
        """``<dwg stem>.xlsx`` next to the open drawing."""
        return self._current_doc_dir(self.doc) / f"{self.document_stem()}.xlsx"

    def default_dxf_path(self) -> Path:
        """``<dwg stem>.dxf`` next to the open drawing.

        If the open drawing itself is a DXF, writing the same name would
        overwrite the source drawing, so the output gets a ``_listofer`` suffix.
        """
        dir_path = self._current_doc_dir(self.doc)
        name = self._doc_property("Name", "").lower()
        if name.endswith(".dxf"):
            return dir_path / f"{self.document_stem()}_listofer.dxf"
        return dir_path / f"{self.document_stem()}.dxf"

    def _layout_scale(self, scale: float | None = None) -> float:
        """Table scale derived from the chosen text height.

        The text height is the actual height of the table text in drawing
        units; the row height and every column width scale with it, so the
        table always keeps the same proportions as in the VBA listofer.
        """
        if scale is not None:
            return float(scale)
        height = self.text_height if self.text_height else (
            _base.DEFAULT_LONGITUDINAL_TABLE_TEXT_H
        )
        reference = (
            _base.DEFAULT_LONGITUDINAL_TABLE_CELL_H
            * _base.DEFAULT_LONGITUDINAL_TABLE_TEXT_FACTOR
        )
        return max(float(height) / reference, 0.0001)

    def _table_text_height(self, scale: float) -> float:
        return _base.resolve_text_height(
            scale,
            text_height=None,
            text_height_factor=_base.DEFAULT_LONGITUDINAL_TABLE_TEXT_FACTOR,
            cell_height=_base.DEFAULT_LONGITUDINAL_TABLE_CELL_H,
            min_text_height=_base.DEFAULT_LONGITUDINAL_TABLE_MIN_TEXT_H,
        )

    # ------------------------------------------------------------ Excel out
    def export_excel(
        self,
        path: str | Path | None = None,
        *,
        summary: bool = True,
    ) -> Path:
        """Write ``<dwg stem>.xlsx`` next to the open drawing.

        The workbook holds only the POS summary sheet (one row per POS with
        its counts added up, plus the optional steel schedule).  The long
        grouped listofer sheet is intentionally not written.
        """
        if not self.rebars:
            raise ValueError("No rebar block has been parsed; call parse_entries() first.")
        target = Path(path) if path is not None else self.default_excel_path()
        target = target.expanduser()
        if target.suffix.lower() != ".xlsx":
            target = target.with_suffix(".xlsx")
        target.parent.mkdir(parents=True, exist_ok=True)

        from openpyxl import Workbook

        wb = Workbook()
        wb.remove(wb.active)
        pos_rows = self.pos_summary()
        ws = wb.create_sheet("POS Summary")
        if pos_rows:
            self._write_pos_summary_sheet(ws, pos_rows, summary=summary)
        wb.calculation.fullCalcOnLoad = True
        wb.save(str(target))
        return target

    def _append_pos_summary_sheet(
        self,
        target: Path,
        rows: list[listofer_summary.PosSummaryRow],
        *,
        summary: bool = True,
    ) -> None:
        from openpyxl import load_workbook

        wb = load_workbook(target)
        ws = wb.create_sheet("POS Summary")
        self._write_pos_summary_sheet(ws, rows, summary=summary)
        wb.calculation.fullCalcOnLoad = True
        wb.save(str(target))

    def _write_pos_summary_sheet(
        self,
        ws: Any,
        rows: list[listofer_summary.PosSummaryRow],
        *,
        summary: bool = True,
    ) -> None:
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        thin = Side(style="thin")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hdr_fill = PatternFill("solid", fgColor="D9E1F2")
        sum_fill = PatternFill("solid", fgColor="F2F2F2")
        bold = Font(bold=True)

        totals = listofer_summary.pos_summary_totals(rows)
        dias = totals.diameters
        headers = listofer_summary.pos_summary_headers(dias)
        values = listofer_summary.pos_summary_row_values(rows, dias)
        for c, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=c, value=header)
            cell.border, cell.alignment, cell.fill, cell.font = border, center, hdr_fill, bold
        ws.freeze_panes = "A2"
        for r, row_values in enumerate(values, 2):
            for c, value in enumerate(row_values, 1):
                cell = ws.cell(row=r, column=c, value=self._xl_value(value))
                cell.border, cell.alignment = border, center
        if summary and dias:
            fixed = len(listofer_summary.POS_SUMMARY_HEADERS)
            r = len(values) + 2

            def summary_row(label: str, dia_values: list[Any], fmt: str | None = None):
                nonlocal r
                ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=fixed)
                cell = ws.cell(row=r, column=1, value=label)
                cell.border, cell.alignment, cell.fill, cell.font = border, center, sum_fill, bold
                for c in range(2, fixed + 1):
                    ws.cell(row=r, column=c).border = border
                for j, value in enumerate(dia_values):
                    cell = ws.cell(row=r, column=fixed + 1 + j, value=value)
                    cell.border, cell.alignment, cell.fill = border, center, sum_fill
                    if fmt:
                        cell.number_format = fmt
                r += 1

            summary_row(
                "TOTAL LENGTH (m)",
                [round(totals.length_m.get(d, 0.0), 2) for d in dias],
                "0.00",
            )
            summary_row(
                "TOTAL WEIGHT (Kg)",
                [round(totals.weight_kg.get(d, 0.0), 2) for d in dias],
                "0.00",
            )
            summary_row(
                "PERCENTAGE (%)",
                [round(totals.percent.get(d, 0.0), 0) for d in dias],
                "0%",
            )
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=fixed)
            cell = ws.cell(row=r, column=1, value="GRAND TOTAL (Kg)")
            cell.border, cell.alignment, cell.fill, cell.font = border, center, sum_fill, bold
            ws.merge_cells(
                start_row=r, start_column=fixed + 1, end_row=r, end_column=len(headers)
            )
            cell = ws.cell(row=r, column=fixed + 1,
                           value=round(totals.grand_weight_kg, 2))
            cell.border, cell.alignment, cell.fill = border, center, sum_fill
            cell.number_format = '0.00" Kg."'

        widths = [7, 10, 22, 14, 8, 8, 8] + [9] * len(dias)
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w

    # ------------------------------------------------------------- DXF out
    def export_dxf(
        self,
        path: str | Path | None = None,
        *,
        scale: float | None = None,
        summary: bool = True,
        pos_summary: bool = True,
        open_file: bool = False,
    ) -> Path:
        """Write ``<dwg stem>.dxf`` next to the open drawing.

        The file contains the full listofer table and, below it, the POS
        summary table; shape cells use the template's shape blocks.  With
        ``open_file`` the saved DXF is opened in its default application.
        """
        if not self.rebars:
            raise ValueError("No rebar block has been parsed; call parse_entries() first.")
        try:
            import ezdxf
        except ImportError as exc:  # pragma: no cover - dependency error
            raise ImportError(
                "ezdxf is required for DXF output. Install: pip install ezdxf"
            ) from exc

        readfile = getattr(ezdxf, "readfile", None)
        if readfile is None:
            from ezdxf import filemanagement

            readfile = filemanagement.readfile
        new = getattr(ezdxf, "new", None)
        if new is None:
            from ezdxf import filemanagement

            new = filemanagement.new

        target = Path(path) if path is not None else self.default_dxf_path()
        target = target.expanduser().resolve()
        if target.suffix.lower() != ".dxf":
            target = target.with_suffix(".dxf")
        target.parent.mkdir(parents=True, exist_ok=True)
        scale = self._layout_scale(scale)

        if self.template_path and self.template_path.exists():
            shutil.copy2(self.template_path, target)
            dxf_doc = readfile(str(target))
        else:
            dxf_doc = new("R2010")
        msp = dxf_doc.modelspace()

        cell_h = _base.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
        text_h = self._table_text_height(scale)
        dias = self._used_diameters()
        rows = self.grouped_rows()
        headers, fixed = self._longitudinal_table_headers(dias)
        widths = [w * scale for w in _base.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS] + [
            _base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH * scale for _ in dias
        ]
        if not rows:
            raise ValueError("No rebar annotation (DES1 + DES2) was found.")
        y = self._draw_one_longitudinal_table_dxf(
            msp, rows, 0.0, 0.0, widths, cell_h, text_h, dias, fixed, scale,
            title="LISTOFER", headers=headers,
        )
        if pos_summary:
            pos_rows = self.pos_summary()
            if pos_rows:
                y -= cell_h * _base.VIEW_TABLE_GAP_CELLS
                self._draw_pos_summary_dxf(
                    msp, pos_rows, 0.0, y, scale, cell_h, text_h,
                    summary=summary, title="POS SUMMARY",
                )
        dxf_doc.saveas(str(target))
        if open_file and os.name == "nt":
            try:
                os.startfile(str(target))
            except OSError:
                pass
        return target

    def _draw_pos_summary_dxf(
        self,
        msp: Any,
        rows: list[listofer_summary.PosSummaryRow],
        x0: float,
        y_top: float,
        scale: float,
        cell_h: float,
        text_h: float,
        *,
        summary: bool = True,
        title: str = "",
    ) -> float:
        totals = listofer_summary.pos_summary_totals(rows)
        dias = totals.diameters
        headers = listofer_summary.pos_summary_headers(dias)
        fixed_count = len(listofer_summary.POS_SUMMARY_HEADERS)
        base_widths = [
            _base.POS_COL_WIDTH, 14.0, _base.DESCRIPTION_COL_WIDTH,
            _base.SHAPE_COL_WIDTH, 14.0, _base.COUNT_COL_WIDTH, 14.0,
        ] + [_base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH] * len(dias)
        col_widths = [width * scale for width in base_widths]
        y = y_top
        if title:
            self._add_text_center_dxf(
                msp, title, x0 + sum(col_widths) * 0.5, y - cell_h * 0.5, text_h
            )
            y -= cell_h
        x = x0
        for width, header in zip(col_widths, headers):
            self._draw_cell_dxf(msp, x, y, width, cell_h)
            self._add_text_center_dxf(
                msp, header, x + width * 0.5, y - cell_h * 0.5, text_h
            )
            x += width
        y -= cell_h

        values = listofer_summary.pos_summary_row_values(rows, dias)
        for row, cells in zip(rows, values):
            shape_rd = self._pos_shape_row(row) if row.shape else None
            x = x0
            for col_idx, (width, cell) in enumerate(zip(col_widths, cells)):
                self._draw_cell_dxf(msp, x, y, width, cell_h)
                if col_idx == 3 and shape_rd is not None:
                    self._insert_shape_block_dxf(
                        msp, shape_rd, x, y, width, cell_h, scale
                    )
                else:
                    self._add_text_center_dxf(
                        msp, cell, x + width * 0.5, y - cell_h * 0.5, text_h
                    )
                x += width
            y -= cell_h

        label_width = sum(col_widths[:fixed_count])
        dia_widths = col_widths[fixed_count:]
        if summary and dias:
            x = x0
            for width in col_widths[:fixed_count]:
                self._draw_cell_dxf(msp, x, y, width, cell_h)
                x += width
            for width, dia in zip(dia_widths, dias):
                self._draw_cell_dxf(msp, x, y, width, cell_h)
                self._add_text_center_dxf(
                    msp, f"T{dia}", x + width * 0.5, y - cell_h * 0.5, text_h
                )
                x += width
            y -= cell_h

            def summary_row(label: str, dia_values: list[str]) -> None:
                nonlocal y
                self._draw_cell_dxf(msp, x0, y, label_width, cell_h)
                self._add_text_center_dxf(
                    msp, label, x0 + label_width * 0.5, y - cell_h * 0.5, text_h
                )
                x_cell = x0 + label_width
                for width, value in zip(dia_widths, dia_values):
                    self._draw_cell_dxf(msp, x_cell, y, width, cell_h)
                    self._add_text_center_dxf(
                        msp, value, x_cell + width * 0.5, y - cell_h * 0.5, text_h
                    )
                    x_cell += width
                y -= cell_h

            summary_row(
                "TOTAL LENGTH (m)",
                [f"{totals.length_m.get(d, 0.0):.0f}" for d in dias],
            )
            summary_row(
                "TOTAL WEIGHT (Kg)",
                [f"{totals.weight_kg.get(d, 0.0):.0f}" for d in dias],
            )
            summary_row(
                "PERCENTAGE (%)",
                [f"{totals.percent.get(d, 0.0):.0f}%" for d in dias],
            )
            self._draw_cell_dxf(msp, x0, y, label_width, cell_h)
            self._add_text_center_dxf(
                msp, "GRAND TOTAL (Kg)", x0 + label_width * 0.5,
                y - cell_h * 0.5, text_h,
            )
            dia_total_width = sum(dia_widths)
            self._draw_cell_dxf(msp, x0 + label_width, y, dia_total_width, cell_h)
            self._add_text_center_dxf(
                msp, f"{totals.grand_weight_kg:.0f} Kg.",
                x0 + label_width + dia_total_width * 0.5, y - cell_h * 0.5, text_h,
            )
            y -= cell_h
        return y

    # -------------------------------------------------------- AutoCAD draw
    def _ensure_layer(self) -> None:
        """Create the table layer, waiting out a busy AutoCAD."""
        def ensure() -> None:
            layers = self.doc.Layers
            names = {layers.Item(i).Name for i in range(layers.Count)}
            if self.layer not in names:
                layers.Add(self.layer)

        try:
            self._with_com_retry(ensure)
        except Exception as exc:
            print(f"Layer setup warning: {exc}")

    def _ensure_template_blocks(self) -> None:
        """Shape cells are rendered from template geometry, not block refs."""
        self._template_blocks_ready = True

    @staticmethod
    def _lisp_number(value: float) -> str:
        """Fixed-point LISP real (avoids scientific notation in data files)."""
        number = float(value)
        if abs(number) < 5e-9:
            return "0.0"
        text = f"{number:.8f}".rstrip("0")
        if text.endswith("."):
            text += "0"
        return text

    @staticmethod
    def _dxf_color(color: Any) -> str:
        try:
            value = int(color)
        except (TypeError, ValueError):
            return ""
        return f" (62 . {value})" if value > 0 else ""

    def _dxf_entity_list(self, etype: str, groups: list[str]) -> str:
        layer = _lisp_string(self.layer)
        body = " ".join([f'(0 . "{etype}")', f"(8 . {layer})", *groups])
        return f"({body})"

    def _line_entity(self, x1: float, y1: float, x2: float, y2: float,
                     color: Any = None) -> str:
        n = self._lisp_number
        return self._dxf_entity_list("LINE", [
            f"(10 {n(x1)} {n(y1)} 0.0)",
            f"(11 {n(x2)} {n(y2)} 0.0)" + self._dxf_color(color),
        ])

    def _text_entity(self, text: str, x: float, y: float, height: float,
                     color: Any = None, rotation_deg: float = 0.0,
                     center: bool = False) -> str:
        n = self._lisp_number
        clean = str(text).replace("\r", " ").replace("\n", " ")
        groups = [f"(10 {n(x)} {n(y)} 0.0)"]
        if center:
            groups.append(f"(11 {n(x)} {n(y)} 0.0)")
        groups.append(f"(40 . {n(height)})")
        groups.append(f"(1 . {_lisp_string(clean)})")
        if abs(float(rotation_deg)) > 1e-9:
            groups.append(f"(50 . {n(math.radians(float(rotation_deg)))})")
        if center:
            groups.extend(["(72 . 1)", "(73 . 2)"])
        groups.append(self._dxf_color(color).strip())
        return self._dxf_entity_list("TEXT", [g for g in groups if g])

    def _arc_entity(self, cx: float, cy: float, radius: float,
                    start_deg: float, end_deg: float, color: Any = None) -> str:
        n = self._lisp_number
        return self._dxf_entity_list("ARC", [
            f"(10 {n(cx)} {n(cy)} 0.0)",
            f"(40 . {n(radius)})",
            f"(50 . {n(math.radians(float(start_deg)))})",
            f"(51 . {n(math.radians(float(end_deg)))})"
            + self._dxf_color(color),
        ])

    def _circle_entity(self, cx: float, cy: float, radius: float,
                       color: Any = None) -> str:
        n = self._lisp_number
        return self._dxf_entity_list("CIRCLE", [
            f"(10 {n(cx)} {n(cy)} 0.0)",
            f"(40 . {n(radius)})" + self._dxf_color(color),
        ])

    def _template_shape_primitives(self, name: str) -> list[tuple[Any, ...]] | None:
        """Geometry of a template shape block (LINE/ARC/CIRCLE/ATTDEF)."""
        cache = getattr(self, "_fast_template_shapes", None)
        if cache is None:
            cache = {}
            names = {n.lower() for n in self.TEMPLATE_BLOCK_NAMES}
            if self.template_path and Path(self.template_path).exists():
                try:
                    ezdxf = self._get_ezdxf()
                    readfile = getattr(ezdxf, "readfile", None)
                    if readfile is None:
                        from ezdxf import filemanagement

                        readfile = filemanagement.readfile
                    tdoc = readfile(str(self.template_path))
                    for block in tdoc.blocks:
                        key = str(block.name).lower()
                        if key not in names:
                            continue
                        prims: list[tuple[Any, ...]] = []
                        for ent in block:
                            etype = ent.dxftype()
                            color = self._entity_color(ent)
                            if etype == "LINE":
                                s, e = ent.dxf.start, ent.dxf.end
                                prims.append((
                                    "line", float(s.x), float(s.y),
                                    float(e.x), float(e.y), color,
                                ))
                            elif etype == "ARC":
                                c = ent.dxf.center
                                prims.append((
                                    "arc", float(c.x), float(c.y),
                                    float(ent.dxf.radius),
                                    float(ent.dxf.start_angle),
                                    float(ent.dxf.end_angle), color,
                                ))
                            elif etype == "CIRCLE":
                                c = ent.dxf.center
                                prims.append((
                                    "circle", float(c.x), float(c.y),
                                    float(ent.dxf.radius), color,
                                ))
                            elif etype in ("TEXT", "ATTDEF"):
                                ins = ent.dxf.insert
                                tag = (
                                    str(getattr(ent.dxf, "tag", "") or "").upper()
                                    if etype == "ATTDEF" else ""
                                )
                                prims.append((
                                    "text", tag,
                                    str(getattr(ent.dxf, "text", "") or ""),
                                    float(ins.x), float(ins.y),
                                    float(getattr(ent.dxf, "height", 1.0) or 1.0),
                                    float(getattr(ent.dxf, "rotation", 0.0) or 0.0),
                                    color,
                                ))
                        cache[key] = prims
                except Exception:
                    pass
            self._fast_template_shapes = cache
        return cache.get(str(name).lower())

    def _draw_shape_in_cell(
        self,
        rd: Any,
        x: float,
        y_top: float,
        width: float,
        height: float,
        text_h: float,
        scale: float = 1.0,
    ) -> None:
        """Render the shape from template geometry into the pending batch."""
        if not getattr(self, "_collecting", False):
            super()._draw_shape_in_cell(rd, x, y_top, width, height, text_h, scale)
            return
        name = self._shape_block_name(rd)
        prims = self._template_shape_primitives(name)
        if not prims:
            return
        ins_x, ins_y, bscale = self._shape_placement_for_cell(
            name.lower(), x, y_top, width, height
        )
        attrs = self._shape_attr_values(rd)
        for prim in prims:
            kind = prim[0]
            if kind == "line":
                _, x1, y1, x2, y2, color = prim
                self._pending_shapes.append((
                    "line",
                    ins_x + x1 * bscale, ins_y + y1 * bscale,
                    ins_x + x2 * bscale, ins_y + y2 * bscale, color,
                ))
            elif kind == "arc":
                _, cx, cy, radius, a0, a1, color = prim
                self._pending_shapes.append((
                    "arc", ins_x + cx * bscale, ins_y + cy * bscale,
                    radius * bscale, a0, a1, color,
                ))
            elif kind == "circle":
                _, cx, cy, radius, color = prim
                self._pending_shapes.append((
                    "circle", ins_x + cx * bscale, ins_y + cy * bscale,
                    radius * bscale, color,
                ))
            elif kind == "text":
                _, tag, default, tx, ty, th, rot, color = prim
                value = attrs.get(tag, default) if tag else default
                if not value:
                    continue
                self._pending_shapes.append((
                    "text", str(value),
                    ins_x + tx * bscale, ins_y + ty * bscale,
                    th * bscale, rot, color,
                ))

    def _draw_entities_lisp(self, entity_lines: list[str]) -> bool:
        """Create all entity DXF lists with one AutoLISP entmake command."""
        send = getattr(self.doc, "SendCommand", None)
        if send is None or not entity_lines:
            return False
        folder = Path(tempfile.gettempdir())
        stem = f"civiltools_draw_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        target = folder / f"{stem}.txt"
        marker = folder / f"{stem}.done"
        lisp = _DRAW_ENTITIES_LISP.format(path=_fwd(target), marker=_fwd(marker))
        try:
            target.write_text(
                "\n".join(entity_lines) + "\n", encoding="utf-8"
            )
            self.focus_autocad()
            send(lisp + "\n")
            return _wait_for_marker(marker, 60.0, LISP_POLL)
        except Exception:
            return False
        finally:
            _unlink_quietly(target)
            _unlink_quietly(marker)

    def _emit_shape_com(self, shape: tuple[Any, ...]) -> None:
        """COM fallback for one shape primitive when LISP is unavailable."""
        kind = shape[0]
        try:
            if kind == "line":
                _, x1, y1, x2, y2, color = shape
                self._add_line((x1, y1, 0.0), (x2, y2, 0.0), color=color)
            elif kind == "arc":
                _, cx, cy, radius, a0, a1, color = shape
                self._add_arc(
                    (cx, cy, 0.0), radius,
                    math.radians(a0), math.radians(a1), color=color,
                )
            elif kind == "circle":
                _, cx, cy, radius, color = shape
                circle = self.doc.ModelSpace.AddCircle(
                    _base._spoint3(cx, cy, 0.0), float(radius)
                )
                circle.Layer = self.layer
                if color is not None:
                    circle.Color = color
            elif kind == "text":
                _, text, x, y, height, rot, color = shape
                txt = self.doc.ModelSpace.AddText(
                    str(text), _base._spoint3(x, y, 0.0), float(height)
                )
                txt.Layer = self.layer
                if rot:
                    txt.Rotation = math.radians(float(rot))
                if color is not None:
                    txt.Color = color
        except Exception:
            pass

    def _draw_cell(self, x: float, y_top: float, width: float, height: float) -> None:
        """Collect a table cell while drawing; flush the merged grid later."""
        if getattr(self, "_collecting", False):
            self._pending_cells.append(
                (float(x), float(y_top), float(width), float(height))
            )
            return
        super()._draw_cell(x, y_top, width, height)

    def _add_text_center(
        self,
        text: str,
        x: float,
        y: float,
        text_h: float,
        color: int | None = None,
    ) -> None:
        """Collect centered table text while drawing; emit it in one pass."""
        if getattr(self, "_collecting", False):
            if text:
                self._pending_texts.append(
                    (str(text), float(x), float(y), float(text_h), color)
                )
            return
        super()._add_text_center(text, x, y, text_h, color=color)

    def _draw_longitudinal_summary(
        self,
        dias,
        x0,
        y,
        col_widths,
        cell_h,
        text_h,
        fixed_col_count,
        rebars=None,
    ) -> float:
        if not getattr(self, "_show_table_summary", True):
            return y
        return super()._draw_longitudinal_summary(
            dias, x0, y, col_widths, cell_h, text_h, fixed_col_count,
            rebars=rebars,
        )

    @staticmethod
    def _merge_segments(
        segments: list[tuple[float, float, float]],
    ) -> list[tuple[float, float, float]]:
        """Merge touching collinear ``(coord, start, end)`` segments."""
        groups: dict[float, list[tuple[float, float]]] = {}
        for coord, start, end in segments:
            if end < start:
                start, end = end, start
            key = round(float(coord), 6)
            groups.setdefault(key, []).append((float(start), float(end)))
        merged: list[tuple[float, float, float]] = []
        for coord in sorted(groups):
            spans = sorted(groups[coord])
            cur_a, cur_b = spans[0]
            for a, b in spans[1:]:
                if a <= cur_b + 1e-6:
                    if b > cur_b:
                        cur_b = b
                else:
                    merged.append((coord, cur_a, cur_b))
                    cur_a, cur_b = a, b
            merged.append((coord, cur_a, cur_b))
        return merged

    def _emit_line(self, p1: tuple[float, float], p2: tuple[float, float]) -> None:
        def add_line() -> None:
            line = self.doc.ModelSpace.AddLine(
                _base._spoint3(p1[0], p1[1], 0.0),
                _base._spoint3(p2[0], p2[1], 0.0),
            )
            line.Layer = self.layer

        try:
            self._with_com_retry(add_line)
        except Exception:
            self._add_line((p1[0], p1[1], 0.0), (p2[0], p2[1], 0.0))

    def _emit_text(
        self,
        text: str,
        x: float,
        y: float,
        text_h: float,
        color: int | None = None,
    ) -> None:
        if not text:
            return
        def add_text() -> None:
            txt = self.doc.ModelSpace.AddText(
                str(text), _base._spoint3(x, y, 0.0), float(text_h)
            )
            txt.Alignment = 4  # acAlignmentMiddleCenter
            txt.TextAlignmentPoint = _base._spoint3(x, y, 0.0)
            txt.Layer = self.layer
            if color is not None:
                txt.Color = color

        try:
            self._with_com_retry(add_text)
        except Exception:
            pass

    def _flush_pending(self) -> None:
        """Draw the collected grid, texts and shapes in one LISP batch."""
        cells = list(self._pending_cells)
        texts = list(self._pending_texts)
        shapes = list(getattr(self, "_pending_shapes", []))
        self._pending_cells = []
        self._pending_texts = []
        self._pending_shapes = []
        horizontal: list[tuple[float, float, float]] = []
        vertical: list[tuple[float, float, float]] = []
        for x, y_top, width, height in cells:
            if width <= 0.0 or height <= 0.0:
                continue
            bottom = y_top - height
            horizontal.append((y_top, x, x + width))
            horizontal.append((bottom, x, x + width))
            vertical.append((x, bottom, y_top))
            vertical.append((x + width, bottom, y_top))
        drawn_lines: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for y, x0, x1 in self._merge_segments(horizontal):
            if x1 - x0 > 1e-9:
                drawn_lines.append(((x0, y), (x1, y)))
        for x, y0, y1 in self._merge_segments(vertical):
            if y1 - y0 > 1e-9:
                drawn_lines.append(((x, y0), (x, y1)))

        entity_lines: list[str] = []
        entity_lines.extend(
            self._line_entity(p1[0], p1[1], p2[0], p2[1])
            for p1, p2 in drawn_lines
        )
        entity_lines.extend(
            self._text_entity(text, x, y, text_h, color, center=True)
            for text, x, y, text_h, color in texts
        )
        for shape in shapes:
            kind = shape[0]
            if kind == "line":
                _, x1, y1, x2, y2, color = shape
                entity_lines.append(self._line_entity(x1, y1, x2, y2, color))
            elif kind == "arc":
                _, cx, cy, radius, a0, a1, color = shape
                entity_lines.append(
                    self._arc_entity(cx, cy, radius, a0, a1, color)
                )
            elif kind == "circle":
                _, cx, cy, radius, color = shape
                entity_lines.append(self._circle_entity(cx, cy, radius, color))
            elif kind == "text":
                _, text, x, y, height, rot, color = shape
                entity_lines.append(
                    self._text_entity(text, x, y, height, color, rotation_deg=rot)
                )
        if self._draw_entities_lisp(entity_lines):
            return
        for p1, p2 in drawn_lines:
            self._emit_line(p1, p2)
        for text, x, y, text_h, color in texts:
            self._emit_text(text, x, y, text_h, color)
        for shape in shapes:
            self._emit_shape_com(shape)

    def draw_tables(
        self,
        insert_point: tuple[float, float],
        *,
        scale: float | None = None,
        summary: bool = True,
        draw_full: bool = True,
        draw_pos: bool = True,
    ) -> dict[str, int]:
        """Draw the full listofer and the POS summary table in AutoCAD.

        The cell grid is assembled in memory and flattened into merged grid
        lines, then all texts are emitted together: a table with hundreds of
        rows costs a few hundred COM calls instead of one per cell.
        *scale* is derived from ``self.text_height`` when omitted, and
        *summary* toggles the steel schedule summary rows.
        """
        if not self.rebars:
            raise ValueError("No rebar block has been parsed; call parse_entries() first.")
        scale = self._layout_scale(scale)
        cell_h = _base.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
        text_h = self._table_text_height(scale)
        self._show_table_summary = bool(summary)
        self._pending_cells: list[tuple[float, float, float, float]] = []
        self._pending_texts: list[tuple[str, float, float, float, int | None]] = []
        self._pending_shapes: list[tuple[Any, ...]] = []
        self._collecting = True
        self._ensure_layer()
        x0, y0 = float(insert_point[0]), float(insert_point[1])
        y = y0
        full_rows = 0
        pos_rows = 0
        try:
            if draw_full:
                rows = self.grouped_rows()
                if rows:
                    dias = self._used_diameters()
                    headers, fixed = self._longitudinal_table_headers(dias)
                    widths = [
                        width * scale
                        for width in _base.DEFAULT_LONGITUDINAL_TABLE_COL_WIDTHS
                    ] + [
                        _base.DEFAULT_LONGITUDINAL_TABLE_DIA_COL_WIDTH * scale
                        for _ in dias
                    ]
                    y, full_rows = self._draw_one_longitudinal_table_acad(
                        rows, x0, y, widths, cell_h, text_h, dias, fixed, scale,
                        title="LISTOFER", headers=headers,
                    )
            if draw_pos:
                summary_rows = self.pos_summary()
                if summary_rows:
                    if full_rows:
                        y -= cell_h * _base.VIEW_TABLE_GAP_CELLS
                    pos_rows = len(summary_rows)
                    self.draw_pos_summary(
                        summary_rows,
                        (x0, y),
                        scale=scale,
                        title="POS SUMMARY",
                        cell_h=cell_h,
                        text_h=text_h,
                        show_summary=bool(summary),
                        mark_conflicts=False,
                    )
        finally:
            self._collecting = False
        self._flush_pending()
        return {"full_rows": full_rows, "pos_rows": pos_rows}

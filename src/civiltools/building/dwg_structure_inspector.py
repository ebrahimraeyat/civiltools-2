"""Inspect the structure of a column / beam rebar drawing via AutoCAD COM.

Why this module exists
----------------------
The column listofer needs facts that a screenshot cannot provide:

* are the rebar blocks nested inside a dynamic column block, or do they sit
  directly in the drawing?
* which visibility state does each dynamic block currently show?
* which ``COLUMN xx`` / ``(N Columns)`` texts belong to which block?
* how many times is a block definition referenced (the pieces of one column
  type all point at the same definition)?

This module answers those questions and prints a readable report, so the real
extractor is written against measurements instead of assumptions.

Drawing model (as confirmed on the real drawing)
------------------------------------------------
* A **sheet block** is only a frame around the drawings. Rebar blocks are not
  nested inside it; they merely sit within its bounding rectangle, so a sheet
  is a spatial filter and never a container.
* A **column block** (dynamic, e.g. ``A-P1``) may contain rebar blocks. One
  column split by height becomes several pieces that all share the same block
  name, so the block name identifies the column type.
* Short columns may have **no** column block at all: their rebar blocks sit
  directly in the sheet area.
* A rebar block carries the ``DES1`` + ``DES2`` attributes (``18T20``,
  ``L=650``).

Performance model
-----------------
A block **definition** is walked exactly once and cached, no matter how many
references point at it.  Walking it once per reference is what makes a naive
implementation take minutes on a real drawing (3 sheets x 7 columns x 3 pieces
would read the same definition dozens of times).

Coordinates
-----------
Entities inside a definition use the block's **local** coordinate system, so
they are never compared against a world-space bounding box.  The bounds filter
is applied to top-level block references only, using their insertion point and
bounding box; a definition is reported when a kept reference reaches it.

Notes
-----
* The scan is strictly **read-only**: nothing is created, modified or erased.
* ``Explode()`` is deliberately not used, because it adds temporary entities to
  the drawing database. Visibility filtering belongs to the extractor.
"""

from __future__ import annotations

import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# pywin32 keeps its DLLs outside PATH when running from a conda env.
_pywin32_system32 = os.path.join(
    os.path.dirname(os.path.dirname(os.__file__)),
    "Lib", "site-packages", "pywin32_system32",
)
if os.path.isdir(_pywin32_system32):
    os.add_dll_directory(_pywin32_system32)
    if _pywin32_system32 not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _pywin32_system32 + os.pathsep + os.environ.get("PATH", "")

import pythoncom  # noqa: E402,F401,I001
import win32com.client  # noqa: E402

from civiltools.building import longitudinal_rebar_from_dwg as _rebar_mod  # noqa: E402
from civiltools.building.longitudinal_rebar_from_dwg import (  # noqa: E402
    LongitudinalRebarFromDwg as _Base,
)
from civiltools.building.rebar_block_parsing import parse_length  # noqa: E402
from civiltools.excel_header import save_workbook  # noqa: E402


# ---------------------------------------------------------------------------
#  Patterns
# ---------------------------------------------------------------------------

# "COLUMN C3" / "COLUMN_C3".  The separator is mandatory so that the plural
# "(3 Columns)" is not mistaken for a title.
RE_COLUMN_TITLE = re.compile(r"COLUMN[\s_-]+([A-Za-z0-9_.\-]+)", re.IGNORECASE)
RE_BEAM_TITLE = re.compile(r"BEAM[\s_-]+([A-Za-z0-9_.\-]+)", re.IGNORECASE)
# "(3 Columns)" / "3 COLUMNS" / "(1 Column)"
RE_TYPE_COUNT = re.compile(r"\(?\s*(\d+)\s+COLUMNS?\s*\)?", re.IGNORECASE)

BLOCK_TYPE = "AcDbBlockReference"
TEXT_TYPES = ("AcDbText", "AcDbMText", "AcDbAttribute", "AcDbAttributeDefinition")
REBAR_TAGS = ("DES1", "DES2")

Bounds = tuple[float, float, float, float]


@dataclass
class NodeInfo:
    """One entity read from ModelSpace or from a block definition."""

    object_name: str
    object_id: int = 0
    layer: str = ""
    block_name: str = ""
    is_dynamic: bool = False
    dynamic_state: str = ""
    dynamic_props: dict[str, str] = field(default_factory=dict)
    dynamic_allowed: dict[str, list[str]] = field(default_factory=dict)
    attributes: dict[str, str] = field(default_factory=dict)
    text: str = ""
    ip: tuple[float, float] = (0.0, 0.0)
    bbox: Bounds | None = None
    depth: int = 1
    owner: str = ""          # block name whose definition holds this entity
    path: str = ""

    @property
    def is_block(self) -> bool:
        return self.object_name == BLOCK_TYPE

    @property
    def is_rebar_block(self) -> bool:
        return self.is_block and all(tag in self.attributes for tag in REBAR_TAGS)

    @property
    def des1(self) -> str:
        return self.attributes.get("DES1", "")

    @property
    def des2(self) -> str:
        return self.attributes.get("DES2", "")

    @property
    def des3(self) -> str:
        return self.attributes.get("DES3", "")


@dataclass
class DefinitionInfo:
    """One block definition, walked exactly once."""

    name: str
    entities: list[NodeInfo] = field(default_factory=list)
    nested_names: list[str] = field(default_factory=list)
    refs: int = 0
    top_refs: int = 0
    dynamic_states: set[str] = field(default_factory=set)

    @property
    def entity_count(self) -> int:
        return len(self.entities)

    @property
    def rebar_blocks(self) -> list[NodeInfo]:
        return [n for n in self.entities if n.is_rebar_block]

    @property
    def rebar_count(self) -> int:
        return len(self.rebar_blocks)

    @property
    def texts(self) -> list[NodeInfo]:
        return [n for n in self.entities if n.text]


@dataclass
class InspectionReport:
    """Everything the inspector found, plus the derived findings."""

    nodes: list[NodeInfo] = field(default_factory=list)
    sheets: list[NodeInfo] = field(default_factory=list)
    definitions: dict[str, DefinitionInfo] = field(default_factory=dict)
    titles: list[tuple[str, str, tuple[float, float]]] = field(default_factory=list)
    counts: list[tuple[int, tuple[float, float]]] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    entity_counts: Counter = field(default_factory=Counter)
    bounds_used: list[Bounds] = field(default_factory=list)
    elapsed: float = 0.0
    truncated: bool = False

    @property
    def top_level_blocks(self) -> list[NodeInfo]:
        return [n for n in self.nodes if n.is_block]

    @property
    def top_level_rebars(self) -> list[NodeInfo]:
        return [n for n in self.nodes if n.is_rebar_block]

    @property
    def rebar_blocks(self) -> list[NodeInfo]:
        """Every rebar block: top-level ones first, then per definition."""
        found = list(self.top_level_rebars)
        for name in sorted(self.definitions):
            found.extend(self.definitions[name].rebar_blocks)
        return found


class DwgStructureInspector:
    """Read-only structural report of an open AutoCAD drawing."""

    def __init__(
        self,
        doc: Any = None,
        max_depth: int = 12,
        sheet_block_name: str | None = None,
        bounds: Bounds | list[Bounds] | None = None,
        max_entities: int = 400_000,
        verbose: bool = True,
    ) -> None:
        if doc is None:
            acad = win32com.client.Dispatch("AutoCAD.Application")
            acad.Visible = True
            self.acad: Any = acad
            self.doc: Any = acad.ActiveDocument
        else:
            self.acad = getattr(doc, "Application", None)
            self.doc = doc
        self.max_depth = int(max_depth)
        self.sheet_block_name = (sheet_block_name or "").strip() or None
        self.max_entities = int(max_entities)
        self.verbose = bool(verbose)
        self.report = InspectionReport()

        if bounds is None:
            self.bounds: list[Bounds] = []
        elif isinstance(bounds, list):
            self.bounds = [tuple(b) for b in bounds]  # type: ignore[misc]
        else:
            self.bounds = [tuple(bounds)]  # type: ignore[list-item]

        self._budget = self.max_entities
        self._cache: dict[str, list[NodeInfo]] = {}
        self._ref_counts: Counter = Counter()

    # ----------------------------------------------------------- helpers
    def _definition_of(self, name: str) -> Any:
        """Return the block definition for *name*, or ``None``.

        ``EffectiveName`` must be used for dynamic blocks: their ``Name`` is an
        anonymous ``*U12`` that ``Blocks.Item`` cannot resolve.
        """
        if not name:
            return None
        try:
            return self.doc.Blocks.Item(name)
        except Exception:
            return None

    @staticmethod
    def _is_visibility_prop(name: str, allowed: list[str]) -> bool:
        """Visibility properties are named ``Visibility``, ``Visibility1`` ...

        The name is matched by prefix and confirmed by the presence of allowed
        values, because AutoCAD numbers the property when a block defines more
        than one visibility parameter.
        """
        return bool(allowed) and name.lower().startswith("visibility")

    def _read_dynamic(
        self, block_ref: Any
    ) -> tuple[bool, str, dict[str, str], dict[str, list[str]]]:
        """Return ``(is_dynamic, state, props, allowed_values)``."""
        try:
            is_dyn = bool(block_ref.IsDynamicBlock)
        except Exception:
            is_dyn = False
        if not is_dyn:
            return False, "", {}, {}

        props: dict[str, str] = {}
        allowed: dict[str, list[str]] = {}
        state = ""
        try:
            items = list(block_ref.GetDynamicBlockProperties())
        except Exception:
            return True, "", props, allowed

        for prop in items:
            try:
                name = str(prop.PropertyName)
                value = prop.Value
            except Exception:
                continue
            props[name] = str(value)
            values: list[str] = []
            try:
                raw = prop.AllowedValues
                if raw is not None:
                    values = [str(v) for v in raw]
            except Exception:
                values = []
            if values:
                allowed[name] = values
            if not state and self._is_visibility_prop(name, values):
                state = str(value)
        return True, state, props, allowed

    @staticmethod
    def _bbox_of(block_ref: Any) -> Bounds | None:
        try:
            low, high = block_ref.GetBoundingBox()
            return (float(low[0]), float(low[1]), float(high[0]), float(high[1]))
        except Exception:
            return None

    @staticmethod
    def _inside(point: tuple[float, float], bounds: Bounds, tol: float = 1e-6) -> bool:
        x, y = float(point[0]), float(point[1])
        x0, y0, x1, y1 = bounds
        return x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol

    @staticmethod
    def _intersects(a: Bounds, b: Bounds) -> bool:
        return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])

    def _collect(self, container: Any, depth: int, owner: str) -> list[NodeInfo]:
        """Read every entity of *container* once, without recursing."""
        nodes: list[NodeInfo] = []
        try:
            count = int(container.Count)
        except Exception:
            return nodes

        for index in range(count):
            if self._budget <= 0:
                self.report.truncated = True
                return nodes
            self._budget -= 1
            try:
                obj = container.Item(index)
                oname = str(obj.ObjectName)
            except Exception:
                continue

            node = NodeInfo(object_name=oname, depth=depth, owner=owner, path=owner)
            try:
                node.layer = str(obj.Layer)
            except Exception:
                pass

            if oname == BLOCK_TYPE:
                try:
                    node.object_id = int(obj.ObjectID)
                except Exception:
                    pass
                node.block_name = _Base._block_name_of(obj)
                (
                    node.is_dynamic,
                    node.dynamic_state,
                    node.dynamic_props,
                    node.dynamic_allowed,
                ) = self._read_dynamic(obj)
                try:
                    attrs, ip = _Base._read_attributes(obj)
                    node.attributes = {
                        str(k).strip().upper(): str(v).strip()
                        for k, v in (attrs or {}).items()
                    }
                    node.ip = (float(ip[0]), float(ip[1]))
                except Exception:
                    pass
                if depth == 1:
                    # Only top-level references have world coordinates.
                    node.bbox = self._bbox_of(obj)
            elif oname in TEXT_TYPES:
                try:
                    raw = obj.TextString
                    node.text = (
                        _Base.clean_mtext(raw)
                        if oname == "AcDbMText"
                        else str(raw).strip()
                    )
                except Exception:
                    pass
                try:
                    ip = obj.InsertionPoint
                    node.ip = (float(ip[0]), float(ip[1]))
                except Exception:
                    pass

            nodes.append(node)
        return nodes

    def _definition_entities(self, name: str) -> list[NodeInfo]:
        """Entities of *name*, read once and cached (cycle-safe)."""
        key = name.lower()
        if key in self._cache:
            return self._cache[key]
        self._cache[key] = []          # placeholder breaks reference cycles
        block = self._definition_of(name)
        nodes = self._collect(block, depth=2, owner=name) if block is not None else []
        self._cache[key] = nodes
        return nodes

    # -------------------------------------------------------------- scan
    def scan(self) -> InspectionReport:
        """Read ModelSpace, then every reachable definition exactly once."""
        started = time.perf_counter()
        self.report = InspectionReport()
        self._budget = self.max_entities
        self._cache = {}
        self._ref_counts = Counter()
        self._top_counts = Counter()
        self._ref_states: dict[str, set[str]] = {}

        try:
            msp = self.doc.ModelSpace
        except Exception as exc:
            self.report.warnings.append(f"cannot open ModelSpace: {exc}")
            return self.report

        if self.verbose:
            print("[inspector] reading ModelSpace ...")
        top = self._collect(msp, depth=1, owner="")
        if self.verbose:
            print(f"[inspector] {len(top)} top-level entit(ies)")

        if self.sheet_block_name:
            wanted = self.sheet_block_name.lower()
            self.report.sheets = [
                n for n in top if n.is_block and n.block_name.lower() == wanted
            ]
        else:
            self.report.sheets = [n for n in top if n.is_block]

        kept = self._filter_by_bounds(top)
        self.report.nodes = kept
        self.report.bounds_used = list(self.bounds)
        self.report.entity_counts = Counter(n.object_name for n in kept)
        if self.bounds and self.verbose:
            print(f"[inspector] {len(kept)} top-level entit(ies) inside bounds")

        queue: list[str] = []
        for node in kept:
            if node.is_block and node.block_name:
                self._ref_counts[node.block_name] += 1
                self._top_counts[node.block_name] += 1
                if node.dynamic_state:
                    self._ref_states.setdefault(node.block_name, set()).add(
                        node.dynamic_state
                    )
                if node.is_rebar_block:
                    continue        # a rebar block is a leaf, not a definition
                queue.append(node.block_name)

        seen: set[str] = set()
        while queue:
            name = queue.pop(0)
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            entities = self._definition_entities(name)
            info = DefinitionInfo(
                name=name,
                entities=entities,
                refs=self._ref_counts[name],
                top_refs=self._top_counts[name],
            )
            for node in entities:
                if node.is_block and node.block_name:
                    info.nested_names.append(node.block_name)
                    if node.dynamic_state:
                        info.dynamic_states.add(node.dynamic_state)
                    self._ref_counts[node.block_name] += 1
                    if node.dynamic_state:
                        self._ref_states.setdefault(node.block_name, set()).add(
                            node.dynamic_state
                        )
                    if node.is_rebar_block:
                        continue    # leaf: never queued as a definition
                    queue.append(node.block_name)
            info.dynamic_states.update(self._ref_states.get(name, set()))
            self.report.definitions[name] = info
            if self.verbose:
                print(
                    f"[inspector] {name!r}: {info.entity_count} entities, "
                    f"{info.rebar_count} rebar, refs={info.refs}"
                )

        self._collect_texts()
        self._verdict()
        self.report.elapsed = time.perf_counter() - started
        if self.report.truncated:
            self.report.warnings.append(
                f"stopped after max_entities={self.max_entities}; report is partial"
            )
        return self.report

    def _filter_by_bounds(self, top: list[NodeInfo]) -> list[NodeInfo]:
        """Keep the top-level entities that belong to the selected sheets.

        Nested entities are never tested: they live in block-local coordinates.
        Text entities are always kept, because there are few of them and they
        carry the COLUMN / ``(N Columns)`` labels that identify each sheet; a
        label often sits a little outside the sheet frame.
        """
        if not self.bounds:
            return top
        kept: list[NodeInfo] = []
        for node in top:
            if node.object_name in TEXT_TYPES:
                kept.append(node)
                continue
            if self._node_in_bounds(node):
                kept.append(node)
        return kept

    def _node_in_bounds(self, node: NodeInfo) -> bool:
        for bounds in self.bounds:
            if self._inside(node.ip, bounds):
                return True
            if node.bbox is not None and self._intersects(node.bbox, bounds):
                return True
        return False

    def _collect_texts(self) -> None:
        """Parse the COLUMN/BEAM titles and the '(N Columns)' counts."""
        texts = [n for n in self.report.nodes if n.text]
        for name in sorted(self.report.definitions):
            texts.extend(self.report.definitions[name].texts)

        for node in texts:
            title = RE_COLUMN_TITLE.search(node.text)
            kind = "COLUMN"
            if title is None:
                title = RE_BEAM_TITLE.search(node.text)
                kind = "BEAM"
            if title is not None:
                self.report.titles.append((kind, title.group(1), node.ip))
            count = RE_TYPE_COUNT.search(node.text)
            if count is not None:
                self.report.counts.append((int(count.group(1)), node.ip))

    # ----------------------------------------------------------- verdict
    def _verdict(self) -> None:
        """Derive the findings that decide how the extractor must be written."""
        self._verdict_rebars()
        self._verdict_definitions()
        self._verdict_texts()

    def _verdict_rebars(self) -> None:
        rep = self.report
        top_rebars = rep.top_level_rebars
        defs_with_rebars = [d for d in rep.definitions.values() if d.rebar_count]

        if not top_rebars and not defs_with_rebars:
            rep.warnings.append("no rebar block (DES1 + DES2) was found")
            return
        if top_rebars:
            rep.findings.append(
                f"{len(top_rebars)} rebar block(s) sit directly in the drawing "
                "(short columns without a column block)"
            )
        for info in sorted(defs_with_rebars, key=lambda d: d.name):
            rep.findings.append(
                f"{info.name!r}: {info.rebar_count} rebar block(s) inside the definition"
            )

    def _verdict_definitions(self) -> None:
        rep = self.report
        for name in sorted(rep.definitions):
            info = rep.definitions[name]
            if not info.rebar_count:
                continue
            rep.findings.append(
                f"{name!r}: referenced {info.refs}x "
                f"({info.top_refs}x from the drawing), {info.entity_count} entities"
            )
            if info.top_refs > 1:
                rep.findings.append(
                    f"{name!r}: {info.top_refs} pieces share this definition, so its "
                    f"{info.rebar_count} rebar block(s) are shared by all of them - "
                    "the extractor must not multiply the bar count by the pieces"
                )

    def _verdict_texts(self) -> None:
        rep = self.report
        if rep.titles and not rep.counts:
            rep.findings.append("titles found but no '(N Columns)' text")
        if rep.counts and not rep.titles:
            rep.findings.append("'(N Columns)' texts found but no COLUMN/BEAM title")
        if len(rep.counts) > len(rep.titles):
            rep.findings.append(
                f"{len(rep.counts)} count text(s) vs {len(rep.titles)} title(s): "
                "each count will have to be matched to the nearest title"
            )

    # ------------------------------------------------------------- output
    def report_text(self) -> str:
        """Render the scan result as a plain-text report."""
        rep = self.report
        lines: list[str] = []
        add = lines.append

        add("=" * 72)
        add("DWG STRUCTURE REPORT")
        add("=" * 72)
        try:
            add(f"drawing : {self.doc.Name}")
        except Exception:
            add("drawing : <unknown>")
        add(f"elapsed : {rep.elapsed:.2f} s")
        if rep.bounds_used:
            for index, (x0, y0, x1, y1) in enumerate(rep.bounds_used, 1):
                add(
                    f"bounds {index} : ({x0:.1f}, {y0:.1f}) .. ({x1:.1f}, {y1:.1f})"
                )

        add("")
        add(f"TOP-LEVEL ENTITY TYPES ({sum(rep.entity_counts.values())} in scope)")
        for name, count in rep.entity_counts.most_common():
            add(f"  {name:<26} {count}")
        if not rep.entity_counts:
            add("  <none>")

        add("")
        if self.sheet_block_name:
            add(f"SHEETS matching {self.sheet_block_name!r} ({len(rep.sheets)})")
        else:
            add(f"TOP-LEVEL BLOCKS ({len(rep.sheets)})")
        for sheet in rep.sheets:
            bbox = sheet.bbox
            extra = ""
            if bbox is not None:
                extra = (
                    f" bbox=({bbox[0]:.1f}, {bbox[1]:.1f}).."
                    f"({bbox[2]:.1f}, {bbox[3]:.1f})"
                )
            add(
                f"  {sheet.block_name!r} layer={sheet.layer!r} "
                f"at ({sheet.ip[0]:.1f}, {sheet.ip[1]:.1f}){extra}"
            )
        if not rep.sheets:
            add("  <none>")

        add("")
        add(f"DEFINITIONS ({len(rep.definitions)})   entities | rebars | refs | top-refs")
        for name in sorted(rep.definitions):
            info = rep.definitions[name]
            add(
                f"  {name:<24} entities={info.entity_count:<5} "
                f"rebars={info.rebar_count:<3} refs={info.refs:<3} "
                f"top={info.top_refs}"
            )
            if info.dynamic_states:
                add(f"    visibility states: {sorted(info.dynamic_states)}")
            if info.nested_names:
                unique = sorted(set(info.nested_names))
                add(f"    contains blocks: {unique}")
        if not rep.definitions:
            add("  <none>")

        add("")
        add(f"TITLES ({len(rep.titles)})")
        for kind, value, ip in rep.titles:
            add(f"  {kind} {value!r} at ({ip[0]:.1f}, {ip[1]:.1f})")
        if not rep.titles:
            add("  <none>")

        add("")
        add(f"TYPE COUNTS '(N Columns)' ({len(rep.counts)})")
        for count, ip in rep.counts:
            add(f"  {count} at ({ip[0]:.1f}, {ip[1]:.1f})")
        if not rep.counts:
            add("  <none>")

        add("")
        add(f"REBAR BLOCKS ({len(rep.rebar_blocks)})")
        for node in rep.top_level_rebars:
            add(
                f"  top-level  DES1={node.des1!r} DES2={node.des2!r} "
                f"DES3={node.des3!r} at ({node.ip[0]:.1f}, {node.ip[1]:.1f})"
            )
        for name in sorted(rep.definitions):
            info = rep.definitions[name]
            for node in info.rebar_blocks:
                add(
                    f"  in {name!r}  DES1={node.des1!r} DES2={node.des2!r} "
                    f"DES3={node.des3!r}"
                )
        if not rep.rebar_blocks:
            add("  <none>")

        add("")
        add("DYNAMIC PROPERTIES (one sample per block name)")
        seen: set[str] = set()
        samples: list[NodeInfo] = list(rep.top_level_blocks)
        for name in sorted(rep.definitions):
            samples.extend(rep.definitions[name].entities)
        for node in samples:
            if not node.is_dynamic or not node.block_name:
                continue
            if node.block_name in seen:
                continue
            seen.add(node.block_name)
            add(f"  {node.block_name!r}")
            for key, value in node.dynamic_props.items():
                allowed = node.dynamic_allowed.get(key)
                suffix = f"   allowed={allowed}" if allowed else ""
                marker = (
                    "   <-- VISIBILITY"
                    if key.lower().startswith("visibility") and allowed
                    else ""
                )
                add(f"    {key} = {value!r}{suffix}{marker}")
        if not seen:
            add("  <no dynamic block in scope>")

        add("")
        add("FINDINGS")
        for line in rep.findings:
            add(f"  - {line}")
        for line in rep.warnings:
            add(f"  [warn] {line}")
        if not rep.findings and not rep.warnings:
            add("  <none>")

        add("=" * 72)
        return "\n".join(lines)

    def save_report(self, path: str | Path | bool) -> Path:
        """Write :meth:`report_text` to *path* and return the resolved path."""
        path = self.resolve_output_path(path, "report", "txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.report_text(), encoding="utf-8")
        return path

    # --------------------------------------------------------- output paths
    def doc_directory(self) -> Path:
        """Folder of the DWG, or the working directory for an unsaved drawing."""
        try:
            full_name = str(getattr(self.doc, "FullName", "") or "").strip()
            if full_name:
                return Path(full_name).resolve().parent
        except Exception:
            pass
        return Path.cwd().resolve()

    def drawing_stem(self) -> str:
        """DWG file name without its extension (``Drawing4``)."""
        name = ""
        try:
            name = str(getattr(self.doc, "Name", "") or "").strip()
        except Exception:
            name = ""
        if not name:
            try:
                name = Path(str(self.doc.FullName)).name
            except Exception:
                name = ""
        stem = Path(name).stem if name else ""
        return stem or "drawing"

    def default_output_path(self, suffix: str, extension: str) -> Path:
        """``<dwg folder>/<dwg name>_<suffix>.<extension>``."""
        return self.doc_directory() / f"{self.drawing_stem()}_{suffix}.{extension}"

    def resolve_output_path(
        self,
        path: str | Path | bool,
        suffix: str,
        extension: str,
    ) -> Path:
        """Turn an export target into an absolute path.

        * ``True`` -> ``<dwg folder>/<dwg name>_<suffix>.<extension>``
        * a bare file name -> the DWG folder, prefixed with the DWG name unless
          that name is already part of it
        * a path that carries a directory -> used exactly as given
        """
        if path is True:
            return self.default_output_path(suffix, extension)

        candidate = Path(str(path)).expanduser()
        if candidate.parent not in (Path(""), Path(".")):
            return candidate.resolve()

        extension = extension.lstrip(".")
        name = candidate.name
        stem = self.drawing_stem()
        if stem.lower() not in name.lower():
            name = f"{stem}_{name}"
        target = self.doc_directory() / name
        if target.suffix.lower() != f".{extension}":
            target = target.with_suffix(f".{extension}")
        return target.resolve()

    # ------------------------------------------------------ tabular export
    def summary_rows(self) -> list[list[Any]]:
        """``[key, value]`` pairs describing the scan."""
        rep = self.report
        try:
            drawing = str(self.doc.Name)
        except Exception:
            drawing = "<unknown>"
        rows: list[list[Any]] = [
            ["drawing", drawing],
            ["elapsed (s)", round(rep.elapsed, 2)],
            ["bounds used", len(rep.bounds_used)],
            ["top-level entities", sum(rep.entity_counts.values())],
            ["definitions", len(rep.definitions)],
            ["rebar blocks", len(rep.rebar_blocks)],
            ["titles", len(rep.titles)],
            ["type counts", len(rep.counts)],
            ["truncated", "yes" if rep.truncated else "no"],
        ]
        for index, bounds in enumerate(rep.bounds_used, 1):
            rows.append([
                f"bounds {index}",
                "({:.1f}, {:.1f}) .. ({:.1f}, {:.1f})".format(*bounds),
            ])
        return rows

    def definition_rows(self) -> list[list[Any]]:
        """One row per block definition."""
        rows: list[list[Any]] = []
        for name in sorted(self.report.definitions):
            info = self.report.definitions[name]
            rows.append([
                name,
                info.entity_count,
                info.rebar_count,
                info.refs,
                info.top_refs,
                ", ".join(sorted(info.dynamic_states)) or "-",
                ", ".join(sorted(set(info.nested_names))) or "-",
            ])
        return rows

    def rebar_rows(self) -> list[list[Any]]:
        """One row per rebar block, with DES1/DES2 parsed for checking."""
        rows: list[list[Any]] = []
        for node in self.report.top_level_rebars:
            rows.append(self._rebar_row("top-level", node))
        for name in sorted(self.report.definitions):
            for node in self.report.definitions[name].rebar_blocks:
                rows.append(self._rebar_row(name, node))
        return rows

    @staticmethod
    def _rebar_row(where: str, node: NodeInfo) -> list[Any]:
        count, diameter = _Base._parse_des1(node.des1)
        parsed = parse_length(node.des2)
        length = parsed[0] if parsed else None
        weight = None
        if count and diameter and length:
            unit = _rebar_mod._unit_weight(diameter)
            weight = round(count * unit * length / 100.0, 2)
        return [
            where, node.layer, node.des1, node.des2, node.des3,
            count, diameter, length, weight,
        ]

    def title_rows(self) -> list[list[Any]]:
        return [
            [kind, value, round(ip[0], 2), round(ip[1], 2)]
            for kind, value, ip in self.report.titles
        ]

    def count_rows(self) -> list[list[Any]]:
        return [
            [count, round(ip[0], 2), round(ip[1], 2)]
            for count, ip in self.report.counts
        ]

    def finding_rows(self) -> list[list[Any]]:
        rows: list[list[Any]] = [["FINDING", line] for line in self.report.findings]
        rows.extend(["WARNING", line] for line in self.report.warnings)
        return rows

    # ------------------------------------------- reuse the listofer format
    def as_entries(self) -> list[dict[str, Any]]:
        """The scanned rebar blocks in the shape the listofer expects."""
        entries: list[dict[str, Any]] = []
        for node in self.report.rebar_blocks:
            entries.append(
                {
                    "id": node.object_id,
                    "name": node.block_name,
                    "layer": node.layer,
                    "attrs": dict(node.attributes),
                    "ip": (node.ip[0], node.ip[1], 0.0),
                    "rot": 0.0,
                    "object": None,
                }
            )
        return entries

    def listofer_extractor(self, **kwargs: Any) -> Any:
        """Build the shared listofer extractor loaded with the scanned bars.

        Reusing :class:`LongitudinalRebarExtractor` keeps the Excel layout, the
        summary rows and the AutoCAD table identical to the other listofers, so
        this report never invents a second format.
        """
        from civiltools.building.longitudinal_rebar_sheet_listofer import (
            LongitudinalRebarExtractor,
        )

        extractor = LongitudinalRebarExtractor(doc=self.doc, **kwargs)
        # The drawing already classifies bars by POS, so the summary merges by
        # POS only and checks that every bar inside a POS has the same spec.
        extractor.group_function_name = "group_longitudinal_rebars_by_pos"
        # Coordinates already come from the block itself, so no leader search.
        extractor.leaders = []
        extractor.parse_blocks(self.as_entries())
        return extractor

    def export_listofer_excel(
        self,
        path: str | Path | bool,
        view_mode: str | None = "grouped",
        **kwargs: Any,
    ) -> Path:
        """Write the listofer workbook, in the same layout as the other ones.

        The default is the **summary** view: identical bars collapse into one
        row and their counts are summed, which is what a column listofer is for.
        Pass ``view_mode="both"`` to add the per-bar table.
        """
        target = self.resolve_output_path(path, "listofer", "xlsx")
        return self.listofer_extractor(**kwargs).export_excel(target, view_mode)

    def draw_listofer(
        self,
        insert_point: tuple[float, float],
        scale: float = 1.0,
        view_mode: str | None = "grouped",
        show_warnings: bool = True,
        **kwargs: Any,
    ) -> int:
        """Draw the listofer table into the open AutoCAD drawing.

        Drawing costs a COM round-trip per cell, so a column type with hundreds
        of bars takes minutes in the ``detailed`` view.  The row counts are
        printed before drawing starts; ``view_mode='grouped'`` merges identical
        bars and is usually the readable, fast choice for a column type.
        """
        from civiltools.building import listofer_grouping as grouping

        extractor = self.listofer_extractor(**kwargs)
        try:
            group_fn = getattr(
                grouping,
                extractor.group_function_name,
                grouping.group_longitudinal_rebars,
            )
            planned = grouping.iter_listofer_views(
                extractor.rebars, group_fn, view_mode
            )
            summary = ", ".join(
                f"{label}={len(rows)} row(s)" for label, rows in planned
            )
            print(
                f"[listofer] {len(extractor.rebars)} parsed bar(s) -> {summary}"
                "; drawing in AutoCAD now ..."
            )
        except Exception:
            pass
        return extractor.draw_listofer(insert_point, scale, view_mode, show_warnings)

    # ------------------------------------------------------------ exports
    def export_excel(self, path: str | Path | bool) -> Path:
        """Write the whole report to a workbook, one sheet per table."""
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter

        path = self.resolve_output_path(path, "structure", "xlsx")
        path.parent.mkdir(parents=True, exist_ok=True)

        thin = Side(style="thin")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hdr_fill = PatternFill("solid", fgColor="D9E1F2")
        bold = Font(bold=True)

        workbook = Workbook()
        workbook.remove(workbook.active)

        def add_sheet(title, headers, rows, widths):
            sheet = workbook.create_sheet(str(title)[:31])
            for column, header in enumerate(headers, 1):
                cell = sheet.cell(row=1, column=column, value=header)
                cell.border = border
                cell.alignment = center
                cell.fill = hdr_fill
                cell.font = bold
            for row_index, row in enumerate(rows, 2):
                for column, value in enumerate(row, 1):
                    cell = sheet.cell(row=row_index, column=column, value=value)
                    cell.border = border
                    cell.alignment = center
            sheet.freeze_panes = "A2"
            for column, width in enumerate(widths, 1):
                sheet.column_dimensions[get_column_letter(column)].width = width
            return sheet

        add_sheet("Summary", ["key", "value"], self.summary_rows(), [26, 46])
        add_sheet(
            "Definitions",
            ["Definition", "Entities", "Rebar blocks", "Refs", "Top refs",
             "Visibility states", "Contains blocks"],
            self.definition_rows(),
            [24, 11, 13, 8, 10, 22, 26],
        )
        add_sheet(
            "RebarBlocks",
            ["Where", "Layer", "DES1", "DES2", "DES3", "Cnt", "Dia (mm)",
             "L (cm)", "Weight (kg)"],
            self.rebar_rows(),
            [20, 14, 18, 16, 10, 7, 9, 9, 12],
        )
        add_sheet("Titles", ["Kind", "Name", "X", "Y"],
                  self.title_rows(), [12, 22, 11, 11])
        add_sheet("TypeCounts", ["Count", "X", "Y"],
                  self.count_rows(), [9, 11, 11])
        add_sheet("Findings", ["Kind", "Text"], self.finding_rows(), [12, 110])

        save_workbook(workbook, path)
        return path

    def export_dxf(
        self, path: str | Path | bool, *, text_height: float = 2.5
    ) -> Path:
        """Draw the report tables into a new DXF file.

        Pure ezdxf output: no AutoCAD instance is needed, so the report can be
        inspected on any machine.
        """
        import ezdxf

        path = self.resolve_output_path(path, "structure", "dxf")
        path.parent.mkdir(parents=True, exist_ok=True)

        drawing = ezdxf.new("R2013", setup=True)
        msp = drawing.modelspace()
        for name, color in (("REPORT", 7), ("REPORT_HEAD", 3), ("REPORT_TITLE", 5)):
            if name not in drawing.layers:
                drawing.layers.add(name, color=color)

        tables = [
            ("SUMMARY", ["key", "value"], self.summary_rows()),
            ("DEFINITIONS",
             ["Definition", "Entities", "Rebars", "Refs", "Top", "Visibility",
              "Contains"],
             self.definition_rows()),
            ("REBAR BLOCKS",
             ["Where", "Layer", "DES1", "DES2", "DES3", "Cnt", "Dia",
              "L (cm)", "W (kg)"],
             self.rebar_rows()),
            ("TITLES", ["Kind", "Name", "X", "Y"], self.title_rows()),
            ("TYPE COUNTS", ["Count", "X", "Y"], self.count_rows()),
            ("FINDINGS", ["Kind", "Text"], self.finding_rows()),
        ]

        y = 0.0
        for title, headers, rows in tables:
            y = _draw_dxf_table(msp, 0.0, y, title, headers, rows, text_height)
            y -= text_height * 6.0

        drawing.saveas(str(path))
        return path


def _draw_dxf_table(
    msp: Any,
    x0: float,
    y_top: float,
    title: str,
    headers: list[str],
    rows: list[list[Any]],
    text_height: float = 2.5,
) -> float:
    """Draw one bordered table into *msp* and return the Y below it.

    Column widths follow the longest cell so nothing overlaps, which keeps the
    DXF readable without any measurement pass.
    """
    row_h = text_height * 2.4
    widths: list[float] = []
    for index, header in enumerate(headers):
        longest = len(str(header))
        for row in rows:
            if index < len(row) and row[index] is not None:
                longest = max(longest, len(str(row[index])))
        widths.append(
            max(longest * text_height * 0.75 + text_height * 2.0, text_height * 6.0)
        )
    total_w = sum(widths) if widths else text_height * 20.0

    y = y_top
    msp.add_text(
        title,
        dxfattribs={
            "height": text_height * 1.8,
            "layer": "REPORT_TITLE",
            "insert": (x0, y),
        },
    )
    y -= text_height * 4.0
    table_top = y

    def draw_row(values: list[Any], header: bool = False) -> None:
        nonlocal y
        msp.add_line((x0, y), (x0 + total_w, y), dxfattribs={"layer": "REPORT"})
        cursor = x0
        for index, width in enumerate(widths):
            value = values[index] if index < len(values) else ""
            text = "" if value is None else str(value)
            if text:
                msp.add_text(
                    text,
                    dxfattribs={
                        "height": text_height,
                        "layer": "REPORT_HEAD" if header else "REPORT",
                        "insert": (cursor + text_height * 0.6, y + row_h * 0.25),
                    },
                )
            cursor += width
        y -= row_h

    draw_row(headers, header=True)
    for row in rows:
        draw_row(row)

    msp.add_line((x0, y), (x0 + total_w, y), dxfattribs={"layer": "REPORT"})
    cursor = x0
    for width in widths:
        msp.add_line((cursor, table_top), (cursor, y), dxfattribs={"layer": "REPORT"})
        cursor += width
    msp.add_line((cursor, table_top), (cursor, y), dxfattribs={"layer": "REPORT"})

    return y


def sheet_bounds_all(doc: Any, sheet_block_name: str) -> list[Bounds]:
    """WCS XY extents of **every** matching sheet block reference.

    A drawing usually holds several sheets side by side; returning only the
    first one silently drops the rest of the drawing.
    """
    wanted = str(sheet_block_name or "").strip().lower()
    if not wanted:
        return []
    found: list[Bounds] = []
    try:
        msp = doc.ModelSpace
        count = int(msp.Count)
    except Exception:
        return found
    for index in range(count):
        try:
            obj = msp.Item(index)
            if str(obj.ObjectName) != BLOCK_TYPE:
                continue
            if _Base._block_name_of(obj).lower() != wanted:
                continue
            low, high = obj.GetBoundingBox()
            found.append(
                (float(low[0]), float(low[1]), float(high[0]), float(high[1]))
            )
        except Exception:
            continue
    return found


def sheet_bounds(doc: Any, sheet_block_name: str) -> Bounds | None:
    """Extents of the first matching sheet block reference, or ``None``."""
    found = sheet_bounds_all(doc, sheet_block_name)
    return found[0] if found else None


def inspect_drawing(
    doc: Any = None,
    *,
    max_depth: int = 12,
    sheet_block_name: str | None = None,
    bounds: Bounds | list[Bounds] | None = None,
    max_entities: int = 400_000,
    save_to: str | Path | bool | None = None,
    excel_to: str | Path | bool | None = None,
    structure_excel_to: str | Path | bool | None = None,
    structure_dxf_to: str | Path | bool | None = None,
    draw_at: tuple[float, float] | None = None,
    view_mode: str | None = "grouped",
    scale: float = 1.0,
    print_report: bool = True,
    verbose: bool = True,
) -> str:
    """Scan the open drawing and return the report text.

    Parameters
    ----------
    doc : COM document, optional
        An already open AutoCAD document.  When omitted, the running AutoCAD
        instance and its active document are used.
    sheet_block_name : str, optional
        Name of the sheet block.  When given and *bounds* is omitted, the
        extents of **all** matching sheets are used automatically.
    bounds : bbox or list of bboxes, optional
        Restrict the report to these rectangles.  Only top-level references are
        tested, because nested entities use block-local coordinates.
    max_entities : int
        Safety valve; the scan stops (and says so) when exceeded.
    excel_to : path or True, optional
        Listofer workbook, in the same layout as the other listofers.
    structure_excel_to, structure_dxf_to : path or True, optional
        The report tables themselves (Summary / Definitions / RebarBlocks
        / Titles / TypeCounts / Findings).

    Output paths
    ------------
    Pass ``True`` to write ``<dwg folder>/<dwg name>_<suffix>.<ext>``, which
    keeps every result next to the drawing it came from.  A bare file name
    (no directory) is also placed in the DWG folder and prefixed with the
    DWG name.  A path that carries a directory is used exactly as given.
    draw_at : (x, y), optional
        Insertion point for drawing the listofer table in AutoCAD.
    """
    if bounds is None and sheet_block_name and doc is not None:
        bounds = sheet_bounds_all(doc, sheet_block_name) or None

    inspector = DwgStructureInspector(
        doc=doc,
        max_depth=max_depth,
        sheet_block_name=sheet_block_name,
        bounds=bounds,
        max_entities=max_entities,
        verbose=verbose,
    )
    inspector.scan()
    text = inspector.report_text()
    if print_report:
        print(text)
    if save_to is not None:
        saved = inspector.save_report(save_to)
        if print_report:
            print(f"\nreport saved to {saved}")
    if excel_to is not None:
        saved_excel = inspector.export_listofer_excel(excel_to, view_mode)
        if print_report:
            print(f"listofer excel saved to {saved_excel}")
    if structure_excel_to is not None:
        saved_structure = inspector.export_excel(structure_excel_to)
        if print_report:
            print(f"structure excel saved to {saved_structure}")
    if structure_dxf_to is not None:
        saved_dxf = inspector.export_dxf(structure_dxf_to)
        if print_report:
            print(f"structure dxf saved to {saved_dxf}")
    if draw_at is not None:
        drawn = inspector.draw_listofer(draw_at, scale, view_mode)
        if print_report:
            print(f"listofer drawn in AutoCAD: {drawn} row(s)")
    return text


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m civiltools.building.dwg_structure_inspector``."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Report the block structure of the open AutoCAD drawing."
    )
    parser.add_argument("--sheet", default=None, help="sheet block name")
    parser.add_argument("--save", nargs="?", const=True, default=None,
                        help="write the text report next to the DWG")
    parser.add_argument("--excel", nargs="?", const=True, default=None,
                        help="write the listofer workbook (shared layout)")
    parser.add_argument("--structure-excel", nargs="?", const=True,
                        default=None, help="write the report tables to xlsx")
    parser.add_argument("--structure-dxf", nargs="?", const=True,
                        default=None, help="write the report tables to DXF")
    parser.add_argument("--max-entities", type=int, default=400_000)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    doc = win32com.client.Dispatch("AutoCAD.Application").ActiveDocument
    inspect_drawing(
        doc=doc,
        sheet_block_name=args.sheet,
        max_entities=args.max_entities,
        save_to=args.save,
        excel_to=args.excel,
        structure_excel_to=args.structure_excel,
        structure_dxf_to=args.structure_dxf,
        verbose=not args.quiet,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
OCC viewer widget — wraps pythonocc qtViewer3d and manages displayed shapes.

Bridges the BuildingModel data classes to OCC display shapes.
"""

from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget

from OCC.Display.backend import load_backend

load_backend("pyside6")

from OCC.Display.qtDisplay import qtViewer3d  # noqa: E402

from civiltools.core import BuildingModel, StructuralElement
from civiltools.core.selection import pick_polygon, projected_screen_polygons, rect_select
from civiltools.core.wall_loads import (
    WALL_DISPLAY_THICKNESS,
    frame_prism_corners_of,
    wall_segment_on_beam,
    wall_volume_corners,
)
from civiltools.viewer.shapes import (
    make_column,
    make_beam,
    make_floor_slab,
    make_wall,
    make_axis_line,
    make_section_extrusion,
    make_polygon_face,
    make_wall_volume,
    COLORS,
    TRANSPARENCY,
)


class OccViewerWidget(qtViewer3d):
    """Enhanced OCC viewer with structural-element display management.

    Tracks displayed AIS shapes per (story, element_type) for quick
    visibility toggling.  In wall mode (``set_selection_enabled(True)``) the
    left mouse button selects beams and drawn walls with AutoCAD-style
    single-click and box rules (left-to-right window, right-to-left crossing);
    selected beams are recoloured magenta, selected walls orange.  Drawn beam
    walls are shown as teal volumes; Delete asks to remove the selected walls
    and right-clicking a wall asks to edit its height.
    """

    selectionChanged = Signal(list)  # noqa: N815 - Qt signal name
    wallSelectionChanged = Signal(list)  # noqa: N815 - Qt signal name
    wallDeleteRequested = Signal(list)  # noqa: N815 - Qt signal name
    wallHeightEditRequested = Signal(int)  # noqa: N815 - Qt signal name

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # { story_name: { element_type: [(ais_handle, label), …] } }
        self._shapes: dict[str, dict[str, list]] = {}
        self._story_vis: dict[str, bool] = {}
        self._type_vis: dict[str, bool] = {
            "beam": True, "column": True, "wall": True,
            "floor": True, "brace": True, "opening": True, "beam_wall": True,
        }
        # Keep the Viewer3d created by qtBaseViewer.__init__; InitDriver needs it.
        self._initialized = False
        self._wireframe = False
        self._model: BuildingModel | None = None

        # Beam selection / wall-drawing state
        self._selection_enabled = False
        self._selected: list[str] = []
        self._highlighted: set[str] = set()
        self._beam_ais: dict[str, object] = {}
        self._beam_story: dict[str, str] = {}
        self._prism_corners: dict[str, list[tuple[float, float, float]]] = {}
        self._wall_ais: list = []
        # Wall selection state: wall index in model.beam_walls -> display data
        self._wall_items: dict[int, object] = {}
        self._wall_corners: dict[int, list[tuple[float, float, float]]] = {}
        self._wall_story: dict[int, str] = {}
        self._selected_walls: list[int] = []
        self._highlighted_walls: set[int] = set()
        self._select_press: tuple[int, int] | None = None
        self._select_current: tuple[int, int] | None = None
        self._select_dragging = False
        self._select_additive = False
        self._right_rotating = False
        self._right_press: tuple[int, int] | None = None
        self._right_moved = False
        # AIS_RubberBand shown in the OCC view while box-selecting (the widget
        # is a native OCC window, so QPainter cannot paint an overlay on it).
        self._rubber_band = None
        self._rubber_band_shown = False

    # Guard against events before InitDriver — the base qtViewer3d
    # accesses self._display (not created until InitDriver) in
    # resize/paint/mouse events.
    def _guard(self) -> bool:
        return self._initialized and self._display is not None

    def resizeEvent(self, event):
        if self._guard():
            super().resizeEvent(event)

    def paintEvent(self, event):
        if not self._guard():
            return
        super().paintEvent(event)

    def mouseMoveEvent(self, event):
        if not self._guard():
            return
        if self._right_rotating:
            if event.buttons() & Qt.MouseButton.RightButton:
                x = int(event.position().x())
                y = int(event.position().y())
                if self._right_press is not None:
                    px, py = self._right_press
                    if math.hypot(x - px, y - py) >= 3.0:
                        self._right_moved = True
                ox, oy = self._to_occ_pixels((x, y))
                try:
                    self._display.Rotation(int(round(ox)), int(round(oy)))
                except Exception:  # noqa: BLE001 - rotation is cosmetic
                    pass
            event.accept()
            return
        if self._selection_enabled and self._select_press is not None:
            x = int(event.position().x())
            y = int(event.position().y())
            self._select_current = (x, y)
            sx, sy = self._select_press
            if math.hypot(x - sx, y - sy) >= 3.0:
                self._select_dragging = True
            self._update_selection_box()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if not self._guard():
            return
        if self._selection_enabled and event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            pos = (int(event.position().x()), int(event.position().y()))
            self._select_press = pos
            self._select_current = pos
            self._select_dragging = False
            self._select_additive = bool(
                event.modifiers()
                & (
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.ShiftModifier
                )
            )
            event.accept()
            return
        if self._selection_enabled and event.button() == Qt.MouseButton.RightButton:
            # Left drag selects beams/walls in wall mode, so right drag rotates;
            # a right click without dragging edits the wall height.
            self.setFocus()
            self._right_press = (
                int(event.position().x()), int(event.position().y()),
            )
            self._right_moved = False
            ox, oy = self._to_occ_pixels(self._right_press)
            self._right_rotating = True
            try:
                self._display.StartRotation(int(round(ox)), int(round(oy)))
            except Exception:  # noqa: BLE001 - rotation is cosmetic
                pass
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._guard():
            return
        if (
            self._right_rotating
            and event.button() == Qt.MouseButton.RightButton
        ):
            self._right_rotating = False
            moved = self._right_moved
            press = self._right_press
            self._right_moved = False
            self._right_press = None
            if not moved and press is not None:
                self._handle_wall_right_click(press)
            event.accept()
            return
        if (
            self._selection_enabled
            and self._select_press is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            start = self._select_press
            end = (int(event.position().x()), int(event.position().y()))
            dragging = self._select_dragging
            additive = self._select_additive
            self._select_press = None
            self._select_current = None
            self._select_dragging = False
            self._hide_selection_box()
            if dragging:
                self.select_in_rect(start, end, additive=additive)
            else:
                self.pick_at(end, additive=additive)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self._guard():
            super().wheelEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt API name
        if self._selection_enabled and event.key() == Qt.Key.Key_Delete:
            if self._selected_walls:
                self.wallDeleteRequested.emit(list(self._selected_walls))
                event.accept()
                return
        if (
            self._selection_enabled
            and event.key() == Qt.Key.Key_Escape
            and (self._selected or self._selected_walls)
        ):
            self._set_selection([])
            self._set_wall_selection([])
            event.accept()
            return
        if self._guard():
            super().keyPressEvent(event)

    def _selection_box_rect(self) -> tuple[int, int, int, int] | None:
        """Rubber-band rectangle in OCC device pixels (y origin bottom-left)."""
        if not self._select_dragging:
            return None
        if self._select_press is None or self._select_current is None:
            return None
        dpr = self._pixel_ratio()
        height = self.height() * dpr
        x0, y0 = self._select_press
        x1, y1 = self._select_current
        xa = int(round(x0 * dpr))
        xb = int(round(x1 * dpr))
        ya = int(round(height - y0 * dpr))
        yb = int(round(height - y1 * dpr))
        if xa > xb:
            xa, xb = xb, xa
        if ya > yb:
            ya, yb = yb, ya
        return xa, ya, xb, yb

    def _update_selection_box(self):
        """Show / update the OCC rubber band while box-selecting."""
        if not self._guard():
            return
        rect = self._selection_box_rect()
        if rect is None:
            self._hide_selection_box()
            return
        xa, ya, xb, yb = rect
        x0, y0 = self._select_press
        x1, y1 = self._select_current
        crossing = x1 < x0
        try:
            from OCC.Core.AIS import AIS_RubberBand
            from OCC.Core.Aspect import Aspect_TypeOfLine
            from OCC.Core.Quantity import Quantity_Color, Quantity_TOC_RGB

            if self._rubber_band is None:
                self._rubber_band = AIS_RubberBand(
                    Quantity_Color(0.1, 0.3, 0.9, Quantity_TOC_RGB),
                    Aspect_TypeOfLine.Aspect_TOL_SOLID,
                    2.0,
                )
                self._rubber_band.SetFillColor(
                    Quantity_Color(0.1, 0.3, 0.9, Quantity_TOC_RGB)
                )
                self._rubber_band.SetFillTransparency(0.85)
            rb = self._rubber_band
            if crossing:
                color = Quantity_Color(0.1, 0.6, 0.2, Quantity_TOC_RGB)
                rb.SetLineColor(color)
                rb.SetFillColor(color)
                rb.SetLineType(Aspect_TypeOfLine.Aspect_TOL_DASH)
            else:
                color = Quantity_Color(0.1, 0.3, 0.9, Quantity_TOC_RGB)
                rb.SetLineColor(color)
                rb.SetFillColor(color)
                rb.SetLineType(Aspect_TypeOfLine.Aspect_TOL_SOLID)
            rb.SetRectangle(xa, ya, xb, yb)
            ctx = self._context()
            if not self._rubber_band_shown:
                # SetRectangle must precede Display to give the band a size.
                ctx.Display(rb, False)
                self._rubber_band_shown = True
            else:
                ctx.Redisplay(rb, False)
            ctx.UpdateCurrentViewer()
        except Exception:  # noqa: BLE001 - overlay is cosmetic
            pass

    def _hide_selection_box(self):
        if not self._rubber_band_shown or self._rubber_band is None:
            return
        try:
            ctx = self._context()
            ctx.Erase(self._rubber_band, False)
            ctx.UpdateCurrentViewer()
        except Exception:  # noqa: BLE001 - overlay is cosmetic
            pass
        self._rubber_band_shown = False

    # ── Initialization ────────────────────────────────────────────────

    def init_viewer(self):
        """Call once after the widget is mapped on screen."""
        if self._initialized:
            return
        self._initialized = True
        self.InitDriver()

        # Background gradient
        try:
            self._display.set_bg_gradient_color(
                [217, 230, 242], [130, 150, 172],
            )
        except Exception:
            pass

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    # ── Model loading ─────────────────────────────────────────────────

    def load_model(self, model: BuildingModel):
        """Display all elements from a BuildingModel."""
        if not self._initialized:
            self.init_viewer()

        self._model = model
        self._shapes.clear()
        self._story_vis.clear()
        self._beam_ais.clear()
        self._beam_story.clear()
        self._prism_corners.clear()
        self._wall_ais = []
        self._wall_items.clear()
        self._wall_corners.clear()
        self._wall_story.clear()
        self._highlighted = set()
        self._highlighted_walls = set()
        self._rubber_band = None
        self._rubber_band_shown = False
        had_selection = bool(self._selected)
        had_wall_selection = bool(self._selected_walls)
        self._selected = []
        self._selected_walls = []
        if self._display is not None:
            self._display.EraseAll()

        # Prepare story buckets
        for story in model.stories:
            self._story_vis[story.name] = True
            self._shapes[story.name] = self._empty_buckets()

        # Grid axes
        for ax in model.axes:
            edge = make_axis_line(ax.start, ax.end)
            self._display.DisplayShape(
                edge, color=COLORS["axis"], update=False,
            )

        # Elements
        for elem in model.elements:
            shape = self._build_shape(elem)
            if shape is None:
                continue
            et = elem.element_type
            clr = COLORS.get(et, COLORS["beam"])
            trans = TRANSPARENCY.get(et, 0.0)
            result = self._display.DisplayShape(
                shape, color=clr, transparency=trans, update=False,
            )
            ais = result[0] if isinstance(result, (list, tuple)) else result
            if elem.story not in self._shapes:
                self._story_vis[elem.story] = True
                self._shapes[elem.story] = self._empty_buckets()
            bucket = self._shapes[elem.story]
            if et not in bucket:
                bucket[et] = []
            bucket[et].append((ais, elem.label))
            if et == "beam":
                self._beam_ais[elem.uid] = ais
                self._beam_story[elem.uid] = elem.story
                try:
                    self._prism_corners[elem.uid] = frame_prism_corners_of(elem)
                except Exception:  # noqa: BLE001 - geometry must not block the view
                    self._prism_corners.pop(elem.uid, None)

        self._refresh_walls(model, update=False)
        self._display.FitAll()
        self._display.View_Iso()
        self._display.Repaint()
        if had_selection:
            self.selectionChanged.emit([])
        if had_wall_selection:
            self.wallSelectionChanged.emit([])

    @staticmethod
    def _empty_buckets() -> dict[str, list]:
        return {
            "beam": [], "column": [], "wall": [], "floor": [],
            "brace": [], "opening": [], "beam_wall": [],
        }

    def clear_model(self):
        """Remove all displayed shapes."""
        if self._display:
            self._display.EraseAll()
        self._shapes.clear()
        self._story_vis.clear()
        self._beam_ais.clear()
        self._beam_story.clear()
        self._prism_corners.clear()
        self._wall_ais = []
        self._wall_items.clear()
        self._wall_corners.clear()
        self._wall_story.clear()
        self._highlighted = set()
        self._highlighted_walls = set()
        self._rubber_band = None
        self._rubber_band_shown = False
        had_selection = bool(self._selected)
        had_wall_selection = bool(self._selected_walls)
        self._selected = []
        self._selected_walls = []
        self._model = None
        if had_selection:
            self.selectionChanged.emit([])
        if had_wall_selection:
            self.wallSelectionChanged.emit([])

    # ── Shape factory ─────────────────────────────────────────────────

    @staticmethod
    def _build_shape(elem: StructuralElement):
        """Convert a StructuralElement to a TopoDS_Shape."""
        et = elem.element_type
        sp, ep = elem.start_point, elem.end_point
        props = elem.properties

        if et in ("beam", "column", "brace") and (
            props.get("local2") is not None
            or props.get("section_shape") is not None
            or et == "brace"
        ):
            return make_section_extrusion(
                sp,
                ep,
                local2=props.get("local2"),
                local3=props.get("local3"),
                shape=props.get("section_shape") or "R",
                width=elem.width or props.get("width", 0.30),
                height=elem.depth or props.get("depth", 0.50),
                tw=props.get("tw"),
                tf=props.get("tf"),
                insertion_offset=props.get("insertion_offset", (0.0, 0.0)),
                rotation=props.get("rotation", 0.0),
                is_column=(et == "column"),
            )

        if et == "column":
            z_base = sp[2]
            height = ep[2] - sp[2] if ep[2] > sp[2] else props.get("height", 3.0)
            bx = elem.width or props.get("bx", 0.50)
            by = elem.depth or props.get("by", 0.50)
            return make_column(sp[0], sp[1], z_base, height, bx, by)

        if et == "beam":
            z_top = sp[2] if sp[2] == ep[2] else max(sp[2], ep[2])
            w = elem.width or props.get("width", 0.30)
            d = elem.depth or props.get("depth", 0.50)
            return make_beam(sp[0], sp[1], ep[0], ep[1], z_top, w, d)

        if et in ("floor", "wall", "opening") and elem.vertices and len(elem.vertices) >= 3:
            face = make_polygon_face(elem.vertices)
            if face is not None:
                return face

        if et == "floor":
            # Use vertices if available (for non-rectangular)
            # Otherwise fall back to start/end bounding box
            x1, y1, _ = sp
            x2, y2, _ = ep
            z_top = sp[2]
            thick = elem.thickness or props.get("thickness", 0.25)
            return make_floor_slab(x1, y1, x2, y2, z_top, thick)

        if et == "wall":
            x1, y1, _ = sp
            x2, y2, _ = ep
            z_base = sp[2]
            height = props.get("height", ep[2] - sp[2] if ep[2] != sp[2] else 3.0)
            thick = elem.thickness or props.get("thickness", 0.20)
            return make_wall(x1, y1, x2, y2, z_base, height, thick, elem.openings)

        return None

    # ── Beam walls (drawn on selected beams) ──────────────────────────

    def refresh_walls(self, model: BuildingModel | None = None):
        """Rebuild the displayed teal wall volumes from ``model.beam_walls``."""
        if model is not None:
            self._model = model
        model = self._model
        if not self._guard() or model is None:
            return
        ctx = self._context()
        for ais in self._wall_ais:
            try:
                ctx.Remove(ais, False)
            except Exception:  # noqa: BLE001 - fall back to hiding
                try:
                    ctx.Erase(ais, False)
                except Exception:  # noqa: BLE001
                    pass
        self._wall_ais = []
        had_wall_selection = bool(self._selected_walls)
        self._selected_walls = []
        self._highlighted_walls = set()
        self._wall_items.clear()
        self._wall_corners.clear()
        self._wall_story.clear()
        self._refresh_walls(model, update=True)
        ctx.UpdateCurrentViewer()
        if had_wall_selection:
            self.wallSelectionChanged.emit([])

    def _refresh_walls(self, model: BuildingModel, update: bool = True):
        """Build AIS wall volumes; the old walls must already be removed."""
        for bucket in self._shapes.values():
            bucket["beam_wall"] = []
        self._wall_items.clear()
        self._wall_corners.clear()
        self._wall_story.clear()
        beams = {e.uid: e for e in model.elements if e.element_type == "beam"}
        ctx = self._context() if update else None
        for index, wall in enumerate(model.beam_walls):
            beam = beams.get(wall.beam_uid)
            if beam is None:
                continue
            segment = wall_segment_on_beam(beam, wall)
            if segment is None:
                continue
            p1, p2 = segment
            corners = wall_volume_corners(
                p1, p2, wall.height, WALL_DISPLAY_THICKNESS,
            )
            shape = make_wall_volume(
                p1, p2, wall.height, WALL_DISPLAY_THICKNESS,
            )
            if shape is None or len(corners) < 8:
                continue
            result = self._display.DisplayShape(
                shape, color=COLORS["beam_wall"],
                transparency=TRANSPARENCY["beam_wall"], update=False,
            )
            ais = result[0] if isinstance(result, (list, tuple)) else result
            self._wall_ais.append(ais)
            self._wall_items[index] = ais
            self._wall_corners[index] = corners
            self._wall_story[index] = beam.story
            story = beam.story
            if story not in self._shapes:
                self._story_vis.setdefault(story, True)
                self._shapes[story] = self._empty_buckets()
            self._shapes[story]["beam_wall"].append((ais, beam.label))
            if ctx is not None:
                if self._wireframe:
                    ctx.SetDisplayMode(ais, 0, False)
                if not self._story_vis.get(story, True) or not self._type_vis.get(
                    "beam_wall", True
                ):
                    ctx.Erase(ais, False)

    # ── Beam selection (wall-drawing mode) ────────────────────────────

    @property
    def selection_enabled(self) -> bool:
        return self._selection_enabled

    def set_selection_enabled(self, enabled: bool):
        """When enabled, left mouse selects beams/walls instead of rotating."""
        enabled = bool(enabled)
        if enabled == self._selection_enabled:
            return
        self._selection_enabled = enabled
        self._select_press = None
        self._select_current = None
        self._select_dragging = False
        self._right_rotating = False
        self._right_press = None
        self._right_moved = False
        self._hide_selection_box()
        if enabled:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.unsetCursor()
            if self._selected:
                self._set_selection([])
            if self._selected_walls:
                self._set_wall_selection([])

    def selected_uids(self) -> list[str]:
        return list(self._selected)

    def selected_walls(self) -> list[int]:
        """Indices into ``model.beam_walls`` of the selected walls."""
        return list(self._selected_walls)

    def set_selected_uids(self, uids):
        """Highlight *uids* without emitting selectionChanged."""
        new = [uid for uid in dict.fromkeys(uids) if uid in self._beam_ais]
        if new == self._selected:
            return
        self._selected = new
        self._apply_highlight()

    def set_selected_walls(self, indices):
        """Highlight wall indices without emitting wallSelectionChanged."""
        new = [
            int(i) for i in dict.fromkeys(indices)
            if int(i) in self._wall_items
        ]
        if new == self._selected_walls:
            return
        self._selected_walls = new
        self._apply_wall_highlight()

    def wall_at(self, pos) -> int | None:
        """Index of the visible wall under widget point *pos* (or None)."""
        point = self._to_occ_pixels(pos)
        polygons = self._visible_wall_polygons()
        if not polygons:
            return None
        key = pick_polygon(point, polygons, tolerance=6.0 * self._pixel_ratio())
        if key is None:
            return None
        try:
            return int(key)
        except (TypeError, ValueError):
            return None

    def pick_at(self, pos, additive: bool = False) -> list[str]:
        """Pick the wall or beam under widget point *pos* (logical pixels)."""
        wall_index = self.wall_at(pos)
        if wall_index is not None:
            self._pick_wall(wall_index, additive)
            return list(self._selected)
        point = self._to_occ_pixels(pos)
        polygons = self._visible_beam_polygons()
        uid = pick_polygon(point, polygons, tolerance=6.0 * self._pixel_ratio())
        if uid is None:
            if not additive:
                self._set_selection([])
                self._set_wall_selection([])
            return list(self._selected)
        if additive:
            if uid in self._selected:
                new = [u for u in self._selected if u != uid]
            else:
                new = [*self._selected, uid]
        else:
            new = [uid]
            self._set_wall_selection([])
        self._set_selection(new)
        return list(self._selected)

    def _pick_wall(self, wall_index: int, additive: bool):
        if additive:
            if wall_index in self._selected_walls:
                new = [i for i in self._selected_walls if i != wall_index]
            else:
                new = [*self._selected_walls, wall_index]
        else:
            new = [wall_index]
            self._set_selection([])
        self._set_wall_selection(new)

    def _handle_wall_right_click(self, pos):
        wall_index = self.wall_at(pos)
        if wall_index is None:
            return
        self._set_wall_selection([wall_index])
        self.wallHeightEditRequested.emit(wall_index)

    def select_in_rect(self, start, end, additive: bool = False) -> list[str]:
        """Box-select visible beams and walls using AutoCAD rules.

        *start* and *end* are widget logical pixel points.
        """
        p_start = self._to_occ_pixels(start)
        p_end = self._to_occ_pixels(end)
        polygons = self._visible_beam_polygons()
        if polygons:
            hit, _crossing = rect_select(polygons, p_start, p_end)
        else:
            hit = []
        wall_polygons = self._visible_wall_polygons()
        if wall_polygons:
            wall_keys, _crossing = rect_select(wall_polygons, p_start, p_end)
        else:
            wall_keys = []
        wall_hit: list[int] = []
        for key in wall_keys:
            try:
                wall_hit.append(int(key))
            except (TypeError, ValueError):
                continue
        if additive:
            new = list(self._selected)
            for uid in hit:
                if uid not in new:
                    new.append(uid)
            new_walls = list(self._selected_walls)
            for index in wall_hit:
                if index not in new_walls:
                    new_walls.append(index)
        else:
            new = hit
            new_walls = wall_hit
        self._set_selection(new)
        self._set_wall_selection(new_walls)
        return list(self._selected)

    def _set_selection(self, uids):
        new = [uid for uid in dict.fromkeys(uids) if uid in self._beam_ais]
        if new == self._selected:
            return
        self._selected = new
        self._apply_highlight()
        self.selectionChanged.emit(list(self._selected))

    def _set_wall_selection(self, indices):
        new = [
            int(i) for i in dict.fromkeys(indices)
            if int(i) in self._wall_items
        ]
        if new == self._selected_walls:
            return
        self._selected_walls = new
        self._apply_wall_highlight()
        self.wallSelectionChanged.emit(list(self._selected_walls))

    def _apply_highlight(self):
        if not self._guard():
            return
        ctx = self._context()
        wanted = set(self._selected)
        changed = wanted ^ self._highlighted
        for uid in changed:
            ais = self._beam_ais.get(uid)
            if ais is None:
                continue
            try:
                ais.SetColor(
                    COLORS["selected"] if uid in wanted else COLORS["beam"]
                )
                ctx.Redisplay(ais, False)
            except Exception:  # noqa: BLE001 - highlighting is cosmetic
                pass
        self._highlighted = wanted
        ctx.UpdateCurrentViewer()

    def _apply_wall_highlight(self):
        if not self._guard():
            return
        ctx = self._context()
        wanted = set(self._selected_walls)
        changed = wanted ^ self._highlighted_walls
        for index in changed:
            ais = self._wall_items.get(index)
            if ais is None:
                continue
            try:
                ais.SetColor(
                    COLORS["selected_wall"]
                    if index in wanted
                    else COLORS["beam_wall"]
                )
                ctx.Redisplay(ais, False)
            except Exception:  # noqa: BLE001 - highlighting is cosmetic
                pass
        self._highlighted_walls = wanted
        ctx.UpdateCurrentViewer()

    def _pixel_ratio(self) -> float:
        try:
            return float(self.devicePixelRatioF())
        except Exception:  # noqa: BLE001
            return 1.0

    def _to_occ_pixels(self, pos) -> tuple[float, float]:
        dpr = self._pixel_ratio()
        return (float(pos[0]) * dpr, float(pos[1]) * dpr)

    def _beam_visible(self, uid: str) -> bool:
        story = self._beam_story.get(uid)
        if story is None:
            return False
        if not self._story_vis.get(story, True):
            return False
        return bool(self._type_vis.get("beam", True))

    def _wall_visible(self, index: int) -> bool:
        if index not in self._wall_items:
            return False
        story = self._wall_story.get(index)
        if story is None:
            return False
        if not self._story_vis.get(story, True):
            return False
        return bool(self._type_vis.get("beam_wall", True))

    def _screen_projector(self):
        view = self._display.View

        def project(point):
            try:
                xp, yp = view.Convert(
                    float(point[0]), float(point[1]), float(point[2])
                )
            except Exception:  # noqa: BLE001 - off-screen / invalid point
                return (0.0, 0.0)
            return (float(xp), float(yp))

        return project

    def _visible_beam_polygons(self) -> dict[str, list[tuple[float, float]]]:
        """Screen-space (OCC pixel) convex hull of every visible beam."""
        if not self._guard():
            return {}
        corners = {
            uid: pts
            for uid, pts in self._prism_corners.items()
            if self._beam_visible(uid)
        }
        if not corners:
            return {}
        return projected_screen_polygons(corners, self._screen_projector())

    def _visible_wall_polygons(self) -> dict[str, list[tuple[float, float]]]:
        """Screen-space (OCC pixel) convex hull of every visible wall."""
        if not self._guard():
            return {}
        corners = {
            str(index): pts
            for index, pts in self._wall_corners.items()
            if self._wall_visible(index)
        }
        if not corners:
            return {}
        return projected_screen_polygons(corners, self._screen_projector())

    # ── Visibility ────────────────────────────────────────────────────

    def _context(self):
        return self._display.Context

    def toggle_element_type(self, etype: str, visible: bool):
        """Show / hide all elements of a given type across all stories."""
        self._type_vis[etype] = visible
        ctx = self._context()
        for sn, story_shapes in self._shapes.items():
            if not self._story_vis.get(sn, True):
                continue
            for ais, _ in story_shapes.get(etype, []):
                if visible:
                    ctx.Display(ais, False)
                else:
                    ctx.Erase(ais, False)
        ctx.UpdateCurrentViewer()

    def toggle_story(self, story_name: str, visible: bool):
        """Show / hide all elements in a story."""
        self._story_vis[story_name] = visible
        ctx = self._context()
        for etype, shapes in self._shapes.get(story_name, {}).items():
            if not self._type_vis.get(etype, True):
                continue
            for ais, _ in shapes:
                if visible:
                    ctx.Display(ais, False)
                else:
                    ctx.Erase(ais, False)
        ctx.UpdateCurrentViewer()

    def isolate_story(self, target: str):
        """Hide every story except *target*."""
        ctx = self._context()
        for sn in self._shapes:
            vis = sn == target
            self._story_vis[sn] = vis
            for etype, shapes in self._shapes[sn].items():
                if not self._type_vis.get(etype, True):
                    continue
                for ais, _ in shapes:
                    if vis:
                        ctx.Display(ais, False)
                    else:
                        ctx.Erase(ais, False)
        ctx.UpdateCurrentViewer()

    def show_all_stories(self):
        """Restore visibility of every story."""
        ctx = self._context()
        for sn in self._shapes:
            self._story_vis[sn] = True
            for etype, shapes in self._shapes[sn].items():
                if not self._type_vis.get(etype, True):
                    continue
                for ais, _ in shapes:
                    ctx.Display(ais, False)
        ctx.UpdateCurrentViewer()

    def story_visibility(self) -> dict[str, bool]:
        return dict(self._story_vis)

    # ── Display modes ─────────────────────────────────────────────────

    def toggle_wireframe(self) -> bool:
        """Toggle wireframe / shaded.  Returns new wireframe state."""
        self._wireframe = not self._wireframe
        mode = 0 if self._wireframe else 1
        ctx = self._context()
        for sn in self._shapes:
            for etype, shapes in self._shapes[sn].items():
                for ais, _ in shapes:
                    ctx.SetDisplayMode(ais, mode, False)
        ctx.UpdateCurrentViewer()
        return self._wireframe

    # ── View presets ──────────────────────────────────────────────────

    def view_fit(self):
        if self._display:
            self._display.FitAll()

    def view_iso(self):
        if self._display:
            self._display.View_Iso()

    def view_front(self):
        if self._display:
            self._display.View_Front()

    def view_top(self):
        if self._display:
            self._display.View_Top()

    def view_right(self):
        if self._display:
            self._display.View_Right()

    def view_left(self):
        if self._display:
            self._display.View_Left()

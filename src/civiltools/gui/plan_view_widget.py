"""Plan-view (storey plan) widget for the imported ETABS model.

Ported from py_widget/assign/wall_load_on_frames.py: the FreeCAD original let
the user pick beams in the 3D view; this widget adds a 2D storey plan next to
it with AutoCAD-style selection while walls are being drawn:

* single click selects one beam (Ctrl toggles it);
* dragging left-to-right is a *window* selection (only beams completely
  inside the rectangle);
* dragging right-to-left is a *crossing* selection (beams touching or inside).

Only beams are selectable.  The widget is plain QPainter (no OCC), so it stays
headless-testable.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from civiltools.core import BuildingModel, StructuralElement
from civiltools.core.selection import (
    Point2,
    point_polygon_distance,
    rect_select,
)
from civiltools.core.wall_loads import (
    WALL_DISPLAY_THICKNESS,
    frame_plan_polygon,
    wall_footprint_xy,
)

# ── Palette ─────────────────────────────────────────────────────────────────

_BG = QColor(248, 249, 251)
_FLOOR_FILL = QColor(232, 233, 236)
_FLOOR_EDGE = QColor(176, 178, 184)
_IMPORTED_WALL_FILL = QColor(200, 200, 205, 160)
_IMPORTED_WALL_EDGE = QColor(120, 120, 125)
_OPENING_FILL = QColor(255, 235, 245, 180)
_OPENING_EDGE = QColor(200, 140, 170)
_DRAWN_WALL_FILL = QColor(0, 140, 153, 170)
_DRAWN_WALL_EDGE = QColor(0, 95, 105)
_COLUMN_FILL = QColor(46, 160, 67)
_COLUMN_EDGE = QColor(24, 84, 36)
_BEAM_FILL = QColor(226, 198, 21)
_BEAM_EDGE = QColor(70, 70, 70)
_BEAM_SELECTED_FILL = QColor(242, 38, 191)
_BEAM_SELECTED_EDGE = QColor(110, 8, 84)
_AXIS_COLOR = QColor(120, 140, 200)
_LABEL_COLOR = QColor(35, 35, 35)
_TITLE_COLOR = QColor(55, 55, 65)
_HINT_COLOR = QColor(90, 90, 100)
_WINDOW_COLOR = QColor(30, 90, 220)
_CROSSING_COLOR = QColor(20, 150, 60)

_PICK_TOLERANCE_PX = 6.0
_DRAG_THRESHOLD_PX = 3.0
_MIN_SCALE = 1.0
_MAX_SCALE = 20000.0


class PlanViewWidget(QWidget):
    """2D storey plan with beam selection (window / crossing box rules)."""

    selectionChanged = Signal(list)  # noqa: N815 - Qt signal name
    storyChanged = Signal(str)  # noqa: N815 - Qt signal name

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._model: BuildingModel | None = None
        self._story: str | None = None
        self._selection_enabled = False
        self._selected: list[str] = []

        self._center: Point2 = (0.0, 0.0)
        self._scale = 40.0  # screen pixels per metre
        self._needs_fit = True

        self._beam_polys: dict[str, list[Point2]] = {}
        self._beam_labels: dict[str, str] = {}
        self._column_polys: dict[str, list[Point2]] = {}
        self._floor_polys: dict[str, list[Point2]] = {}
        self._imported_wall_polys: dict[str, list[Point2]] = {}
        self._opening_polys: dict[str, list[Point2]] = {}
        self._beam_wall_polys: list[list[Point2]] = []
        self._axes: list[tuple[Point2, Point2]] = []

        self._drag_mode: str | None = None  # "box" | "pan"
        self._drag_start = QPointF()
        self._drag_end = QPointF()
        self._pan_last = QPointF()
        self._additive = False

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(240, 240)

    # ── Public API ──────────────────────────────────────────────────

    @property
    def story(self) -> str | None:
        return self._story

    @property
    def model(self) -> BuildingModel | None:
        return self._model

    @property
    def selection_enabled(self) -> bool:
        return self._selection_enabled

    @property
    def wall_count_shown(self) -> int:
        return len(self._beam_wall_polys)

    def set_model(self, model: BuildingModel | None) -> None:
        self._model = model
        self._selected = []
        self._clear_polys()
        if model is None:
            self._story = None
            self._needs_fit = True
            self.update()
            return
        stories = [story.name for story in model.stories]
        self._story = self._default_story(model, stories) if stories else None
        self._rebuild_story()
        self._needs_fit = True
        self.fit_view()

    def set_story(self, story_name: str) -> None:
        if story_name == self._story:
            return
        self._story = story_name
        self._rebuild_story()
        self._needs_fit = True
        self.fit_view()
        self.storyChanged.emit(story_name)

    def set_selection_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._selection_enabled:
            return
        self._selection_enabled = enabled
        self._drag_mode = None
        if enabled:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.unsetCursor()
            if self._selected:
                self._set_selection([])
        self.update()

    def set_selected_uids(self, uids) -> None:
        """Highlight *uids* without emitting selectionChanged."""
        self._selected = list(dict.fromkeys(uids))
        self.update()

    def selected_uids(self) -> list[str]:
        return list(self._selected)

    def refresh_walls(self) -> None:
        """Rebuild the drawn-beam-wall footprints for the current storey."""
        self._refresh_wall_polys()
        self.update()

    # ── Coordinate transforms ───────────────────────────────────────

    def world_to_screen(self, x: float, y: float) -> Point2:
        return (
            self.width() / 2.0 + (x - self._center[0]) * self._scale,
            self.height() / 2.0 - (y - self._center[1]) * self._scale,
        )

    def screen_to_world(self, sx: float, sy: float) -> Point2:
        return (
            self._center[0] + (sx - self.width() / 2.0) / self._scale,
            self._center[1] - (sy - self.height() / 2.0) / self._scale,
        )

    def fit_view(self) -> None:
        points: list[Point2] = []
        for group in (
            self._floor_polys, self._imported_wall_polys, self._opening_polys,
            self._column_polys, self._beam_polys,
        ):
            for poly in group.values():
                points.extend(poly)
        for poly in self._beam_wall_polys:
            points.extend(poly)
        for a, b in self._axes:
            points.extend((a, b))
        if not points:
            self._center = (0.0, 0.0)
            self._scale = 40.0
        else:
            xs = [p[0] for p in points]
            ys = [p[1] for p in points]
            cx = (min(xs) + max(xs)) / 2.0
            cy = (min(ys) + max(ys)) / 2.0
            dx = max(xs) - min(xs)
            dy = max(ys) - min(ys)
            avail_w = max(self.width() - 40.0, 40.0)
            avail_h = max(self.height() - 40.0, 40.0)
            if dx < 1e-9 and dy < 1e-9:
                scale = 40.0
            else:
                sx = avail_w / dx if dx > 1e-9 else _MAX_SCALE
                sy = avail_h / dy if dy > 1e-9 else _MAX_SCALE
                scale = max(_MIN_SCALE, min(sx, sy, _MAX_SCALE))
            self._center = (cx, cy)
            self._scale = scale
        self._needs_fit = False
        self.update()

    # ── Selection (also usable directly from tests) ────────────────

    def pick_at(self, pos: Point2, additive: bool = False) -> list[str]:
        """Single-click pick at a widget screen point *pos*."""
        uid = self._pick_beam_uid(pos)
        if uid is None:
            if not additive:
                self._set_selection([])
            return list(self._selected)
        if additive:
            if uid in self._selected:
                new = [u for u in self._selected if u != uid]
            else:
                new = [*self._selected, uid]
        else:
            new = [uid]
        self._set_selection(new)
        return list(self._selected)

    def select_in_rect(
        self,
        start: Point2,
        end: Point2,
        additive: bool = False,
    ) -> tuple[list[str], bool]:
        """Box-select beams using AutoCAD direction rules.

        *start*/*end* are widget screen points.  Returns
        ``(hit_uids, crossing)``.
        """
        polygons = {
            uid: [self.world_to_screen(x, y) for x, y in poly]
            for uid, poly in self._beam_polys.items()
        }
        hit, crossing = rect_select(polygons, start, end)
        if additive:
            new = list(self._selected)
            for uid in hit:
                if uid not in new:
                    new.append(uid)
        else:
            new = hit
        self._set_selection(new)
        return list(hit), crossing

    def _pick_beam_uid(self, pos: Point2) -> str | None:
        best: tuple[tuple[bool, float], str] | None = None
        for uid, poly in self._beam_polys.items():
            screen = [self.world_to_screen(x, y) for x, y in poly]
            dist = point_polygon_distance(pos, screen)
            if dist > _PICK_TOLERANCE_PX:
                continue
            cx = sum(p[0] for p in screen) / len(screen)
            cy = sum(p[1] for p in screen) / len(screen)
            rank = (dist > 1e-6, math.hypot(pos[0] - cx, pos[1] - cy))
            if best is None or rank < best[0]:
                best = (rank, uid)
        return best[1] if best is not None else None

    def _set_selection(self, uids) -> None:
        new = list(dict.fromkeys(uids))
        if new == self._selected:
            self.update()
            return
        self._selected = new
        self.update()
        self.selectionChanged.emit(list(self._selected))

    # ── Geometry preparation ────────────────────────────────────────

    def _clear_polys(self) -> None:
        self._beam_polys = {}
        self._beam_labels = {}
        self._column_polys = {}
        self._floor_polys = {}
        self._imported_wall_polys = {}
        self._opening_polys = {}
        self._beam_wall_polys = []
        self._axes = []

    @staticmethod
    def _default_story(model: BuildingModel, stories: list[str]) -> str:
        preferred = [s for s in stories if any(
            e.story == s and e.element_type == "beam" for e in model.elements
        )]
        if preferred:
            return preferred[0]
        with_elements = [s for s in stories if any(
            e.story == s for e in model.elements
        )]
        if with_elements:
            return with_elements[0]
        return stories[0]

    def _rebuild_story(self) -> None:
        self._clear_polys()
        model = self._model
        if model is None or self._story is None:
            return
        for elem in model.elements:
            if elem.story != self._story:
                continue
            self._add_element_polygon(elem)
        self._axes = [
            ((axis.start[0], axis.start[1]), (axis.end[0], axis.end[1]))
            for axis in model.axes
        ]
        self._refresh_wall_polys()

    def _add_element_polygon(self, elem: StructuralElement) -> None:
        et = elem.element_type
        if et in ("beam", "column", "brace"):
            poly = frame_plan_polygon(elem)
            if len(poly) < 3:
                return
            if et == "beam":
                self._beam_polys[elem.uid] = poly
                props = elem.properties or {}
                self._beam_labels[elem.uid] = str(
                    props.get("etabs_name") or elem.label or ""
                )
            elif et == "column":
                self._column_polys[elem.uid] = poly
            return

        if et in ("floor", "wall", "opening"):
            poly = self._area_polygon(elem)
            if not poly:
                return
            if et == "floor":
                self._floor_polys[elem.uid] = poly
            elif et == "wall":
                self._imported_wall_polys[elem.uid] = poly
            else:
                self._opening_polys[elem.uid] = poly

    @staticmethod
    def _area_polygon(elem: StructuralElement) -> list[Point2] | None:
        if elem.vertices and len(elem.vertices) >= 3:
            return [(float(v[0]), float(v[1])) for v in elem.vertices]
        if elem.element_type == "floor":
            x1, y1 = elem.start_point[0], elem.start_point[1]
            x2, y2 = elem.end_point[0], elem.end_point[1]
            return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        return None

    def _refresh_wall_polys(self) -> None:
        self._beam_wall_polys = []
        model = self._model
        if model is None or self._story is None:
            return
        beams = {
            e.uid: e for e in model.elements
            if e.element_type == "beam" and e.story == self._story
        }
        for wall in model.beam_walls:
            beam = beams.get(wall.beam_uid)
            if beam is None:
                continue
            poly = wall_footprint_xy(beam, wall, WALL_DISPLAY_THICKNESS)
            if poly:
                self._beam_wall_polys.append(poly)

    # ── Qt events ───────────────────────────────────────────────────

    def resizeEvent(self, event):  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        if self._needs_fit and self.width() > 10 and self.height() > 10:
            self.fit_view()

    def paintEvent(self, event):  # noqa: N802 - Qt API name
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.fillRect(self.rect(), _BG)
            self._paint_content(painter)
            self._paint_labels(painter)
            self._paint_title(painter)
            self._paint_rubber_band(painter)
        finally:
            painter.end()

    def _paint_content(self, painter: QPainter) -> None:
        for a, b in self._axes:
            painter.setPen(QPen(_AXIS_COLOR, 1.0, Qt.PenStyle.DashLine))
            ax, ay = self.world_to_screen(*a)
            bx, by = self.world_to_screen(*b)
            painter.drawLine(QPointF(ax, ay), QPointF(bx, by))

        for poly in self._floor_polys.values():
            self._draw_polygon(painter, poly, _FLOOR_FILL, _FLOOR_EDGE, 1.0)
        for poly in self._imported_wall_polys.values():
            self._draw_polygon(
                painter, poly, _IMPORTED_WALL_FILL, _IMPORTED_WALL_EDGE, 1.0,
            )
        for poly in self._opening_polys.values():
            self._draw_polygon(painter, poly, _OPENING_FILL, _OPENING_EDGE, 1.0)

        for poly in self._beam_wall_polys:
            self._draw_polygon(painter, poly, _DRAWN_WALL_FILL, _DRAWN_WALL_EDGE, 1.2)

        for poly in self._column_polys.values():
            self._draw_polygon(painter, poly, _COLUMN_FILL, _COLUMN_EDGE, 1.2)

        selected = set(self._selected)
        for uid, poly in self._beam_polys.items():
            if uid in selected:
                continue
            self._draw_polygon(painter, poly, _BEAM_FILL, _BEAM_EDGE, 1.2)
        for uid, poly in self._beam_polys.items():
            if uid in selected:
                self._draw_polygon(
                    painter, poly, _BEAM_SELECTED_FILL, _BEAM_SELECTED_EDGE, 2.5,
                )

    def _draw_polygon(
        self,
        painter: QPainter,
        poly: list[Point2],
        fill: QColor,
        edge: QColor,
        width: float,
    ) -> None:
        qpoly = QPolygonF([
            QPointF(*self.world_to_screen(x, y)) for x, y in poly
        ])
        painter.setPen(QPen(edge, width))
        painter.setBrush(QBrush(fill))
        painter.drawPolygon(qpoly)

    def _paint_labels(self, painter: QPainter) -> None:
        if self._scale < 8.0:
            return
        font = QFont("Segoe UI")
        font.setPixelSize(9)
        painter.setFont(font)
        painter.setPen(QPen(_LABEL_COLOR))
        for uid, poly in self._beam_polys.items():
            label = self._beam_labels.get(uid)
            if not label:
                continue
            cx = sum(p[0] for p in poly) / len(poly)
            cy = sum(p[1] for p in poly) / len(poly)
            sx, sy = self.world_to_screen(cx, cy)
            painter.drawText(QPointF(sx + 3.0, sy - 3.0), label)

    def _paint_title(self, painter: QPainter) -> None:
        font = QFont("Segoe UI")
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QPen(_TITLE_COLOR))
        if self._story:
            painter.drawText(QPointF(10.0, 20.0), f"Plan: {self._story}")
        if self._model is None:
            return
        font = QFont("Segoe UI")
        font.setPixelSize(9)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QPen(_HINT_COLOR))
        if self._selection_enabled:
            hint = (
                "Click: pick  |  Drag left -> window  |  "
                "Drag right -> crossing  |  Wheel: zoom"
            )
        else:
            hint = "Wall Mode is off - turn on Wall Mode to select beams"
        painter.drawText(QPointF(10.0, self.height() - 8.0), hint)

    def _paint_rubber_band(self, painter: QPainter) -> None:
        if self._drag_mode != "box":
            return
        x0, y0 = self._drag_start.x(), self._drag_start.y()
        x1, y1 = self._drag_end.x(), self._drag_end.y()
        crossing = x1 < x0
        color = _CROSSING_COLOR if crossing else _WINDOW_COLOR
        style = Qt.PenStyle.DashLine if crossing else Qt.PenStyle.SolidLine
        fill = QColor(color)
        fill.setAlpha(35)
        painter.setPen(QPen(color, 1.5, style))
        painter.setBrush(QBrush(fill))
        painter.drawRect(QRectF(QPointF(x0, y0), QPointF(x1, y1)).normalized())

    def mousePressEvent(self, event):  # noqa: N802 - Qt API name
        pos = event.position()
        if event.button() == Qt.MouseButton.LeftButton and self._selection_enabled:
            self.setFocus()
            self._drag_mode = "box"
            self._drag_start = QPointF(pos)
            self._drag_end = QPointF(pos)
            self._additive = bool(
                event.modifiers()
                & (
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.ShiftModifier
                )
            )
            event.accept()
            return
        if event.button() in (
            Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton,
        ):
            self._drag_mode = "pan"
            self._pan_last = QPointF(pos)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt API name
        pos = event.position()
        if self._drag_mode == "box":
            self._drag_end = QPointF(pos)
            self.update()
            event.accept()
            return
        if self._drag_mode == "pan":
            dx = pos.x() - self._pan_last.x()
            dy = pos.y() - self._pan_last.y()
            self._center = (
                self._center[0] - dx / self._scale,
                self._center[1] + dy / self._scale,
            )
            self._pan_last = QPointF(pos)
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802 - Qt API name
        if event.button() == Qt.MouseButton.LeftButton and self._drag_mode == "box":
            start = (self._drag_start.x(), self._drag_start.y())
            end = (self._drag_end.x(), self._drag_end.y())
            moved = math.hypot(end[0] - start[0], end[1] - start[1])
            if moved < _DRAG_THRESHOLD_PX:
                self.pick_at(end, additive=self._additive)
            else:
                self.select_in_rect(start, end, additive=self._additive)
            self._drag_mode = None
            self.update()
            event.accept()
            return
        if self._drag_mode == "pan" and event.button() in (
            Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton,
        ):
            self._drag_mode = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):  # noqa: N802 - Qt API name
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.15 if delta > 0 else 1.0 / 1.15
        pos = event.position()
        before = self.screen_to_world(pos.x(), pos.y())
        self._scale = max(_MIN_SCALE, min(self._scale * factor, _MAX_SCALE))
        after = self.screen_to_world(pos.x(), pos.y())
        self._center = (
            self._center[0] + (before[0] - after[0]),
            self._center[1] + (before[1] - after[1]),
        )
        self.update()
        event.accept()

    def keyPressEvent(self, event):  # noqa: N802 - Qt API name
        if event.key() == Qt.Key.Key_Escape and self._selected:
            self._set_selection([])
            event.accept()
            return
        super().keyPressEvent(event)

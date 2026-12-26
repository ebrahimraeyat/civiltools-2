"""Tests for the wall-on-beam drawing workflow (ported from FreeCAD).

Covers the pure selection / wall-height rules, the plan view selection
behaviour (window / crossing), the viewer panel integration and the transfer
of drawn wall loads to ETABS through ``etabs_api``.
"""

from __future__ import annotations

from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMainWindow, QTabWidget, QWidget

from civiltools.core import (
    BeamWall,
    BuildingModel,
    LoadCase,
    Story,
    StructuralElement,
)
from civiltools.core.selection import (
    pick_polygon,
    projected_screen_polygons,
    rect_select,
)
from civiltools.core.wall_loads import (
    WallDrawOptions,
    beam_z_bounds,
    build_beam_wall,
    compute_wall_height,
    draw_walls_on_beams,
    etabs_label_of,
    find_above_beam,
    frame_plan_polygon,
    frame_prism_corners_of,
    remove_walls,
    set_wall_height,
    wall_footprint_xy,
    wall_indices_on_floors,
    wall_segment_on_beam,
    wall_volume_corners,
)
from civiltools.etabs.wall_assign import assign_walls_to_etabs

# ═══════════════════════════════════════════════════════════════════════════
# Model builders
# ═══════════════════════════════════════════════════════════════════════════

def _beam(
    uid,
    name,
    story,
    start,
    end,
    *,
    local2=(0.0, 0.0, 1.0),
    local3=(0.0, -1.0, 0.0),
    width=0.3,
    depth=0.5,
):
    return StructuralElement(
        uid=uid,
        element_type="beam",
        story=story,
        label=f"{name}_{story}",
        section="B1",
        material="CONC",
        start_point=tuple(float(v) for v in start),
        end_point=tuple(float(v) for v in end),
        width=width,
        depth=depth,
        properties={
            "etabs_name": name,
            "etabs_label": name,
            "section_shape": "R",
            "local2": tuple(local2),
            "local3": tuple(local3),
            "rotation": 0.0,
            "insertion_offset": (0.0, 0.0),
        },
    )


def _column(uid, name, story, start, end):
    return StructuralElement(
        uid=uid,
        element_type="column",
        story=story,
        label=f"{name}_{story}",
        section="C1",
        material="CONC",
        start_point=tuple(float(v) for v in start),
        end_point=tuple(float(v) for v in end),
        width=0.5,
        depth=0.5,
        properties={
            "etabs_name": name,
            "etabs_label": name,
            "section_shape": "R",
            "local2": (1.0, 0.0, 0.0),
            "local3": (0.0, 1.0, 0.0),
            "rotation": 0.0,
            "insertion_offset": (0.0, 0.0),
        },
    )


def _floor():
    return StructuralElement(
        uid="area:F1",
        element_type="floor",
        story="Story1",
        label="1_Story1",
        vertices=[(0, 0, 3), (8, 0, 3), (8, 5, 3), (0, 5, 3)],
        properties={"etabs_name": "F1"},
    )


def _model() -> BuildingModel:
    stories = [
        Story("Base", elevation=0.0, height=0.0),
        Story("Story1", elevation=3.0, height=3.0),
        Story("Story2", elevation=6.0, height=3.0),
    ]
    elements = [
        _beam("frame:B1_1", "B1", "Story1", (0, 0, 3), (6, 0, 3)),
        _beam(
            "frame:B2_1", "B2", "Story1", (0, 0, 3), (0, 4, 3),
            local3=(-1.0, 0.0, 0.0),
        ),
        _beam("frame:B1_2", "B1", "Story2", (0, 0, 6), (6, 0, 6)),
        _column("frame:C1", "C1", "Story1", (12, 0, 0), (12, 0, 3)),
        _floor(),
    ]
    return BuildingModel(
        project_name="WallTest",
        stories=stories,
        elements=elements,
        load_cases=[LoadCase("DEAD", "dead"), LoadCase("LIVE", "live")],
    )


def _beam_by_uid(model, uid):
    return next(e for e in model.elements if e.uid == uid)


# ═══════════════════════════════════════════════════════════════════════════
# Pure selection geometry
# ═══════════════════════════════════════════════════════════════════════════

def test_rect_select_window_only_takes_fully_inside_polygons():
    polygons = {
        "inside": [(3, 3), (8, 3), (8, 8), (3, 8)],
        "partial": [(0, 3), (5, 3), (5, 8), (0, 8)],
        "outside": [(20, 20), (30, 20), (30, 30), (20, 30)],
    }
    hit, crossing = rect_select(polygons, (2, 2), (12, 12))
    assert crossing is False
    assert hit == ["inside"]


def test_rect_select_crossing_takes_touching_polygons():
    polygons = {
        "inside": [(3, 3), (8, 3), (8, 8), (3, 8)],
        "partial": [(0, 3), (5, 3), (5, 8), (0, 8)],
        "outside": [(20, 20), (30, 20), (30, 30), (20, 30)],
    }
    hit, crossing = rect_select(polygons, (12, 12), (2, 2))
    assert crossing is True
    assert hit == ["inside", "partial"]


def test_rect_select_crossing_touches_at_boundary():
    polygons = {"beam": [(10, 0), (20, 0), (20, 0.5), (10, 0.5)]}
    hit, crossing = rect_select(polygons, (12, 5), (10, 0.25))
    assert crossing is True
    assert hit == ["beam"]


def test_pick_polygon_uses_tolerance():
    polygons = {"beam": [(0, 0), (10, 0), (10, 1), (0, 1)]}
    assert pick_polygon((5, 0.5), polygons) == "beam"
    assert pick_polygon((5, 1.05), polygons, tolerance=0.1) == "beam"
    assert pick_polygon((5, 2.0), polygons, tolerance=0.1) is None
    assert pick_polygon((5, 3.0), polygons) is None


def test_projected_screen_polygons_builds_convex_hull():
    corners = {
        "a": [(0, 0, 0), (2, 0, 0), (2, 2, 0), (0, 2, 0),
              (0, 0, 3), (2, 0, 3), (2, 2, 3), (0, 2, 3)],
    }
    hull = projected_screen_polygons(corners, lambda p: (p[0], p[1]))
    assert set(hull["a"]) == {(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)}


# ═══════════════════════════════════════════════════════════════════════════
# Frame prism geometry and wall rules
# ═══════════════════════════════════════════════════════════════════════════

def test_beam_prism_corners_match_section_and_span():
    beam = _beam_by_uid(_model(), "frame:B1_1")
    corners = frame_prism_corners_of(beam)
    assert len(corners) == 8
    xs = {round(c[0], 6) for c in corners}
    ys = {round(c[1], 6) for c in corners}
    zs = {round(c[2], 6) for c in corners}
    assert xs == {0.0, 6.0}
    assert ys == {-0.15, 0.15}
    assert zs == {2.75, 3.25}


def test_beam_plan_polygon_is_section_footprint():
    beam = _beam_by_uid(_model(), "frame:B1_1")
    poly = frame_plan_polygon(beam)
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    assert (min(xs), max(xs)) == pytest.approx((0.0, 6.0))
    assert (min(ys), max(ys)) == pytest.approx((-0.15, 0.15))


def test_etabs_label_prefers_property_and_falls_back_to_label():
    beam = _beam_by_uid(_model(), "frame:B1_1")
    assert etabs_label_of(beam) == "B1"
    legacy = StructuralElement(
        uid="frame:X", element_type="beam", story="Story1", label="B7_Story1",
    )
    assert etabs_label_of(legacy) == "B7"


def test_find_above_beam_and_auto_height():
    model = _model()
    beam = _beam_by_uid(model, "frame:B1_1")
    above = find_above_beam(model, beam)
    assert above is not None and above.uid == "frame:B1_2"
    assert beam_z_bounds(beam) == pytest.approx((2.75, 3.25))

    options = WallDrawOptions(loadpat="DEAD", auto_height=True, parapet=1.2)
    height = compute_wall_height(model, beam, options)
    assert height == pytest.approx(2.5)  # top of lower to bottom of upper

    top_beam = _beam_by_uid(model, "frame:B1_2")
    assert find_above_beam(model, top_beam) is None
    assert compute_wall_height(model, top_beam, options) == pytest.approx(1.2)

    second = _beam_by_uid(model, "frame:B2_1")
    assert compute_wall_height(model, second, options) == pytest.approx(1.2)


def test_wall_height_override_and_from_below():
    model = _model()
    beam = _beam_by_uid(model, "frame:B1_1")
    override = WallDrawOptions(
        loadpat="DEAD", auto_height=False, user_height=3.4,
    )
    assert compute_wall_height(model, beam, override) == pytest.approx(3.4)

    below = WallDrawOptions(
        loadpat="DEAD", auto_height=True, height_from_below=True,
    )
    # (storey height 3.0 - beam depth 0.5) / 2
    assert compute_wall_height(model, beam, below) == pytest.approx(1.25)


def test_none_beam_height_used_when_above_beam_has_no_depth():
    model = _model()
    # Both storeys carry a depth-less beam with the same ETABS label.
    above = _beam(
        "frame:Z_2", "Z1", "Story2", (0, 0, 6), (6, 0, 6), depth=0.0,
    )
    lower = _beam(
        "frame:Z_1", "Z1", "Story1", (0, 0, 3), (6, 0, 3), depth=0.0,
    )
    model.elements.extend([above, lower])
    options = WallDrawOptions(loadpat="DEAD", none_beam_h=0.15)
    height = compute_wall_height(model, lower, options)
    assert height == pytest.approx(6.0 - 0.15 - 3.0)


def test_wall_draw_options_validation():
    with pytest.raises(ValueError, match="load pattern"):
        WallDrawOptions(loadpat="").validate()
    with pytest.raises(ValueError, match="mass per area"):
        WallDrawOptions(loadpat="DEAD", mass_per_area=0).validate()
    with pytest.raises(ValueError, match="Opening ratio"):
        WallDrawOptions(loadpat="DEAD", opening_ratio=1.0).validate()
    with pytest.raises(ValueError, match="dist 2"):
        WallDrawOptions(loadpat="DEAD", dist1=0.5, dist2=0.5).validate()
    with pytest.raises(ValueError, match="Relative distances"):
        WallDrawOptions(loadpat="DEAD", dist1=0.0, dist2=1.5).validate()
    with pytest.raises(ValueError, match="Override wall height"):
        WallDrawOptions(
            loadpat="DEAD", auto_height=False, user_height=None,
        ).validate()
    # Absolute distances beyond 1 are allowed.
    WallDrawOptions(
        loadpat="DEAD", relative=False, dist1=1.0, dist2=2.0,
    ).validate()


def test_draw_walls_on_beams_creates_records_and_skips():
    model = _model()
    options = WallDrawOptions(
        loadpat="DEAD", mass_per_area=220.0, opening_ratio=0.0,
        dist1=0.1, dist2=0.9,
    )
    added, skipped = draw_walls_on_beams(
        model, ["frame:B1_1", "frame:B2_1"], options,
    )
    assert skipped == []
    assert len(added) == 2
    assert model.beam_walls == added
    first = added[0]
    assert first.beam_uid == "frame:B1_1"
    assert first.height == pytest.approx(2.5)
    assert first.dist1 == pytest.approx(0.1)
    assert first.loadpat == "DEAD"

    # Top storey beam skipped when no parapet height is requested.
    top_options = WallDrawOptions(loadpat="DEAD", parapet=0.0)
    added_top, skipped_top = draw_walls_on_beams(
        model, ["frame:B1_2", "frame:unknown"], top_options,
    )
    assert added_top == []
    assert set(skipped_top) == {"frame:B1_2", "frame:unknown"}


def test_draw_walls_replace_removes_previous_walls_on_selected_beams():
    model = _model()
    draw_walls_on_beams(
        model, ["frame:B1_1", "frame:B2_1"], WallDrawOptions(loadpat="DEAD"),
    )
    assert len(model.beam_walls) == 2
    old_b1 = next(w for w in model.beam_walls if w.beam_uid == "frame:B1_1")
    old_b2 = next(w for w in model.beam_walls if w.beam_uid == "frame:B2_1")

    added, _ = draw_walls_on_beams(
        model, ["frame:B1_1"],
        WallDrawOptions(loadpat="LIVE", mass_per_area=285.0, replace=True),
    )
    assert len(model.beam_walls) == 2
    current_b1 = next(w for w in model.beam_walls if w.beam_uid == "frame:B1_1")
    current_b2 = next(w for w in model.beam_walls if w.beam_uid == "frame:B2_1")
    assert current_b1 is not old_b1
    assert current_b1 is added[0]
    assert current_b1.loadpat == "LIVE"
    assert current_b2 is old_b2

    draw_walls_on_beams(
        model, ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD", replace=False),
    )
    assert len(model.beam_walls) == 3


def test_wall_segment_respects_relative_and_absolute_distances():
    model = _model()
    beam = _beam_by_uid(model, "frame:B1_1")
    relative = BeamWall(
        beam_uid=beam.uid, loadpat="DEAD", mass_per_area=220.0, height=2.5,
        dist1=0.25, dist2=0.75, relative=True,
    )
    p1, p2 = wall_segment_on_beam(beam, relative)
    assert p1 == pytest.approx((1.5, 0.0, 3.25))
    assert p2 == pytest.approx((4.5, 0.0, 3.25))

    absolute = BeamWall(
        beam_uid=beam.uid, loadpat="DEAD", mass_per_area=220.0, height=2.5,
        dist1=1.0, dist2=2.0, relative=False,
    )
    p1, p2 = wall_segment_on_beam(beam, absolute)
    assert p1 == pytest.approx((1.0, 0.0, 3.25))
    assert p2 == pytest.approx((2.0, 0.0, 3.25))

    clamped = BeamWall(
        beam_uid=beam.uid, loadpat="DEAD", mass_per_area=220.0, height=2.5,
        dist1=-1.0, dist2=100.0, relative=False,
    )
    p1, p2 = wall_segment_on_beam(beam, clamped)
    assert p1 == pytest.approx((0.0, 0.0, 3.25))
    assert p2 == pytest.approx((6.0, 0.0, 3.25))

    degenerate = BeamWall(
        beam_uid=beam.uid, loadpat="DEAD", mass_per_area=220.0, height=2.5,
        dist1=0.5, dist2=0.5, relative=True,
    )
    assert wall_segment_on_beam(beam, degenerate) is None


def test_wall_footprint_is_perpendicular_rectangle():
    model = _model()
    beam = _beam_by_uid(model, "frame:B1_1")
    wall = BeamWall(
        beam_uid=beam.uid, loadpat="DEAD", mass_per_area=220.0, height=2.5,
        dist1=0.25, dist2=0.75, relative=True,
    )
    poly = wall_footprint_xy(beam, wall, thickness=0.2)
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    assert (min(xs), max(xs)) == pytest.approx((1.5, 4.5))
    assert (min(ys), max(ys)) == pytest.approx((-0.1, 0.1))


def test_build_beam_wall_none_when_no_height():
    model = _model()
    top_beam = _beam_by_uid(model, "frame:B1_2")
    assert build_beam_wall(
        model, top_beam, WallDrawOptions(loadpat="DEAD", parapet=0.0),
    ) is None


def test_building_model_round_trips_beam_walls(tmp_path):
    model = _model()
    draw_walls_on_beams(
        model, ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD", opening_ratio=0.3, mass_per_area=285.0),
    )
    path = tmp_path / "model.json"
    model.save(path)
    loaded = BuildingModel.load(path)
    assert loaded.beam_walls == model.beam_walls
    wall = loaded.beam_walls[0]
    assert wall.beam_uid == "frame:B1_1"
    assert wall.height == pytest.approx(2.5)
    assert wall.opening_ratio == pytest.approx(0.3)


# ═══════════════════════════════════════════════════════════════════════════
# Plan view widget
# ═══════════════════════════════════════════════════════════════════════════

def _plan(qtbot, model=None):
    from civiltools.gui.plan_view_widget import PlanViewWidget

    widget = PlanViewWidget()
    qtbot.addWidget(widget)
    widget.resize(800, 600)
    widget.set_model(model if model is not None else _model())
    widget.fit_view()
    return widget


def test_plan_default_story_and_story_navigation(qtbot):
    widget = _plan(qtbot)
    # Base has no elements, so the first storey with beams is chosen.
    assert widget.story == "Story1"

    changes = []
    widget.storyChanged.connect(changes.append)
    widget.set_story("Story2")
    assert widget.story == "Story2"
    assert changes == ["Story2"]

    widget.set_selection_enabled(True)
    picked = widget.pick_at(widget.world_to_screen(3.0, 0.0))
    assert picked == ["frame:B1_2"]


def test_plan_window_selection_requires_full_containment(qtbot):
    widget = _plan(qtbot)
    widget.set_selection_enabled(True)

    # L -> R box around only part of B1: window selection selects nothing.
    start = widget.world_to_screen(3.0, -0.5)
    end = widget.world_to_screen(8.0, 0.5)
    hit, crossing = widget.select_in_rect(start, end)
    assert crossing is False
    assert hit == []
    assert widget.selected_uids() == []

    # L -> R box enclosing the whole of B1 (and not B2 or the column).
    start = widget.world_to_screen(-0.5, -0.5)
    end = widget.world_to_screen(6.5, 0.5)
    hit, crossing = widget.select_in_rect(start, end)
    assert crossing is False
    assert hit == ["frame:B1_1"]
    assert widget.selected_uids() == ["frame:B1_1"]


def test_plan_crossing_selection_takes_partial_beams(qtbot):
    widget = _plan(qtbot)
    widget.set_selection_enabled(True)

    # R -> L box overlapping the right half of B1 only.
    start = widget.world_to_screen(8.0, 0.5)
    end = widget.world_to_screen(3.0, -0.5)
    hit, crossing = widget.select_in_rect(start, end)
    assert crossing is True
    assert hit == ["frame:B1_1"]
    assert widget.selected_uids() == ["frame:B1_1"]


def test_plan_single_pick_selects_only_beams(qtbot):
    widget = _plan(qtbot)
    widget.set_selection_enabled(True)

    assert widget.pick_at(widget.world_to_screen(3.0, 0.0)) == ["frame:B1_1"]
    # The column is not selectable in wall mode.
    assert widget.pick_at(widget.world_to_screen(12.0, 0.0)) == []
    # Clicking empty space clears the selection.
    assert widget.pick_at(widget.world_to_screen(3.0, 0.0)) == ["frame:B1_1"]
    assert widget.pick_at(widget.world_to_screen(20.0, 20.0)) == []


def test_plan_ctrl_add_toggle_and_selection_signal(qtbot):
    widget = _plan(qtbot)
    widget.set_selection_enabled(True)
    events = []
    widget.selectionChanged.connect(lambda uids: events.append(list(uids)))

    widget.pick_at(widget.world_to_screen(3.0, 0.0))
    widget.pick_at(widget.world_to_screen(0.0, 2.0), additive=True)
    assert widget.selected_uids() == ["frame:B1_1", "frame:B2_1"]
    widget.pick_at(widget.world_to_screen(3.0, 0.0), additive=True)
    assert widget.selected_uids() == ["frame:B2_1"]
    assert events[-1] == ["frame:B2_1"]
    assert len(events) == 3

    # Programmatic sync must not re-emit.
    widget.set_selected_uids(["frame:B1_1"])
    assert widget.selected_uids() == ["frame:B1_1"]
    assert len(events) == 3


def test_plan_disabling_selection_clears_selection(qtbot):
    widget = _plan(qtbot)
    widget.set_selection_enabled(True)
    widget.pick_at(widget.world_to_screen(3.0, 0.0))
    events = []
    widget.selectionChanged.connect(lambda uids: events.append(list(uids)))
    widget.set_selection_enabled(False)
    assert widget.selected_uids() == []
    assert events == [[]]


def test_plan_refresh_walls_shows_drawn_walls(qtbot):
    model = _model()
    widget = _plan(qtbot, model)
    assert widget.wall_count_shown == 0
    draw_walls_on_beams(model, ["frame:B1_1"], WallDrawOptions(loadpat="DEAD"))
    widget.refresh_walls()
    assert widget.wall_count_shown == 1


# ═══════════════════════════════════════════════════════════════════════════
# ETABS transfer (fake etabs_api)
# ═══════════════════════════════════════════════════════════════════════════

class _FakeFrameObj:
    def __init__(self, fail_names=()):
        self.calls = []
        self.fail_names = set(fail_names)

    def assign_gravity_load_from_wall(self, **kwargs):
        if kwargs["name"] in self.fail_names:
            raise RuntimeError("boom")
        self.calls.append(kwargs)


class _FakeLoadPatterns:
    def get_load_patterns(self):
        return ["DEAD", "LIVE"]


class _FakeEtabs:
    def __init__(self, fail_names=()):
        self.frame_obj = _FakeFrameObj(fail_names)
        self.load_patterns = _FakeLoadPatterns()
        self.units = ("tonf", "m")
        self.unit_calls = []
        self.unlocked = 0
        self.settings = {"beams_wall_loads": {}}
        self.saved_settings = None
        self.refreshed = 0
        self.SapModel = SimpleNamespace(
            View=SimpleNamespace(RefreshView=self._refresh),
        )

    def _refresh(self):
        self.refreshed += 1

    def get_current_unit(self):
        return self.units

    def set_current_unit(self, force, length):
        self.unit_calls.append((force, length))
        self.units = (force, length)

    def unlock_model(self):
        self.unlocked += 1

    def get_settings_from_model(self):
        return self.settings

    def update_setting(self, settings):
        self.saved_settings = settings


def _wall_model():
    model = _model()
    draw_walls_on_beams(
        model, ["frame:B1_1", "frame:B2_1"],
        WallDrawOptions(
            loadpat="DEAD", dist1=0.25, dist2=0.75, opening_ratio=0.3,
        ),
    )
    return model


def test_assign_walls_calls_etabs_api_and_restores_units():
    model = _wall_model()
    etabs = _FakeEtabs()

    result = assign_walls_to_etabs(etabs, model)

    assert result == {"applied": 2, "skipped": 0, "errors": []}
    assert len(etabs.frame_obj.calls) == 2
    first = etabs.frame_obj.calls[0]
    assert first["name"] == "B1"
    assert first["loadpat"] == "DEAD"
    assert first["mass_per_area"] == pytest.approx(220.0)
    assert first["dist1"] == pytest.approx(0.25)
    assert first["dist2"] == pytest.approx(0.75)
    assert first["relative"] is True
    assert first["replace"] is True
    assert first["height"] == pytest.approx(2.5)
    assert first["opening_ratio"] == pytest.approx(0.3)
    assert first["none_beam_h"] == pytest.approx(0.15)
    assert first["parapet"] == pytest.approx(1.2)
    assert first["height_from_below"] is False

    assert etabs.unit_calls == [("kgf", "m"), ("tonf", "m")]
    assert etabs.units == ("tonf", "m")
    assert etabs.unlocked == 1
    assert etabs.refreshed == 1
    saved = etabs.saved_settings["beams_wall_loads"]
    assert saved["wall_loadpat"]["B1"] == "DEAD"
    assert saved["wall_weight_per_area"]["B2"] == pytest.approx(220.0)
    assert saved["parapet"]["B1"] == pytest.approx(1.2)


def test_assign_walls_same_frame_name_replaces_only_once():
    model = _model()
    draw_walls_on_beams(
        model, ["frame:B1_1", "frame:B1_2"], WallDrawOptions(loadpat="DEAD"),
    )
    assert [w.beam_uid for w in model.beam_walls] == [
        "frame:B1_1", "frame:B1_2",
    ]
    etabs = _FakeEtabs()
    result = assign_walls_to_etabs(etabs, model)
    assert result["applied"] == 2
    replaces = [call["replace"] for call in etabs.frame_obj.calls]
    assert replaces == [True, False]


def test_assign_walls_override_height_does_not_save_auto_settings():
    model = _model()
    draw_walls_on_beams(
        model, ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD", auto_height=False, user_height=3.2),
    )
    etabs = _FakeEtabs()
    result = assign_walls_to_etabs(etabs, model)
    assert result["applied"] == 1
    assert etabs.frame_obj.calls[0]["height"] == pytest.approx(3.2)
    assert etabs.saved_settings is None
    assert etabs.settings["beams_wall_loads"] == {}


def test_assign_walls_reports_errors_and_missing_beams():
    model = _wall_model()
    model.beam_walls.append(BeamWall(
        beam_uid="frame:missing", loadpat="DEAD", mass_per_area=220.0,
        height=2.5,
    ))
    etabs = _FakeEtabs(fail_names={"B2"})

    result = assign_walls_to_etabs(etabs, model)

    assert result["applied"] == 1
    assert result["skipped"] == 2
    assert any("B2: boom" in msg for msg in result["errors"])
    assert any("frame:missing" in msg for msg in result["errors"])
    assert etabs.units == ("tonf", "m")


def test_assign_walls_empty_model_does_nothing():
    etabs = _FakeEtabs()
    result = assign_walls_to_etabs(etabs, _model())
    assert result == {"applied": 0, "skipped": 0, "errors": []}
    assert etabs.unit_calls == []
    assert etabs.frame_obj.calls == []


# ═══════════════════════════════════════════════════════════════════════════
# Viewer panel integration
# ═══════════════════════════════════════════════════════════════════════════

class _FakeSelectableViewer(QWidget):
    selectionChanged = Signal(list)  # noqa: N815 - Qt signal name
    wallSelectionChanged = Signal(list)  # noqa: N815 - Qt signal name
    wallDeleteRequested = Signal(list)  # noqa: N815 - Qt signal name
    wallHeightEditRequested = Signal(int)  # noqa: N815 - Qt signal name

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_initialized = False
        self.models = []
        self.actions = []
        self.selection_enabled = False
        self.selected = []
        self.selected_walls = []
        self.wall_refreshes = 0

    def init_viewer(self):
        self.is_initialized = True

    def load_model(self, model):
        self.models.append(model)

    def view_fit(self):
        self.actions.append("fit")

    def view_iso(self):
        self.actions.append("iso")

    def toggle_wireframe(self):
        self.actions.append("wireframe")
        return True

    def set_selection_enabled(self, enabled):
        self.selection_enabled = bool(enabled)

    def set_selected_uids(self, uids):
        self.selected = list(uids)

    def set_selected_walls(self, indices):
        self.selected_walls = list(indices)

    def refresh_walls(self, model=None):
        self.wall_refreshes += 1

    def emit_selection(self, uids):
        self.selectionChanged.emit(list(uids))

    def emit_wall_selection(self, indices):
        self.wallSelectionChanged.emit(list(indices))

    def emit_wall_delete(self, indices):
        self.wallDeleteRequested.emit(list(indices))

    def emit_wall_height(self, index):
        self.wallHeightEditRequested.emit(int(index))


def _panel(qtbot, monkeypatch):
    import civiltools.viewer.occ_widget as occ_widget
    from civiltools.gui.model_viewer_panel import ModelViewerPanel

    monkeypatch.setattr(occ_widget, "OccViewerWidget", _FakeSelectableViewer)
    panel = ModelViewerPanel()
    qtbot.addWidget(panel)
    panel.resize(1100, 750)
    return panel


def test_panel_story_navigation_and_selection_sync(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    panel.show()
    panel.show_model(_model())
    qtbot.waitUntil(
        lambda: panel.viewer is not None and len(panel.viewer.models) == 1
    )

    items = [panel.story_combo.itemText(i) for i in range(panel.story_combo.count())]
    assert items == ["Base", "Story1", "Story2"]
    assert panel.story_combo.currentText() == "Story1"
    assert panel.plan_view.story == "Story1"
    assert panel.btn_prev_story.isEnabled()
    assert panel.btn_next_story.isEnabled()

    panel.btn_next_story.click()
    assert panel.story_combo.currentText() == "Story2"
    assert panel.plan_view.story == "Story2"
    assert not panel.btn_next_story.isEnabled()
    panel.btn_prev_story.click()
    assert panel.plan_view.story == "Story1"

    assert panel.selection_label.text() == "Selected beams: 0"
    panel.btn_wall_mode.setChecked(True)
    assert panel.plan_view.selection_enabled
    assert panel.viewer.selection_enabled

    # Selecting in the plan updates the count label and the 3D viewer.
    panel.plan_view.fit_view()
    panel.plan_view.pick_at(panel.plan_view.world_to_screen(3.0, 0.0))
    assert panel.selected_uids == ["frame:B1_1"]
    assert panel.selection_label.text() == "Selected beams: 1"
    assert panel.viewer.selected == ["frame:B1_1"]

    # Selecting in the 3D viewer updates the plan highlight and the label.
    panel.viewer.emit_selection(["frame:B2_1", "frame:B1_1"])
    assert panel.selected_uids == ["frame:B2_1", "frame:B1_1"]
    assert panel.selection_label.text() == "Selected beams: 2"
    assert panel.plan_view.selected_uids() == ["frame:B2_1", "frame:B1_1"]

    # Turning wall mode off clears the selection.
    panel.btn_wall_mode.setChecked(False)
    assert panel.selected_uids == []
    assert panel.selection_label.text() == "Selected beams: 0"
    assert panel.viewer.selected == []
    assert not panel.plan_view.selection_enabled


def test_panel_draws_walls_and_transfers_to_etabs(qtbot, monkeypatch):
    etabs = _FakeEtabs()
    panel = _panel(qtbot, monkeypatch)
    panel.set_etabs(etabs)
    panel.show()
    model = _model()
    panel.show_model(model)
    qtbot.waitUntil(
        lambda: panel.viewer is not None and len(panel.viewer.models) == 1
    )
    assert panel.wall_loadpat_combo.currentText() == "DEAD"

    panel.btn_wall_mode.setChecked(True)
    panel.plan_view.fit_view()
    panel.plan_view.pick_at(panel.plan_view.world_to_screen(3.0, 0.0))
    assert panel.selected_uids == ["frame:B1_1"]

    added, skipped = panel.draw_walls_on_selected()
    assert len(added) == 1
    assert skipped == []
    wall = model.beam_walls[0]
    assert wall.beam_uid == "frame:B1_1"
    assert wall.loadpat == "DEAD"
    assert wall.mass_per_area == pytest.approx(220.0)
    assert wall.opening_ratio == 0.0
    assert wall.height == pytest.approx(2.5)
    assert panel.walls_label.text() == "Walls drawn: 1"
    assert panel.viewer.wall_refreshes == 1
    assert panel.plan_view.wall_count_shown == 1
    assert panel.btn_transfer_walls.isEnabled()

    result = panel.transfer_walls_to_etabs()
    assert result["applied"] == 1
    assert result["skipped"] == 0
    call = etabs.frame_obj.calls[0]
    assert call["name"] == "B1"
    assert call["loadpat"] == "DEAD"
    assert call["height"] == pytest.approx(2.5)
    assert etabs.units == ("tonf", "m")
    assert "transferred" in panel._status.text()


def test_panel_facade_options_and_type_toggle(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    options = panel.wall_options()
    assert options.mass_per_area == pytest.approx(220.0)
    assert options.opening_ratio == 0.0
    assert options.auto_height is True
    assert not panel.height_spin.isEnabled()
    assert not panel.opening_spin.isEnabled()

    panel.radio_facade.setChecked(True)
    options = panel.wall_options()
    assert options.mass_per_area == pytest.approx(285.0)
    assert options.opening_ratio == pytest.approx(0.3)
    assert panel.interior_mass_spin.isEnabled() is False
    assert panel.opening_spin.isEnabled()

    panel.radio_override_height.setChecked(True)
    options = panel.wall_options()
    assert options.auto_height is False
    assert options.user_height == pytest.approx(3.0)
    assert panel.height_spin.isEnabled()


def test_panel_draw_requires_load_pattern_and_selection(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    model = _model()
    model.load_cases = []
    panel.show_model(model)
    panel._set_selected(["frame:B1_1"])
    panel.wall_loadpat_combo.setCurrentText("")
    with pytest.raises(ValueError, match="load pattern"):
        panel.draw_walls_on_selected()
    assert model.beam_walls == []

    panel._apply_selection([], source="plan")
    panel.wall_loadpat_combo.setCurrentText("DEAD")
    with pytest.raises(ValueError, match="Select at least one beam"):
        panel.draw_walls_on_selected()


def test_panel_transfer_requirements(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    with pytest.raises(RuntimeError, match="No model"):
        panel.transfer_walls_to_etabs()

    model = _model()
    panel.show_model(model)
    with pytest.raises(ValueError, match="Draw at least one wall"):
        panel.transfer_walls_to_etabs()

    draw_walls_on_beams(model, ["frame:B1_1"], WallDrawOptions(loadpat="DEAD"))
    panel._update_wall_count()
    with pytest.raises(RuntimeError, match="ETABS"):
        panel.transfer_walls_to_etabs()


def test_panel_without_etabs_stays_usable_for_drawing(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    model = _model()
    panel.show_model(model)
    panel._set_selected(["frame:B1_1"])
    panel.wall_loadpat_combo.setCurrentText("DEAD")
    added, skipped = panel.draw_walls_on_selected()
    assert len(added) == 1 and skipped == []
    assert panel.walls_label.text() == "Walls drawn: 1"


def test_panel_starts_in_wall_mode_with_beam_selection_active(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    panel.show()
    panel.show_model(_model())
    qtbot.waitUntil(
        lambda: panel.viewer is not None and len(panel.viewer.models) == 1
    )
    # Selection is available right away; the user does not need to toggle first.
    assert panel.btn_wall_mode.isChecked()
    assert panel.plan_view.selection_enabled
    assert panel.viewer.selection_enabled

    panel.plan_view.fit_view()
    panel.plan_view.pick_at(panel.plan_view.world_to_screen(3.0, 0.0))
    assert panel.selection_label.text() == "Selected beams: 1"
    assert panel.viewer.selected == ["frame:B1_1"]

    panel.btn_wall_mode.setChecked(False)
    assert not panel.plan_view.selection_enabled
    assert not panel.viewer.selection_enabled
    panel.btn_wall_mode.setChecked(True)
    assert panel.plan_view.selection_enabled
    assert panel.viewer.selection_enabled


# ═══════════════════════════════════════════════════════════════════════════
# MainWindow wiring
# ═══════════════════════════════════════════════════════════════════════════

def test_main_window_passes_etabs_to_viewer_panel(qapp, monkeypatch):
    import civiltools.gui.model_viewer_panel as panel_module
    from civiltools.gui.main_window import MainWindow

    class _FakePanel(QWidget):
        _is_model_viewer = True

        def __init__(self, parent=None):
            super().__init__(parent)
            self.etabs_calls = []
            self.shown = []

        @property
        def model(self):
            return None

        def set_etabs(self, etabs):
            self.etabs_calls.append(etabs)

        def show_model(self, model):
            self.shown.append(model)

    monkeypatch.setattr(panel_module, "ModelViewerPanel", _FakePanel)
    etabs = object()
    window = QMainWindow()
    window._conn = SimpleNamespace(etabs=etabs)
    window._tabs = QTabWidget()
    window._sync_poll_with_current_tab = lambda index: None
    window._current_viewer_model = MethodType(
        MainWindow._current_viewer_model, window
    )
    window._open_model_viewer_tab = MethodType(
        MainWindow._open_model_viewer_tab, window
    )

    model = SimpleNamespace(elements=[])
    idx = window._open_model_viewer_tab(model)
    panel = window._tabs.widget(idx)
    assert panel.etabs_calls == [etabs]
    assert panel.shown == [model]


# ═══════════════════════════════════════════════════════════════════════════
# Floor selection rule (FreeCAD add_wall_on_beams labels x stories)
# ═══════════════════════════════════════════════════════════════════════════


def test_draw_walls_on_selected_floors_uses_beam_line_not_selected_floor():
    model = _model()

    added, skipped = draw_walls_on_beams(
        model,
        ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD"),
        stories=["Story2"],
    )

    assert skipped == []
    assert [w.beam_uid for w in added] == ["frame:B1_2"]
    # The selected beam's own floor was not selected -> no wall on Story1.
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B1_2"]


def test_draw_walls_on_floors_without_matching_beam_draws_nothing():
    model = _model()

    added, skipped = draw_walls_on_beams(
        model,
        ["frame:B2_1"],
        WallDrawOptions(loadpat="DEAD"),
        stories=["Story2"],
    )

    assert added == []
    assert skipped == []
    assert model.beam_walls == []


def test_draw_walls_without_floors_draws_selected_beams_only():
    model = _model()

    added, skipped = draw_walls_on_beams(
        model,
        ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD"),
        stories=[],
    )

    assert skipped == []
    assert [w.beam_uid for w in added] == ["frame:B1_1"]


def test_draw_walls_on_floors_replace_targets_only():
    model = _model()
    options = WallDrawOptions(loadpat="DEAD")
    draw_walls_on_beams(model, ["frame:B2_1"], options)
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B2_1"]

    added, _skipped = draw_walls_on_beams(
        model,
        ["frame:B1_1"],
        options,
        stories=["Story1", "Story2"],
    )

    assert sorted(w.beam_uid for w in added) == ["frame:B1_1", "frame:B1_2"]
    # B2's existing wall is not a target of this run, so it stays.
    assert sorted(w.beam_uid for w in model.beam_walls) == [
        "frame:B1_1",
        "frame:B1_2",
        "frame:B2_1",
    ]


# ═══════════════════════════════════════════════════════════════════════════
# Panel floors list
# ═══════════════════════════════════════════════════════════════════════════


def test_panel_floors_list_limits_drawing_to_selected_floors(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    model = _model()
    panel.show_model(model)

    items = [
        panel.floors_list.item(i).text()
        for i in range(panel.floors_list.count())
    ]
    assert items == ["Base", "Story1", "Story2"]
    assert panel.selected_floors() == []

    panel.floors_list.item(2).setSelected(True)  # Story2
    assert panel.selected_floors() == ["Story2"]

    panel._set_selected(["frame:B1_1"])
    panel.wall_loadpat_combo.setCurrentText("DEAD")
    added, skipped = panel.draw_walls_on_selected()

    assert skipped == []
    assert [w.beam_uid for w in added] == ["frame:B1_2"]
    assert panel.walls_label.text() == "Walls drawn: 1"


def test_panel_refresh_walls_updates_display_and_count(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    panel.show()
    model = _model()
    panel.show_model(model)
    qtbot.waitUntil(
        lambda: panel.viewer is not None and len(panel.viewer.models) == 1
    )
    draw_walls_on_beams(
        model, ["frame:B1_1"], WallDrawOptions(loadpat="DEAD")
    )

    panel.refresh_walls()

    assert panel.viewer.wall_refreshes == 1
    assert panel.walls_label.text() == "Walls drawn: 1"
    assert panel.plan_view.wall_count_shown == 1


# ═══════════════════════════════════════════════════════════════════════════
# Wall Load on Frames dialog
# ═══════════════════════════════════════════════════════════════════════════


class _FakeDialogFrameObj(_FakeFrameObj):
    def __init__(self):
        super().__init__()
        self.direct_calls = []
        self.beams = {"B1", "B2"}
        self.labels = {"B1": ("B1", "Story1"), "B2": ("B2", "Story1")}

    def is_beam(self, name):
        return name in self.beams

    def get_label_from_name(self, name):
        return self.labels[name]

    def assign_gravity_load_to_selfs_and_above_beams(self, **kwargs):
        self.direct_calls.append(kwargs)


class _FakeDialogEtabs(_FakeEtabs):
    def __init__(self, selected=()):
        super().__init__()
        self.frame_obj = _FakeDialogFrameObj()
        self.selected_frames = list(selected)
        self.story = SimpleNamespace(
            get_sorted_story_name=lambda **kwargs: ["Story1", "Story2"],
        )
        self.select_obj = SimpleNamespace(
            get_selected_obj_type=(
                lambda n: list(self.selected_frames) if n == 2 else []
            )
        )


class _MessageCapture:
    def __init__(self):
        self.information = []
        self.warning = []
        self.critical = []


def _patch_dialog_messages(monkeypatch):
    import civiltools.gui.dialogs.wall_load_dialog as dialog_module

    capture = _MessageCapture()

    class _FakeMessageBox:
        @staticmethod
        def information(parent, title, text):
            capture.information.append(text)

        @staticmethod
        def warning(parent, title, text):
            capture.warning.append(text)

        @staticmethod
        def critical(parent, title, text):
            capture.critical.append(text)

    monkeypatch.setattr(dialog_module, "QMessageBox", _FakeMessageBox)
    return dialog_module, capture


def _wall_dialog(qtbot, etabs):
    from civiltools.gui.dialogs.wall_load_dialog import WallLoadDialog

    dialog = WallLoadDialog(etabs)
    qtbot.addWidget(dialog)
    return dialog


def _select_story(dialog, name):
    for i in range(dialog.ui.stories.count()):
        item = dialog.ui.stories.item(i)
        if item.text() == name:
            item.setSelected(True)


def test_wall_dialog_without_imported_model_uses_etabs_directly(qtbot, monkeypatch):
    _module, _capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs()
    dialog = _wall_dialog(qtbot, etabs)

    assert dialog._apply_mode() == "etabs"
    assert not dialog.ui.etabs_button.isHidden()
    assert dialog.ui.etabs_button.isChecked()
    assert dialog.ui.freecad_button.isHidden()
    assert dialog.ui.etabs_from_freecad_button.isHidden()
    assert dialog.ui.get_from_etabs_draw_on_freecad.isHidden()
    assert dialog.ui.assign_button.text() == "Assign"
    # The Refresh button has been removed from the .ui.
    assert dialog.ui.findChild(QWidget, "refresh_button") is None
    stories = [
        dialog.ui.stories.item(i).text()
        for i in range(dialog.ui.stories.count())
    ]
    assert stories == ["Story1", "Story2"]
    assert dialog._selected_stories() == []
    loadpats = [
        dialog.ui.loadpat.itemText(i)
        for i in range(dialog.ui.loadpat.count())
    ]
    assert loadpats == ["DEAD", "LIVE"]


def test_wall_dialog_with_model_offers_civiltools_and_transfer(qtbot, monkeypatch):
    _module, _capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs()
    dialog = _wall_dialog(qtbot, etabs)

    dialog.set_existing_model(_model())

    assert dialog._apply_mode() == "civiltools"
    # FreeCAD keeps all three Apply To choices visible with a model imported.
    assert not dialog.ui.etabs_button.isHidden()
    assert not dialog.ui.freecad_button.isHidden()
    assert dialog.ui.freecad_button.isChecked()
    assert dialog.ui.freecad_button.text() == "civilTools"
    assert not dialog.ui.etabs_from_freecad_button.isHidden()
    assert dialog.ui.etabs_from_freecad_button.text() == "Transfer to ETABS"
    assert dialog.ui.assign_button.text() == "Draw Walls"
    assert dialog.ui.get_from_etabs_draw_on_freecad.isEnabled()
    assert dialog._selected_stories() == []
    stories = [
        dialog.ui.stories.item(i).text()
        for i in range(dialog.ui.stories.count())
    ]
    assert stories == ["Base", "Story1", "Story2"]

    dialog.ui.etabs_button.setChecked(True)
    assert dialog._apply_mode() == "etabs"
    assert dialog.ui.assign_button.text() == "Assign"
    assert not dialog.ui.get_from_etabs_draw_on_freecad.isEnabled()

    dialog.ui.etabs_from_freecad_button.setChecked(True)
    assert dialog._apply_mode() == "transfer"
    assert dialog.ui.assign_button.text() == "Transfer to ETABS"
    assert not dialog.ui.get_from_etabs_draw_on_freecad.isEnabled()


def test_wall_dialog_draws_on_selected_floors_in_civiltools(qtbot, monkeypatch):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs()
    panel = _panel(qtbot, monkeypatch)
    model = _model()
    panel.show_model(model)
    panel._set_selected(["frame:B1_1"])
    dialog = _wall_dialog(qtbot, etabs)
    dialog.set_existing_model(model)
    dialog.set_model_viewer_panel(panel)
    _select_story(dialog, "Story2")
    panel.story_combo.setCurrentText("Story2")  # plan shows the floor drawn on

    dialog._run()

    assert capture.warning == []
    assert capture.critical == []
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B1_2"]
    assert dialog.result is not None and dialog.result.ok
    assert panel.walls_label.text() == "Walls drawn: 1"
    assert panel.plan_view.wall_count_shown == 1
    assert capture.information


def test_wall_dialog_without_floors_draws_selected_beam_only(qtbot, monkeypatch):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs()
    panel = _panel(qtbot, monkeypatch)
    model = _model()
    panel.show_model(model)
    panel._set_selected(["frame:B1_1"])
    dialog = _wall_dialog(qtbot, etabs)
    dialog.set_existing_model(model)
    dialog.set_model_viewer_panel(panel)

    dialog._run()

    assert capture.warning == []
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B1_1"]


def test_wall_dialog_from_etabs_selection_maps_labels_to_floors(qtbot, monkeypatch):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs(selected=["B1"])
    etabs.frame_obj.labels["B1"] = ("B1", "Story2")
    panel = _panel(qtbot, monkeypatch)
    model = _model()
    panel.show_model(model)
    dialog = _wall_dialog(qtbot, etabs)
    dialog.set_existing_model(model)
    dialog.set_model_viewer_panel(panel)
    dialog.ui.get_from_etabs_draw_on_freecad.setChecked(True)
    _select_story(dialog, "Story1")

    dialog._run()

    assert capture.warning == []
    # ETABS-selected beam is B1@Story2; the wall goes on the ticked floor Story1.
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B1_1"]


def test_wall_dialog_transfer_to_etabs_calls_etabs_api(qtbot, monkeypatch):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs()
    model = _wall_model()
    dialog = _wall_dialog(qtbot, etabs)
    dialog.set_existing_model(model)
    dialog.ui.etabs_from_freecad_button.setChecked(True)

    dialog._run()

    assert capture.warning == []
    assert [call["name"] for call in etabs.frame_obj.calls] == ["B1", "B2"]
    assert dialog.result is not None and dialog.result.ok
    assert "2 applied" in capture.information[0]


def test_wall_dialog_transfer_requires_drawn_walls(qtbot, monkeypatch):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs()
    dialog = _wall_dialog(qtbot, etabs)
    dialog.set_existing_model(_model())
    dialog.ui.etabs_from_freecad_button.setChecked(True)

    dialog._run()

    assert etabs.frame_obj.calls == []
    assert dialog.result is None
    assert capture.warning == ["Draw at least one wall before transferring loads."]


def test_wall_dialog_etabs_directly_without_floors_uses_selected_storey(
    qtbot, monkeypatch
):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs(selected=["B1", "C1"])
    etabs.frame_obj.beams = {"B1"}  # C1 is a column, not a beam
    dialog = _wall_dialog(qtbot, etabs)

    dialog._run()

    assert capture.warning == []
    assert len(etabs.frame_obj.direct_calls) == 1
    call = etabs.frame_obj.direct_calls[0]
    assert call["names"] == ["B1"]
    assert call["stories"] == ["Story1"]
    assert call["loadpat"] == "DEAD"
    assert call["mass_per_area"] == pytest.approx(220.0)
    assert call["opening_ratio"] == 0.0
    assert call["height"] is None
    assert call["relative"] is True
    assert call["replace"] is True
    assert call["dist1"] == pytest.approx(0.0)
    assert call["dist2"] == pytest.approx(1.0)
    assert etabs.units == ("tonf", "m")
    assert dialog.result is not None and dialog.result.ok


def test_wall_dialog_etabs_directly_with_floors_uses_ticked_floors(
    qtbot, monkeypatch
):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs(selected=["B1"])
    dialog = _wall_dialog(qtbot, etabs)
    dialog.ui.facade_wall_radiobutton.setChecked(True)
    dialog.ui.override_height.setChecked(True)
    dialog.ui.user_height.setValue(2.4)
    dialog.ui.dist1.setValue(0.2)
    dialog.ui.dist2.setValue(0.8)
    _select_story(dialog, "Story2")

    dialog._run()

    assert capture.warning == []
    call = etabs.frame_obj.direct_calls[0]
    assert call["names"] == ["B1"]
    assert call["stories"] == ["Story2"]
    assert call["mass_per_area"] == pytest.approx(285.0)
    assert call["opening_ratio"] == pytest.approx(0.3)
    assert call["height"] == pytest.approx(2.4)
    assert call["dist1"] == pytest.approx(0.2)
    assert call["dist2"] == pytest.approx(0.8)


def test_wall_dialog_etabs_directly_requires_etabs_selection(qtbot, monkeypatch):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs(selected=[])
    dialog = _wall_dialog(qtbot, etabs)

    dialog._run()

    assert etabs.frame_obj.direct_calls == []
    assert capture.warning == ["Select at least one beam in ETABS."]
    assert dialog.result is None


def test_wall_dialog_widget_states_follow_wall_type_height_and_relative(
    qtbot, monkeypatch
):
    _module, _capture = _patch_dialog_messages(monkeypatch)
    dialog = _wall_dialog(qtbot, _FakeDialogEtabs())

    ui = dialog.ui
    assert ui.mass.isEnabled()
    assert not ui.facade_wall_mass.isEnabled()
    assert not ui.opening_ratio.isEnabled()
    assert ui.none_beam_h.isEnabled()
    assert not ui.user_height.isEnabled()

    ui.facade_wall_radiobutton.setChecked(True)
    assert not ui.mass.isEnabled()
    assert ui.facade_wall_mass.isEnabled()
    assert ui.opening_ratio.isEnabled()

    ui.override_height.setChecked(True)
    assert not ui.none_beam_h.isEnabled()
    assert ui.user_height.isEnabled()

    ui.relative.setChecked(False)
    assert ui.dist1.suffix() == " m"
    assert ui.dist1.maximum() == pytest.approx(30.0)
    ui.relative.setChecked(True)
    assert ui.dist1.suffix() == ""
    assert ui.dist1.maximum() == pytest.approx(1.0)


def test_wall_dialog_invalid_distances_warn_and_do_not_assign(qtbot, monkeypatch):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs(selected=["B1"])
    dialog = _wall_dialog(qtbot, etabs)
    dialog.ui.dist1.setValue(0.6)
    dialog.ui.dist2.setValue(0.4)

    dialog._run()

    assert etabs.frame_obj.direct_calls == []
    assert capture.warning and "dist 2" in capture.warning[0]
    assert dialog.result is None


def test_main_window_passes_existing_model_and_panel_to_wall_dialog(
    qapp, monkeypatch
):
    import civiltools.gui.dialogs.wall_load_dialog as dialog_module
    from civiltools.gui.main_window import MainWindow

    received = {}

    class _FakeDialog:
        DialogCode = SimpleNamespace(Accepted=1, Rejected=0)

        def __init__(self, etabs, parent=None):
            self.result = None

        def set_existing_model(self, model):
            received["model"] = model

        def set_model_viewer_panel(self, panel):
            received["panel"] = panel

        def exec(self):
            return self.DialogCode.Rejected

    monkeypatch.setattr(dialog_module, "WallLoadDialog", _FakeDialog)

    model = SimpleNamespace(elements=[])
    panel = SimpleNamespace(model=model)
    window = QMainWindow()
    window._conn = SimpleNamespace(etabs=object())
    window._model_viewer_panel = panel
    window._tabs = QTabWidget()
    window._sync_poll_with_current_tab = lambda index: None
    window._current_viewer_model = MethodType(
        MainWindow._current_viewer_model, window
    )

    class _Cmd:
        dialog_class = "civiltools.gui.dialogs.wall_load_dialog.WallLoadDialog"

    result = MainWindow._run_dialog_command(window, _Cmd)

    assert result is None
    assert received["model"] is model
    assert received["panel"] is panel


# ═══════════════════════════════════════════════════════════════════════════
# Wall picking, deletion and height editing
# ═══════════════════════════════════════════════════════════════════════════


def test_wall_volume_corners_span_wall_extent():
    p1 = (0.0, 0.0, 3.0)
    p2 = (6.0, 0.0, 3.0)
    corners = wall_volume_corners(p1, p2, 2.5, thickness=0.2)
    assert len(corners) == 8
    assert sorted({round(c[2], 6) for c in corners}) == [3.0, 5.5]
    assert sorted({round(c[1], 6) for c in corners}) == [-0.1, 0.1]
    assert wall_volume_corners(p1, p2, 0.0) == []


def test_wall_indices_on_floors_filters_by_beam_story():
    model = _model()
    draw_walls_on_beams(
        model,
        ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD"),
        stories=["Story1", "Story2"],
    )
    assert [w.beam_uid for w in model.beam_walls] == [
        "frame:B1_1",
        "frame:B1_2",
    ]
    assert wall_indices_on_floors(model, [0, 1], ["Story2"]) == [1]
    assert wall_indices_on_floors(model, [0, 1], []) == [0, 1]
    assert wall_indices_on_floors(model, [0, 5], None) == [0]


def test_remove_walls_deletes_only_requested():
    model = _model()
    draw_walls_on_beams(
        model,
        ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD"),
        stories=["Story1", "Story2"],
    )
    removed = remove_walls(model, [1])
    assert [w.beam_uid for w in removed] == ["frame:B1_2"]
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B1_1"]


def test_set_wall_height_overrides_wall_and_validates():
    model = _wall_model()
    wall = set_wall_height(model, 0, 4.25)
    assert wall is model.beam_walls[0]
    assert wall.height == pytest.approx(4.25)
    assert wall.auto_height is False
    with pytest.raises(IndexError):
        set_wall_height(model, 9, 3.0)
    with pytest.raises(ValueError):
        set_wall_height(model, 0, 0.0)


def _occ_viewer_for_selection(qtbot):
    from civiltools.viewer.occ_widget import OccViewerWidget

    viewer = OccViewerWidget()
    qtbot.addWidget(viewer)
    viewer._guard = lambda: True
    viewer._beam_ais = {"frame:B1": object()}
    viewer._wall_items = {0: object()}
    viewer._apply_highlight = lambda: None
    viewer._apply_wall_highlight = lambda: None
    square = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    viewer._visible_beam_polygons = lambda: {"frame:B1": square}
    viewer._visible_wall_polygons = lambda: {"0": square}
    return viewer


def test_occ_viewer_wall_pick_and_box_selection(qtbot):
    viewer = _occ_viewer_for_selection(qtbot)
    beams, walls = [], []
    viewer.selectionChanged.connect(beams.append)
    viewer.wallSelectionChanged.connect(walls.append)

    viewer.pick_at((50, 50))
    assert viewer.selected_walls() == [0]
    assert viewer.selected_uids() == []
    assert walls == [[0]]
    assert beams == []

    viewer.select_in_rect((0, 0), (120, 120))
    assert viewer.selected_uids() == ["frame:B1"]
    assert viewer.selected_walls() == [0]

    viewer._set_selection(["frame:B1"])
    viewer.pick_at((50, 50))  # the wall wins over the beam below it
    assert viewer.selected_walls() == [0]
    assert viewer.selected_uids() == []


def test_occ_viewer_right_click_wall_and_delete_key_emit_requests(qtbot):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    viewer = _occ_viewer_for_selection(qtbot)
    height_requests, delete_requests = [], []
    viewer.wallHeightEditRequested.connect(height_requests.append)
    viewer.wallDeleteRequested.connect(delete_requests.append)

    viewer._handle_wall_right_click((50, 50))
    assert height_requests == [0]
    assert viewer.selected_walls() == [0]

    viewer._selection_enabled = True
    event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_Delete,
        Qt.KeyboardModifier.NoModifier,
    )
    viewer.keyPressEvent(event)
    assert delete_requests == [[0]]

    viewer._set_wall_selection([])
    viewer.keyPressEvent(event)
    assert delete_requests == [[0]]


class _FakeSettings:
    def __init__(self, data=None, store=None):
        self.data = dict(data or {})
        self.store = store if store is not None else []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.store.append((key, value))


def _patch_settings(monkeypatch, data=None):
    import civiltools.gui.model_viewer_panel as panel_module

    state = {"data": dict(data or {}), "set_calls": []}

    class _FakeSettingsClass:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, key, default=None):
            return state["data"].get(key, default)

        def set(self, key, value):
            state["data"][key] = value
            state["set_calls"].append((key, value))

    monkeypatch.setattr(panel_module, "Settings", _FakeSettingsClass)
    return state


def _shown_panel_with_walls(qtbot, monkeypatch):
    panel = _panel(qtbot, monkeypatch)
    panel.show()
    model = _model()
    draw_walls_on_beams(
        model,
        ["frame:B1_1"],
        WallDrawOptions(loadpat="DEAD"),
        stories=["Story1", "Story2"],
    )
    panel.show_model(model)
    qtbot.waitUntil(
        lambda: panel.viewer is not None and len(panel.viewer.models) == 1
    )
    return panel, model


def test_panel_tracks_wall_selection_in_label(qtbot, monkeypatch):
    panel, _model_ = _shown_panel_with_walls(qtbot, monkeypatch)

    panel.viewer.emit_wall_selection([0, 1])
    assert panel.selected_wall_indices == [0, 1]
    assert panel.selection_label.text() == "Selected beams: 0, walls: 2"

    panel.viewer.emit_selection(["frame:B1_1"])
    assert panel.selection_label.text() == "Selected beams: 1, walls: 2"

    panel.viewer.emit_wall_selection([])
    assert panel.selected_wall_indices == []
    assert panel.selection_label.text() == "Selected beams: 1"

    panel.viewer.emit_wall_selection([0])
    panel.btn_wall_mode.setChecked(False)
    assert panel.selected_wall_indices == []
    assert panel.viewer.selected_walls == []


def test_panel_delete_walls_respects_floors_and_asks_beforehand(qtbot, monkeypatch):
    panel, model = _shown_panel_with_walls(qtbot, monkeypatch)
    settings_state = _patch_settings(monkeypatch)
    asked = []
    monkeypatch.setattr(
        panel,
        "_ask_delete_walls",
        lambda count: asked.append(count) or (True, False),
    )
    panel.floors_list.item(2).setSelected(True)  # Story2 only
    panel.viewer.emit_wall_delete([0, 1])

    assert asked == [1]
    assert settings_state["set_calls"] == []
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B1_1"]
    assert panel.walls_label.text() == "Walls drawn: 1"
    assert panel._status.text() == "1 wall(s) deleted."


def test_panel_delete_walls_cancel_and_remember_choice(qtbot, monkeypatch):
    panel, model = _shown_panel_with_walls(qtbot, monkeypatch)
    settings_state = _patch_settings(monkeypatch)
    answers = [(False, True)]
    asked = []
    monkeypatch.setattr(
        panel,
        "_ask_delete_walls",
        lambda count: asked.append(count) or answers.pop(0),
    )

    assert panel.delete_walls([0]) == []
    assert len(model.beam_walls) == 2
    assert settings_state["set_calls"] == []

    answers.append((True, True))
    removed = panel.delete_walls([0])
    assert [w.beam_uid for w in removed] == ["frame:B1_1"]
    assert settings_state["set_calls"] == [("confirm_delete_walls", False)]


def test_panel_delete_walls_skips_confirmation_when_preference_saved(
    qtbot, monkeypatch
):
    panel, model = _shown_panel_with_walls(qtbot, monkeypatch)
    _patch_settings(monkeypatch, {"confirm_delete_walls": False})
    asked = []
    monkeypatch.setattr(
        panel,
        "_ask_delete_walls",
        lambda count: asked.append(count) or (True, True),
    )

    removed = panel.delete_walls([0])

    assert asked == []
    assert [w.beam_uid for w in removed] == ["frame:B1_1"]
    assert [w.beam_uid for w in model.beam_walls] == ["frame:B1_2"]


def test_panel_delete_walls_rejects_selection_outside_selected_floors(
    qtbot, monkeypatch
):
    panel, model = _shown_panel_with_walls(qtbot, monkeypatch)
    _patch_settings(monkeypatch)
    asked = []
    monkeypatch.setattr(
        panel,
        "_ask_delete_walls",
        lambda count: asked.append(count) or (True, False),
    )
    panel.floors_list.item(2).setSelected(True)  # Story2

    with pytest.raises(ValueError, match="selected floors"):
        panel.delete_walls([0])  # wall on Story1

    assert asked == []
    assert len(model.beam_walls) == 2


def test_panel_wall_height_set_and_right_click_prompt(qtbot, monkeypatch):
    panel, model = _shown_panel_with_walls(qtbot, monkeypatch)
    wall = panel.set_wall_height(0, 4.2)
    assert wall.height == pytest.approx(4.2)
    assert wall.auto_height is False
    assert panel.viewer.wall_refreshes == 1
    assert panel._status.text() == "Wall height set to 4.2 m."
    with pytest.raises(IndexError):
        panel.set_wall_height(9, 3.0)
    with pytest.raises(ValueError):
        panel.set_wall_height(0, 0.0)

    prompts = []
    monkeypatch.setattr(
        panel,
        "_prompt_wall_height",
        lambda current: prompts.append(current) or 2.75,
    )
    panel.viewer.emit_wall_height(0)
    assert prompts and prompts[0] == pytest.approx(4.2)
    assert model.beam_walls[0].height == pytest.approx(2.75)

    refreshes = panel.viewer.wall_refreshes
    monkeypatch.setattr(panel, "_prompt_wall_height", lambda current: None)
    panel.viewer.emit_wall_height(0)
    assert model.beam_walls[0].height == pytest.approx(2.75)
    assert panel.viewer.wall_refreshes == refreshes


def test_confirm_delete_walls_setting_persists(tmp_path):
    from civiltools.config import Settings

    path = tmp_path / "settings.json"
    settings = Settings(path)
    assert settings.get("confirm_delete_walls") is True
    settings.set("confirm_delete_walls", False)
    assert Settings(path).get("confirm_delete_walls") is False


def test_wall_dialog_with_model_etabs_directly_uses_etabs_selection(
    qtbot, monkeypatch
):
    _module, capture = _patch_dialog_messages(monkeypatch)
    etabs = _FakeDialogEtabs(selected=["B1"])
    panel = _panel(qtbot, monkeypatch)
    model = _model()
    panel.show_model(model)
    dialog = _wall_dialog(qtbot, etabs)
    dialog.set_existing_model(model)
    dialog.set_model_viewer_panel(panel)
    dialog.ui.etabs_button.setChecked(True)

    assert dialog._apply_mode() == "etabs"
    dialog._run()

    assert capture.warning == []
    assert capture.critical == []
    assert len(etabs.frame_obj.direct_calls) == 1
    call = etabs.frame_obj.direct_calls[0]
    assert call["names"] == ["B1"]
    assert call["stories"] == ["Story1"]
    # Direct ETABS assignment must not draw walls in the imported model.
    assert model.beam_walls == []
    assert dialog.result is not None and dialog.result.ok


def test_wall_dialog_height_settings_live_in_wall_height_group(qtbot, monkeypatch):
    _module, _capture = _patch_dialog_messages(monkeypatch)
    dialog = _wall_dialog(qtbot, _FakeDialogEtabs())
    group = dialog.ui.groupBox

    for name in (
        "auto_height",
        "override_height",
        "none_beam_h",
        "parapet_wall_height",
        "user_height",
        "height_from_below",
    ):
        assert getattr(dialog.ui, name).parent() is group
    assert dialog.ui.replace.parent() is dialog.ui.frame

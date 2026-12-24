"""Tests for the ported Import ETABS Model command.

Covers the pure geometry helpers, the extracted-geometry → BuildingModel
conversion, the OCC shape builders, the IFC writer, and command registration.
Runs headless with fake ETABS data (no live ETABS needed).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from civiltools.commands import REGISTRY
from civiltools.core.etabs_model_import import ImportOptions, build_building_model
from civiltools.core.geometry3d import frame_local_axes, section_outline

# ═══════════════════════════════════════════════════════════════════════════
# Pure geometry helpers
# ═══════════════════════════════════════════════════════════════════════════

class TestFrameLocalAxes:
    def test_beam_mapping_matches_freecad(self):
        # +X beam: ETABS local2=+Z, local3=-Y -> width (T2) along +Y,
        # height (T3) along +Z.  Provided axes already include rotation.
        e1, width_axis, height_axis = frame_local_axes(
            (0, 0, 3), (6, 0, 3),
            local2=(0, 0, 1), local3=(0, -1, 0), rotation=30.0,
        )
        assert e1 == pytest.approx((1, 0, 0))
        assert width_axis == pytest.approx((0, 1, 0))
        assert height_axis == pytest.approx((0, 0, 1))

    def test_column_mapping_matches_freecad(self):
        # The FreeCAD original adds 90 degrees to column rotations, so the
        # width lies on local3 and the height is opposite local2.
        e1, width_axis, height_axis = frame_local_axes(
            (0, 0, 0), (0, 0, 3),
            local2=(1, 0, 0), local3=(0, 1, 0), is_column=True,
        )
        assert e1 == pytest.approx((0, 0, 1))
        assert width_axis == pytest.approx((0, 1, 0))
        assert height_axis == pytest.approx((-1, 0, 0))

    def test_column_rotation_90_matrix(self):
        # Column with ETABS rotation 90: local2=+Y, local3=-X.
        _, width_axis, height_axis = frame_local_axes(
            (0, 0, 0), (0, 0, 3),
            local2=(0, 1, 0), local3=(-1, 0, 0), is_column=True,
        )
        assert width_axis == pytest.approx((-1, 0, 0))
        assert height_axis == pytest.approx((0, -1, 0))

    def test_fallback_for_horizontal_member(self):
        e1, width_axis, height_axis = frame_local_axes((0, 0, 3), (6, 0, 3))
        assert e1 == pytest.approx((1, 0, 0))
        assert width_axis == pytest.approx((0, 1, 0))
        assert height_axis == pytest.approx((0, 0, 1))

    def test_fallback_rotation_is_right_handed_about_member(self):
        _, width_axis, height_axis = frame_local_axes(
            (0, 0, 3), (6, 0, 3), rotation=30.0
        )
        assert width_axis == pytest.approx((0.0, 0.8660254, 0.5), abs=1e-6)
        assert height_axis == pytest.approx((0.0, -0.5, 0.8660254), abs=1e-6)

    def test_fallback_for_vertical_column(self):
        e1, width_axis, height_axis = frame_local_axes(
            (0, 0, 0), (0, 0, 3), is_column=True
        )
        assert e1 == pytest.approx((0, 0, 1))
        assert width_axis == pytest.approx((0, 1, 0))
        assert height_axis == pytest.approx((-1, 0, 0))

    def test_zero_length_member_raises(self):
        with pytest.raises(ValueError):
            frame_local_axes((0, 0, 0), (0, 0, 0))


class TestSectionOutline:
    def test_rectangular_with_offset(self):
        outline = section_outline("R", 0.5, 0.4, offset=(0.1, -0.2))
        assert outline["kind"] == "polygon"
        us = [p[0] for p in outline["outer"]]
        vs = [p[1] for p in outline["outer"]]
        assert (min(us), max(us)) == pytest.approx((-0.15, 0.35))
        assert (min(vs), max(vs)) == pytest.approx((-0.4, 0.0))

    def test_circle_uses_width_as_diameter(self):
        outline = section_outline("C", 0.4, 0.4, offset=(0.05, 0.1))
        assert outline == {
            "kind": "circle",
            "center": (0.05, 0.1),
            "radius": pytest.approx(0.2),
        }

    def test_h_section_has_twelve_points(self):
        outline = section_outline("H", 0.2, 0.4, tw=0.01, tf=0.015)
        assert outline["kind"] == "polygon"
        assert len(outline["outer"]) == 12
        assert outline["inner"] is None
        # web width at mid-height
        us = sorted({round(p[0], 6) for p in outline["outer"]})
        assert us == [-0.1, -0.005, 0.005, 0.1]

    def test_u_section_matches_freecad_profile_orientation(self):
        outline = section_outline("U", 0.2, 0.3, tw=0.01, tf=0.015)
        assert outline["kind"] == "polygon"
        assert len(outline["outer"]) == 8
        # web along the bottom (v = -height/2), flanges at u = +/-width/2
        assert min(v for _, v in outline["outer"]) == pytest.approx(-0.15)
        assert max(v for _, v in outline["outer"]) == pytest.approx(0.15)
        top_us = sorted(round(u, 6) for u, v in outline["outer"] if v > 0.14)
        assert top_us == [-0.1, -0.085, 0.085, 0.1]

    def test_box_section_has_inner_void(self):
        outline = section_outline("RH", 0.4, 0.6, tw=0.02, tf=0.02)
        assert outline["inner"] is not None
        us = [p[0] for p in outline["inner"]]
        assert max(us) == pytest.approx(0.18)

    def test_steel_shape_with_missing_web_falls_back_to_rectangle(self):
        outline = section_outline("H", 0.2, 0.4, tw=None, tf=None)
        assert len(outline["outer"]) == 4

    def test_unknown_shape_falls_back_to_rectangle(self):
        outline = section_outline("None", 0.3, 0.3)
        assert len(outline["outer"]) == 4

    def test_non_positive_dimensions_raise(self):
        with pytest.raises(ValueError):
            section_outline("R", 0.0, 0.3)


# ═══════════════════════════════════════════════════════════════════════════
# Extracted geometry → BuildingModel
# ═══════════════════════════════════════════════════════════════════════════

def _frame(name, obj_type, **overrides):
    data = dict(
        name=name,
        obj_type=obj_type,
        story="Story1",
        start=(0.0, 0.0, 3.0),
        end=(6.0, 0.0, 3.0),
        width=0.3,
        height=0.5,
        rotation=0.0,
        local2=(0.0, 0.0, 1.0),
        local3=(0.0, -1.0, 0.0),
        label="1",
        section="B1",
        section_type=8,
        section_shape="R",
        section_category="REC",
        tw=0.0,
        tf=0.0,
        cardinal_point=5,
        insertion_offset=(0.0, 0.0),
    )
    data.update(overrides)
    return SimpleNamespace(**data)


def _area(name, obj_type, **overrides):
    data = dict(
        name=name,
        obj_type=obj_type,
        story="Story1",
        vertices=[(0, 0, 3), (4, 0, 3), (4, 3, 3), (0, 3, 3)],
        label="1",
        design_type=2,
    )
    data.update(overrides)
    return SimpleNamespace(**data)


def _extracted():
    return {
        "model_name": "TestModel",
        "stories": [
            SimpleNamespace(name="Story1", elevation=3.0, height=3.0),
            SimpleNamespace(name="Base", elevation=0.0, height=0.0),
        ],
        "frames": [
            _frame("F1", "beam"),
            _frame("F2", "column", start=(0, 0, 0), end=(0, 0, 3),
                   local2=(1, 0, 0), local3=(0, 1, 0),
                   section="C1", section_shape="C", section_category="CIRCLE"),
            _frame("F3", "brace", start=(6, 0, 0), end=(6, 0, 3),
                   local2=(1, 0, 0), local3=(0, 1, 0)),
            _frame("F4", "beam", start=(0, 0, 3), end=(0, 0, 3)),  # zero length
        ],
        "areas": [
            _area("A1", "floor"),
            _area("A2", "wall", label="2", design_type=1),
            _area("A3", "opening", label="3", design_type=4),
        ],
    }


class TestBuildBuildingModel:
    def test_builds_stories_sorted_and_all_element_types(self):
        model = build_building_model(_extracted(), ImportOptions())

        assert model.project_name == "TestModel"
        assert [s.name for s in model.stories] == ["Base", "Story1"]

        types = [e.element_type for e in model.elements]
        assert types == [
            "beam", "column", "brace",
            "floor", "wall", "opening",
        ]
        # zero-length F4 skipped
        assert all(e.properties.get("etabs_name") != "F4" for e in model.elements)

    def test_frame_keeps_section_and_placement_data(self):
        model = build_building_model(_extracted(), ImportOptions())
        beam = next(e for e in model.elements if e.properties["etabs_name"] == "F1")

        assert beam.uid == "frame:F1"
        assert beam.label == "1_Story1"
        assert beam.story == "Story1"
        assert beam.section == "B1"
        assert beam.width == 0.3
        assert beam.depth == 0.5
        assert beam.properties["section_shape"] == "R"
        assert beam.properties["local2"] == (0.0, 0.0, 1.0)
        assert beam.properties["local3"] == (0.0, -1.0, 0.0)
        assert beam.properties["insertion_offset"] == (0.0, 0.0)
        assert model.sections["B1"].shape == "R"

    def test_area_keeps_polygon_vertices(self):
        model = build_building_model(_extracted(), ImportOptions())
        floor = next(e for e in model.elements if e.properties["etabs_name"] == "A1")

        assert floor.uid == "area:A1"
        assert floor.element_type == "floor"
        assert floor.vertices == [(0.0, 0.0, 3.0), (4.0, 0.0, 3.0),
                                   (4.0, 3.0, 3.0), (0.0, 3.0, 3.0)]
        assert floor.properties["design_type"] == 2

    def test_type_checkboxes_filter_elements(self):
        options = ImportOptions(
            import_beams=True,
            import_columns=False,
            import_braces=False,
            import_floors=True,
            import_walls=False,
            import_openings=False,
        )
        model = build_building_model(_extracted(), options)
        assert [e.element_type for e in model.elements] == ["beam", "floor"]

    def test_new_model_false_updates_existing_model(self):
        first = build_building_model(_extracted(), ImportOptions())
        assert len(first.elements) == 6

        updated = _extracted()
        updated["frames"] = [_frame("F1", "beam", width=0.35, height=0.55)]
        updated["areas"] = []
        options = ImportOptions(new_model=False)
        model = build_building_model(updated, options, existing=first)

        assert model is first
        beam = next(e for e in model.elements if e.uid == "frame:F1")
        assert beam.width == 0.35
        # untouched elements are preserved
        assert any(e.uid == "frame:F2" for e in model.elements)
        assert len(model.elements) == 6


# ═══════════════════════════════════════════════════════════════════════════
# OCC shape builders
# ═══════════════════════════════════════════════════════════════════════════

class TestOccShapes:
    @pytest.mark.parametrize(
        "shape,kwargs,area",
        [
            ("R", {"width": 0.5, "height": 0.5}, 0.25),
            ("H", {"width": 0.2, "height": 0.4, "tw": 0.01, "tf": 0.015}, 0.0097),
            ("U", {"width": 0.2, "height": 0.3, "tw": 0.01, "tf": 0.015}, 0.0107),
            ("RH", {"width": 0.4, "height": 0.6, "tw": 0.02, "tf": 0.02}, 0.0384),
        ],
    )
    def test_section_extrusion_volume_matches_outline_area(self, shape, kwargs, area):
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        from OCC.Core.BRepGProp import brepgprop
        from OCC.Core.GProp import GProp_GProps

        from civiltools.viewer.shapes import make_section_extrusion

        solid = make_section_extrusion((0, 0, 0), (0, 0, 3), shape=shape, **kwargs)
        assert solid is not None and not solid.IsNull()
        props = GProp_GProps()
        brepgprop.VolumeProperties(solid, props)
        assert props.Mass() == pytest.approx(area * 3.0, rel=1e-6)

    @staticmethod
    def _bbox(solid):
        from OCC.Core.Bnd import Bnd_Box
        from OCC.Core.BRepBndLib import brepbndlib

        box = Bnd_Box()
        brepbndlib.Add(solid, box)
        return box.Get()

    def test_beam_section_orientation_matches_freecad(self):
        # +X beam: width (0.4) across Y, height (0.6) vertical.
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        from civiltools.viewer.shapes import make_section_extrusion

        solid = make_section_extrusion(
            (0, 0, 3), (6, 0, 3),
            local2=(0, 0, 1), local3=(0, -1, 0),
            shape="R", width=0.4, height=0.6,
        )
        xmin, ymin, zmin, xmax, ymax, zmax = self._bbox(solid)
        assert (xmin, xmax) == pytest.approx((0.0, 6.0), abs=1e-5)
        assert (ymin, ymax) == pytest.approx((-0.2, 0.2), abs=1e-5)
        assert (zmin, zmax) == pytest.approx((2.7, 3.3), abs=1e-5)

    def test_column_rotation_90_matches_freecad(self):
        # Column with ETABS rotation 90: width along -X (0.4), height along -Y (0.6).
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        from civiltools.viewer.shapes import make_section_extrusion

        solid = make_section_extrusion(
            (0, 0, 0), (0, 0, 3),
            local2=(0, 1, 0), local3=(-1, 0, 0),
            shape="R", width=0.4, height=0.6,
            is_column=True,
        )
        xmin, ymin, zmin, xmax, ymax, zmax = self._bbox(solid)
        assert (xmin, xmax) == pytest.approx((-0.2, 0.2), abs=1e-5)
        assert (ymin, ymax) == pytest.approx((-0.3, 0.3), abs=1e-5)
        assert (zmin, zmax) == pytest.approx((0.0, 3.0), abs=1e-5)

    def test_column_rotation_0_matches_freecad(self):
        # Column at ETABS rotation 0: width along +Y (0.4), height along X (0.6).
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        from civiltools.viewer.shapes import make_section_extrusion

        solid = make_section_extrusion(
            (0, 0, 0), (0, 0, 3),
            local2=(1, 0, 0), local3=(0, 1, 0),
            shape="R", width=0.4, height=0.6,
            is_column=True,
        )
        xmin, ymin, zmin, xmax, ymax, zmax = self._bbox(solid)
        assert (xmin, xmax) == pytest.approx((-0.3, 0.3), abs=1e-5)
        assert (ymin, ymax) == pytest.approx((-0.2, 0.2), abs=1e-5)

    def test_u_section_centroid_matches_freecad_probes(self):
        # FreeCAD probes: channel web sits at -height/2 along profile v.
        # For a +X beam v=+Z -> centroid z < 0; for a +Z column v=-X -> x > 0.
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        from OCC.Core.BRepGProp import brepgprop
        from OCC.Core.GProp import GProp_GProps

        from civiltools.viewer.shapes import make_section_extrusion

        common = dict(shape="U", width=2.0, height=6.0, tw=0.2, tf=0.4)
        beam = make_section_extrusion(
            (0, 0, 0), (10, 0, 0),
            local2=(0, 0, 1), local3=(0, -1, 0), **common,
        )
        column = make_section_extrusion(
            (0, 0, 0), (0, 0, 10),
            local2=(1, 0, 0), local3=(0, 1, 0), is_column=True, **common,
        )
        beam_props = GProp_GProps()
        brepgprop.VolumeProperties(beam, beam_props)
        col_props = GProp_GProps()
        brepgprop.VolumeProperties(column, col_props)
        assert beam_props.CentreOfMass().Z() == pytest.approx(-0.138, abs=1e-3)
        assert col_props.CentreOfMass().X() == pytest.approx(0.138, abs=1e-3)

    def test_circular_extrusion_volume(self):
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        import math

        from OCC.Core.BRepGProp import brepgprop
        from OCC.Core.GProp import GProp_GProps

        from civiltools.viewer.shapes import make_section_extrusion

        solid = make_section_extrusion(
            (0, 0, 0), (0, 0, 3), shape="C", width=0.4, height=0.4,
        )
        props = GProp_GProps()
        brepgprop.VolumeProperties(solid, props)
        assert props.Mass() == pytest.approx(math.pi * 0.2**2 * 3.0, rel=1e-6)

    def test_polygon_face_area(self):
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        from OCC.Core.BRepGProp import brepgprop
        from OCC.Core.GProp import GProp_GProps

        from civiltools.viewer.shapes import make_polygon_face

        face = make_polygon_face([(0, 0, 3), (4, 0, 3), (4, 3, 3), (0, 3, 3)])
        assert face is not None and not face.IsNull()
        props = GProp_GProps()
        brepgprop.SurfaceProperties(face, props)
        assert props.Mass() == pytest.approx(12.0)

    def test_degenerate_polygon_returns_none(self):
        pytest.importorskip("OCC.Core.BRepPrimAPI")
        from civiltools.viewer.shapes import make_polygon_face

        assert make_polygon_face([(0, 0, 0), (1, 0, 0)]) is None


# ═══════════════════════════════════════════════════════════════════════════
# IFC export
# ═══════════════════════════════════════════════════════════════════════════

class TestIfcExport:
    def test_export_ifc4_round_trip(self, tmp_path):
        ifcopenshell = pytest.importorskip("ifcopenshell")
        from civiltools.core.ifc_export import export_ifc

        extracted = _extracted()
        extracted["frames"][1] = _frame(
            "F2", "column", start=(0, 0, 0), end=(0, 0, 3),
            local2=(1, 0, 0), local3=(0, 1, 0),
            section="C1", section_shape="C", section_category="CIRCLE",
        )
        extracted["frames"][2] = _frame(
            "F3", "brace", start=(6, 0, 0), end=(6, 0, 3),
            local2=(1, 0, 0), local3=(0, 1, 0),
            section="IPE200", section_type=1, section_shape="H",
            section_category="IPE", tw=0.01, tf=0.015,
        )
        model = build_building_model(extracted, ImportOptions())

        path = export_ifc(model, tmp_path / "model.ifc")
        assert path.exists() and path.stat().st_size > 0

        ifc = ifcopenshell.open(str(path))
        assert ifc.schema == "IFC4"
        assert len(ifc.by_type("IfcProject")) == 1
        assert len(ifc.by_type("IfcBuilding")) == 1
        assert len(ifc.by_type("IfcBuildingStorey")) == 2
        assert len(ifc.by_type("IfcBeam")) == 1
        assert len(ifc.by_type("IfcColumn")) == 1
        assert len(ifc.by_type("IfcMember")) == 1
        assert len(ifc.by_type("IfcSlab")) == 1
        assert len(ifc.by_type("IfcWall")) == 1
        assert len(ifc.by_type("IfcOpeningElement")) == 1
        assert len(ifc.by_type("IfcCircleProfileDef")) == 1
        assert len(ifc.by_type("IfcExtrudedAreaSolid")) == 3
        assert len(ifc.by_type("IfcFaceBasedSurfaceModel")) == 3
        assert len(ifc.by_type("IfcRelContainedInSpatialStructure")) == 1

    def test_box_profile_written_with_voids(self, tmp_path):
        ifcopenshell = pytest.importorskip("ifcopenshell")
        from civiltools.core.ifc_export import export_ifc

        extracted = _extracted()
        extracted["frames"] = [
            _frame("F5", "column", start=(0, 0, 0), end=(0, 0, 3),
                   local2=(1, 0, 0), local3=(0, 1, 0),
                   section="BOX", section_type=6, section_shape="RH",
                   section_category="BOX", width=0.4, height=0.6,
                   tw=0.02, tf=0.02),
        ]
        extracted["areas"] = []
        model = build_building_model(extracted, ImportOptions())
        path = export_ifc(model, tmp_path / "box.ifc")
        ifc = ifcopenshell.open(str(path))
        assert len(ifc.by_type("IfcArbitraryProfileDefWithVoids")) == 1


# ═══════════════════════════════════════════════════════════════════════════
# Command registration
# ═══════════════════════════════════════════════════════════════════════════

def test_command_is_registered_with_dialog():
    assert "import_model" in REGISTRY
    cmd = REGISTRY["import_model"]
    assert cmd.label == "Import ETABS Model"
    assert cmd.menu_path == "Tools"
    assert cmd.dialog_class.endswith("ImportModelDialog")

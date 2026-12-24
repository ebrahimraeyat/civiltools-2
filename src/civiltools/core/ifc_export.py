"""Export a BuildingModel to an IFC4 file using ifcopenshell.

The FreeCAD original exported IFC through FreeCAD's Arch workbench (objects
carried ``IfcType`` labels).  The standalone app has no FreeCAD, so this module
writes the IFC entities directly: beams/columns/members as swept solids with
real section profiles, and floors/walls/openings as planar surfaces, grouped
under their building storeys.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from civiltools.core import BuildingModel, StructuralElement
from civiltools.core.geometry3d import (
    frame_local_axes,
    section_outline,
    vec_length,
    vec_sub,
)

_ELEMENT_TYPES = {
    "beam": ("IfcBeam", "BEAM"),
    "column": ("IfcColumn", "COLUMN"),
    "brace": ("IfcMember", "BRACE"),
    "floor": ("IfcSlab", "FLOOR"),
    "wall": ("IfcWall", "SHEAR"),
    "opening": ("IfcOpeningElement", "OPENING"),
}


def _require_ifcopenshell():
    try:
        import ifcopenshell
        import ifcopenshell.guid
    except ImportError as exc:  # pragma: no cover - dependency installed in app env
        raise RuntimeError(
            "IFC export requires ifcopenshell. Install it with: pip install ifcopenshell"
        ) from exc
    return ifcopenshell


class _IFCWriter:
    def __init__(self, model: BuildingModel):
        self.ifcopenshell = _require_ifcopenshell()
        self.model = model
        self.file = self.ifcopenshell.file(schema="IFC4")
        self._point_cache: dict[tuple[float, float, float], Any] = {}
        self._direction_cache: dict[tuple[float, float, float], Any] = {}
        self.owner_history = None
        self.context = None
        self.project = None
        self.site = None
        self.building = None
        self.story_placements: dict[str, Any] = {}
        self.story_elevations: dict[str, float] = {}

    # ── primitives ────────────────────────────────────────────────────

    def _guid(self) -> str:
        return self.ifcopenshell.guid.new()

    def point(self, coords: tuple[float, float, float]):
        key = (round(float(coords[0]), 9), round(float(coords[1]), 9), round(float(coords[2]), 9))
        if key not in self._point_cache:
            self._point_cache[key] = self.file.create_entity(
                "IfcCartesianPoint", Coordinates=list(key)
            )
        return self._point_cache[key]

    def point2d(self, coords: tuple[float, float]):
        return self.file.create_entity(
            "IfcCartesianPoint", Coordinates=[float(coords[0]), float(coords[1])]
        )

    def direction(self, coords: tuple[float, float, float]):
        key = (round(float(coords[0]), 9), round(float(coords[1]), 9), round(float(coords[2]), 9))
        if key not in self._direction_cache:
            self._direction_cache[key] = self.file.create_entity(
                "IfcDirection", DirectionRatios=list(key)
            )
        return self._direction_cache[key]

    def axis3d(
        self,
        location: tuple[float, float, float],
        axis: tuple[float, float, float] | None = None,
        ref_direction: tuple[float, float, float] | None = None,
    ):
        kwargs: dict[str, Any] = {"Location": self.point(location)}
        if axis is not None:
            kwargs["Axis"] = self.direction(axis)
        if ref_direction is not None:
            kwargs["RefDirection"] = self.direction(ref_direction)
        return self.file.create_entity("IfcAxis2Placement3D", **kwargs)

    def polyline2d(self, points: list[tuple[float, float]]):
        return self.file.create_entity(
            "IfcPolyline", Points=[self.point2d(p) for p in points]
        )

    # ── header / spatial structure ────────────────────────────────────

    def _init_project(self):
        f = self.file
        org = f.create_entity("IfcOrganization", Name="civilTools")
        person = f.create_entity("IfcPerson", Identification="civilTools")
        pao = f.create_entity(
            "IfcPersonAndOrganization", ThePerson=person, TheOrganization=org
        )
        app = f.create_entity(
            "IfcApplication",
            ApplicationDeveloper=org,
            Version="1.0",
            ApplicationFullName="civilTools",
            ApplicationIdentifier="civiltools",
        )
        self.owner_history = f.create_entity(
            "IfcOwnerHistory",
            OwningUser=pao,
            OwningApplication=app,
            CreationDate=int(time.time()),
        )
        units = f.create_entity(
            "IfcUnitAssignment",
            Units=[
                f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE"),
                f.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE"),
                f.create_entity("IfcSIUnit", UnitType="VOLUMEUNIT", Name="CUBIC_METRE"),
            ],
        )
        world = self.axis3d((0.0, 0.0, 0.0))
        self.context = f.create_entity(
            "IfcGeometricRepresentationContext",
            ContextIdentifier="Body",
            ContextType="Model",
            CoordinateSpaceDimension=3,
            Precision=1e-5,
            WorldCoordinateSystem=world,
        )
        self.project = f.create_entity(
            "IfcProject",
            GlobalId=self._guid(),
            OwnerHistory=self.owner_history,
            Name=self.model.project_name or "civiltools",
            RepresentationContexts=[self.context],
            UnitsInContext=units,
        )

        site_placement = f.create_entity(
            "IfcLocalPlacement",
            PlacementRelTo=None,
            RelativePlacement=self.axis3d((0.0, 0.0, 0.0)),
        )
        self.site = f.create_entity(
            "IfcSite",
            GlobalId=self._guid(),
            OwnerHistory=self.owner_history,
            Name="Site",
            ObjectPlacement=site_placement,
            CompositionType="ELEMENT",
        )
        building_placement = f.create_entity(
            "IfcLocalPlacement",
            PlacementRelTo=site_placement,
            RelativePlacement=self.axis3d((0.0, 0.0, 0.0)),
        )
        self.building = f.create_entity(
            "IfcBuilding",
            GlobalId=self._guid(),
            OwnerHistory=self.owner_history,
            Name=self.model.project_name or "Building",
            ObjectPlacement=building_placement,
            CompositionType="ELEMENT",
        )
        f.create_entity(
            "IfcRelAggregates",
            GlobalId=self._guid(),
            OwnerHistory=self.owner_history,
            RelatingObject=self.project,
            RelatedObjects=[self.site],
        )
        f.create_entity(
            "IfcRelAggregates",
            GlobalId=self._guid(),
            OwnerHistory=self.owner_history,
            RelatingObject=self.site,
            RelatedObjects=[self.building],
        )

    def _init_stories(self) -> dict[str, Any]:
        """Create storeys for model stories, plus any missing element stories."""
        f = self.file
        story_specs = [(story.name, float(story.elevation)) for story in self.model.stories]
        known = {name for name, _ in story_specs}
        for elem in self.model.elements:
            if elem.story not in known:
                known.add(elem.story)
                story_specs.append((elem.story, 0.0))

        storeys: dict[str, Any] = {}
        for name, elevation in story_specs:
            placement = f.create_entity(
                "IfcLocalPlacement",
                PlacementRelTo=self.building.ObjectPlacement,
                RelativePlacement=self.axis3d((0.0, 0.0, elevation)),
            )
            storey = f.create_entity(
                "IfcBuildingStorey",
                GlobalId=self._guid(),
                OwnerHistory=self.owner_history,
                Name=name,
                ObjectPlacement=placement,
                CompositionType="ELEMENT",
                Elevation=elevation,
            )
            self.story_placements[name] = placement
            self.story_elevations[name] = elevation
            storeys[name] = storey

        if storeys:
            f.create_entity(
                "IfcRelAggregates",
                GlobalId=self._guid(),
                OwnerHistory=self.owner_history,
                RelatingObject=self.building,
                RelatedObjects=list(storeys.values()),
            )
        return storeys

    # ── geometry helpers ──────────────────────────────────────────────

    def _frame_representation(self, elem: StructuralElement):
        f = self.file
        props = elem.properties
        start, end = elem.start_point, elem.end_point
        if vec_length(vec_sub(end, start)) < 1e-9:
            return None, None

        e1, e2, e3 = frame_local_axes(
            start,
            end,
            props.get("local2"),
            props.get("local3"),
            props.get("rotation", 0.0) or 0.0,
            is_column=(elem.element_type == "column"),
        )
        elevation = self.story_elevations.get(elem.story, 0.0)
        local_start = (start[0], start[1], start[2] - elevation)

        shape = props.get("section_shape") or "R"
        width = elem.width or 0.30
        height = elem.depth or 0.50
        offset = props.get("insertion_offset") or (0.0, 0.0)
        outline = section_outline(
            shape,
            width,
            height,
            tw=props.get("tw"),
            tf=props.get("tf"),
            offset=offset,
        )
        profile_name = elem.section or None

        if outline["kind"] == "circle":
            profile = f.create_entity(
                "IfcCircleProfileDef",
                ProfileType="AREA",
                ProfileName=profile_name,
                Position=f.create_entity(
                    "IfcAxis2Placement2D",
                    Location=self.point2d(outline["center"]),
                ),
                Radius=float(outline["radius"]),
            )
        else:
            outer_pts = list(outline["outer"]) + [outline["outer"][0]]
            outer_curve = self.polyline2d(outer_pts)
            if outline.get("inner"):
                inner_pts = list(outline["inner"]) + [outline["inner"][0]]
                profile = f.create_entity(
                    "IfcArbitraryProfileDefWithVoids",
                    ProfileType="AREA",
                    ProfileName=profile_name,
                    OuterCurve=outer_curve,
                    InnerCurves=[self.polyline2d(inner_pts)],
                )
            else:
                profile = f.create_entity(
                    "IfcArbitraryClosedProfileDef",
                    ProfileType="AREA",
                    ProfileName=profile_name,
                    OuterCurve=outer_curve,
                )

        solid = f.create_entity(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=self.axis3d((0.0, 0.0, 0.0)),
            ExtrudedDirection=self.direction((0.0, 0.0, 1.0)),
            Depth=float(vec_length(vec_sub(end, start))),
        )
        placement = f.create_entity(
            "IfcLocalPlacement",
            PlacementRelTo=self.story_placements.get(elem.story),
            RelativePlacement=self.axis3d(local_start, axis=e1, ref_direction=e2),
        )
        rep = f.create_entity(
            "IfcShapeRepresentation",
            ContextOfItems=self.context,
            RepresentationIdentifier="Body",
            RepresentationType="SweptSolid",
            Items=[solid],
        )
        return placement, rep

    def _area_representation(self, elem: StructuralElement):
        f = self.file
        if not elem.vertices or len(elem.vertices) < 3:
            return None, None
        elevation = self.story_elevations.get(elem.story, 0.0)
        local_points = [
            (float(v[0]), float(v[1]), float(v[2]) - elevation) for v in elem.vertices
        ]
        loop = f.create_entity(
            "IfcPolyLoop", Polygon=[self.point(p) for p in local_points]
        )
        bound = f.create_entity(
            "IfcFaceOuterBound", Bound=loop, Orientation=True
        )
        face = f.create_entity("IfcFace", Bounds=[bound])
        face_set = f.create_entity("IfcConnectedFaceSet", CfsFaces=[face])
        surface = f.create_entity(
            "IfcFaceBasedSurfaceModel", FbsmFaces=[face_set]
        )
        placement = f.create_entity(
            "IfcLocalPlacement",
            PlacementRelTo=self.story_placements.get(elem.story),
            RelativePlacement=self.axis3d((0.0, 0.0, 0.0)),
        )
        rep = f.create_entity(
            "IfcShapeRepresentation",
            ContextOfItems=self.context,
            RepresentationIdentifier="Body",
            RepresentationType="SurfaceModel",
            Items=[surface],
        )
        return placement, rep

    # ── products ──────────────────────────────────────────────────────

    def _write_element(self, elem: StructuralElement):
        entity, predefined = _ELEMENT_TYPES.get(elem.element_type, (None, None))
        if entity is None:
            return None

        if elem.element_type in ("beam", "column", "brace"):
            placement, rep = self._frame_representation(elem)
        else:
            placement, rep = self._area_representation(elem)
        if placement is None or rep is None:
            return None

        shape = self.file.create_entity(
            "IfcProductDefinitionShape", Representations=[rep]
        )
        product = self.file.create_entity(
            entity,
            GlobalId=self._guid(),
            OwnerHistory=self.owner_history,
            Name=elem.label,
            ObjectPlacement=placement,
            Representation=shape,
            Tag=elem.uid,
            PredefinedType=predefined,
        )
        return product

    def write(self, path: Path) -> Path:
        self._init_project()
        storeys = self._init_stories()

        by_story: dict[str, list[Any]] = {name: [] for name in storeys}
        for elem in self.model.elements:
            product = self._write_element(elem)
            if product is not None:
                by_story.setdefault(elem.story, []).append(product)

        for story_name, products in by_story.items():
            if not products:
                continue
            storey = storeys.get(story_name)
            if storey is None:
                continue
            self.file.create_entity(
                "IfcRelContainedInSpatialStructure",
                GlobalId=self._guid(),
                OwnerHistory=self.owner_history,
                RelatedElements=products,
                RelatingStructure=storey,
            )

        path.parent.mkdir(parents=True, exist_ok=True)
        self.file.write(str(path))
        return path


def export_ifc(model: BuildingModel, path: Path | str) -> Path:
    """Write *model* as an IFC4 file at *path* and return the path."""
    return _IFCWriter(model).write(Path(path))

"""Tests for :mod:`civiltools.building.dwg_structure_inspector`.

Every COM object is faked, so the suite runs headless (no AutoCAD needed).
Two regressions are covered explicitly:

* nested entities live in block-local coordinates and must not be dropped by a
  world-space bounds filter;
* a block definition must be read once, not once per reference.
"""

from __future__ import annotations

from collections import Counter

import pytest

from civiltools.building.dwg_structure_inspector import (
    DwgStructureInspector,
    inspect_drawing,
    sheet_bounds,
    sheet_bounds_all,
)


class FakeProp:
    """Stand-in for ``AcadDynamicBlockReferenceProperty``."""

    def __init__(self, name: str, value, allowed=None) -> None:
        self.PropertyName = name
        self.Value = value
        self.AllowedValues = allowed


class FakeAttr:
    """Stand-in for a block attribute reference."""

    def __init__(self, tag: str, value: str) -> None:
        self.TagString = tag
        self.TextString = value


class FakeBlockRef:
    """Stand-in for ``AcDbBlockReference``."""

    ObjectName = "AcDbBlockReference"

    def __init__(
        self,
        oid: int,
        name: str,
        layer: str = "0",
        ip=(0.0, 0.0, 0.0),
        attrs: dict[str, str] | None = None,
        dynamic: list[FakeProp] | None = None,
        bbox=None,
    ) -> None:
        self.ObjectID = oid
        self.EffectiveName = name
        self.Name = name
        self.Layer = layer
        self.InsertionPoint = ip
        self._attrs = attrs or {}
        self._dynamic = dynamic
        self._bbox = bbox

    @property
    def IsDynamicBlock(self) -> bool:  # noqa: N802 - mirrors the COM property
        return self._dynamic is not None

    def GetDynamicBlockProperties(self):  # noqa: N802 - mirrors the COM method
        return list(self._dynamic or [])

    def GetAttributes(self):  # noqa: N802 - mirrors the COM method
        return [FakeAttr(k, v) for k, v in self._attrs.items()]

    def GetBoundingBox(self):  # noqa: N802 - mirrors the COM method
        x0, y0, x1, y1 = self._bbox
        return (x0, y0, 0.0), (x1, y1, 0.0)


class FakeText:
    """Stand-in for ``AcDbText``."""

    ObjectName = "AcDbText"

    def __init__(self, oid: int, text: str, ip=(0.0, 0.0, 0.0), layer: str = "0") -> None:
        self.ObjectID = oid
        self.TextString = text
        self.InsertionPoint = ip
        self.Layer = layer


class FakeContainer:
    """Stand-in for ModelSpace / a block definition."""

    def __init__(self, items) -> None:
        self._items = list(items)

    @property
    def Count(self) -> int:  # noqa: N802 - mirrors the COM property
        return len(self._items)

    def Item(self, index: int):  # noqa: N802 - mirrors the COM method
        return self._items[index]


class FakeBlocks:
    """Stand-in for ``Document.Blocks`` that records how often it is asked."""

    def __init__(self, definitions: dict[str, list]) -> None:
        self._defs = definitions
        self.item_calls: Counter = Counter()

    def Item(self, name: str):  # noqa: N802 - mirrors the COM method
        self.item_calls[name] += 1
        if name not in self._defs:
            raise KeyError(name)
        return FakeContainer(self._defs[name])


class FakeDoc:
    """Stand-in for an AutoCAD document."""

    def __init__(self, model_space, definitions: dict[str, list] | None = None,
                 name: str = "test.dwg", full_name: str | None = None) -> None:
        self.ModelSpace = FakeContainer(model_space)
        self.Blocks = FakeBlocks(definitions or {})
        self.Name = name
        self.FullName = full_name or ""


def rebar(oid: int, des1: str = "18T20", des2: str = "L=650",
          ip=(0.0, 0.0, 0.0), pos=None):
    attrs = {"DES1": des1, "DES2": des2, "DES3": "TI"}
    if pos is not None:
        attrs["PO"] = str(pos)
    return FakeBlockRef(oid, "buble", layer="REBAR", ip=ip, attrs=attrs)


def column(oid: int, name: str = "A-P1", ip=(0.0, 0.0, 0.0), dynamic=None, bbox=None):
    return FakeBlockRef(oid, name, layer="COLS", ip=ip, dynamic=dynamic, bbox=bbox)


class TestDefinitions:
    def test_rebar_inside_definition_is_found(self):
        doc = FakeDoc(model_space=[column(1)], definitions={"A-P1": [rebar(10)]})

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        info = rep.definitions["A-P1"]
        assert info.rebar_count == 1
        assert info.rebar_blocks[0].des1 == "18T20"
        assert info.rebar_blocks[0].des2 == "L=650"
        assert rep.top_level_rebars == []
        assert len(rep.rebar_blocks) == 1

    def test_definition_read_once_for_many_references(self):
        """Regression: walking per reference made a real drawing take minutes."""
        doc = FakeDoc(
            model_space=[column(1), column(2), column(3)],
            definitions={"A-P1": [rebar(10)]},
        )

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert doc.Blocks.item_calls["A-P1"] == 1, "definition must be cached"
        info = rep.definitions["A-P1"]
        assert info.top_refs == 3
        assert info.refs == 3
        assert info.rebar_count == 1, "bars are counted once, not once per piece"

    def test_nested_definition_reported(self):
        doc = FakeDoc(
            model_space=[FakeBlockRef(1, "SHEET")],
            definitions={"SHEET": [column(2)], "A-P1": [rebar(10)]},
        )

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert set(rep.definitions) == {"SHEET", "A-P1"}
        assert rep.definitions["SHEET"].nested_names == ["A-P1"]
        assert rep.definitions["A-P1"].refs == 1

    def test_self_reference_terminates(self):
        doc = FakeDoc(
            model_space=[column(1, "A-P1")],
            definitions={"A-P1": [column(2, "A-P1")]},
        )

        DwgStructureInspector(doc=doc, verbose=False).scan()

        assert doc.Blocks.item_calls["A-P1"] == 1

    def test_top_level_rebar(self):
        doc = FakeDoc(model_space=[rebar(10)])

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert len(rep.top_level_rebars) == 1
        assert rep.top_level_rebars[0].des1 == "18T20"
        assert any("directly in the drawing" in f for f in rep.findings)

    def test_missing_definition_is_tolerated(self):
        doc = FakeDoc(model_space=[column(1, "MISSING")], definitions={})

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.definitions["MISSING"].entity_count == 0
        assert any("no rebar block" in w for w in rep.warnings)


class TestDynamicBlocks:
    def test_numbered_visibility_property(self):
        props = [
            FakeProp("Visibility1", "PART-1", ["PART-1", "PART-2"]),
            FakeProp("Height", 140.0),
        ]
        doc = FakeDoc(model_space=[column(1, dynamic=props)],
                      definitions={"A-P1": [rebar(10)]})

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        node = rep.top_level_blocks[0]
        assert node.dynamic_state == "PART-1"
        assert node.dynamic_props["Height"] == "140.0"
        assert node.dynamic_allowed["Visibility1"] == ["PART-1", "PART-2"]

    def test_plain_visibility_property(self):
        props = [FakeProp("Visibility", "Full", ["Full", "Part"])]
        doc = FakeDoc(model_space=[column(1, dynamic=props)],
                      definitions={"A-P1": [rebar(10)]})

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.top_level_blocks[0].dynamic_state == "Full"

    def test_static_block_has_no_state(self):
        doc = FakeDoc(model_space=[column(1)], definitions={"A-P1": [rebar(10)]})

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.top_level_blocks[0].is_dynamic is False
        assert rep.top_level_blocks[0].dynamic_state == ""


class TestBounds:
    def test_top_level_rebar_inside_bounds(self):
        doc = FakeDoc(model_space=[
            rebar(1, ip=(10.0, 10.0, 0.0)),
            rebar(2, ip=(500.0, 500.0, 0.0)),
        ])

        rep = DwgStructureInspector(
            doc=doc, bounds=(0.0, 0.0, 100.0, 100.0), verbose=False
        ).scan()

        assert [n.object_id for n in rep.top_level_rebars] == [1]

    def test_block_kept_by_bbox_intersection(self):
        """Regression: a sheet's insertion point sits outside its own bbox."""
        doc = FakeDoc(
            model_space=[column(1, "KADR-A1", ip=(-2.0, 92.5, 0.0),
                                bbox=(0.0, 93.6, 84.1, 153.0))],
            definitions={"KADR-A1": [rebar(10)]},
        )

        rep = DwgStructureInspector(
            doc=doc, bounds=(0.0, 93.6, 84.1, 153.0), verbose=False
        ).scan()

        assert len(rep.sheets) == 1
        assert "KADR-A1" in rep.definitions
        assert rep.definitions["KADR-A1"].rebar_count == 1

    def test_nested_entities_not_filtered_by_world_bounds(self):
        """Regression: nested entities use block-local coordinates."""
        doc = FakeDoc(
            model_space=[column(1, ip=(5000.0, 5000.0, 0.0),
                                bbox=(5000.0, 5000.0, 5100.0, 5100.0))],
            definitions={"A-P1": [rebar(10, ip=(0.0, 0.0, 0.0))]},
        )

        rep = DwgStructureInspector(
            doc=doc, bounds=(5000.0, 5000.0, 5100.0, 5100.0), verbose=False
        ).scan()

        assert rep.definitions["A-P1"].rebar_count == 1

    def test_multiple_bounds(self):
        doc = FakeDoc(model_space=[
            rebar(1, ip=(10.0, 10.0, 0.0)),
            rebar(2, ip=(110.0, 10.0, 0.0)),
            rebar(3, ip=(300.0, 10.0, 0.0)),
        ])

        rep = DwgStructureInspector(
            doc=doc,
            bounds=[(0.0, 0.0, 50.0, 50.0), (100.0, 0.0, 150.0, 50.0)],
            verbose=False,
        ).scan()

        assert [n.object_id for n in rep.top_level_rebars] == [1, 2]


class TestTexts:
    def test_column_title_and_count(self):
        doc = FakeDoc(model_space=[
            FakeText(1, "COLUMN C3", ip=(0.0, 100.0, 0.0)),
            FakeText(2, "(3 Columns)", ip=(0.0, 90.0, 0.0)),
        ])

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.titles == [("COLUMN", "C3", (0.0, 100.0))]
        assert rep.counts == [(3, (0.0, 90.0))]

    def test_beam_title(self):
        doc = FakeDoc(model_space=[FakeText(1, "BEAM B12", ip=(5.0, 6.0, 0.0))])

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.titles == [("BEAM", "B12", (5.0, 6.0))]

    def test_single_column_count(self):
        doc = FakeDoc(model_space=[FakeText(1, "(1 Column)", ip=(0.0, 0.0, 0.0))])

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.counts == [(1, (0.0, 0.0))]

    def test_title_inside_definition(self):
        doc = FakeDoc(
            model_space=[column(1)],
            definitions={"A-P1": [FakeText(2, "COLUMN A-P1")]},
        )

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.titles[0][1] == "A-P1"

    def test_counts_without_titles(self):
        doc = FakeDoc(model_space=[FakeText(1, "(3 Columns)")])

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert any("no COLUMN/BEAM title" in f for f in rep.findings), rep.findings


class TestReport:
    def test_all_sections_present(self):
        doc = FakeDoc(
            model_space=[
                column(1, dynamic=[FakeProp("Visibility1", "PART-1", ["PART-1"])]),
                FakeText(2, "COLUMN C3", ip=(0.0, 100.0, 0.0)),
                FakeText(3, "(3 Columns)", ip=(0.0, 90.0, 0.0)),
            ],
            definitions={"A-P1": [rebar(10)]},
        )

        text = inspect_drawing(doc=doc, print_report=False, verbose=False)

        for section in (
            "DWG STRUCTURE REPORT",
            "elapsed",
            "TOP-LEVEL ENTITY TYPES",
            "DEFINITIONS",
            "TITLES",
            "TYPE COUNTS",
            "REBAR BLOCKS",
            "DYNAMIC PROPERTIES",
            "FINDINGS",
        ):
            assert section in text, section
        assert "A-P1" in text
        assert "18T20" in text
        assert "PART-1" in text
        assert "VISIBILITY" in text

    def test_shared_definition_finding(self):
        doc = FakeDoc(
            model_space=[column(1), column(2), column(3)],
            definitions={"A-P1": [rebar(10)]},
        )

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert any("pieces share this definition" in f for f in rep.findings), rep.findings

    def test_no_rebar_warning(self):
        doc = FakeDoc(model_space=[FakeText(1, "nothing here")])

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert any("no rebar block" in w for w in rep.warnings), rep.warnings

    def test_truncation_is_reported(self):
        doc = FakeDoc(model_space=[rebar(i) for i in range(10)])

        rep = DwgStructureInspector(doc=doc, max_entities=3, verbose=False).scan()

        assert rep.truncated is True
        assert any("max_entities" in w for w in rep.warnings), rep.warnings

    def test_save_report(self, tmp_path):
        doc = FakeDoc(model_space=[rebar(10)])
        inspector = DwgStructureInspector(doc=doc, verbose=False)
        inspector.scan()

        out = inspector.save_report(tmp_path / "report.txt")

        assert out.exists()
        assert "DWG STRUCTURE REPORT" in out.read_text(encoding="utf-8")


class TestSheetHelpers:
    def test_sheet_bounds_all(self):
        doc = FakeDoc(model_space=[
            FakeBlockRef(1, "KADR-A1", bbox=(0, 0, 84, 60)),
            FakeBlockRef(2, "KADR-A1", bbox=(100, 0, 184, 60)),
            FakeBlockRef(3, "OTHER", bbox=(200, 0, 280, 60)),
        ])

        assert sheet_bounds_all(doc, "KADR-A1") == [
            (0.0, 0.0, 84.0, 60.0),
            (100.0, 0.0, 184.0, 60.0),
        ]

    def test_sheet_bounds_first(self):
        doc = FakeDoc(model_space=[
            FakeBlockRef(1, "KADR-A1", bbox=(0, 0, 84, 60)),
            FakeBlockRef(2, "KADR-A1", bbox=(100, 0, 184, 60)),
        ])

        assert sheet_bounds(doc, "KADR-A1") == (0.0, 0.0, 84.0, 60.0)

    def test_sheet_bounds_unknown(self):
        doc = FakeDoc(model_space=[FakeBlockRef(1, "KADR-A1", bbox=(0, 0, 1, 1))])

        assert sheet_bounds(doc, "NOPE") is None
        assert sheet_bounds(doc, "") is None
        assert sheet_bounds_all(doc, "NOPE") == []

    def test_all_sheets_used_as_bounds(self):
        doc = FakeDoc(model_space=[
            FakeBlockRef(1, "KADR-A1", bbox=(0, 0, 84, 60)),
            FakeBlockRef(2, "KADR-A1", bbox=(100, 0, 184, 60)),
            rebar(3, ip=(10.0, 10.0, 0.0)),
            rebar(4, ip=(110.0, 10.0, 0.0)),
            rebar(5, ip=(300.0, 10.0, 0.0)),
        ])

        bounds = sheet_bounds_all(doc, "KADR-A1")
        rep = DwgStructureInspector(
            doc=doc, sheet_block_name="KADR-A1", bounds=bounds, verbose=False
        ).scan()

        assert len(bounds) == 2
        assert [n.object_id for n in rep.top_level_rebars] == [3, 4]


class TestDefinitionStates:
    def test_visibility_states_come_from_references(self):
        """The states live on the references, not inside the definition."""
        doc = FakeDoc(
            model_space=[
                column(1, dynamic=[FakeProp("Visibility1", "PART-1",
                                            ["PART-1", "PART-2"])]),
                column(2, dynamic=[FakeProp("Visibility1", "PART-2",
                                            ["PART-1", "PART-2"])]),
            ],
            definitions={"A-P1": [rebar(10)]},
        )

        rep = DwgStructureInspector(doc=doc, verbose=False).scan()

        assert rep.definitions["A-P1"].dynamic_states == {"PART-1", "PART-2"}


class TestExports:
    def _scanned(self):
        doc = FakeDoc(
            model_space=[
                column(1, dynamic=[FakeProp("Visibility1", "PART-1", ["PART-1"])]),
                FakeText(2, "COLUMN A-P1", ip=(0.0, 100.0, 0.0)),
                FakeText(3, "(3 Columns)", ip=(0.0, 90.0, 0.0)),
            ],
            definitions={
                "A-P1": [
                    rebar(10, "18T20", "L=650"),
                    rebar(11, "4T12", "L=440~840"),
                ]
            },
        )
        inspector = DwgStructureInspector(doc=doc, verbose=False)
        inspector.scan()
        return inspector

    def test_excel_has_all_sheets(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_excel(tmp_path / "r.xlsx")

        assert load_workbook(out).sheetnames == [
            "Summary", "Definitions", "RebarBlocks", "Titles", "TypeCounts",
            "Findings",
        ]

    def test_excel_parses_des1_and_des2(self, tmp_path):
        from openpyxl import load_workbook

        from civiltools.building.longitudinal_rebar_from_dwg import _unit_weight

        out = self._scanned().export_excel(tmp_path / "r.xlsx")
        sheet = load_workbook(out)["RebarBlocks"]
        rows = list(sheet.iter_rows(min_row=2, values_only=True))

        assert rows[0][:5] == ("A-P1", "REBAR", "18T20", "L=650", "TI")
        assert rows[0][5] == 18          # count
        assert rows[0][6] == 20          # diameter
        assert rows[0][7] == 650         # length
        assert rows[0][8] == pytest.approx(
            round(18 * _unit_weight(20) * 650 / 100.0, 2)
        )

    def test_excel_range_length_uses_mean(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_excel(tmp_path / "r.xlsx")
        rows = list(load_workbook(out)["RebarBlocks"].iter_rows(
            min_row=2, values_only=True))

        assert rows[1][3] == "L=440~840"
        assert rows[1][7] == 640, "440~840 must become the mean 640"

    def test_excel_definitions_sheet(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_excel(tmp_path / "r.xlsx")
        rows = list(load_workbook(out)["Definitions"].iter_rows(
            min_row=2, values_only=True))

        assert rows[0][0] == "A-P1"
        assert rows[0][1] == 2      # entities
        assert rows[0][2] == 2      # rebar blocks
        assert rows[0][5] == "PART-1"

    def test_dxf_is_readable(self, tmp_path):
        import ezdxf

        out = self._scanned().export_dxf(tmp_path / "r.dxf")

        texts = [e.dxf.text for e in ezdxf.readfile(str(out)).modelspace().query("TEXT")]
        for expected in ("SUMMARY", "DEFINITIONS", "REBAR BLOCKS", "TITLES",
                         "TYPE COUNTS", "FINDINGS"):
            assert expected in texts, expected
        assert "18T20" in texts
        assert "A-P1" in texts

    def test_inspect_drawing_writes_all_outputs(self, tmp_path):
        doc = FakeDoc(model_space=[rebar(10)], definitions={})

        text = inspect_drawing(
            doc=doc,
            print_report=False,
            verbose=False,
            save_to=tmp_path / "r.txt",
            excel_to=tmp_path / "listofer.xlsx",
            structure_excel_to=tmp_path / "structure.xlsx",
            structure_dxf_to=tmp_path / "structure.dxf",
        )

        assert (tmp_path / "r.txt").exists()
        assert (tmp_path / "listofer.xlsx").exists()
        assert (tmp_path / "structure.xlsx").exists()
        assert (tmp_path / "structure.dxf").exists()
        assert "DWG STRUCTURE REPORT" in text


class TestListoferBridge:
    """The listofer output must keep the layout used by the other listofers."""

    def _scanned(self):
        doc = FakeDoc(
            model_space=[column(1)],
            definitions={
                "A-P1": [
                    rebar(10, "18T20", "L=650"),
                    rebar(11, "8T16", "L=120"),
                    rebar(12, "4T12", "L=440~840"),
                ]
            },
        )
        inspector = DwgStructureInspector(doc=doc, verbose=False)
        inspector.scan()
        return inspector

    def test_rebars_are_parsed(self):
        rebars = self._scanned().listofer_extractor().rebars

        assert len(rebars) == 3
        first = rebars[0]
        assert (first.count, first.diameter, first.length) == (18, 20, 650.0)
        assert first.shape_code == "TI"
        assert first.weight_kg() == pytest.approx(288.52, abs=0.01)

    def test_range_length_uses_mean(self):
        rebars = self._scanned().listofer_extractor().rebars
        ranged = next(r for r in rebars if r.diameter == 12)

        assert ranged.length_text == "440~840"
        assert ranged.length == 640.0

    def test_excel_keeps_the_previous_layout(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_listofer_excel(tmp_path / "l.xlsx", "both")
        workbook = load_workbook(out)

        assert workbook.sheetnames[:2] == ["detailed", "grouped"]
        sheet = workbook["detailed"]
        headers = [c.value for c in sheet[1]]
        assert headers[:8] == [
            "Row", "POS", "Description", "Shape", "Cnt", "Len", "Bend", "UnitW",
        ]
        assert headers[8:] == ["T12", "T16", "T20"], "one column per diameter"

    def test_excel_weight_is_a_formula(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_listofer_excel(tmp_path / "l.xlsx", "detailed")
        sheet = load_workbook(out)["detailed"]

        # T20 is column K; the first row is a T20 bar
        assert sheet["K2"].value == "=E2*F2*H2/100"

    def test_excel_summary_rows(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_listofer_excel(tmp_path / "l.xlsx", "detailed")
        sheet = load_workbook(out)["detailed"]
        labels = [
            sheet.cell(row=r, column=1).value
            for r in range(1, sheet.max_row + 1)
        ]

        for label in ("TOTAL LENGTH (m)", "TOTAL WEIGHT (Kg)",
                      "PERCENTAGE (%)", "GRAND TOTAL (Kg)"):
            assert label in labels, label

    def test_description_uses_the_mean_length_for_a_range(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_listofer_excel(tmp_path / "l.xlsx", "detailed")
        rows = list(load_workbook(out)["detailed"].iter_rows(
            min_row=2, values_only=True))

        assert rows[2][2] == "4T12 L=640"
        assert rows[2][5] == 640

    def test_draw_listofer_delegates_to_the_shared_drawer(self, monkeypatch):
        """Drawing must reuse the previous table drawer, not a new one."""
        from civiltools.building import longitudinal_rebar_sheet_listofer as sheet_mod

        seen = {}

        def fake_draw(self, insert_point, scale=1.0, view_mode=None,
                      show_warnings=True):
            seen["args"] = (insert_point, scale, view_mode, show_warnings)
            seen["rebars"] = len(self.rebars)
            return 42

        monkeypatch.setattr(
            sheet_mod.LongitudinalRebarExtractor, "draw_listofer", fake_draw
        )

        drawn = self._scanned().draw_listofer((5.0, 7.0), 2.0, "grouped", False)

        assert drawn == 42
        assert seen["args"] == ((5.0, 7.0), 2.0, "grouped", False)
        assert seen["rebars"] == 3


class TestOutputPaths:
    """Excel / DXF / txt must land next to the DWG and carry its name."""

    def _inspector(self, tmp_path, name="Drawing4.dwg"):
        doc = FakeDoc(
            model_space=[rebar(10)],
            definitions={"A-P1": [rebar(11)]},
            name=name,
            full_name=str(tmp_path / name),
        )
        inspector = DwgStructureInspector(doc=doc, verbose=False)
        inspector.scan()
        return inspector

    def test_default_path_uses_dwg_folder_and_name(self, tmp_path):
        insp = self._inspector(tmp_path)

        assert insp.default_output_path("listofer", "xlsx") == (
            tmp_path / "Drawing4_listofer.xlsx"
        )
        assert insp.default_output_path("report", "txt") == (
            tmp_path / "Drawing4_report.txt"
        )

    def test_true_writes_listofer_next_to_the_dwg(self, tmp_path):
        out = self._inspector(tmp_path).export_listofer_excel(True)

        assert out == tmp_path / "Drawing4_listofer.xlsx"
        assert out.exists()

    def test_true_writes_structure_dxf_next_to_the_dwg(self, tmp_path):
        out = self._inspector(tmp_path).export_dxf(True)

        assert out == tmp_path / "Drawing4_structure.dxf"
        assert out.exists()

    def test_true_writes_report_next_to_the_dwg(self, tmp_path):
        out = self._inspector(tmp_path).save_report(True)

        assert out == tmp_path / "Drawing4_report.txt"
        assert out.exists()

    def test_bare_name_gets_dwg_folder_and_prefix(self, tmp_path):
        out = self._inspector(tmp_path).export_excel("structure.xlsx")

        assert out == tmp_path / "Drawing4_structure.xlsx"
        assert out.exists()

    def test_name_already_holding_the_dwg_name_is_not_prefixed(self, tmp_path):
        out = self._inspector(tmp_path).export_excel("Drawing4_structure.xlsx")

        assert out.name == "Drawing4_structure.xlsx"

    def test_explicit_directory_is_respected(self, tmp_path):
        other = tmp_path / "out"
        other.mkdir()

        out = self._inspector(tmp_path).export_listofer_excel(other / "listofer.xlsx")

        assert out == other / "listofer.xlsx"

    def test_inspect_drawing_true_writes_everything_next_to_dwg(self, tmp_path):
        doc = FakeDoc(
            model_space=[rebar(10)],
            definitions={"A-P1": [rebar(11)]},
            name="Drawing4.dwg",
            full_name=str(tmp_path / "Drawing4.dwg"),
        )

        inspect_drawing(
            doc=doc,
            print_report=False,
            verbose=False,
            save_to=True,
            excel_to=True,
            structure_excel_to=True,
            structure_dxf_to=True,
        )

        for name in (
            "Drawing4_report.txt",
            "Drawing4_listofer.xlsx",
            "Drawing4_structure.xlsx",
            "Drawing4_structure.dxf",
        ):
            assert (tmp_path / name).exists(), name


class _FakePolyline:
    def __init__(self):
        self.Closed = False
        self.Layer = "0"


class _FakeLineObj:
    def __init__(self):
        self.Layer = "0"


class _FakeMsp:
    """Records what the table drawer puts into model space."""

    def __init__(self, polylines_ok: bool = True) -> None:
        self.polylines = []
        self.lines = []
        self.circles = []
        self._ok = polylines_ok

    def AddLightWeightPolyline(self, points):  # noqa: N802 - COM name
        if not self._ok:
            raise RuntimeError("no polyline support")
        poly = _FakePolyline()
        self.polylines.append(poly)
        return poly

    def AddLine(self, p1, p2):  # noqa: N802 - COM name
        line = _FakeLineObj()
        self.lines.append(line)
        return line

    def AddCircle(self, center, radius):  # noqa: N802 - COM name
        circle = _FakeLineObj()
        self.circles.append(circle)
        return circle


class _FakeMspDoc:
    def __init__(self, msp) -> None:
        self.ModelSpace = msp

    def Activate(self) -> None:  # noqa: N802 - COM name
        pass


def _table_extractor(msp):
    from civiltools.building.longitudinal_rebar_sheet_listofer import (
        LongitudinalRebarExtractor,
    )

    extractor = LongitudinalRebarExtractor(doc=_FakeMspDoc(msp))
    extractor.layer = "TEST"
    return extractor


class TestCellDrawing:
    """A cell must cost one COM call, not four."""

    def test_cell_is_one_closed_polyline(self):
        msp = _FakeMsp()

        _table_extractor(msp)._draw_cell(0.0, 10.0, 5.0, 2.0)

        assert len(msp.polylines) == 1
        assert msp.lines == [], "four separate lines would be 4x the COM cost"
        assert msp.polylines[0].Closed is True
        assert msp.polylines[0].Layer == "TEST"

    def test_falls_back_to_four_lines(self):
        msp = _FakeMsp(polylines_ok=False)

        _table_extractor(msp)._draw_cell(0.0, 10.0, 5.0, 2.0)

        assert msp.polylines == []
        assert len(msp.lines) == 4
        assert all(line.Layer == "TEST" for line in msp.lines)


class TestDrawPlan:
    """The row counts must be visible before the slow AutoCAD drawing."""

    def _scanned(self):
        doc = FakeDoc(
            model_space=[column(1)],
            definitions={
                "A-P1": [
                    rebar(10, "18T20", "L=650"),
                    rebar(11, "18T20", "L=650"),
                    rebar(12, "8T16", "L=120"),
                ]
            },
        )
        inspector = DwgStructureInspector(doc=doc, verbose=False)
        inspector.scan()
        return inspector

    def test_row_counts_are_printed(self, capsys, monkeypatch):
        from civiltools.building import longitudinal_rebar_sheet_listofer as sheet_mod

        monkeypatch.setattr(
            sheet_mod.LongitudinalRebarExtractor,
            "draw_listofer",
            lambda self, *args, **kwargs: 0,
        )

        self._scanned().draw_listofer((0.0, 0.0), 1.0, "both")

        out = capsys.readouterr().out
        assert "[listofer]" in out
        assert "3 parsed bar(s)" in out
        assert "detailed=3 row(s)" in out
        assert "grouped=2 row(s)" in out


class TestSummaryOnly:
    """The listofer must be the summary table, with counts summed."""

    def _scanned(self):
        doc = FakeDoc(
            model_space=[column(1)],
            definitions={
                "A-P1": [
                    rebar(10, "18T20", "L=650"),
                    rebar(11, "18T20", "L=650"),
                    rebar(12, "18T20", "L=650"),
                    rebar(13, "8T16", "L=120"),
                ]
            },
        )
        inspector = DwgStructureInspector(doc=doc, verbose=False)
        inspector.scan()
        return inspector

    def test_default_view_is_grouped(self):
        import inspect as pyinspect

        for func in (DwgStructureInspector.export_listofer_excel,
                     DwgStructureInspector.draw_listofer,
                     inspect_drawing):
            default = pyinspect.signature(func).parameters["view_mode"].default
            assert default == "grouped", func

    def test_excel_has_only_the_summary_sheet(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_listofer_excel(tmp_path / "l.xlsx")
        names = load_workbook(out).sheetnames

        assert "grouped" in names
        assert "detailed" not in names, "the per-bar table must not be produced"

    def test_identical_bars_are_merged_and_counted(self, tmp_path):
        from openpyxl import load_workbook

        out = self._scanned().export_listofer_excel(tmp_path / "l.xlsx")
        rows = list(load_workbook(out)["grouped"].iter_rows(
            min_row=2, values_only=True))

        data = [r for r in rows if isinstance(r[0], int)]
        assert len(data) == 2, "three 18T20 bars collapse into one row"

        t20 = next(r for r in data if r[3] == "TI" and r[4] == 54)
        assert t20[4] == 54, "18 bars x 3 identical rows = 54"
        t16 = next(r for r in data if r[4] == 8)
        assert t16[2] == "8T16 L=120"


class TestPosGrouping:
    """POS is the only grouping key; its spec must be consistent."""

    def _scanned(self, bars):
        doc = FakeDoc(model_space=[column(1)], definitions={"A-P1": bars})
        inspector = DwgStructureInspector(doc=doc, verbose=False)
        inspector.scan()
        return inspector

    def _grouped_rows(self, inspector, tmp_path):
        from openpyxl import load_workbook

        out = inspector.export_listofer_excel(tmp_path / "l.xlsx")
        sheet = load_workbook(out)["grouped"]
        return [
            row for row in sheet.iter_rows(min_row=2, values_only=True)
            if isinstance(row[0], int)
        ]

    def test_same_pos_is_merged_and_counted(self, tmp_path):
        insp = self._scanned([
            rebar(10, "18T20", "L=650", pos="1"),
            rebar(11, "18T20", "L=650", pos="1"),
            rebar(12, "8T16", "L=120", pos="2"),
        ])

        rows = self._grouped_rows(insp, tmp_path)

        assert len(rows) == 2, rows
        assert rows[0][1] == 1          # POS (Excel stores it as a number)
        assert rows[0][4] == 36         # 18 bars x 2 blocks
        assert rows[1][1] == 2
        assert rows[1][4] == 8

    def test_mixed_spec_in_one_pos_is_not_merged(self, tmp_path):
        insp = self._scanned([
            rebar(10, "18T20", "L=650", pos="1"),
            rebar(11, "8T16", "L=120", pos="1"),
        ])

        rows = self._grouped_rows(insp, tmp_path)

        assert len(rows) == 2, "a POS holding two specs must not be merged"
        assert {row[4] for row in rows} == {18, 8}

    def test_mixed_spec_is_a_red_warning(self):
        insp = self._scanned([
            rebar(10, "18T20", "L=650", pos="1"),
            rebar(11, "8T16", "L=120", pos="1"),
        ])
        extractor = insp.listofer_extractor()
        extractor.rebars = extractor._longitudinal_view_rows(
            extractor.rebars, "grouped")[0][1]

        rows = extractor.warning_rows()

        red = [row for row in rows if row[2] == 1]
        assert red, rows
        assert any("bars disagree" in row[1] for row in red)

    def test_red_circle_is_drawn_for_the_conflict(self):
        insp = self._scanned([
            rebar(10, "18T20", "L=650", pos="1"),
            rebar(11, "8T16", "L=120", pos="1"),
        ])
        extractor = insp.listofer_extractor()
        extractor.rebars = extractor._longitudinal_view_rows(
            extractor.rebars, "grouped")[0][1]

        msp = _FakeMsp()
        extractor.doc = _FakeMspDoc(msp)
        drawn = extractor.draw_warning_circles_in_drawing(scale=1.0, verbose=False)

        assert drawn == 2, "one circle per conflicting bar"
        assert all(circle.Color == 1 for circle in msp.circles), "must be red"

    def test_consistent_pos_has_no_warning(self):
        insp = self._scanned([
            rebar(10, "18T20", "L=650", pos="1"),
            rebar(11, "18T20", "L=650", pos="1"),
        ])
        extractor = insp.listofer_extractor()
        extractor.rebars = extractor._longitudinal_view_rows(
            extractor.rebars, "grouped")[0][1]

        red = [row for row in extractor.warning_rows() if row[2] == 1]
        assert red == [], "a consistent POS must not raise an error"

"""Tests for the listofer-only fast extractor (no drawing checks)."""

from __future__ import annotations

import pytest

from civiltools.building.fast_listofer import FastListoferExtractor, plan_renumber


class _FakeAttr:
    def __init__(self, tag: str, value: str) -> None:
        self.TagString = tag
        self.TextString = value


class _FakeBlock:
    def __init__(self, name: str, attrs: dict[str, str], object_id: int = 1,
                 layer: str = "REBAR", rotation: float = 0.0) -> None:
        self.ObjectName = "AcDbBlockReference"
        self.EffectiveName = name
        self.Name = name
        self.Layer = layer
        self.ObjectID = object_id
        self.Handle = f"F{object_id:X}"
        self.Rotation = rotation
        self.InsertionPoint = (float(object_id), 2.0, 0.0)
        self.HasAttributes = bool(attrs)
        self._attrs = [_FakeAttr(k, v) for k, v in attrs.items()]

    def GetAttributes(self):  # noqa: N802 - matches AutoCAD COM API
        return self._attrs


class _FakeLine:
    def __init__(self, start, end) -> None:
        self.start = start
        self.end = end
        self.Layer = "0"


class _FakeText:
    def __init__(self, text: str, point, height: float) -> None:
        self.text = text
        self.point = point
        self.height = height
        self.Alignment = 0
        self.TextAlignmentPoint = None
        self.Layer = "0"
        self.Color = None


class _FakeLayer:
    def __init__(self, name: str) -> None:
        self.Name = name


class _FakeLayers:
    def __init__(self) -> None:
        self._layers = [_FakeLayer("ListoferRebarShapes")]

    @property
    def Count(self) -> int:  # noqa: N802 - matches AutoCAD COM API
        return len(self._layers)

    def Item(self, index: int):  # noqa: N802 - matches AutoCAD COM API
        return self._layers[index]

    def Add(self, name: str):  # noqa: N802 - matches AutoCAD COM API
        self._layers.append(_FakeLayer(name))
        return self._layers[-1]


class _FakeMsp:
    def __init__(self, entities: list[object]) -> None:
        self._entities = entities
        self.lines: list[_FakeLine] = []
        self.texts: list[_FakeText] = []

    @property
    def Count(self) -> int:  # noqa: N802 - matches AutoCAD COM API
        return len(self._entities)

    def Item(self, index: int):  # noqa: N802 - matches AutoCAD COM API
        return self._entities[index]

    def AddLine(self, start, end):  # noqa: N802 - matches AutoCAD COM API
        line = _FakeLine(tuple(start.value), tuple(end.value))
        self.lines.append(line)
        return line

    def AddText(self, text, point, height):  # noqa: N802 - matches AutoCAD COM API
        txt = _FakeText(str(text), tuple(point.value), float(height))
        self.texts.append(txt)
        return txt


class _FakeDoc:
    def __init__(self, entities: list[object]) -> None:
        self.ModelSpace = _FakeMsp(entities)
        self.Layers = _FakeLayers()
        self.Name = "Drawing1.dwg"
        self._by_handle = {
            e.Handle: e for e in entities if hasattr(e, "Handle")
        }

    def HandleToObject(self, handle: str):  # noqa: N802 - matches AutoCAD COM API
        return self._by_handle[handle]


@pytest.fixture(autouse=True)
def _plain_dispatch(monkeypatch):
    # Dynamic Dispatch() is for real COM entities; the fakes are plain Python.
    monkeypatch.setattr(
        FastListoferExtractor, "_dispatch", staticmethod(lambda obj: obj)
    )


def _blocks() -> list[object]:
    return [
        _FakeBlock(
            "REBAR-COL",
            {"DES1": "16T20", "DES2": "L=400", "DES3": "TL40", "PO": "2", "N": "16"},
            object_id=1,
        ),
        _FakeBlock(
            "POS",
            {"des1": "T12@12", "des2": "L=100~700", "des3": "TO70,70",
             "po": "5", "n": "24"},
            object_id=2,
        ),
        _FakeBlock(
            "REBAR-COL",
            {"DES1": "4T20", "DES2": "L=400", "DES3": "TL40", "PO": "2", "N": "4"},
            object_id=3,
            rotation=1.5,
        ),
        _FakeBlock("NOATTR", {}, object_id=4),
        _FakeBlock("PARTIAL", {"DES1": "T12"}, object_id=5),
    ]


def test_scan_blocks_counts_only_annotations_with_des1_and_des2():
    ex = FastListoferExtractor(doc=_FakeDoc(_blocks()))
    entries = ex.scan_blocks()

    assert len(entries) == 3
    assert ex.block_summary() == [("REBAR-COL", 2), ("POS", 1)]
    assert entries[0]["attrs"]["PO"] == "2"
    assert entries[1]["attrs"]["PO"] == "5"     # tag case normalized
    assert entries[2]["rot"] == 1.5
    assert entries[0]["handle"] == "F1"


def test_entries_for_blocks_filters_names_case_insensitively():
    ex = FastListoferExtractor(doc=_FakeDoc(_blocks()))
    ex.scan_blocks()

    assert len(ex.entries_for_blocks(["rebar-col"])) == 2
    assert len(ex.entries_for_blocks(["POS"])) == 1
    assert len(ex.entries_for_blocks(None)) == 3


def test_parse_entries_has_no_warnings_and_uses_block_attributes_only():
    ex = FastListoferExtractor(doc=_FakeDoc(_blocks()))
    ex.scan_blocks()
    rows = ex.parse_entries()

    assert len(rows) == 3
    by_xy = {(round(r.block_xy[0]), round(r.block_xy[1])): r for r in rows}
    bar = by_xy[(1, 2)]
    assert (bar.pos, bar.count, bar.diameter, bar.length) == ("2", 16, 20, 400.0)
    assert bar.kind == "longitudinal"
    assert bar.error_warnings == [] and bar.info_warnings == []
    assert bar.errors == [] and bar.warnings == []

    tie = by_xy[(2, 2)]
    assert tie.pos == "5"
    assert tie.count == 24
    assert tie.diameter == 12
    assert tie.length == 400.0                 # mean of 100~700
    assert tie.kind == "stirrup"
    assert tie.description() == "T12@12 L=400"
    assert tie.error_warnings == []


def test_pos_summary_and_grouped_rows_reuse_pos_grouping():
    ex = FastListoferExtractor(doc=_FakeDoc(_blocks()))
    ex.scan_blocks()
    ex.parse_entries()

    pos_rows = ex.pos_summary()
    assert [(r.pos, r.count, r.diameter) for r in pos_rows] == [
        ("2", 20, 20),
        ("5", 24, 12),
    ]

    grouped = ex.grouped_rows()
    assert [(r.pos, r.count, r.diameter) for r in grouped] == [
        ("2", 20, 20),
        ("5", 24, 12),
    ]


def test_plan_renumber_groups_by_diameter_and_length_ignoring_old_pos():
    entries = [
        {"attrs": {"PO": "9", "DES1": "4T20", "DES2": "L=400"}},
        {"attrs": {"PO": "3", "DES1": "2T12", "DES2": "L=300"}},
        {"attrs": {"PO": "3", "DES1": "6T20", "DES2": "L=400"}},
        {"attrs": {"PO": "1", "DES1": "T12@12", "DES2": "L=100~700"}},
        {"attrs": {"PO": "7", "DES1": "T12", "DES2": ""}},
    ]
    pairs = plan_renumber(entries, start=1)
    new_by_id = {id(entry): new for entry, new in pairs}

    assert new_by_id[id(entries[1])] == "1"     # T12, L=300
    assert new_by_id[id(entries[3])] == "2"     # T12, mean length 400
    assert new_by_id[id(entries[0])] == "3"     # T20, L=400
    assert new_by_id[id(entries[2])] == "3"     # same size as entry 0
    assert new_by_id[id(entries[4])] == "4"     # unreadable length gets its own


def test_apply_renumber_writes_po_attribute_and_updates_rows():
    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()

    updated = ex.apply_renumber(start=10)

    assert updated == 3
    assert sorted(e["attrs"]["PO"] for e in ex.entries) == ["10", "11", "11"]
    blocks = {b.ObjectID: b for b in doc.ModelSpace._entities}
    pos_values = {}
    for object_id, block in blocks.items():
        for att in block.GetAttributes():
            if att.TagString.strip().upper() == "PO":
                pos_values[object_id] = att.TextString
    assert pos_values == {1: "11", 2: "10", 3: "11"}
    assert sorted(rd.pos for rd in ex.rebars) == ["10", "11", "11"]


def test_apply_renumber_only_touches_the_selected_entries():
    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()

    selected = ex.entries_for_blocks(["POS"])
    updated = ex.apply_renumber(selected, start=1)

    assert updated == 1
    blocks = {b.ObjectID: b for b in doc.ModelSpace._entities}
    pos_values = {}
    for object_id, block in blocks.items():
        for att in block.GetAttributes():
            if att.TagString.strip().upper() == "PO":
                pos_values[object_id] = att.TextString
    assert pos_values == {1: "2", 2: "1", 3: "2"}
    assert [e["attrs"]["PO"] for e in selected] == ["1"]


def test_output_paths_use_the_open_drawing_name_next_to_it(tmp_path):
    doc = _FakeDoc(_blocks())
    doc.Name = "plan.dwg"
    doc.FullName = str(tmp_path / "plan.dwg")
    ex = FastListoferExtractor(doc=doc)
    assert ex.default_excel_path() == tmp_path / "plan.xlsx"
    assert ex.default_dxf_path() == tmp_path / "plan.dxf"

    doc.Name = "plan.dxf"
    assert ex.default_dxf_path() == tmp_path / "plan_listofer.dxf"


def test_export_excel_writes_full_listofer_and_pos_summary(tmp_path):
    from openpyxl import load_workbook

    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()
    target = ex.export_excel(tmp_path / "Drawing1.xlsx")

    assert target.exists()
    wb = load_workbook(target)
    assert "POS Summary" in wb.sheetnames
    ws = wb["POS Summary"]
    headers = [ws.cell(row=1, column=c).value
               for c in range(1, ws.max_column + 1)]
    assert headers[:4] == ["Pos", "Spec.", "Description", "Shape"]
    assert [ws.cell(row=r, column=1).value for r in (2, 3)] == [2, 5]
    assert ws.cell(row=2, column=2).value == "T20"
    assert ws.cell(row=3, column=2).value == "T12@12"
    full = wb["grouped"]
    assert full.cell(row=1, column=2).value == "POS"
    assert [full.cell(row=r, column=2).value for r in (2, 3)] == [2, 5]


def test_export_dxf_writes_both_tables(tmp_path):
    import ezdxf

    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()
    target = ex.export_dxf(tmp_path / "Drawing1.dxf")

    assert target.exists()
    drawing = ezdxf.readfile(str(target))
    texts = [e.dxf.text for e in drawing.modelspace().query("TEXT")]
    assert "LISTOFER" in texts
    assert "POS SUMMARY" in texts
    assert "TOTAL LENGTH (m)" in texts


def test_draw_tables_merges_grid_lines_and_scales_with_text_height(monkeypatch):
    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc, text_height=0.6)
    ex.scan_blocks()
    ex.parse_entries()
    ex._template_blocks_ready = True
    shape_calls: list[tuple] = []
    monkeypatch.setattr(
        FastListoferExtractor, "_draw_shape_in_cell",
        lambda self, *args, **kwargs: shape_calls.append(args),
    )

    result = ex.draw_tables((100.0, 200.0))

    assert result == {"full_rows": 2, "pos_rows": 2}
    msp = doc.ModelSpace
    assert msp.lines and msp.texts
    # One merged line per row/column boundary, not one polyline per cell.
    assert len(msp.lines) < 80
    assert {round(t.height, 3) for t in msp.texts} == {0.6}
    texts = [t.text for t in msp.texts]
    assert "LISTOFER" in texts and "POS SUMMARY" in texts
    assert "TOTAL LENGTH (m)" in texts
    assert shape_calls                       # shape cells were requested
    assert all(line.Layer == ex.layer for line in msp.lines)


def test_draw_tables_without_summary_omits_schedule_rows(monkeypatch):
    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc, text_height=0.6)
    ex.scan_blocks()
    ex.parse_entries()
    ex._template_blocks_ready = True
    monkeypatch.setattr(FastListoferExtractor, "_draw_shape_in_cell", lambda *a, **k: None)

    ex.draw_tables((0.0, 0.0), summary=False)

    texts = [t.text for t in doc.ModelSpace.texts]
    assert "TOTAL LENGTH (m)" not in texts
    assert "GRAND TOTAL (Kg)" not in texts
    assert "LISTOFER" in texts and "POS SUMMARY" in texts


class TestAcadConnectionVisibility:
    def _construct(self, monkeypatch, acad):
        from civiltools.building import longitudinal_rebar_from_dwg as base

        monkeypatch.setattr(base.win32com.client, "Dispatch", lambda name: acad)
        monkeypatch.setattr(
            base.LongitudinalRebarFromDwg, "wait_for_document", lambda self, **kw: True
        )
        return base.LongitudinalRebarFromDwg()

    def test_visible_is_set_only_when_autocad_is_hidden(self, monkeypatch):
        class _Acad:
            def __init__(self, visible: bool) -> None:
                self.ActiveDocument = None
                self._visible = visible
                self.visible_writes = 0

            @property
            def Visible(self):  # noqa: N802 - matches AutoCAD COM API
                return self._visible

            @Visible.setter
            def Visible(self, value):  # noqa: N802 - matches AutoCAD COM API
                self.visible_writes += 1
                self._visible = bool(value)

        visible = _Acad(True)
        self._construct(monkeypatch, visible)
        assert visible.visible_writes == 0

        hidden = _Acad(False)
        self._construct(monkeypatch, hidden)
        assert hidden.visible_writes == 1
        assert hidden.Visible is True


class _ComBusyError(Exception):
    def __init__(self, hresult: int) -> None:
        super().__init__(hresult)
        self.hresult = hresult


class _PickUtility:
    def __init__(self, results: list[object]) -> None:
        self.results = list(results)
        self.activated = 0
        self.prompts: list[str] = []
        self.get_point_calls = 0

    def Activate(self):  # noqa: N802 - matches AutoCAD COM API
        self.activated += 1

    def Prompt(self, text: str):  # noqa: N802 - matches AutoCAD COM API
        self.prompts.append(text)

    def GetPoint(self):  # noqa: N802 - matches AutoCAD COM API
        self.get_point_calls += 1
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _picker(results: list[object]):
    from types import SimpleNamespace

    ex = object.__new__(FastListoferExtractor)
    doc = _PickUtility(results)
    doc.Utility = doc
    ex.doc = doc
    ex.acad = SimpleNamespace(HWND=1234)
    ex.wait_for_document = lambda *a, **k: True
    return ex, doc


def test_pick_point_activates_and_foregrounds_autocad(monkeypatch):
    from civiltools.building import longitudinal_rebar_sheet_listofer as sheet

    foregrounded: list[object] = []
    monkeypatch.setattr(sheet, "_win32_foreground", foregrounded.append)
    ex, doc = _picker([(10.5, 20.5, 0.0)])
    assert ex.pick_point() == (10.5, 20.5)
    assert doc.activated == 1
    assert foregrounded == [1234]
    assert "Specify insertion point of the listofer" in doc.prompts[0]


def test_pick_point_returns_none_on_cancel_without_retrying(monkeypatch):
    from civiltools.building import longitudinal_rebar_sheet_listofer as sheet

    monkeypatch.setattr(sheet, "_win32_foreground", lambda hwnd: None)
    ex, doc = _picker([RuntimeError("User pressed Escape"), (1.0, 2.0, 0.0)])
    assert ex.pick_point() is None
    assert doc.get_point_calls == 1


def test_pick_point_retries_a_transient_com_rejection(monkeypatch):
    from civiltools.building import longitudinal_rebar_sheet_listofer as sheet

    monkeypatch.setattr(sheet, "_win32_foreground", lambda hwnd: None)
    slept: list[float] = []
    monkeypatch.setattr(sheet.time, "sleep", slept.append)
    ex, doc = _picker([_ComBusyError(-2147418111), (1.5, 2.5, 0.0)])
    assert ex.pick_point() == (1.5, 2.5)
    assert doc.get_point_calls == 2
    assert slept == [0.2]

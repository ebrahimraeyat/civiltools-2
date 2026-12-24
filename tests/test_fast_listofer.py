"""Tests for the listofer-only fast extractor (no drawing checks)."""

from __future__ import annotations

import tempfile
from pathlib import Path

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


def test_plan_renumber_splits_same_diameter_and_length_by_shape():
    entries = [
        {"attrs": {"DES1": "4T20", "DES2": "L=1200", "DES3": "TI"}},
        {"attrs": {"DES1": "4T20", "DES2": "L=1200", "DES3": "TL40"}},
        {"attrs": {"DES1": "2T20", "DES2": "L=1200", "DES3": "TL40"}},
        {"attrs": {"DES1": "2T20", "DES2": "L=1200", "DES3": "TL60"}},
        {"attrs": {"DES1": "2T20", "DES2": "L=1200", "DES3": "TU40"}},
        {"attrs": {"DES1": "6T20", "DES2": "L=1200", "DES3": ""}},
    ]
    pairs = plan_renumber(entries, start=1)
    new_by_id = {id(entry): new for entry, new in pairs}

    # Straight (TI, also empty DES3) is not the L shape (TL40).
    assert new_by_id[id(entries[0])] == new_by_id[id(entries[5])]
    assert new_by_id[id(entries[1])] == new_by_id[id(entries[2])]
    assert new_by_id[id(entries[0])] != new_by_id[id(entries[1])]
    # A different bend length or shape code is a different POS too.
    assert len({new_by_id[id(entry)] for entry in entries}) == 4
    assert new_by_id[id(entries[0])] == "1"     # TI
    assert new_by_id[id(entries[1])] == "2"     # TL, bend 40
    assert new_by_id[id(entries[3])] == "3"     # TL, bend 60
    assert new_by_id[id(entries[4])] == "4"     # TU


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


def test_export_excel_writes_only_the_pos_summary_sheet(tmp_path):
    from openpyxl import load_workbook

    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()
    target = ex.export_excel(tmp_path / "Drawing1.xlsx")

    assert target.exists()
    wb = load_workbook(target)
    assert wb.sheetnames == ["POS Summary"]
    ws = wb["POS Summary"]
    headers = [ws.cell(row=1, column=c).value
               for c in range(1, ws.max_column + 1)]
    assert headers[:4] == ["Pos", "Spec.", "Description", "Shape"]
    assert [ws.cell(row=r, column=1).value for r in (2, 3)] == [2, 5]
    assert ws.cell(row=2, column=2).value == "T20"
    assert ws.cell(row=3, column=2).value == "T12@12"
    assert "TOTAL LENGTH (m)" in [ws.cell(row=r, column=1).value
                                  for r in range(1, ws.max_row + 1)]


def test_export_excel_adds_configured_header_image(tmp_path, monkeypatch):
    import zipfile

    from PIL import Image

    from civiltools import excel_header

    image = tmp_path / "letterhead.jpg"
    Image.new("RGB", (40, 20), "white").save(image, format="JPEG")
    monkeypatch.setattr(excel_header, "configured_header_image", lambda *a, **k: image)

    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()
    target = ex.export_excel(tmp_path / "Drawing1.xlsx")

    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
    assert "xl/drawings/vmlDrawing1.vml" in names
    assert "xl/media/excel_header.jpeg" in names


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


def test_export_dxf_scales_shape_blocks_to_fit_their_cell(tmp_path):
    import ezdxf

    from civiltools.building import longitudinal_rebar_from_dwg as base

    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc, text_height=0.2)
    ex.scan_blocks()
    ex.parse_entries()
    # Metrics lookup must ignore block-name case: the template block names are
    # upper-case (TL, TO) while the cached metrics are keyed lower-case.
    assert ex._shape_block_metrics_for("TL") == ex._shape_block_metrics_for("tl")
    assert ex._shape_block_metrics_for("TL") is not None

    target = ex.export_dxf(tmp_path / "Drawing1.dxf")
    drawing = ezdxf.readfile(str(target))
    inserts = list(drawing.modelspace().query("INSERT"))
    assert inserts

    scale = ex._layout_scale()
    cell_h = base.DEFAULT_LONGITUDINAL_TABLE_CELL_H * scale
    shape_width = base.SHAPE_COL_WIDTH * scale
    for ins in inserts:
        expected = ex._shape_placement_for_cell(
            ins.dxf.name, 0.0, 0.0, shape_width, cell_h
        )[2]
        assert expected < 1.0
        assert ins.dxf.xscale == pytest.approx(expected)
        assert ins.dxf.yscale == pytest.approx(expected)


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


class _FakeLispDoc(_FakeDoc):
    """Fake drawing that answers SendCommand LISP by writing marker files."""

    def __init__(self, entities, scan_lines=None, pick_result="OK|12.5|34.0",
                 answer=True, selection_handles=None) -> None:
        super().__init__(entities)
        self.scan_lines = list(scan_lines or [])
        self.pick_result = pick_result
        self.answer = answer
        self.selection_handles = list(selection_handles or [])
        self.draw_lines: list[str] = []
        self.update_lines: list[str] = []
        self.commands: list[str] = []
        self.activated = 0

    def Activate(self):  # noqa: N802 - matches AutoCAD COM API
        self.activated += 1

    def SendCommand(self, command: str):  # noqa: N802 - matches AutoCAD COM API
        import re
        from pathlib import Path as _Path

        self.commands.append(command)
        if not self.answer:
            return
        paths = re.findall(r'"([^"]+\.(?:txt|done))"', command)
        target = next((p for p in paths if p.endswith(".txt")), None)
        marker = next((p for p in paths if p.endswith(".done")), None)
        if target is None or marker is None:
            return
        if "entmake" in command:
            self.draw_lines = (
                _Path(target).read_text(encoding="utf-8").splitlines()
                if _Path(target).exists() else []
            )
            _Path(marker).write_text("", encoding="utf-8")
            return
        if "handent" in command:
            self.update_lines = (
                _Path(target).read_text(encoding="utf-8").splitlines()
                if _Path(target).exists() else []
            )
            _Path(marker).write_text("", encoding="utf-8")
            return
        if "Select the rebar blocks" in command:
            text = "\n".join(self.selection_handles)
        elif "getpoint" in command:
            text = self.pick_result
        else:
            text = "\n".join(self.scan_lines)
        _Path(target).write_text(text, encoding="utf-8")
        _Path(marker).write_text("", encoding="utf-8")


def _lisp_scan_lines() -> list[str]:
    return [
        "B|A1|REBAR-COL|REBAR|1.0|2.0|0.0|0.0",
        "A|A1|DES1|16T20",
        "A|A1|DES2|L=400",
        "A|A1|DES3|TL40",
        "A|A1|PO|2",
        "A|A1|N|16",
        "B|A2|POS|REBAR|3.0|4.0|0.0|1.5",
        "A|A2|DES1|T12@12",
        "A|A2|DES2|L=100~700",
        "A|A2|DES3|TO70,70",
        "A|A2|PO|5",
        "A|A2|N|24",
        "B|A3|IGNORED|0|0.0|0.0|0.0|0.0",
        "A|A3|DES1|T12",
    ]


def test_scan_blocks_uses_lisp_result_when_available():
    doc = _FakeLispDoc(_blocks(), scan_lines=_lisp_scan_lines())
    ex = FastListoferExtractor(doc=doc)
    entries = ex.scan_blocks()

    assert len(doc.commands) == 1
    assert "(ssget" in doc.commands[0]
    assert len(entries) == 2
    assert ex.block_summary() == [("POS", 1), ("REBAR-COL", 1)]
    bar = entries[0]
    assert bar["handle"] == "A1"
    assert bar["ip"] == (1.0, 2.0, 0.0)
    assert bar["attrs"]["DES1"] == "16T20"
    assert bar["attrs"]["PO"] == "2"
    tie = entries[1]
    assert tie["rot"] == 1.5
    assert tie["attrs"]["N"] == "24"

    rows = ex.parse_entries(entries)
    assert [r.kind for r in rows] == ["stirrup", "longitudinal"] or \
        {r.kind for r in rows} == {"stirrup", "longitudinal"}
    assert sorted((r.pos, r.count, r.diameter) for r in rows) == [
        ("2", 16, 20), ("5", 24, 12)
    ]


def test_scan_blocks_falls_back_to_com_when_lisp_is_unavailable():
    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    entries = ex.scan_blocks()
    assert len(entries) == 3
    assert ex.block_summary() == [("REBAR-COL", 2), ("POS", 1)]


def test_pick_point_uses_lisp_getpoint_and_returns_the_point():
    doc = _FakeLispDoc(_blocks(), pick_result="OK|12.5|34.0")
    ex = FastListoferExtractor(doc=doc)
    assert ex.pick_point(timeout=1.0, poll=0.01) == (12.5, 34.0)
    assert len(doc.commands) == 1
    assert "getpoint" in doc.commands[0]
    assert "Specify insertion point of the listofer" in doc.commands[0]
    assert doc.activated >= 1


def test_pick_point_returns_none_immediately_on_lisp_cancel():
    doc = _FakeLispDoc(_blocks(), pick_result="CANCELLED")
    ex = FastListoferExtractor(doc=doc)
    assert ex.pick_point(timeout=1.0, poll=0.01) is None
    assert len(doc.commands) == 1


def test_pick_point_returns_none_when_lisp_does_not_answer():
    doc = _FakeLispDoc(_blocks(), answer=False)
    ex = FastListoferExtractor(doc=doc)
    assert ex.pick_point(timeout=0.05, poll=0.01) is None
    assert len(doc.commands) == 1


def test_select_blocks_lisp_returns_selected_block_handles():
    doc = _FakeLispDoc(_blocks(), selection_handles=["A1", "a2"])
    ex = FastListoferExtractor(doc=doc)
    assert ex.select_blocks_lisp(timeout=1.0, poll=0.01) == {"A1", "A2"}
    assert len(doc.commands) == 1
    command = doc.commands[0]
    assert "Select the rebar blocks" in command
    assert "(prompt " in command
    # ssget must get the filter directly: a prompt string as its first
    # argument is rejected by AutoCAD with "bad point argument".
    assert "(ssget '((0 . \"INSERT\")))" in command


def test_select_blocks_lisp_returns_empty_set_on_enter():
    doc = _FakeLispDoc(_blocks(), selection_handles=[])
    ex = FastListoferExtractor(doc=doc)
    assert ex.select_blocks_lisp(timeout=1.0, poll=0.01) == set()


def test_lisp_scan_parse_handles_commas_in_numbers():
    from civiltools.building.fast_listofer import _read_scan_file

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "scan.txt"
        path.write_text(
            "B|B1|POS|REBAR|1,5|2,5|0,0|0,0\nA|B1|DES1|2T12\nA|B1|DES2|L=300\n",
            encoding="utf-8",
        )
        entries = _read_scan_file(path)
    assert entries[0]["ip"][0] == 1.5
    assert entries[0]["ip"][1] == 2.5
    assert entries[0]["attrs"]["DES2"] == "L=300"


def test_lisp_expressions_have_balanced_parentheses():
    from civiltools.building.fast_listofer import (
        _BLOCK_SCAN_LISP,
        _DRAW_ENTITIES_LISP,
        _PICK_POINT_LISP,
        _SELECT_BLOCKS_LISP,
        _UPDATE_POS_LISP,
        _lisp_string,
    )

    expressions = [
        _BLOCK_SCAN_LISP.format(path="C:/tmp/a.txt", marker="C:/tmp/a.done"),
        _DRAW_ENTITIES_LISP.format(path="C:/tmp/d.txt", marker="C:/tmp/d.done"),
        _SELECT_BLOCKS_LISP.format(path="C:/tmp/s.txt", marker="C:/tmp/s.done"),
        _UPDATE_POS_LISP.format(path="C:/tmp/p.txt", marker="C:/tmp/p.done"),
        _PICK_POINT_LISP.format(
            prompt=_lisp_string("Pick: "), path="C:/tmp/b.txt", marker="C:/tmp/b.done"
        ),
    ]
    for expr in expressions:
        depth = 0
        in_string = False
        escaped = False
        for ch in expr:
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                assert depth >= 0, expr
        assert depth == 0, expr


def test_lisp_entries_renumber_rows_by_handle():
    # LISP-scanned entries have no ObjectID; rows must follow the handle.
    doc = _FakeLispDoc(_blocks(), scan_lines=_lisp_scan_lines())
    ex = FastListoferExtractor(doc=doc)
    entries = ex.scan_blocks()
    assert [e["handle"] for e in entries] == ["A1", "A2"]
    ex.parse_entries(entries)

    ex.apply_renumber(entries, start=1)

    assert {e["handle"]: e["attrs"]["PO"] for e in entries} == {"A1": "2", "A2": "1"}
    assert {r.des1: r.pos for r in ex.rebars} == {"16T20": "2", "T12@12": "1"}


class _BusyComError(Exception):
    """Simulates AutoCAD's RPC_E_CALL_REJECTED while it is busy."""

    def __init__(self) -> None:
        super().__init__(-2147418111, "Call was rejected by callee.", None, None)
        self.hresult = -2147418111


def test_doc_paths_retry_while_autocad_rejects_com_calls(tmp_path, monkeypatch):
    from civiltools.building import fast_listofer as mod

    monkeypatch.setattr(mod, "DOC_RETRY_POLL", 0.0)

    class _BusyDoc(_FakeDoc):
        def __init__(self, entities, name_failures, full_failures):
            self.name_failures = name_failures
            self.full_failures = full_failures
            super().__init__(entities)

        @property
        def Name(self):  # noqa: N802 - matches AutoCAD COM API
            if self.name_failures > 0:
                self.name_failures -= 1
                raise _BusyComError()
            return "plan.dwg"

        @Name.setter
        def Name(self, value):  # noqa: N802 - matches AutoCAD COM API
            pass

        @property
        def FullName(self):  # noqa: N802 - matches AutoCAD COM API
            if self.full_failures > 0:
                self.full_failures -= 1
                raise _BusyComError()
            return str(tmp_path / "plan.dwg")

        @FullName.setter
        def FullName(self, value):  # noqa: N802 - matches AutoCAD COM API
            pass

    doc = _BusyDoc(_blocks(), name_failures=2, full_failures=1)
    ex = FastListoferExtractor(doc=doc)

    assert ex.default_excel_path() == tmp_path / "plan.xlsx"
    assert ex.default_dxf_path() == tmp_path / "plan.dxf"
    assert doc.name_failures == 0
    assert doc.full_failures == 0


def test_emit_line_retries_while_autocad_rejects_com_calls(monkeypatch):
    from civiltools.building import fast_listofer as mod

    monkeypatch.setattr(mod, "DOC_RETRY_POLL", 0.0)
    doc = _FakeDoc(_blocks())
    msp = doc.ModelSpace
    original = msp.AddLine
    attempts = {"n": 0}

    def flaky_add_line(start, end):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise _BusyComError()
        return original(start, end)

    msp.AddLine = flaky_add_line
    ex = FastListoferExtractor(doc=doc)
    ex._emit_line((0.0, 0.0), (1.0, 0.0))

    assert attempts["n"] == 2
    assert len(msp.lines) == 1


def test_draw_tables_batches_entities_through_lisp_entmake():
    doc = _FakeLispDoc(_blocks(), scan_lines=_lisp_scan_lines())
    ex = FastListoferExtractor(doc=doc, text_height=0.6)
    ex.scan_blocks()
    ex.parse_entries()

    result = ex.draw_tables((100.0, 200.0))

    assert result == {"full_rows": 2, "pos_rows": 2}
    # Everything was sent as native LISP entities, not per-entity COM calls.
    assert doc.ModelSpace.lines == []
    assert doc.ModelSpace.texts == []
    assert len(doc.draw_lines) > 50
    assert any('(0 . "LINE")' in line for line in doc.draw_lines)
    assert any('(0 . "TEXT")' in line for line in doc.draw_lines)
    assert any('(0 . "ARC")' in line for line in doc.draw_lines)
    # Template shape labels (TL 40 on a 400 cm bar -> 360 / 40) are emitted.
    assert any('(1 . "360")' in line for line in doc.draw_lines)
    for line in doc.draw_lines:
        assert line.startswith("((") and line.endswith(")")
        depth = 0
        in_string = False
        escaped = False
        for ch in line:
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
        assert depth == 0 and not in_string


def test_apply_renumber_uses_lisp_batch_when_available():
    doc = _FakeLispDoc(_blocks(), scan_lines=_lisp_scan_lines())
    ex = FastListoferExtractor(doc=doc)
    entries = ex.scan_blocks()
    ex.parse_entries(entries)

    updated = ex.apply_renumber(entries, start=1)

    # A1 already had PO=2 and keeps it; only A2 changes from 5 to 1.
    assert updated == 1
    assert any("handent" in command for command in doc.commands)
    assert doc.update_lines == ["A2|1"]
    assert {e["handle"]: e["attrs"]["PO"] for e in entries} == {"A1": "2", "A2": "1"}
    assert {rd.des1: rd.pos for rd in ex.rebars} == {"16T20": "2", "T12@12": "1"}


def test_export_dxf_opens_the_saved_file_only_when_asked(tmp_path, monkeypatch):
    import os

    from civiltools.building import fast_listofer as mod

    opened: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda path: opened.append(path), raising=False)
    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()

    ex.export_dxf(tmp_path / "plain.dxf")
    assert opened == []

    target = ex.export_dxf(tmp_path / "opened.dxf", open_file=True)
    if mod.os.name == "nt":
        assert opened == [str(target)]
    else:
        assert opened == []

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


class _FakeMsp:
    def __init__(self, entities: list[object]) -> None:
        self._entities = entities

    @property
    def Count(self) -> int:  # noqa: N802 - matches AutoCAD COM API
        return len(self._entities)

    def Item(self, index: int):  # noqa: N802 - matches AutoCAD COM API
        return self._entities[index]


class _FakeDoc:
    def __init__(self, entities: list[object]) -> None:
        self.ModelSpace = _FakeMsp(entities)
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


def test_plan_renumber_keeps_shared_pos_and_numbers_naturally():
    entries = [
        {"attrs": {"PO": "10"}},
        {"attrs": {"PO": "2"}},
        {"attrs": {"PO": "2"}},
        {"attrs": {"PO": ""}},
    ]
    pairs = plan_renumber(entries, start=1)
    new_by_id = {id(entry): new for entry, new in pairs}
    assert new_by_id[id(entries[0])] == "2"     # old 10 -> second
    assert new_by_id[id(entries[1])] == "1"     # old 2 -> first
    assert new_by_id[id(entries[2])] == "1"     # same old POS, same new POS
    assert new_by_id[id(entries[3])] == "3"     # empty POS gets its own number


def test_apply_renumber_writes_po_attribute_and_updates_rows():
    doc = _FakeDoc(_blocks())
    ex = FastListoferExtractor(doc=doc)
    ex.scan_blocks()
    ex.parse_entries()

    updated = ex.apply_renumber(start=10)

    assert updated == 3
    assert sorted(e["attrs"]["PO"] for e in ex.entries) == ["10", "10", "11"]
    blocks = {b.ObjectID: b for b in doc.ModelSpace._entities}
    pos_values = {}
    for object_id, block in blocks.items():
        for att in block.GetAttributes():
            if att.TagString.strip().upper() == "PO":
                pos_values[object_id] = att.TextString
    assert pos_values == {1: "10", 2: "11", 3: "10"}
    assert sorted(rd.pos for rd in ex.rebars) == ["10", "10", "11"]

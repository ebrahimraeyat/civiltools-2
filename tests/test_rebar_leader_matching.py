"""Unit tests for the leader-matching helpers used by the rebar listofer.

Only the pure helpers in :mod:`civiltools.building.rebar_block_parsing` are
exercised here, so the tests run headless (no AutoCAD / COM, no Qt).
"""

from __future__ import annotations

import math

import pytest

from civiltools.building.longitudinal_rebar_from_dwg import _LeaderInfo
from civiltools.building.longitudinal_rebar_sheet_listofer import LongitudinalRebarExtractor
from civiltools.building.rebar_block_parsing import (
    match_blocks_to_leaders,
    split_warnings,
)


class TestMatchBlocksToLeaders:
    def test_single_block_and_leader(self):
        blocks = [(0.0, 0.0)]
        leaders = [((0.0, 0.5), (0.0, 20.0))]      # tail, arrow

        result = match_blocks_to_leaders(blocks, leaders, tol_abs=1.0)

        assert set(result) == {0}
        leader_index, dist, tail, arrow = result[0]
        assert leader_index == 0
        assert dist == pytest.approx(0.5)
        assert tail == (0.0, 0.5)
        assert arrow == (0.0, 20.0)

    def test_endpoint_order_is_resolved(self):
        """The tail is whichever endpoint is closer, whatever COM reports."""
        blocks = [(0.0, 0.0)]
        # vertices given arrow-first instead of tail-first
        leaders = [((0.0, 20.0), (0.0, 0.5))]

        _idx, _dist, tail, arrow = match_blocks_to_leaders(
            blocks, leaders, tol_abs=1.0)[0]

        assert tail == (0.0, 0.5)
        assert arrow == (0.0, 20.0)

    def test_leader_is_used_by_one_block_only(self):
        """Two blocks near one leader: the closer one wins, the other gets none."""
        blocks = [(0.0, 0.0), (0.0, 1.0)]
        leaders = [((0.0, 0.2), (0.0, 20.0))]

        result = match_blocks_to_leaders(blocks, leaders, tol_abs=5.0)

        assert set(result) == {0}, "only the closest block may claim the leader"
        assert result[0][1] == pytest.approx(0.2)

    def test_block_gets_at_most_one_leader(self):
        blocks = [(0.0, 0.0)]
        leaders = [
            ((0.0, 1.0), (0.0, 20.0)),
            ((0.0, 2.0), (0.0, 25.0)),
        ]

        result = match_blocks_to_leaders(blocks, leaders, tol_abs=5.0)

        assert set(result) == {0}
        assert result[0][0] == 0, "nearest leader wins"
        assert result[0][1] == pytest.approx(1.0)

    def test_two_blocks_two_leaders_paired_correctly(self):
        """Dense annotation: each block keeps its own leader."""
        blocks = [(0.0, 0.0), (10.0, 0.0)]
        leaders = [
            ((10.0, 0.5), (10.0, 30.0)),      # belongs to block 1
            ((0.0, 0.5), (0.0, 30.0)),        # belongs to block 0
        ]

        result = match_blocks_to_leaders(blocks, leaders, tol_abs=2.0)

        assert result[0][0] == 1
        assert result[1][0] == 0
        assert result[0][2] == (0.0, 0.5)
        assert result[1][2] == (10.0, 0.5)

    def test_out_of_tolerance_is_unmatched(self):
        blocks = [(0.0, 0.0)]
        leaders = [((0.0, 50.0), (0.0, 90.0))]

        assert match_blocks_to_leaders(blocks, leaders, tol_abs=5.0) == {}

    def test_relative_tolerance_scales_with_leader_length(self):
        """A long leader still reaches its block via ``tol_rel * length``."""
        blocks = [(0.0, 0.0)]
        leaders = [((0.0, 9.0), (0.0, 109.0))]     # length 100, tail 9 away

        assert match_blocks_to_leaders(blocks, leaders, tol_abs=5.0, tol_rel=0.0) == {}

        result = match_blocks_to_leaders(blocks, leaders, tol_abs=5.0, tol_rel=0.25)
        assert set(result) == {0}
        assert result[0][1] == pytest.approx(9.0)

    def test_empty_inputs(self):
        assert match_blocks_to_leaders([], [((0, 0), (1, 1))]) == {}
        assert match_blocks_to_leaders([(0.0, 0.0)], []) == {}

    def test_distance_uses_tail_not_arrow(self):
        blocks = [(0.0, 0.0)]
        leaders = [((0.0, 3.0), (0.0, 100.0))]

        _idx, dist, tail, _arrow = match_blocks_to_leaders(
            blocks, leaders, tol_abs=5.0)[0]

        assert dist == pytest.approx(3.0)
        assert math.isclose(dist, math.hypot(tail[0], tail[1]))

    def test_deterministic_for_identical_distances(self):
        blocks = [(0.0, 0.0), (0.0, 0.0)]
        leaders = [((0.0, 1.0), (0.0, 10.0)), ((0.0, 1.0), (0.0, 10.0))]

        first = match_blocks_to_leaders(blocks, leaders, tol_abs=2.0)
        second = match_blocks_to_leaders(blocks, leaders, tol_abs=2.0)

        assert first == second
        assert set(first) == {0, 1}
        assert {v[0] for v in first.values()} == {0, 1}


class TestSplitWarnings:
    def test_missing_fields_are_red(self):
        red, yellow = split_warnings(errors=["count", "length"])
        assert red == ["missing count, length"]
        assert yellow == []

    def test_real_contradiction_is_red(self):
        red, _yellow = split_warnings(
            error_warnings=["L=1200 but drawn rebar = 800 cm"])
        assert red == ["L=1200 but drawn rebar = 800 cm"]

    def test_parse_note_is_yellow(self):
        _red, yellow = split_warnings(warnings=["Des3 empty; TI assumed"])
        assert yellow == ["Des3 empty; TI assumed"]

    def test_algorithmic_note_is_yellow(self):
        _red, yellow = split_warnings(
            info_warnings=["no leader attached to this block"])
        assert yellow == ["no leader attached to this block"]

    def test_mixed_keeps_red_before_yellow(self):
        red, yellow = split_warnings(
            errors=["diameter"],
            error_warnings=["L mismatch"],
            warnings=["assumed TI"],
            info_warnings=["no leader"],
        )
        assert red == ["missing diameter", "L mismatch"]
        assert yellow == ["assumed TI", "no leader"]

    def test_nothing_collected(self):
        assert split_warnings() == ([], [])

    def test_empty_strings_are_ignored(self):
        red, yellow = split_warnings(error_warnings=[""], info_warnings=[""])
        assert red == []
        assert yellow == []


# ---------------------------------------------------------------------------
#  Integration: the real extractor driven by fake COM objects (no AutoCAD)
# ---------------------------------------------------------------------------
class _FakeLine:
    """Minimal stand-in for an ``AcDbLine`` COM object."""

    ObjectName = "AcDbLine"

    def __init__(self, oid: int, start, end, layer: str) -> None:
        self.ObjectID = oid
        self.StartPoint = start
        self.EndPoint = end
        self.Layer = layer
        self.Length = math.dist(start[:2], end[:2])


class _FakeEntity:
    """Minimal stand-in for a COM entity that can delete itself."""

    def __init__(self, msp: _FakeModelSpace, layer: str) -> None:
        self._msp = msp
        self.Layer = layer

    def Delete(self) -> None:  # noqa: N802 - mirrors the COM method name
        self._msp._items.remove(self)


class _FakeModelSpace:
    """ModelSpace stub supporting ``Count`` / ``Item`` / entity deletion."""

    def __init__(self) -> None:
        self._items: list[_FakeEntity] = []

    @property
    def Count(self) -> int:  # noqa: N802 - mirrors the COM property name
        return len(self._items)

    def Item(self, index: int) -> _FakeEntity:  # noqa: N802 - mirrors the COM method
        return self._items[index]

    def add(self, layer: str) -> _FakeEntity:
        entity = _FakeEntity(self, layer)
        self._items.append(entity)
        return entity


class _FakeDoc:
    """Document stub: enough for ``clear_warning_layer`` and the extractor."""

    def __init__(self) -> None:
        self.ModelSpace = _FakeModelSpace()


def _entry(eid: int, ip, attrs: dict[str, str], rot: float = 0.0) -> dict:
    return {
        "id": eid, "name": "buble", "layer": "TEXT", "attrs": attrs,
        "ip": (ip[0], ip[1], 0.0), "rot": rot, "object": None,
    }


def _extractor(**kwargs):
    """Extractor on a stub document: 1 model unit == 1 cm, 1:1."""
    ex = LongitudinalRebarExtractor(doc=object(), **kwargs)
    ex.unit = "cm"
    ex.drawing_scale = 1.0
    return ex


BAR_ATTRS = {"DES1": "3T20(T)", "DES2": "L=400", "DES3": "TI", "PO": "5"}


class TestLeaderFirstFlow:
    def test_leader_is_resolved_before_geometry(self):
        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0), entity_type="LEADER")]
        ex.leader_layer_of = {1: "LEADER"}
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 20.0, 0.0), (400.0, 20.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
            (_FakeLine(101, (0.0, 5.0, 0.0), (400.0, 5.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        rd = ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS)])[0]

        assert rd.leader_id == 1
        assert rd.leader_type == "LEADER"
        assert rd.leader_layer == "LEADER"
        assert rd.leader_tail_xy == (0.0, 0.4)
        assert rd.leader_arrow_xy == (0.0, 20.0)
        assert rd.leader_dist == pytest.approx(0.4)
        assert rd.anchor_point == (0.0, 20.0, 0.0)
        assert rd.has_leader is True

        ex.match_geometry()
        # the bar under the arrow tip, not the one near the block
        assert rd.geom_length_cm == pytest.approx(400.0)
        assert rd.error_warnings == []
        assert rd.info_warnings == []
        assert ex.warning_rows() == []

    def test_length_mismatch_at_arrow_is_red(self):
        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0))]
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 20.0, 0.0), (900.0, 20.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS)])
        ex.match_geometry()

        rows = ex.warning_rows()
        assert len(rows) == 1
        _rd, msg, colour = rows[0]
        assert colour == 1, "a real contradiction must be red"
        assert "L=400 but drawn rebar = 900 cm" in msg

    def test_without_leader_falls_back_to_block_search(self):
        ex = _extractor()
        ex.leaders = []
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 0.2, 0.0), (400.0, 0.2, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        rd = ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS)])[0]
        assert rd.leader_id is None
        assert any("no leader attached" in m for m in rd.info_warnings)

        ex.match_geometry()
        assert rd.geom_length_cm == pytest.approx(400.0)

        rows = ex.warning_rows()
        assert len(rows) == 1
        assert rows[0][2] == 2, "advisory notes must be yellow"

    def test_require_leader_skips_and_reports(self):
        ex = _extractor(require_leader=True)
        ex.leaders = []
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 0.2, 0.0), (400.0, 0.2, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        assert ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS)]) == []
        assert len(ex.skipped_no_leader) == 1

        rows = ex.warning_rows()
        assert len(rows) == 1
        assert rows[0][2] == 1
        assert "skipped: require_leader" in rows[0][1]

    def test_two_blocks_keep_their_own_leaders(self):
        ex = _extractor()
        # deliberately out of order: leader 0 belongs to the second block
        ex.leaders = [
            _LeaderInfo(obj_id=1, start_pt=(10.0, 30.0, 0.0),
                        end_pt=(10.0, 0.4, 0.0)),
            _LeaderInfo(obj_id=2, start_pt=(0.0, 30.0, 0.0),
                        end_pt=(0.0, 0.4, 0.0)),
        ]
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 30.0, 0.0), (200.0, 30.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
            (_FakeLine(101, (10.0, 30.0, 0.0), (310.0, 30.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        ex.parse_blocks([
            _entry(10, (0.0, 0.0), {"DES1": "2T16", "DES2": "L=200",
                                    "DES3": "TI", "PO": "1"}),
            _entry(11, (10.0, 0.0), {"DES1": "2T18", "DES2": "L=300",
                                     "DES3": "TI", "PO": "2"}),
        ])
        by_pos = {rd.pos: rd for rd in ex.rebars}
        assert by_pos["1"].leader_id == 2
        assert by_pos["2"].leader_id == 1

        ex.match_geometry()
        assert by_pos["1"].geom_length_cm == pytest.approx(200.0)
        assert by_pos["2"].geom_length_cm == pytest.approx(300.0)
        assert ex.warning_rows() == []

    def test_warning_counts_split(self):
        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0))]
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 20.0, 0.0), (900.0, 20.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]
        ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS)])
        ex.match_geometry()

        assert ex.warning_counts() == (1, 0)

    def test_excel_export_has_leader_check_sheet(self, tmp_path):
        """Regression: warning_rows() yields 3-tuples, so every consumer must unpack 3."""
        from openpyxl import load_workbook

        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0))]
        ex.leader_layer_of = {1: "LEADER"}
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 20.0, 0.0), (400.0, 20.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
            (_FakeLine(101, (50.0, 20.0, 0.0), (900.0, 20.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]
        ex.parse_blocks([
            _entry(10, (0.0, 0.0), BAR_ATTRS),
            # no leader in reach; only the 850 cm bar is close -> red mismatch
            _entry(11, (600.0, 0.0), {"DES1": "3T20(T)", "DES2": "L=400",
                                      "DES3": "TI", "PO": "3"}),
        ])
        ex.match_geometry()

        out = ex.export_excel(tmp_path / "listofer.xlsx", "detailed")

        wb = load_workbook(out)
        assert "LeaderCheck" in wb.sheetnames
        assert "Warnings" in wb.sheetnames

        lead = [[c.value for c in r] for r in wb["LeaderCheck"].iter_rows(min_row=2)]
        assert len(lead) == 1, lead                       # only POS 5 has a leader
        assert lead[0][1] == 5
        assert lead[0][3] == "LEADER"                     # leader type
        assert lead[0][4] == "LEADER"                     # leader layer
        assert lead[0][11] == 400                         # drawn length
        assert lead[0][12] == "OK"

        warn = [[c.value for c in r] for r in wb["Warnings"].iter_rows(min_row=2)]
        assert len(warn) == 1, warn
        assert warn[0][1] == "ERROR"                      # severity
        assert warn[0][2] == 3                            # POS
        assert "L=400 but drawn rebar = 850 cm" in warn[0][7]

    def test_clear_warning_layer_removes_only_that_layer(self):
        """Regression: user notebooks call clear_warning_layer() before redrawing."""
        doc = _FakeDoc()
        ex = LongitudinalRebarExtractor(doc=doc)
        ex.unit, ex.drawing_scale = "cm", 1.0
        doc.ModelSpace.add("ListoferWarnings")
        doc.ModelSpace.add("ListoferWarnings")
        doc.ModelSpace.add("ListoferWarnings")
        doc.ModelSpace.add("0")

        removed = ex.clear_warning_layer()

        assert removed == 3
        assert doc.ModelSpace.Count == 1
        assert doc.ModelSpace.Item(0).Layer == "0"

    def test_clear_warning_layer_accepts_custom_layer(self):
        doc = _FakeDoc()
        ex = LongitudinalRebarExtractor(doc=doc)
        doc.ModelSpace.add("ListoferWarnings")
        doc.ModelSpace.add("MyWarnings")

        assert ex.clear_warning_layer(layer="MyWarnings") == 1
        assert doc.ModelSpace.Count == 1
        assert doc.ModelSpace.Item(0).Layer == "ListoferWarnings"

    def test_clear_warning_layer_on_empty_drawing(self):
        doc = _FakeDoc()
        ex = LongitudinalRebarExtractor(doc=doc)

        assert ex.clear_warning_layer() == 0


class TestExcelFormulas:
    """The weight cells must be live formulas, not baked-in numbers."""

    def _export(self, tmp_path):
        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0))]
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 20.0, 0.0), (400.0, 20.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]
        ex.parse_blocks([
            _entry(10, (0.0, 0.0), {"DES1": "2T25(T)", "DES2": "L=400",
                                    "DES3": "TI", "PO": "1"}),
            _entry(11, (200.0, 0.0), {"DES1": "9T25(T)", "DES2": "L=400",
                                      "DES3": "TI", "PO": "2"}),
            _entry(12, (400.0, 0.0), {"DES1": "5T20(T)", "DES2": "L=400",
                                      "DES3": "TI", "PO": "3"}),
        ])
        ex.match_geometry()
        return ex, ex.export_excel(tmp_path / "formulas.xlsx", "detailed")

    def test_row_weight_is_a_formula(self, tmp_path):
        from openpyxl import load_workbook

        ex, out = self._export(tmp_path)
        ws = load_workbook(out)["detailed"]

        # headers: A..H fixed, then one column per diameter (T20=I, T25=J)
        assert [c.value for c in ws[1]][4:8] == ["Cnt", "Len", "Bend", "UnitW"]

        assert ws["J2"].value == "=E2*F2*H2/100"      # 2T25
        assert ws["J3"].value == "=E3*F3*H3/100"      # 9T25
        assert ws["I4"].value == "=E4*F4*H4/100"      # 5T20
        assert ws["I2"].value is None, "T20 cell must stay empty for a T25 row"
        assert ws["J4"].value is None

    def test_formula_matches_the_python_weight(self, tmp_path):
        from openpyxl import load_workbook

        ex, out = self._export(tmp_path)
        ws = load_workbook(out)["detailed"]

        # evaluate =E*F*H/100 by hand and compare with weight_kg()
        for row, rebar in zip((2, 3, 4), ex.rebars):
            cnt = ws[f"E{row}"].value
            length = ws[f"F{row}"].value
            unit_w = ws[f"H{row}"].value
            assert round(cnt * length * unit_w / 100, 2) == pytest.approx(
                rebar.weight_kg(), abs=0.01)

    def test_totals_and_percentage_are_formulas(self, tmp_path):
        from openpyxl import load_workbook

        _ex, out = self._export(tmp_path)
        ws = load_workbook(out)["detailed"]

        # rows 2..4 are data; 5 TOTAL LENGTH, 6 TOTAL WEIGHT,
        # 7 PERCENTAGE, 8 GRAND TOTAL
        assert ws["A5"].value == "TOTAL LENGTH (m)"
        assert ws["I6"].value == "=SUM(I2:I4)"
        assert ws["J6"].value == "=SUM(J2:J4)"
        assert ws["I7"].value == "=IFERROR(I6/$I8,0)"
        assert ws["J7"].value == "=IFERROR(J6/$I8,0)"
        assert ws["I8"].value == "=SUM(I6:J6)"

    def test_workbook_recalculates_on_open(self, tmp_path):
        from openpyxl import load_workbook

        _ex, out = self._export(tmp_path)
        assert load_workbook(out).calculation.fullCalcOnLoad is True


class TestWarningSeverity:
    def test_count_mismatch_is_red(self):
        """DES1 says 5 bars but N says 4: a real contradiction, not a note."""
        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0))]
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 20.0, 0.0), (400.0, 20.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        rd = ex.parse_blocks([
            _entry(10, (0.0, 0.0), {"DES1": "5T20(T)", "DES2": "L=400",
                                    "DES3": "TI", "N": "4", "PO": "1"}),
        ])[0]

        assert rd.count == 4, "N wins over the DES1 prefix"
        rows = ex.warning_rows()
        assert len(rows) == 1
        _rd, msg, colour = rows[0]
        assert colour == 1, f"count mismatch must be red, got {colour}"
        assert "count mismatch (DES1=5 vs n=4); used n" in msg

    def test_non_parallel_is_suppressed_when_leader_matches(self):
        """With a leader the arrow tip decides, so rotation is irrelevant."""
        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0))]
        # vertical bar (90 deg to the horizontal block text), length matches L=
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 20.0, 0.0), (0.0, 420.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        rd = ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS, rot=0.0)])[0]
        ex.match_geometry()

        assert rd.geom_length_cm == pytest.approx(400.0)
        assert not any("not parallel" in m for m in rd.info_warnings), rd.info_warnings
        assert ex.warning_rows() == [], ex.warning_rows()

    def test_non_parallel_still_reported_on_block_fallback(self):
        """Without a leader the rotation check is the only orientation clue."""
        ex = _extractor()
        ex.leaders = []
        ex.curve_refs = [
            (_FakeLine(100, (0.0, 0.2, 0.0), (0.0, 400.2, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        rd = ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS, rot=0.0)])[0]
        ex.match_geometry()

        assert rd.geom_length_cm == pytest.approx(400.0)
        assert any("not parallel" in m for m in rd.info_warnings), rd.info_warnings

        rows = ex.warning_rows()
        assert len(rows) == 1
        assert rows[0][2] == 2, "still only an advisory note"

    def test_non_parallel_reported_when_arrow_search_falls_back(self):
        """Leader exists but the arrow found nothing -> the note is meaningful."""
        ex = _extractor()
        ex.leaders = [_LeaderInfo(obj_id=1, start_pt=(0.0, 20.0, 0.0),
                                  end_pt=(0.0, 0.4, 0.0))]
        # nothing near the arrow tip; a vertical bar sits near the block instead
        ex.curve_refs = [
            (_FakeLine(100, (25.0, 0.0, 0.0), (25.0, 400.0, 0.0), "REBAR"),
             "AcDbLine", "REBAR"),
        ]

        rd = ex.parse_blocks([_entry(10, (0.0, 0.0), BAR_ATTRS, rot=0.0)])[0]
        ex.match_geometry()

        assert rd.leader_id == 1
        assert rd.geom_length_cm == pytest.approx(400.0)
        assert any("no rebar within" in m for m in rd.info_warnings)
        assert any("not parallel" in m for m in rd.info_warnings)


"""The interactive POS listofer prompt order.

The user picks the blocks and the insertion point before the (potentially
long) ModelSpace scan/check starts, and the table is drawn after the
calculations finish.
"""

from __future__ import annotations

from types import SimpleNamespace

from civiltools.building import column_rebar_listofer, rebar_drawing_checker
from civiltools.building.listofer_summary import PosItem


def test_column_listofer_asks_first_and_draws_after_calculations(monkeypatch):
    events: list[str] = []

    class FakeExtractor:
        def __init__(self, **kwargs):
            self.columns = []
            self.rebars = []

        def select_blocks_on_screen(self):
            events.append("select")
            return None

        def ask_insertion_point(self):
            events.append("point")
            return (10.0, 20.0)

        def scan_document(self):
            events.append("scan")

        def build_entries(self):
            events.append("build")
            return []

        def prepare(self, entries):
            events.append("prepare")
            self.rebars = [SimpleNamespace(
                pos="1", count=2, diameter=12, length=100.0,
                des1="T12@12", des3="TO50,50", block_id=1,
                block_xy=(1.0, 2.0))]

        def export_excel(self, path):
            events.append("excel")
            return "xlsx"

        def export_dxf(self, path, open_file=False):
            events.append("dxf")
            return "dxf"

        def warning_counts(self):
            return 0, 0

        def grouped_rows(self):
            return []

        def report_text(self):
            return ""

        def draw_pos_summary(self, rows, point, scale=1.0):
            events.append("draw")

    monkeypatch.setattr(column_rebar_listofer, "ColumnRebarExtractor", FakeExtractor)
    result = column_rebar_listofer.run(verbose=False, draw_in_file=True)

    assert events == [
        "select", "point", "scan", "build", "prepare", "excel", "dxf", "draw",
    ]
    assert result["pos_point"] == (10.0, 20.0)
    assert len(result["pos_rows"]) == 1


def test_drawing_checker_asks_first_and_draws_after_checks(monkeypatch):
    events: list[str] = []

    class FakeChecker:
        factor = 1.0

        def __init__(self, **kwargs):
            pass

        def select_blocks_on_screen(self):
            events.append("select")
            return None

        def ask_insertion_point(self):
            events.append("point")
            return (5.0, 6.0)

        def wait_for_document(self):
            events.append("wait")
            return True

        def scan_document(self):
            events.append("scan")

        def check(self):
            events.append("check")
            return []

        def u_rows(self):
            events.append("u_rows")
            return []

        def to_rows(self):
            events.append("to_rows")
            return []

        def report_text(self):
            return ""

        def draw_issue_circles(self, verbose=True):
            events.append("circles")
            return 0

        def pos_summary_items(self, rows, to_rows, selected):
            events.append("items")
            return [PosItem(pos="1", count=2, diameter=12, length_cm=100.0,
                            shape="TI", block_id=1, block_xy=(1.0, 2.0))]

        def draw_pos_summary(self, rows, point, scale=1.0):
            events.append("draw")

    monkeypatch.setattr(
        rebar_drawing_checker, "RebarDrawingChecker", FakeChecker)
    result = rebar_drawing_checker.run(verbose=False, draw_in_file=True)

    assert events == [
        "select", "point", "wait", "scan", "check", "u_rows", "to_rows",
        "circles", "items", "draw",
    ]
    assert result["pos_point"] == (5.0, 6.0)
    assert len(result["pos_rows"]) == 1


def test_column_listofer_skips_drawing_and_point_by_default(monkeypatch):
    events: list[str] = []

    class FakeExtractor:
        def __init__(self, **kwargs):
            self.columns = []
            self.rebars = []

        def select_blocks_on_screen(self):
            events.append("select")
            return None

        def ask_insertion_point(self):
            events.append("point")
            return (10.0, 20.0)

        def scan_document(self):
            events.append("scan")

        def build_entries(self):
            return []

        def prepare(self, entries):
            self.rebars = [SimpleNamespace(
                pos="1", count=2, diameter=12, length=100.0,
                des1="T12@12", des3="TO50,50", block_id=1,
                block_xy=(1.0, 2.0))]

        def export_excel(self, path):
            return "xlsx"

        def export_dxf(self, path, open_file=False):
            return "dxf"

        def warning_counts(self):
            return 0, 0

        def grouped_rows(self):
            return []

        def report_text(self):
            return ""

        def draw_pos_summary(self, rows, point, scale=1.0):
            events.append("draw")

    monkeypatch.setattr(column_rebar_listofer, "ColumnRebarExtractor", FakeExtractor)
    result = column_rebar_listofer.run(verbose=False)

    assert events == ["select", "scan"]
    assert result["pos_point"] is None
    assert len(result["pos_rows"]) == 1


def test_drawing_checker_skips_drawing_and_point_by_default(monkeypatch):
    events: list[str] = []

    class FakeChecker:
        factor = 1.0

        def __init__(self, **kwargs):
            pass

        def select_blocks_on_screen(self):
            events.append("select")
            return None

        def ask_insertion_point(self):
            events.append("point")
            return (5.0, 6.0)

        def wait_for_document(self):
            return True

        def scan_document(self):
            pass

        def check(self):
            return []

        def u_rows(self):
            return []

        def to_rows(self):
            return []

        def report_text(self):
            return ""

        def draw_issue_circles(self, verbose=True):
            return 0

        def pos_summary_items(self, rows, to_rows, selected):
            return [PosItem(pos="1", count=2, diameter=12, length_cm=100.0,
                            shape="TI", block_id=1, block_xy=(1.0, 2.0))]

        def draw_pos_summary(self, rows, point, scale=1.0):
            events.append("draw")

    monkeypatch.setattr(
        rebar_drawing_checker, "RebarDrawingChecker", FakeChecker)
    result = rebar_drawing_checker.run(verbose=False)

    assert events == ["select"]
    assert result["pos_point"] is None
    assert len(result["pos_rows"]) == 1

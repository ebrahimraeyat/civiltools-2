"""Tests for the DWG-to-PDF engine.

Ported from civilTools/functions/dwg_to_pdf.py. The AutoCAD side is faked;
everything that decides order, command text or file handling is real.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from civiltools.dxf.autocad_plot import (
    DEFAULT_CONFIG,
    DEFAULT_PAPER,
    DEFAULT_STYLE,
    AutocadPlotter,
    PlotError,
    merge_pdfs,
    merged_pdf_name,
    numbered_pdf_paths,
    plot_command,
    plot_command_lines,
    sort_blocks_by_position,
    wait_for_pdf,
)

# ── ordering ───────────────────────────────────────────────────────────
# Two columns of two sheets. x grows to the right, y grows upwards.
BOXES = {
    "left_bottom": (0.0, 0.0, 10.0, 10.0),
    "left_top": (0.0, 100.0, 10.0, 110.0),
    "right_bottom": (500.0, 0.0, 510.0, 10.0),
    "right_top": (500.0, 100.0, 510.0, 110.0),
}


def test_vertical_preference_walks_columns_right_to_left_for_left():
    """The original's convention: "left" starts from the right-hand column."""
    order = sort_blocks_by_position(BOXES, "left", "up", "vertical")
    assert order == ["right_bottom", "right_top", "left_bottom", "left_top"]


def test_vertical_preference_left_to_right_when_horizontal_is_right():
    order = sort_blocks_by_position(BOXES, "right", "up", "vertical")
    assert order == ["left_bottom", "left_top", "right_bottom", "right_top"]


def test_horizontal_preference_groups_rows_and_walks_left():
    order = sort_blocks_by_position(BOXES, "left", "up", "horizontal")
    assert order == ["right_bottom", "left_bottom", "right_top", "left_top"]


def test_vertical_down_walks_each_column_from_the_top():
    order = sort_blocks_by_position(BOXES, "left", "down", "vertical")
    assert order == ["right_top", "right_bottom", "left_top", "left_bottom"]


def test_no_blocks_returns_an_empty_list():
    """The original raised UnboundLocalError here."""
    assert sort_blocks_by_position({}) == []


# ── command construction ───────────────────────────────────────────────
def test_plot_command_asks_for_a_window_plot_of_the_block():
    lines = plot_command_lines((1.0, 2.0), (3.0, 4.0), Path("C:/out/1.pdf"))

    assert lines[0] == "-plot"
    assert lines[1] == "Y"          # the command-line variant
    assert lines[2] == "Model"
    assert lines[3] == DEFAULT_CONFIG
    assert lines[4] == DEFAULT_PAPER
    assert lines[5] == "Millimeters"
    assert lines[6] == "LANDSCAPE"
    # The window corners are the block's bounding box.
    assert lines[8:11] == ["Window", "1.0,2.0", "3.0,4.0"]
    assert lines[11] == "Fit"
    assert lines[12] == "Center"
    assert lines[14] == DEFAULT_STYLE
    assert lines[18] == "Y" and lines[19] == "Y"   # overwrite, proceed


def test_plot_command_quotes_the_path_and_uses_forward_slashes():
    lines = plot_command_lines(
        (0, 0), (1, 1), Path(r"C:\my drawings\1.pdf")
    )
    assert lines[17] == '"C:/my drawings/1.pdf"'


def test_plot_command_ends_with_a_newline():
    """SendCommand needs a terminating newline to execute the last answer."""
    assert plot_command(
        min_point=(0, 0), max_point=(1, 1), pdf_path="x.pdf"
    ).endswith("\n")


def test_portrait_orientation_is_upper_cased():
    lines = plot_command_lines((0, 0), (1, 1), "x.pdf", orientation="Portrait")
    assert lines[6] == "PORTRAIT"


# ── files ──────────────────────────────────────────────────────────────
def test_numbered_paths_start_at_one():
    assert [p.name for p in numbered_pdf_paths("C:/out", 3)] == ["1.pdf", "2.pdf", "3.pdf"]


def test_merged_name_comes_from_the_drawing():
    assert merged_pdf_name(r"C:\dwg\plan.dwg", "C:/tmp") == Path(r"C:\dwg\plan.pdf")


def test_merged_name_falls_back_to_a_temp_folder():
    assert merged_pdf_name(None, "C:/tmp").name == "civiltools_plot_to_dwg.pdf"


def _blank_pdf(path: Path, pages: int = 1) -> None:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=100, height=100)
    with open(path, "wb") as stream:
        writer.write(stream)


def test_merge_pdfs_keeps_the_page_order_and_count(tmp_path):
    first, second = tmp_path / "1.pdf", tmp_path / "2.pdf"
    _blank_pdf(first, 1)
    _blank_pdf(second, 2)

    out = tmp_path / "all.pdf"
    assert merge_pdfs([first, second], out) == 3

    from pypdf import PdfReader

    assert len(PdfReader(str(out)).pages) == 3


def test_wait_for_pdf_reports_a_missing_file(tmp_path):
    assert wait_for_pdf(tmp_path / "nope.pdf", timeout=0.05, poll=0.01) is False


def test_wait_for_pdf_accepts_a_written_file(tmp_path):
    target = tmp_path / "1.pdf"
    _blank_pdf(target)
    assert wait_for_pdf(target, timeout=1.0) is True


def test_wait_for_pdf_ignores_an_empty_file(tmp_path):
    target = tmp_path / "1.pdf"
    target.write_bytes(b"")
    assert wait_for_pdf(target, timeout=0.05, poll=0.01) is False


def test_wait_for_pdf_ignores_a_truncated_pdf(tmp_path):
    target = tmp_path / "1.pdf"
    target.write_bytes(b"%PDF-1.4\nnot really a pdf")
    assert wait_for_pdf(target, timeout=0.05, poll=0.01) is False


# ── the AutoCAD run, against a fake document ───────────────────────────
class _Block:
    def __init__(self, box, name="TITLE", attributes=None):
        self._box = box
        self.Name = name
        self.HasAttributes = attributes is not None
        self._attributes = attributes or []

    def GetBoundingBox(self):
        return (self._box[:2], self._box[2:])

    def GetAttributes(self):
        return self._attributes


class _Attribute:
    def __init__(self, tag, text=""):
        self.TagString = tag
        self.TextString = text
        self.updated = 0

    def Update(self):
        self.updated += 1


class _Doc:
    def __init__(self, folder: Path, blocks: dict, full_name: str | None = None):
        self.Path = str(folder)
        self.Name = "plan.dwg"
        self.FullName = full_name or str(folder / "plan.dwg")
        self._blocks = blocks
        self.commands = []
        self.variables = {"FILEDIA": 1}
        self.failed = set()

    def GetVariable(self, name):
        return self.variables[name]

    def SetVariable(self, name, value):
        self.variables[name] = value

    def ObjectIdToObject(self, block_id):
        return self._blocks[block_id]

    def SendCommand(self, command):
        self.commands.append(command)
        if command.startswith("-plot"):
            pdf_path = Path(command.splitlines()[17].strip('"'))
            if pdf_path.stem in self.failed:
                return
            _blank_pdf(pdf_path)


class _Acad:
    def __init__(self, doc):
        self.ActiveDocument = doc
        self.Documents = [doc]


def _plotter(tmp_path, blocks, failed=()):
    doc = _Doc(tmp_path, blocks)
    doc.failed = set(failed)
    return AutocadPlotter(acad=_Acad(doc)), doc


def test_export_plots_every_block_in_reading_order_and_merges(tmp_path):
    blocks = {
        "b1": _Block((0.0, 0.0, 10.0, 10.0)),
        "b2": _Block((0.0, 100.0, 10.0, 110.0)),
    }
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b2", "b1"]

    output = plotter.export(remove_pdfs=True)

    assert output == tmp_path / "plan.pdf"
    assert len(doc.commands) == 2
    # The original's order: the lower sheet first, then the one above it.
    assert "0.0,0.0" in doc.commands[0]
    assert "0.0,100.0" in doc.commands[1]
    from pypdf import PdfReader

    assert len(PdfReader(str(output)).pages) == 2
    # Temporary pages are cleaned up and FILEDIA is restored.
    assert not (tmp_path / "1.pdf").exists()
    assert doc.variables["FILEDIA"] == 1


def test_export_keeps_the_pages_when_asked(tmp_path):
    plotter, _doc = _plotter(tmp_path, {"b1": _Block((0.0, 0.0, 1.0, 1.0))})
    plotter.block_ids = ["b1"]

    plotter.export(remove_pdfs=False)

    assert (tmp_path / "1.pdf").exists()


def test_a_failed_sheet_raises_instead_of_merging_a_gap(tmp_path):
    """The original swallowed the error and merged whatever pages existed."""
    blocks = {
        "b1": _Block((0.0, 0.0, 1.0, 1.0)),
        "b2": _Block((0.0, 100.0, 1.0, 101.0)),
    }
    plotter, doc = _plotter(tmp_path, blocks, failed={"2"})
    plotter.block_ids = ["b1", "b2"]

    with pytest.raises(PlotError, match="did not write"):
        plotter.export()

    assert not (tmp_path / "plan.pdf").exists()
    assert doc.variables["FILEDIA"] == 1


def test_export_without_blocks_returns_none(tmp_path):
    plotter, doc = _plotter(tmp_path, {})
    plotter.block_ids = []

    assert plotter.export() is None
    assert doc.commands == []


def test_number_blocks_writes_one_based_sheet_numbers(tmp_path):
    first = _Attribute("SHEET_NO")
    second = _Attribute("SHEET_NO")
    blocks = {
        "b1": _Block((0.0, 0.0, 1.0, 1.0), attributes=[first]),
        "b2": _Block((0.0, 100.0, 1.0, 101.0), attributes=[second]),
    }
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1", "b2"]

    assert plotter.number_blocks() == 2
    assert first.TextString == "1"      # the lower sheet is sheet 1
    assert second.TextString == "2"
    assert first.updated == 1


def test_number_blocks_refuses_a_block_without_the_attribute(tmp_path):
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0), attributes=[_Attribute("OTHER")])}
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    with pytest.raises(PlotError, match="SHEET_NO"):
        plotter.number_blocks()

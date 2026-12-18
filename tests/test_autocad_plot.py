"""Tests for the DWG-to-PDF engine.

Ported from civilTools/functions/dwg_to_pdf.py. The AutoCAD side is faked;
everything that decides order, command text or file handling is real.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from civiltools.dxf.autocad_plot import (
    _CENSUS_LISP,
    DEFAULT_CONFIG,
    DEFAULT_PAPER,
    DEFAULT_STYLE,
    AutocadPlotter,
    BlockCensus,
    PlotError,
    closest_paper,
    column_tolerance,
    default_block_name,
    find_media,
    insert_token,
    looks_rtl,
    media_key,
    merge_pdfs,
    merged_pdf_name,
    numbered_pdf_paths,
    parse_media_size,
    plot_command,
    plot_command_lines,
    read_census,
    remove_token,
    render_sheet_label,
    sheet_label,
    sort_blocks_by_position,
    token_span,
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


def test_horizontal_preference_walks_left_to_right_when_horizontal_is_right():
    order = sort_blocks_by_position(BOXES, "right", "up", "horizontal")
    assert order == ["left_bottom", "right_bottom", "left_top", "right_top"]


def test_vertical_down_walks_each_column_from_the_top():
    order = sort_blocks_by_position(BOXES, "left", "down", "vertical")
    assert order == ["right_top", "right_bottom", "left_top", "left_bottom"]


def test_no_blocks_returns_an_empty_list():
    """The original raised UnboundLocalError here."""
    assert sort_blocks_by_position({}) == []


# ── column grouping ────────────────────────────────────────────────────
def test_column_tolerance_is_half_the_median_sheet_width():
    boxes = {
        "a": (0.0, 0.0, 10.0, 10.0),
        "b": (0.0, 50.0, 20.0, 60.0),
        "c": (0.0, 100.0, 30.0, 110.0),
    }
    assert column_tolerance(boxes) == 10.0


def test_column_tolerance_of_nothing_is_zero():
    assert column_tolerance({}) == 0.0


def test_sheets_that_almost_line_up_share_a_column():
    """The original's int() split these into two columns; a tolerance does not."""
    boxes = {
        "low": (0.0, 0.0, 10.0, 10.0),
        "high": (0.9, 100.0, 10.9, 110.0),
        "far": (500.0, 0.0, 510.0, 10.0),
    }
    order = sort_blocks_by_position(boxes, "right", "up", "vertical")
    assert order == ["low", "high", "far"]


def test_an_explicit_tolerance_overrides_the_measured_one():
    boxes = {
        "a": (0.0, 0.0, 10.0, 10.0),
        "c": (0.0, 50.0, 10.0, 60.0),
        "b": (6.0, 100.0, 16.0, 110.0),
    }
    # Measured tolerance is 5, so b falls into its own column and comes first
    # for a "left" walk (the original's columns run right to left).
    assert sort_blocks_by_position(boxes, "left", "up", "vertical") == ["b", "a", "c"]
    # A wide tolerance keeps all three in one column, ordered by y.
    assert sort_blocks_by_position(boxes, "left", "up", "vertical", tolerance=100) == [
        "a",
        "c",
        "b",
    ]


# ── sheet labels ───────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("number", "total", "expected"),
    [
        (5, 9, "5"),
        (8, 40, "08"),
        (8, 400, "008"),
        (12, 99, "12"),
        (99, 99, "99"),
        (100, 100, "100"),
    ],
)
def test_sheet_labels_are_padded_to_the_sheet_count(number, total, expected):
    assert sheet_label(number, total) == expected


@pytest.mark.parametrize(
    ("number", "total", "expected"),
    [
        (12, 99, "21"),
        (8, 40, "80"),
        (123, 400, "321"),
        (5, 9, "5"),
    ],
)
def test_rtl_labels_are_reversed(number, total, expected):
    assert sheet_label(number, total, reverse=True) == expected


@pytest.mark.parametrize(
    ("font", "expected"),
    [
        ("b nazanin.ttf", True),
        ("IRANSans.ttf", True),
        ("naskhd.shx", True),
        ("NASKHD.SHX", True),
        ("zibas.shx", True),
        ("tahrir2.shx", True),
        ("sade6.shx", True),
        ("arial.ttf", False),
        ("simplex.shx", False),
        ("romans.shx", False),
        ("", False),
    ],
)
def test_looks_rtl(font, expected):
    assert looks_rtl(font) is expected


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
    def __init__(
        self,
        box,
        name="TITLE",
        attributes=None,
        insertion=None,
        rotation=0.0,
        x_scale=1.0,
        y_scale=1.0,
    ):
        self._box = box
        self.Name = name
        self.HasAttributes = attributes is not None
        self._attributes = attributes or []
        self.InsertionPoint = insertion or (box[0], box[1], 0.0)
        self.Rotation = rotation
        self.XScaleFactor = x_scale
        self.YScaleFactor = y_scale

    def GetBoundingBox(self):
        return (self._box[:2], self._box[2:])

    def GetAttributes(self):
        return self._attributes


class _Attribute:
    def __init__(self, tag, text=""):
        self.TagString = tag
        self.TextString = text
        self.StyleName = "Standard"
        self.InsertionPoint = (0.0, 0.0, 0.0)
        self.updated = 0

    def Update(self):
        self.updated += 1


class _AttributeDefinition:
    """An attribute definition inside ``doc.Blocks.Item(name)``."""

    EntityName = "AcDbAttributeDefinition"

    def __init__(self, tag, point):
        self.TagString = tag
        self.InsertionPoint = point


class _BlockDefinition:
    """``doc.Blocks.Item(name)``; records the attribute definitions added."""

    def __init__(self, doc, name):
        self._doc = doc
        self.Name = name

    @property
    def Count(self):
        return len(self._doc.attribute_definitions.get(self.Name, []))

    def Item(self, index):
        return self._doc.attribute_definitions[self.Name][index]

    def AddAttribute(self, height, mode, prompt, point, tag, value):
        self._doc.attribute_definitions.setdefault(self.Name, []).append(
            _AttributeDefinition(tag, point)
        )
        self._doc.definition_additions.append(
            {
                "block": self.Name,
                "tag": tag,
                "height": height,
                "point": point,
                "value": value,
            }
        )


class _Blocks:
    def __init__(self, doc):
        self._doc = doc

    def Item(self, name):
        return _BlockDefinition(self._doc, name)


class _Plot:
    """The ``doc.Plot`` object used by plot method 1."""

    def __init__(self, doc):
        self._doc = doc

    def PlotToFile(self, path):
        self._doc.api_calls.append(path)
        if self._doc.api_fails:
            raise RuntimeError("PlotToFile failed")
        _blank_pdf(Path(path))


class _Layout:
    def __init__(self):
        self.ConfigName = ""
        self.CanonicalMediaName = ""
        self.PaperUnits = 0
        self.UseStandardScale = True
        self.CenterPlot = False
        self.PlotRotation = 0
        self.StyleSheet = ""
        self.PlotType = 0
        self.StandardScale = 0
        self.window = None

    def SetCustomScale(self, numerator, denominator):
        self.scale = (numerator, denominator)

    def SetWindowToPlot(self, first, second):
        self.window = (first, second)

    def GetCanonicalMediaNames(self):
        return ["ISO full bleed A3 (420.00 x 297.00 MM)", "ISO A4 (210.00 x 297.00 MM)"]


class _TextStyles:
    def __init__(self, fonts, flags=None):
        self._fonts = fonts
        self._flags = flags or {}

    def Item(self, name):
        return _TextStyle(self._fonts.get(name, ""), self._flags.get(name, 0))


class _TextStyle:
    def __init__(self, font, flags=0):
        self.FontFile = font
        self.GenerationFlags = flags


class _Doc:
    def __init__(self, folder: Path, blocks: dict, full_name: str | None = None):
        self.Path = str(folder)
        self.Name = "plan.dwg"
        self.FullName = full_name or str(folder / "plan.dwg")
        self._blocks = blocks
        self.commands = []
        self.variables = {"FILEDIA": 1}
        self.failed = set()
        self.api_fails = False
        self.api_calls = []
        self.ActiveLayout = _Layout()
        self.Plot = _Plot(self)
        self.TextStyles = _TextStyles({})
        self.Blocks = _Blocks(self)
        #: Attribute definitions this fake was asked to add.
        self.definition_additions: list[dict] = []
        #: Per block name, the attribute definitions inside its definition.
        self.attribute_definitions: dict[str, list[_AttributeDefinition]] = {}
        #: Block names the LISP census should write back, one per line.
        self.census: list[str] | None = None
        #: Pretend AutoCAD died before finishing the census.
        self.omit_marker = False
        self.activated = 0

    def Activate(self):
        self.activated += 1

    def GetVariable(self, name):
        return self.variables[name]

    def SetVariable(self, name, value):
        self.variables[name] = value

    def ObjectIdToObject(self, block_id):
        return self._blocks[block_id]

    def _sync_attributes(self, block_name):
        """What ``ATTSYNC`` does: push the block definition to every insert."""
        for block in self._blocks.values():
            if block.Name != block_name:
                continue
            for attribute_definition in self.attribute_definitions.get(block_name, []):
                attribute = next(
                    (
                        a
                        for a in block._attributes
                        if a.TagString == attribute_definition.TagString
                    ),
                    None,
                )
                if attribute is None:
                    attribute = _Attribute(attribute_definition.TagString)
                    block._attributes.append(attribute)
                    block.HasAttributes = True
                raw = getattr(attribute_definition.InsertionPoint, "value", None)
                if raw is None:
                    raw = attribute_definition.InsertionPoint
                dx = float(raw[0]) * block.XScaleFactor
                dy = float(raw[1]) * block.YScaleFactor
                cos_r = math.cos(block.Rotation)
                sin_r = math.sin(block.Rotation)
                origin = block.InsertionPoint
                attribute.InsertionPoint = (
                    origin[0] + dx * cos_r - dy * sin_r,
                    origin[1] + dx * sin_r + dy * cos_r,
                    0.0,
                )

    def SendCommand(self, command):
        self.commands.append(command)
        if "ATTSYNC" in command:
            name = re.search(r'ATTSYNC" "_N" "([^"]*)"', command).group(1)
            self._sync_attributes(name)
            return
        if command.startswith("(progn"):
            if self.census is None:
                return  # AutoCAD never answered
            path = re.search(r'\(open "([^"]+)" "w"\) i 0', command).group(1)
            marker = re.search(r'\(open "([^"]+)" "w"\)\) \(princ', command).group(1)
            Path(path).write_text("\n".join(self.census) + "\n", encoding="mbcs")
            if not self.omit_marker:
                Path(marker).write_text("", encoding="mbcs")
            return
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
    plotter = AutocadPlotter(acad=_Acad(doc))
    # A real plot takes a moment; the fake writes instantly or not at all.
    plotter.plot_timeout = 0.2
    return plotter, doc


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
    """The original swallowed the error and merged whatever pages existed.

    Both plot methods fail for page 2 here, so the fallback cannot rescue it.
    """
    blocks = {
        "b1": _Block((0.0, 0.0, 1.0, 1.0)),
        "b2": _Block((0.0, 100.0, 1.0, 101.0)),
    }
    plotter, doc = _plotter(tmp_path, blocks, failed={"2"})
    plotter.block_ids = ["b1", "b2"]

    def plot_to_file(path):
        doc.api_calls.append(path)
        if Path(path).stem == "2":
            raise RuntimeError("PlotToFile failed")

        _blank_pdf(Path(path))

    doc.Plot.PlotToFile = plot_to_file

    with pytest.raises(PlotError, match="did not write"):
        plotter.export()

    assert not (tmp_path / "plan.pdf").exists()
    assert doc.variables["FILEDIA"] == 1


def test_export_without_blocks_returns_none(tmp_path):
    plotter, doc = _plotter(tmp_path, {})
    plotter.block_ids = []

    assert plotter.export() is None
    assert doc.commands == []


def test_export_reports_each_sheet_before_plotting_it(tmp_path):
    """The busy dialog shows which sheet is being produced right now."""
    blocks = {
        "b1": _Block((0.0, 0.0, 10.0, 10.0)),
        "b2": _Block((0.0, 100.0, 10.0, 110.0)),
    }
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1", "b2"]
    seen = []

    def progress(index, total):
        seen.append((index, total, len(doc.commands)))

    plotter.export(progress=progress)

    assert [(index, total) for index, total, _ in seen] == [(1, 2), (2, 2)]
    # Each report comes before that sheet's plot command is sent.
    assert [commands for _, _, commands in seen] == [0, 1]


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


def test_number_blocks_pads_to_the_digit_count_of_the_sheet_total(tmp_path):
    """Twelve sheets means every label is two digits, so sheet 8 is "08"."""
    attributes = {}
    blocks = {}
    for index in range(12):
        attribute = _Attribute("SHEET_NO")
        attributes[index] = attribute
        blocks[f"b{index}"] = _Block(
            (0.0, float(index) * 100, 10.0, float(index) * 100 + 10),
            attributes=[attribute],
        )
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = list(blocks)

    assert plotter.number_blocks() == 12
    assert attributes[0].TextString == "01"
    assert attributes[7].TextString == "08"
    assert attributes[11].TextString == "12"


def test_number_blocks_clears_a_previous_number(tmp_path):
    """Running the command twice must not leave the old value behind."""
    attribute = _Attribute("SHEET_NO", text="77")
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0), attributes=[attribute])}
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    plotter.number_blocks()

    assert attribute.TextString == "1"


def test_clear_numbers_blanks_the_selected_blocks(tmp_path):
    first = _Attribute("SHEET_NO", text="3")
    second = _Attribute("SHEET_NO", text="4")
    blocks = {
        "b1": _Block((0.0, 0.0, 1.0, 1.0), attributes=[first]),
        "b2": _Block((0.0, 100.0, 1.0, 101.0), attributes=[second]),
    }
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1", "b2"]

    assert plotter.clear_numbers() == 2
    assert first.TextString == ""
    assert second.TextString == ""


def test_number_blocks_reverses_digits_for_an_rtl_text_style(tmp_path):
    attribute = _Attribute("SHEET_NO")
    attribute.StyleName = "Farsi"
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0), attributes=[attribute])}
    plotter, doc = _plotter(tmp_path, blocks)
    doc.TextStyles = _TextStyles({"Farsi": "b nazanin.ttf"})
    plotter.block_ids = ["b1"]

    plotter.number_blocks()

    # One sheet, so one digit: reversing "1" changes nothing.
    assert attribute.TextString == "1"


def test_number_blocks_reverses_two_digits_for_an_rtl_text_style(tmp_path):
    attributes = []
    blocks = {}
    for index in range(12):
        attribute = _Attribute("SHEET_NO")
        attribute.StyleName = "Farsi"
        attributes.append(attribute)
        blocks[f"b{index}"] = _Block(
            (0.0, float(index) * 100, 10.0, float(index) * 100 + 10),
            attributes=[attribute],
        )
    plotter, doc = _plotter(tmp_path, blocks)
    doc.TextStyles = _TextStyles({"Farsi": "b nazanin.ttf"})
    plotter.block_ids = list(blocks)

    plotter.number_blocks()

    # Sheet 12 of 12 would render as "21" in the RTL font, so it is written "21".
    assert attributes[11].TextString == "21"
    assert attributes[0].TextString == "10"


def test_number_blocks_reverses_digits_for_the_persian_shx_title_style(tmp_path):
    """The real title block uses style sharifnaskhd with font naskhd.shx."""
    attributes = []
    blocks = {}
    for index in range(12):
        attribute = _Attribute("SHEET_NO")
        attribute.StyleName = "sharifnaskhd"
        attributes.append(attribute)
        blocks[f"b{index}"] = _Block(
            (0.0, float(index) * 100, 10.0, float(index) * 100 + 10),
            attributes=[attribute],
        )
    plotter, doc = _plotter(tmp_path, blocks)
    doc.TextStyles = _TextStyles({"sharifnaskhd": "naskhd.shx"})
    plotter.block_ids = list(blocks)

    plotter.number_blocks()

    assert attributes[11].TextString == "21"
    assert attributes[0].TextString == "10"


def test_number_blocks_reverses_digits_for_a_backwards_text_style(tmp_path):
    """acTextFlagBackward (2) makes AutoCAD draw the string reversed."""
    attributes = []
    blocks = {}
    for index in range(12):
        attribute = _Attribute("SHEET_NO")
        attribute.StyleName = "Backwards"
        attributes.append(attribute)
        blocks[f"b{index}"] = _Block(
            (0.0, float(index) * 100, 10.0, float(index) * 100 + 10),
            attributes=[attribute],
        )
    plotter, doc = _plotter(tmp_path, blocks)
    doc.TextStyles = _TextStyles(
        {"Backwards": "simplex.shx"}, flags={"Backwards": 2}
    )
    plotter.block_ids = list(blocks)

    plotter.number_blocks()

    assert attributes[11].TextString == "21"
    assert attributes[0].TextString == "10"


def test_number_blocks_can_be_forced_to_keep_ltr_digits(tmp_path):
    attribute = _Attribute("SHEET_NO")
    attribute.StyleName = "Farsi"
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0), attributes=[attribute])}
    plotter, doc = _plotter(tmp_path, blocks)
    doc.TextStyles = _TextStyles({"Farsi": "b nazanin.ttf"})
    plotter.block_ids = ["b1"]

    plotter.number_blocks(reverse_digits=False)

    assert attribute.TextString == "1"


def test_number_blocks_adds_the_attribute_when_it_is_missing(tmp_path):
    """The original created SHEET_NO in the block instead of giving up."""
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0), attributes=[_Attribute("OTHER")])}
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    plotter.number_blocks()

    assert doc.definition_additions[0]["block"] == "TITLE"
    assert doc.definition_additions[0]["tag"] == "SHEET_NO"
    assert any("ATTSYNC" in command for command in doc.commands)
    assert blocks["b1"]._attributes[-1].TagString == "SHEET_NO"
    assert blocks["b1"]._attributes[-1].TextString == "1"


def test_the_attribute_definition_is_added_once_per_block_name(tmp_path):
    """Every insert would otherwise add another definition to the same block."""
    blocks = {
        "b1": _Block((0.0, 0.0, 1.0, 1.0)),
        "b2": _Block((0.0, 100.0, 1.0, 101.0)),
    }
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1", "b2"]

    plotter.number_blocks()

    assert len(doc.definition_additions) == 1
    assert sum("ATTSYNC" in c for c in doc.commands) == 1
    # Each insert still gets its own number.
    assert blocks["b1"]._attributes[-1].TextString == "1"
    assert blocks["b2"]._attributes[-1].TextString == "2"


def test_a_new_attribute_takes_the_drawings_text_height(tmp_path):
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0))}
    plotter, doc = _plotter(tmp_path, blocks)
    doc.variables["TEXTSIZE"] = 3.5
    plotter.block_ids = ["b1"]

    plotter.number_blocks()

    assert doc.definition_additions[0]["height"] == 3.5


def test_comtypes_can_unpack_the_attribute_collection(tmp_path):
    """``GetAttributes()`` returns a SAFEARRAY of IDispatch.

    comtypes had no VT_DISPATCH entry in its type table, so unpacking the
    attribute collection raised KeyError: 9 inside comtypes. The dialog
    showed that as a bare "9" and no sheet was numbered at all.
    """
    from ctypes import POINTER

    import comtypes.automation as automation
    from comtypes.automation import IDispatch

    _plotter(tmp_path, {})

    assert automation._vartype_to_ctype[automation.VT_DISPATCH] is POINTER(IDispatch)


def test_the_new_attribute_point_is_a_double_safearray(tmp_path):
    """A tuple became an array of VARIANTs, which AutoCAD rejects."""
    from comtypes.automation import VT_ARRAY, VT_R8

    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0))}
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    plotter.number_blocks()

    point = doc.definition_additions[0]["point"]
    assert point.vt == VT_ARRAY | VT_R8
    assert point.value == (5.0, 5.0, 0.0)


def test_the_attribute_sync_passes_the_block_name_as_one_lisp_argument(tmp_path):
    """AutoLISP keeps a block name with a space in one piece.

    Sending ``_-ATTSYNC _N name`` as command text did not run at all, and
    an ATTSYNC command typed line by line split the name at its space.
    """
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0), name="TITLE A")}
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    plotter.number_blocks()

    sync = [c for c in doc.commands if "ATTSYNC" in c]
    assert len(sync) == 1
    assert '(command "_.ATTSYNC" "_N" "TITLE A")' in sync[0]
    assert blocks["b1"]._attributes[-1].TextString == "1"


# ── where the new attribute goes ───────────────────────────────────────
def test_a_picked_point_is_measured_from_the_block_base_point(tmp_path):
    blocks = {
        "b1": _Block((100.0, 200.0, 181.0, 255.0), insertion=(100.0, 200.0, 0.0))
    }
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    assert plotter.attribute_offset_at((112.5, 230.0)) == (12.5, 30.0)


def test_the_picked_point_undoes_the_block_rotation_and_scale(tmp_path):
    blocks = {
        "b1": _Block(
            (0.0, 0.0, 100.0, 100.0),
            insertion=(10.0, 20.0, 0.0),
            rotation=math.pi / 2,
            x_scale=2.0,
            y_scale=2.0,
        )
    }
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    # Block base at (10, 20), turned a quarter turn; WCS (10, 30) is the
    # local point (5, 0): (0, 10) unrotated, then divided by the scale.
    assert plotter.attribute_offset_at((10.0, 30.0)) == pytest.approx((5.0, 0.0))


def test_overlapping_boxes_pick_the_smallest_block(tmp_path):
    blocks = {
        "frame": _Block((0.0, 0.0, 1000.0, 800.0)),
        "sheet": _Block((100.0, 100.0, 200.0, 200.0)),
    }
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["frame", "sheet"]

    assert plotter.block_containing((150.0, 150.0)) == "sheet"


def test_a_point_outside_every_selected_block_has_no_offset(tmp_path):
    blocks = {"b1": _Block((0.0, 0.0, 10.0, 10.0))}
    plotter, _doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    assert plotter.block_containing((50.0, 50.0)) is None
    assert plotter.attribute_offset_at((50.0, 50.0)) is None


def test_pick_attribute_offset_asks_autocad_for_a_point(tmp_path):
    blocks = {
        "b1": _Block((100.0, 200.0, 181.0, 255.0), insertion=(100.0, 200.0, 0.0))
    }
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]
    asked = {}

    class _Utility:
        def Prompt(self, prompt):
            asked["prompt"] = prompt

        def GetPoint(self):
            return (110.0, 230.0, 0.0)

    doc.Utility = _Utility()

    assert plotter.pick_attribute_offset() == pytest.approx((10.0, 30.0))
    assert "Pick" in asked["prompt"]


def test_pick_attribute_offset_returns_none_when_cancelled(tmp_path):
    blocks = {"b1": _Block((0.0, 0.0, 10.0, 10.0))}
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    class _Utility:
        def Prompt(self, prompt):
            pass

        def GetPoint(self):
            raise RuntimeError("The user pressed Esc")

    doc.Utility = _Utility()

    assert plotter.pick_attribute_offset() is None


def test_pick_attribute_offset_rejects_a_point_outside_the_sheets(tmp_path):
    blocks = {"b1": _Block((0.0, 0.0, 10.0, 10.0))}
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    class _Utility:
        def Prompt(self, prompt):
            pass

        def GetPoint(self):
            return (500.0, 500.0, 0.0)

    doc.Utility = _Utility()

    with pytest.raises(PlotError, match="not inside"):
        plotter.pick_attribute_offset()


def test_number_blocks_places_a_new_attribute_at_the_given_offset(tmp_path):
    blocks = {"b1": _Block((0.0, 0.0, 1.0, 1.0))}
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1"]

    plotter.number_blocks(attribute_offset=(12.5, -4.0))

    point = doc.definition_additions[0]["point"]
    assert point.value == (12.5, -4.0, 0.0)


def test_an_explicit_offset_moves_an_existing_attribute_definition(tmp_path):
    attribute = _Attribute("SHEET_NO")
    attribute.InsertionPoint = (15.0, 25.0, 0.0)
    blocks = {
        "b1": _Block(
            (10.0, 20.0, 30.0, 40.0),
            attributes=[attribute],
            insertion=(10.0, 20.0, 0.0),
        )
    }
    plotter, doc = _plotter(tmp_path, blocks)
    doc.attribute_definitions["TITLE"] = [
        _AttributeDefinition("SHEET_NO", (5.0, 5.0, 0.0))
    ]
    plotter.block_ids = ["b1"]

    plotter.number_blocks(attribute_offset=(30.0, 40.0))

    assert doc.definition_additions == []
    definition = doc.attribute_definitions["TITLE"][0]
    assert tuple(definition.InsertionPoint.value) == pytest.approx((30.0, 40.0, 0.0))
    assert attribute.InsertionPoint == pytest.approx((40.0, 60.0, 0.0))
    assert attribute.TextString == "1"
    assert any("ATTSYNC" in command for command in doc.commands)


def test_without_an_explicit_offset_an_existing_attribute_keeps_its_place(tmp_path):
    attribute = _Attribute("SHEET_NO")
    attribute.InsertionPoint = (15.0, 25.0, 0.0)
    blocks = {
        "b1": _Block(
            (10.0, 20.0, 30.0, 40.0),
            attributes=[attribute],
            insertion=(10.0, 20.0, 0.0),
        )
    }
    plotter, doc = _plotter(tmp_path, blocks)
    doc.attribute_definitions["TITLE"] = [
        _AttributeDefinition("SHEET_NO", (5.0, 5.0, 0.0))
    ]
    plotter.block_ids = ["b1"]

    plotter.number_blocks()

    assert attribute.InsertionPoint == (15.0, 25.0, 0.0)
    assert not any("ATTSYNC" in command for command in doc.commands)


def test_an_explicit_offset_moves_a_shared_definition_once_for_all_sheets(tmp_path):
    first = _Attribute("SHEET_NO")
    second = _Attribute("SHEET_NO")
    blocks = {
        "b1": _Block(
            (0.0, 0.0, 10.0, 10.0),
            attributes=[first],
            insertion=(0.0, 0.0, 0.0),
        ),
        "b2": _Block(
            (0.0, 100.0, 10.0, 110.0),
            attributes=[second],
            insertion=(0.0, 100.0, 0.0),
        ),
    }
    plotter, doc = _plotter(tmp_path, blocks)
    doc.attribute_definitions["TITLE"] = [
        _AttributeDefinition("SHEET_NO", (5.0, 5.0, 0.0))
    ]
    plotter.block_ids = ["b1", "b2"]

    plotter.number_blocks(attribute_offset=(12.0, 8.0))

    assert sum("ATTSYNC" in command for command in doc.commands) == 1
    assert first.InsertionPoint == pytest.approx((12.0, 8.0, 0.0))
    assert second.InsertionPoint == pytest.approx((12.0, 108.0, 0.0))
    assert {first.TextString, second.TextString} == {"1", "2"}


# ── plot method fallback ───────────────────────────────────────────────
def test_a_block_falls_back_to_the_other_plot_method(tmp_path):
    """Method 2 writes nothing here, so method 1 must be tried."""
    plotter, doc = _plotter(tmp_path, {"b1": _Block((0.0, 0.0, 1.0, 1.0))})
    plotter.block_ids = ["b1"]
    doc.failed = {"1"}          # the -plot command never produces a page

    used = plotter.plot_block("b1", tmp_path / "1.pdf", way=2)

    assert used == 1
    assert doc.api_calls == [str(tmp_path / "1.pdf")]
    assert (tmp_path / "1.pdf").exists()


def test_the_fallback_can_be_turned_off(tmp_path):
    plotter, doc = _plotter(tmp_path, {"b1": _Block((0.0, 0.0, 1.0, 1.0))})
    doc.failed = {"1"}

    with pytest.raises(PlotError, match="method 2"):
        plotter.plot_block("b1", tmp_path / "1.pdf", way=2, fallback=False)
    assert doc.api_calls == []


# ── selection filter marshalling ───────────────────────────────────────
def test_the_filter_arrays_are_built_for_the_comtypes_connection():
    """A win32com VARIANT cannot be handed to a comtypes object.

    ``get_autocad_app`` connects through comtypes, so the filter arrays must
    come from comtypes too; mixing the two raised
    "Cannot put win32com.client.VARIANT ... in VARIANT" in the dialog.
    """
    from comtypes.automation import VT_I2, VT_VARIANT

    from civiltools.dxf import autocad_selection

    types = autocad_selection.int_array([2, 0])
    values = autocad_selection.variant_array(["KADR-A1", "INSERT"])

    assert types._vartype_ == VT_I2
    assert values._vartype_ == VT_VARIANT
    assert list(types.unpack()) == [2, 0]
    assert list(values.unpack()) == ["KADR-A1", "INSERT"]


def test_the_filter_values_stay_plain_strings():
    """comtypes wraps plain strings itself.

    Wrapping them by hand (``VARIANT(VT_BSTR, ...)``) produced empty variants;
    AutoCAD then matched nothing and reported no error at all.
    """
    from civiltools.dxf import autocad_selection

    values = autocad_selection.variant_array(["KADR-A1", "INSERT"])

    assert [type(value) for value in values.unpack()] == [str, str]


# ── block census ───────────────────────────────────────────────────────
def _census_file(tmp_path, rows):
    census = tmp_path / "census.txt"
    census.write_bytes("\n".join(rows).encode("mbcs") + b"\n")
    return census


def test_read_census_counts_identical_names(tmp_path):
    census = _census_file(
        tmp_path, ["TITLE|1|84.0|59.0", "TITLE|1|84.0|59.0", "REBAR|0|3.0|3.0"]
    )

    result = read_census(census)

    assert result["TITLE"].count == 2
    assert result["REBAR"].count == 1
    assert result["TITLE"].has_attributes
    assert not result["REBAR"].has_attributes


def test_read_census_reads_the_ansi_codepage_autocad_writes(tmp_path):
    # \xe9 is "é" in the ANSI codepage but not valid UTF-8, so decoding with
    # the wrong codec would mangle the name and the later filter would miss.
    census = _census_file(tmp_path, ["Caf\xe9|0|1.0|1.0", "Caf\xe9|0|1.0|1.0"])

    assert read_census(census)["Café"].count == 2


def test_read_census_takes_the_median_size(tmp_path):
    census = _census_file(
        tmp_path,
        ["T|0|10.0|10.0", "T|0|20.0|20.0", "T|0|90.0|90.0"],
    )

    assert read_census(census)["T"].width == 20.0


def test_read_census_skips_a_malformed_line(tmp_path):
    census = _census_file(tmp_path, ["T|0|10.0|10.0", "broken", "X|0|no|size"])

    assert list(read_census(census)) == ["T"]


def test_block_census_asks_autocad_for_the_census(tmp_path):
    """Counting over COM took minutes; the LISP answer is the fast path."""
    plotter, doc = _plotter(tmp_path, {})
    doc.census = ["TITLE|1|84.0|59.0", "TITLE|1|84.0|59.0", "REBAR|0|3.0|3.0"]

    census = plotter.block_census()

    assert census["TITLE"].count == 2
    assert census["REBAR"].count == 1
    # The LISP ran in the active document, and its scratch files are gone.
    assert doc.activated == 1
    assert doc.commands[0].startswith("(progn")
    paths = re.findall(r'\(open "([^"]+)" "w"\)', doc.commands[0])
    assert paths, "the census wrote nothing"
    assert not [path for path in paths if Path(path).exists()]


def test_block_census_returns_nothing_when_autocad_stays_silent(tmp_path):
    plotter, doc = _plotter(tmp_path, {})
    doc.census = None

    census = plotter.block_census(timeout=0.05, poll=0.005)

    assert census == {}


def test_a_worker_connection_is_a_plotter_of_its_own_on_that_thread(tmp_path, monkeypatch):
    """AutoCAD COM objects belong to the thread that made them.

    BusyDialog.run runs its work on a new thread, so the work cannot use the
    dialog's plotter there (RPC_E_WRONG_THREAD). It asks for a plotter whose
    connection is opened on the calling thread, with the same block ids.
    """
    import threading

    from civiltools.dxf import autocad_reader

    plotter, doc = _plotter(tmp_path, {})
    plotter.block_ids = [101, 102]
    acad = _Acad(doc)
    asked_on: list[threading.Thread] = []

    def fake_get_app():
        asked_on.append(threading.current_thread())
        return acad

    monkeypatch.setattr(autocad_reader, "get_autocad_app", fake_get_app)
    seen = {}

    def worker():
        with plotter.on_this_thread() as w:
            seen["plotter"] = w
            seen["ids"] = list(w.block_ids)
            seen["thread"] = threading.current_thread()
            seen["doc"] = w.doc

    t = threading.Thread(target=worker, name="busy-worker")
    t.start()
    t.join(10)

    assert seen["plotter"] is not plotter
    assert seen["ids"] == [101, 102]
    assert seen["thread"] is t
    assert seen["doc"] is doc
    assert asked_on == [t]


def test_the_census_lisp_survives_an_insert_it_cannot_read():
    """One bad insert used to kill the loop and return no blocks at all.

    A drawing here holds inserts whose ``entget`` is nil. The error aborted
    the ``repeat``, so the data file stayed half-written and the marker was
    never created — the reader then waited out its whole timeout for nothing.
    """
    lisp = _CENSUS_LISP.format(path="C:/t/c.txt", marker="C:/t/c.done")

    # The guard has to cover the whole per-insert body, not just the geometry.
    body = lisp[lisp.index("(vl-catch-all-apply"): lisp.index("(setq i (1+ i))")]
    assert "entget" in body
    assert "write-line" in body
    # An empty selection set is not a crash either.
    assert "(if ss" in lisp
    # The marker is written after the loop, so a finished census always reports.
    assert lisp.index("(setq i (1+ i))") < lisp.index('(open "C:/t/c.done"')


def test_block_names_by_frequency_puts_the_most_inserted_first(tmp_path):
    plotter, doc = _plotter(tmp_path, {})
    doc.census = [
        "sanjag|0|1.0|1.0",
        "rebar|0|1.0|1.0",
        "sanjag|0|1.0|1.0",
        "KADR-A1|1|84.0|59.0",
        "sanjag|0|1.0|1.0",
        "rebar|0|1.0|1.0",
    ]

    names = [info.name for info in plotter.block_names_by_frequency()]

    assert names == ["sanjag", "rebar", "KADR-A1"]


# ── which block is the title block ─────────────────────────────────────
def _info(name, count, attributes, width, height):
    return BlockCensus(
        name=name, count=count, has_attributes=attributes, width=width, height=height
    )


def test_the_default_block_is_the_largest_one():
    """Most-inserted ranks rebar symbols first; the title block is the biggest."""
    census = {
        "sanjag": _info("sanjag", 4185, False, 0.08, 0.08),
        "rebar-col": _info("rebar-col", 761, True, 3.0, 3.0),
        "POS": _info("POS", 218, True, 2.1, 0.4),
        "KADR-A1": _info("KADR-A1", 19, True, 84.0, 59.0),
    }

    assert default_block_name(census) == "KADR-A1"


def test_attributes_do_not_decide_the_default_block():
    """A big block without attributes beats a small attributed one."""
    census = {
        "POS": _info("POS", 218, True, 2.1, 0.4),
        "title-A2": _info("title-A2", 36, False, 81.75, 55.44),
    }

    assert default_block_name(census) == "title-A2"


def test_a_one_off_detail_does_not_beat_the_repeated_title_block():
    """A 320-wide detail strip is bigger than the A1 frame but placed once."""
    census = {
        "B Fon": _info("B Fon", 1, False, 320.17, 59.79),
        "KADR-A1": _info("KADR-A1", 19, False, 84.10, 59.40),
    }

    assert default_block_name(census) == "KADR-A1"


def test_when_nothing_repeats_the_largest_box_wins():
    census = {
        "small": _info("small", 1, False, 1.0, 1.0),
        "big": _info("big", 1, False, 90.0, 60.0),
    }

    assert default_block_name(census) == "big"


def test_anonymous_blocks_are_never_the_default():
    census = {"*U10056": _info("*U10056", 9, True, 320.0, 60.0)}

    assert default_block_name(census) is None


def test_no_blocks_means_no_default():
    assert default_block_name({}) is None


# ── closest paper size ─────────────────────────────────────────────────
_MEDIA = [
    "ISO_full_bleed_A5_(210.00_x_148.00_MM)",
    "ISO_full_bleed_A5_(148.00_x_210.00_MM)",
    "ISO_full_bleed_A4_(297.00_x_210.00_MM)",
    "ISO_full_bleed_A4_(210.00_x_297.00_MM)",
    "ISO_full_bleed_A3_(420.00_x_297.00_MM)",
    "ISO_full_bleed_A3_(297.00_x_420.00_MM)",
    "ISO_full_bleed_A2_(594.00_x_420.00_MM)",
    "ISO_full_bleed_A2_(420.00_x_594.00_MM)",
    "ISO_full_bleed_A1_(841.00_x_594.00_MM)",
    "ISO_full_bleed_A1_(594.00_x_841.00_MM)",
    "ISO_full_bleed_A0_(841.00_x_1189.00_MM)",
]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ISO_full_bleed_A3_(420.00_x_297.00_MM)", (420.0, 297.0)),
        ("ISO_full_bleed_A1_(594.00_x_841.00_MM)", (594.0, 841.0)),
        ("PostScript Custom Page Size", None),
        ("", None),
    ],
)
def test_parse_media_size_reads_the_millimetres(name, expected):
    assert parse_media_size(name) == expected


def test_closest_paper_matches_a_centimetre_drawing_to_a1():
    """KADR-A1 measures 84 x 59 in a drawing whose units are centimetres."""
    assert closest_paper(84.0, 59.0, _MEDIA) == "ISO_full_bleed_A1_(841.00_x_594.00_MM)"


def test_closest_paper_keeps_the_orientation_of_the_sheet():
    assert closest_paper(59.0, 84.0, _MEDIA) == "ISO_full_bleed_A1_(594.00_x_841.00_MM)"


def test_closest_paper_picks_the_smaller_paper_when_both_fit():
    """A0 also contains an A1 sheet; choosing it would waste half the paper."""
    assert closest_paper(84.0, 59.0, _MEDIA) != "ISO_full_bleed_A0_(841.00_x_1189.00_MM)"


def test_closest_paper_reads_a_millimetre_drawing():
    assert closest_paper(420.0, 297.0, _MEDIA) == "ISO_full_bleed_A3_(420.00_x_297.00_MM)"


def test_closest_paper_reads_a_metre_drawing():
    assert closest_paper(0.841, 0.594, _MEDIA) == "ISO_full_bleed_A1_(841.00_x_594.00_MM)"


def test_closest_paper_needs_a_size():
    assert closest_paper(0.0, 59.0, _MEDIA) is None


def test_closest_paper_without_sized_media_returns_none():
    assert closest_paper(84.0, 59.0, ["PostScript Custom Page Size"]) is None


def test_media_key_treats_underscores_as_spaces():
    """AutoCAD returns underscores where its dialog shows spaces."""
    assert media_key("ISO_full_bleed_A3_(420.00_x_297.00_MM)") == media_key(
        "ISO full bleed A3 (420.00 x 297.00 MM)"
    )


def test_find_media_matches_the_displayed_name():
    names = ["ISO_full_bleed_A3_(420.00_x_297.00_MM)", "ISO_full_bleed_A1_(841.00_x_594.00_MM)"]

    assert find_media(names, "ISO full bleed A1 (841.00 x 594.00 MM)") == (
        "ISO_full_bleed_A1_(841.00_x_594.00_MM)"
    )
    assert find_media(names, "ISO full bleed A0 (841.00 x 1189.00 MM)") is None


# ── sheet pattern ──────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("pattern", "number", "total", "expected"),
    [
        ("$NUMBER", 8, 40, "08"),
        ("S-$NUMBER/$TOTALPAGE", 3, 35, "S-03/35"),
        ("$TOTALPAGE", 3, 35, "35"),
        ("SHEET $NUMBER", 7, 9, "SHEET 7"),
        # A pattern without a token is written as typed on every sheet.
        ("TYP", 1, 3, "TYP"),
    ],
)
def test_render_sheet_label_fills_the_pattern(pattern, number, total, expected):
    assert render_sheet_label(pattern, number, total) == expected


def test_an_empty_pattern_numbers_the_sheets_as_before():
    assert render_sheet_label("", 8, 40) == sheet_label(8, 40)


def test_the_pattern_keeps_its_punctuation_when_digits_are_reversed():
    """Only the values reverse; the title block's own text does not."""
    assert render_sheet_label("S-$NUMBER/$TOTALPAGE", 12, 35, reverse=True) == "S-21/53"


def test_both_tokens_get_the_same_digit_count():
    assert render_sheet_label("$NUMBER/$TOTALPAGE", 8, 120) == "008/120"


def test_insert_token_puts_the_token_at_the_cursor():
    text, cursor = insert_token("S-/", 2, "$NUMBER")

    assert text == "S-$NUMBER/"
    assert cursor == len("S-$NUMBER")


def test_insert_token_clamps_a_cursor_past_the_end():
    assert insert_token("S-", 99, "$NUMBER")[0] == "S-$NUMBER"


def test_token_span_finds_the_token_under_the_cursor():
    text = "S-$NUMBER/$TOTALPAGE"

    assert token_span(text, 4) == (2, 9)
    assert token_span(text, 11) == (10, 20)


def test_token_span_accepts_a_cursor_just_past_the_token():
    """Right after Insert the caret sits at the end of what was inserted."""
    assert token_span("S-$NUMBER/", 9) == (2, 9)


def test_token_span_is_none_away_from_any_token():
    assert token_span("S-/", 2) is None


def test_remove_token_deletes_the_one_under_the_cursor():
    text, cursor = remove_token("S-$NUMBER/$TOTALPAGE", 4)

    assert text == "S-/$TOTALPAGE"
    assert cursor == 2


def test_remove_token_leaves_the_text_alone_away_from_a_token():
    assert remove_token("S-/", 2) == ("S-/", 2)


def test_number_blocks_writes_the_pattern(tmp_path):
    blocks = {
        "b1": _Block((0.0, 0.0, 10.0, 10.0), attributes=[_Attribute("SHEET_NO")]),
        "b2": _Block((0.0, 100.0, 10.0, 110.0), attributes=[_Attribute("SHEET_NO")]),
    }
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1", "b2"]

    plotter.number_blocks(pattern="S-$NUMBER/$TOTALPAGE")

    assert blocks["b1"]._attributes[0].TextString == "S-1/2"
    assert blocks["b2"]._attributes[0].TextString == "S-2/2"


# ── census temp files ──────────────────────────────────────────────────
def test_block_census_uses_a_fresh_file_each_time(tmp_path):
    """Reusing the name crashed with WinError 32 when AutoCAD still held it."""
    plotter, doc = _plotter(tmp_path, {})
    doc.census = ["T|0|1.0|1.0"]

    first = re.search(
        r'\(open "([^"]+)" "w"\) i 0', plotter.block_census() and doc.commands[0]
    ).group(1)
    plotter.block_census()
    second = re.search(
        r'\(open "([^"]+)" "w"\) i 0', doc.commands[1]
    ).group(1)

    assert first != second


def test_block_census_waits_for_the_marker_not_just_the_file(tmp_path):
    """The data file appears before AutoCAD has finished writing it."""
    plotter, doc = _plotter(tmp_path, {})
    doc.census = ["T|0|1.0|1.0"]
    doc.omit_marker = True

    assert plotter.block_census(timeout=0.05, poll=0.005) == {}


def test_block_census_survives_a_file_autocad_still_holds(tmp_path, monkeypatch):
    """A locked temp file must not fail the dialog; the number is still read."""
    from civiltools.dxf import autocad_plot as module

    def _locked(_path):
        raise PermissionError(32, "The process cannot access the file")

    plotter, doc = _plotter(tmp_path, {})
    doc.census = ["T|0|1.0|1.0"]
    monkeypatch.setattr(module, "_unlink_quietly", lambda path: None)
    monkeypatch.setattr(Path, "unlink", _locked, raising=False)

    assert plotter.block_census()["T"].count == 1


# ── busy AutoCAD retries ───────────────────────────────────────────────
class _BusyComError(Exception):
    """What AutoCAD raises while it is busy: RPC_E_CALL_REJECTED."""

    def __init__(self, hresult: int = -2147418111) -> None:
        super().__init__(hresult, "Call was rejected by callee.", None, None)
        self.hresult = hresult


def test_is_com_busy_error_recognises_rejected_and_retry_later():
    from civiltools.dxf.autocad_plot import is_com_busy_error

    assert is_com_busy_error(_BusyComError(-2147418111))
    assert is_com_busy_error(_BusyComError(-2147417846))
    assert not is_com_busy_error(RuntimeError("PlotToFile failed"))
    assert not is_com_busy_error(AttributeError("Missing"))

    class _ArgsOnlyError(Exception):
        def __init__(self) -> None:
            super().__init__(-2147418111, "Call was rejected by callee.", None, None)

    assert is_com_busy_error(_ArgsOnlyError())


def test_com_retry_waits_until_autocad_answers(monkeypatch):
    from civiltools.dxf import autocad_plot

    monkeypatch.setattr(autocad_plot, "COM_RETRY_POLL", 0.0)
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise _BusyComError()
        return "ok"

    assert autocad_plot.com_retry(flaky, timeout=5.0) == "ok"
    assert len(attempts) == 3


def test_com_retry_does_not_retry_other_errors(monkeypatch):
    from civiltools.dxf import autocad_plot

    monkeypatch.setattr(autocad_plot, "COM_RETRY_POLL", 0.0)
    attempts = []

    def broken():
        attempts.append(1)
        raise RuntimeError("not a COM busy error")

    with pytest.raises(RuntimeError, match="not a COM busy error"):
        autocad_plot.com_retry(broken, timeout=5.0)
    assert len(attempts) == 1


def test_com_retry_gives_up_when_autocad_stays_busy():
    from civiltools.dxf.autocad_plot import com_retry

    ticks = iter([0.0, 0.0, 5.0])

    with pytest.raises(_BusyComError):
        com_retry(
            lambda: (_ for _ in ()).throw(_BusyComError()),
            timeout=1.0,
            poll=0.0,
            sleep=lambda _seconds: None,
            clock=lambda: next(ticks, 5.0),
        )


def test_plotter_waits_for_a_busy_autocad_while_connecting(tmp_path, monkeypatch):
    from civiltools.dxf import autocad_plot

    monkeypatch.setattr(autocad_plot, "COM_RETRY_POLL", 0.0)
    doc = _Doc(tmp_path, {})

    class _BusyAcad:
        def __init__(self):
            self.calls = 0

        @property
        def ActiveDocument(self):  # noqa: N802 - matches AutoCAD COM API
            self.calls += 1
            if self.calls == 1:
                raise _BusyComError()
            return doc

    acad = _BusyAcad()
    plotter = AutocadPlotter(acad=acad)

    assert plotter.doc is doc
    assert acad.calls == 2


def test_drawing_properties_retry_while_autocad_is_busy(tmp_path, monkeypatch):
    from civiltools.dxf import autocad_plot

    monkeypatch.setattr(autocad_plot, "COM_RETRY_POLL", 0.0)
    failures = {"name": 1, "path": 1, "full": 1}

    class _FlakyDoc:
        def __init__(self, wrapped):
            self._wrapped = wrapped

        def __getattr__(self, item):
            return getattr(self._wrapped, item)

        @property
        def Name(self):  # noqa: N802 - matches AutoCAD COM API
            if failures["name"]:
                failures["name"] -= 1
                raise _BusyComError()
            return "plan.dwg"

        @property
        def Path(self):  # noqa: N802 - matches AutoCAD COM API
            if failures["path"]:
                failures["path"] -= 1
                raise _BusyComError()
            return str(tmp_path)

        @property
        def FullName(self):  # noqa: N802 - matches AutoCAD COM API
            if failures["full"]:
                failures["full"] -= 1
                raise _BusyComError()
            return str(tmp_path / "plan.dwg")

    plotter, real_doc = _plotter(tmp_path, {"b1": _Block((0.0, 0.0, 1.0, 1.0))})
    plotter.doc = _FlakyDoc(real_doc)

    assert plotter.drawing_name == "plan.dwg"
    assert plotter.drawing_path == tmp_path
    plotter.block_ids = ["b1"]
    # The merged PDF is named from FullName, which was also busy once.
    assert plotter.export(remove_pdfs=True) == tmp_path / "plan.pdf"
    assert failures == {"name": 0, "path": 0, "full": 0}
    assert len(real_doc.commands) == 1


def test_export_retries_busy_com_calls_between_pages(tmp_path, monkeypatch):
    from pypdf import PdfReader

    from civiltools.dxf import autocad_plot

    monkeypatch.setattr(autocad_plot, "COM_RETRY_POLL", 0.0)
    blocks = {
        "b1": _Block((0.0, 0.0, 10.0, 10.0)),
        "b2": _Block((0.0, 100.0, 10.0, 110.0)),
    }
    plotter, doc = _plotter(tmp_path, blocks)
    plotter.block_ids = ["b1", "b2"]

    original_object = doc.ObjectIdToObject
    original_send = doc.SendCommand
    original_get = doc.GetVariable
    original_set = doc.SetVariable
    busy = {"object": 1, "send": 1, "get": 1, "set": 1}

    def flaky_object(block_id):
        if block_id == "b2" and busy["object"]:
            busy["object"] -= 1
            raise _BusyComError()
        return original_object(block_id)

    def flaky_send(command):
        if command.startswith("-plot") and busy["send"]:
            busy["send"] -= 1
            raise _BusyComError()
        return original_send(command)

    def flaky_get(name):
        if busy["get"]:
            busy["get"] -= 1
            raise _BusyComError()
        return original_get(name)

    def flaky_set(name, value):
        if value == 0 and busy["set"]:
            busy["set"] -= 1
            raise _BusyComError()
        return original_set(name, value)

    doc.ObjectIdToObject = flaky_object
    doc.SendCommand = flaky_send
    doc.GetVariable = flaky_get
    doc.SetVariable = flaky_set

    output = plotter.export(remove_pdfs=True)

    assert output == tmp_path / "plan.pdf"
    assert len(PdfReader(str(output)).pages) == 2
    assert busy == {"object": 0, "send": 0, "get": 0, "set": 0}
    assert doc.variables["FILEDIA"] == 1


def test_export_reports_a_real_error_without_retrying(tmp_path, monkeypatch):
    from civiltools.dxf import autocad_plot

    monkeypatch.setattr(autocad_plot, "COM_RETRY_POLL", 0.0)
    plotter, doc = _plotter(tmp_path, {"b1": _Block((0.0, 0.0, 1.0, 1.0))})
    plotter.block_ids = ["b1"]
    calls = []

    def broken_object(block_id):
        calls.append(block_id)
        raise RuntimeError("object was deleted")

    doc.ObjectIdToObject = broken_object
    with pytest.raises(RuntimeError, match="object was deleted"):
        plotter.export()
    assert calls == ["b1"]


# ── output PDF availability ────────────────────────────────────────────
def test_output_file_problem_reports_a_missing_folder(tmp_path):
    from civiltools.dxf.autocad_plot import output_file_problem

    assert output_file_problem(tmp_path / "missing" / "plan.pdf") == "folder"


def test_output_file_problem_accepts_a_new_file_in_a_writable_folder(tmp_path):
    from civiltools.dxf.autocad_plot import output_file_problem

    assert output_file_problem(tmp_path / "plan.pdf") is None


def test_output_file_problem_accepts_an_existing_writable_file(tmp_path):
    from civiltools.dxf.autocad_plot import output_file_problem

    path = tmp_path / "plan.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    assert output_file_problem(path) is None


def test_output_file_problem_reports_and_clears_a_readonly_file(tmp_path):
    import stat

    from civiltools.dxf.autocad_plot import free_output_file, output_file_problem

    path = tmp_path / "plan.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    path.chmod(stat.S_IREAD)
    try:
        assert output_file_problem(path) == "readonly"
        free_output_file(path)
        assert output_file_problem(path) is None
    finally:
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


def _exclusive_lock(path: Path):
    """Hold *path* open exclusively on Windows; return (handle, close)."""
    import ctypes
    import os
    from ctypes import wintypes

    if os.name != "nt":
        pytest.skip("Windows file locking test")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    close = kernel32.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    handle = create(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle not in (wintypes.HANDLE(-1).value, 0, None)

    def release():
        close(wintypes.HANDLE(handle))

    return handle, release


def test_output_file_problem_reports_a_locked_file(tmp_path):
    from civiltools.dxf.autocad_plot import output_file_problem

    path = tmp_path / "plan.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    _handle, release = _exclusive_lock(path)
    try:
        assert output_file_problem(path) == "locked"
    finally:
        release()
    assert output_file_problem(path) is None


def test_free_output_file_closes_the_holder_and_waits_for_unlock(
    tmp_path, monkeypatch
):
    from civiltools.dxf import autocad_plot

    path = tmp_path / "plan.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    _handle, release = _exclusive_lock(path)
    closed: list[int] = []
    monkeypatch.setattr(
        autocad_plot,
        "file_holders",
        lambda _path: [autocad_plot.FileHolder(4242, "Acrobat.exe")],
    )

    def close(pid):
        closed.append(pid)
        release()

    monkeypatch.setattr(autocad_plot, "_post_close_to_pid", close)
    try:
        autocad_plot.free_output_file(path, timeout=0.2)
    finally:
        # release() is idempotent enough for the assertion below; guard anyway.
        pass
    assert closed == [4242]
    assert autocad_plot.output_file_problem(path) is None


def test_free_output_file_raises_when_the_holder_does_not_close(
    tmp_path, monkeypatch
):
    from civiltools.dxf import autocad_plot

    path = tmp_path / "plan.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    _handle, release = _exclusive_lock(path)
    monkeypatch.setattr(
        autocad_plot,
        "file_holders",
        lambda _path: [autocad_plot.FileHolder(4242, "Acrobat.exe")],
    )
    monkeypatch.setattr(autocad_plot, "_post_close_to_pid", lambda _pid: None)
    try:
        with pytest.raises(PlotError, match="still in use by Acrobat.exe"):
            autocad_plot.free_output_file(path, timeout=0.05)
    finally:
        release()


def test_output_pdf_path_is_the_drawing_name_next_to_the_drawing(tmp_path):
    plotter, _doc = _plotter(tmp_path, {})
    assert plotter.output_pdf_path() == tmp_path / "plan.pdf"

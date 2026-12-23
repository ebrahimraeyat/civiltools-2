"""Tests for the DWG-to-PDF dialog and command.

Ported from civilTools/py_widget/import_export/export_dwg_to_pdf.py.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

from civiltools.gui.dialogs.dwg_to_pdf_dialog import (
    ORDER_CHOICES,
    describe_order,
    selected_order,
)


# ── the order radio ────────────────────────────────────────────────────
class _Radio:
    def __init__(self, checked=False):
        self._checked = checked

    def isChecked(self):
        return self._checked


class _Ui:
    def __init__(self, checked_name):
        for name in ORDER_CHOICES:
            setattr(self, name, _Radio(name == checked_name))


def test_every_radio_has_a_distinct_order():
    assert len(set(ORDER_CHOICES.values())) == len(ORDER_CHOICES)


@pytest.mark.parametrize("name", list(ORDER_CHOICES))
def test_selected_order_reads_the_checked_radio(name):
    assert selected_order(_Ui(name)) == ORDER_CHOICES[name]


def test_selected_order_falls_back_to_the_default():
    assert selected_order(_Ui(None)) == ORDER_CHOICES["left_up_vertical"]


# ── the preview text ───────────────────────────────────────────────────
BOXES = {
    "a": (0.0, 0.0, 10.0, 10.0),
    "b": (0.0, 100.0, 10.0, 110.0),
}


def test_describe_order_lists_the_sheets_in_plot_order():
    text = describe_order(["a", "b"], BOXES)
    assert text.startswith("2 sheet(s)")
    assert text.index("1. block a") < text.index("2. block b")


def test_describe_order_is_empty_without_blocks():
    assert describe_order([], {}) == "No blocks selected."


# ── the command ────────────────────────────────────────────────────────
def test_command_is_registered_under_drawing_and_needs_no_etabs():
    from civiltools.commands import REGISTRY

    assert "dwg_to_pdf" in REGISTRY
    cmd = REGISTRY["dwg_to_pdf"]
    assert cmd.menu_path == "Drawing"
    assert cmd.requires_etabs is False
    assert cmd.dialog_class.endswith("DwgToPdfDialog")


# ── the dialog, with AutoCAD unavailable ───────────────────────────────
def _no_autocad(monkeypatch, message="AutoCAD is not running."):
    def _raise(*_args, **_kwargs):
        from civiltools.dxf.autocad_plot import PlotError

        raise PlotError(message)

    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter", _raise
    )


def test_dialog_opens_and_explains_that_autocad_is_missing(qtbot, monkeypatch):
    _no_autocad(monkeypatch, "AutoCAD is not running. Open the drawing in AutoCAD first.")
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "DWG to PDF"
    assert "AutoCAD is not running" in dlg._connect_error
    assert dlg._plotter is None
    assert (
        dlg.ui.paper_size_combobox.currentText()
        == "ISO full bleed A3 (420.00 x 297.00 MM)"
    )
    # Nothing to plot yet.
    assert not dlg.ui.export_button.isEnabled()


def test_export_without_autocad_warns_instead_of_crashing(qtbot, monkeypatch):
    warnings = []
    _no_autocad(monkeypatch, "AutoCAD is not running.")
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg._export()

    assert warnings == ["AutoCAD is not running."]


# ── icons ──────────────────────────────────────────────────────────────
def test_every_order_radio_has_its_original_icon():
    """The ported .ui lost its <iconset> elements; the icons are set in Python.

    Without them the sheet-order radios showed text only, which is what the
    original never did — the picture is the whole point of that control.
    """
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import ORDER_CHOICES, ORDER_ICONS
    from civiltools.gui.icons import icon_path

    assert set(ORDER_ICONS) == set(ORDER_CHOICES)
    missing = [name for name, file in ORDER_ICONS.items() if not icon_path(file)]
    assert not missing, f"order icons missing from gui/icons: {missing}"


def test_the_buttons_keep_their_original_icons():
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import BUTTON_ICONS
    from civiltools.gui.icons import icon_path

    missing = [name for name, file in BUTTON_ICONS.items() if not icon_path(file)]
    assert not missing, f"button icons missing from gui/icons: {missing}"


def test_apply_icons_sets_an_icon_on_every_named_widget(qapp):
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import apply_icons

    class _Widget:
        def __init__(self):
            self.icon = None

        def setIcon(self, value):
            self.icon = value

    class _Ui:
        def __init__(self):
            for name in ("left_up_vertical", "select_blocks_button"):
                setattr(self, name, _Widget())

    ui = _Ui()
    apply_icons(ui)

    assert ui.left_up_vertical.icon is not None
    assert not ui.left_up_vertical.icon.isNull()
    assert ui.select_blocks_button.icon is not None


# ── defaults ───────────────────────────────────────────────────────────
def _fake_plotter(monkeypatch, blocks, media=None):
    class _Layout:
        ConfigName = ""

        def GetCanonicalMediaNames(self):
            return list(media or [])

    class _Doc:
        ActiveLayout = _Layout()

    class _Plotter:
        drawing_name = "plan.dwg"
        block_ids: list = []
        doc = _Doc()

        def open_drawing_names(self):
            return ["plan.dwg"]

        def block_names_by_frequency(self):
            return list(blocks)

    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter",
        lambda *_args, **_kwargs: _Plotter(),
    )


def _census(name, count, attributes, width=1.0, height=1.0):
    from civiltools.dxf.autocad_plot import BlockCensus

    return BlockCensus(
        name=name, count=count, has_attributes=attributes, width=width, height=height
    )


def test_select_by_name_is_the_default(qtbot, monkeypatch):
    """The port dropped the original's "Select in Autocad" radio entirely.

    With only the by-name radio present and unchecked, "Select Blocks" fell
    through to the on-screen branch, which is why the default had to be made
    explicit — and why the second radio is back, so on-screen is still
    reachable.
    """
    _fake_plotter(monkeypatch, [_census("sanjag", 4185, False), _census("KADR-A1", 19, True)])
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    assert dlg.ui.select_block_by_name.isChecked()
    assert not dlg.ui.select_in_autocad.isChecked()


def test_the_title_block_is_selected_by_default_not_the_most_inserted(qtbot, monkeypatch):
    """sanjag repeats 4,185 times but is a rebar symbol, not a sheet frame."""
    _fake_plotter(
        monkeypatch,
        [
            _census("sanjag", 4185, False, 0.08, 0.08),
            _census("rebar", 761, True, 3.0, 3.0),
            _census("KADR-A1", 19, True, 84.0, 59.0),
        ],
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    assert dlg.ui.block_names.count() == 3
    assert dlg.ui.block_names.currentText() == "KADR-A1"
    # The list itself stays in frequency order.
    assert dlg.ui.block_names.itemText(0) == "sanjag"


def test_the_block_list_is_empty_when_autocad_has_no_inserts(qtbot, monkeypatch):
    _fake_plotter(monkeypatch, [])
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    assert dlg.ui.block_names.count() == 0
    assert dlg.ui.block_names.currentText() == ""


# ── paper size ─────────────────────────────────────────────────────────
_MEDIA = [
    "ISO_full_bleed_A4_(297.00_x_210.00_MM)",
    "ISO_full_bleed_A3_(420.00_x_297.00_MM)",
    "ISO_full_bleed_A2_(594.00_x_420.00_MM)",
    "ISO_full_bleed_A1_(841.00_x_594.00_MM)",
]


def test_the_paper_follows_the_size_of_the_selected_block(qtbot, monkeypatch):
    """KADR-A1 measures 84 x 59 in centimetres, so the sheet is an A1."""
    _fake_plotter(monkeypatch, [_census("KADR-A1", 19, True, 84.0, 59.0)], media=_MEDIA)
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    assert dlg.ui.paper_size_combobox.currentText() == "ISO_full_bleed_A1_(841.00_x_594.00_MM)"


def test_choosing_another_block_resizes_the_paper(qtbot, monkeypatch):
    _fake_plotter(
        monkeypatch,
        [
            _census("KADR-A1", 19, True, 84.0, 59.0),
            _census("SMALL", 3, True, 29.7, 21.0),
        ],
        media=_MEDIA,
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg.ui.block_names.setCurrentText("SMALL")

    assert dlg.ui.paper_size_combobox.currentText() == "ISO_full_bleed_A4_(297.00_x_210.00_MM)"


# ── sheet order radios ─────────────────────────────────────────────────
def test_all_eight_sheet_orders_are_offered():
    """The original offered eight; the port had dropped right/up (rows)."""
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import ORDER_CHOICES

    assert len(ORDER_CHOICES) == 8
    assert ("right", "up", "horizontal") in ORDER_CHOICES.values()


def test_the_order_radios_carry_no_text_only_a_tooltip(qtbot, monkeypatch):
    """The original showed the arrows alone; the words belong in the tooltip."""
    _fake_plotter(monkeypatch, [])
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import ORDER_CHOICES, DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    for name in ORDER_CHOICES:
        radio = getattr(dlg.ui, name)
        assert radio.text() == "", f"{name} still shows a label"
        assert radio.toolTip(), f"{name} has no tooltip"
        assert not radio.icon().isNull(), f"{name} has no icon"


# ── the sheet-number pattern field ─────────────────────────────────────
def test_the_pattern_defaults_to_a_bare_number(qtbot, monkeypatch):
    _fake_plotter(monkeypatch, [])
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    assert dlg.ui.sheet_pattern.text() == "$NUMBER"


def test_the_token_combo_offers_both_placeholders(qtbot, monkeypatch):
    _fake_plotter(monkeypatch, [])
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)

    tokens = [dlg.ui.pattern_tokens.itemText(i) for i in range(dlg.ui.pattern_tokens.count())]
    assert tokens == ["$NUMBER", "$TOTALPAGE"]


def test_insert_puts_the_chosen_token_at_the_cursor(qtbot, monkeypatch):
    _fake_plotter(monkeypatch, [])
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg.ui.sheet_pattern.setText("S-/")
    dlg.ui.sheet_pattern.setCursorPosition(2)
    dlg.ui.pattern_tokens.setCurrentText("$NUMBER")

    dlg._insert_pattern_token()

    assert dlg.ui.sheet_pattern.text() == "S-$NUMBER/"
    assert dlg.ui.sheet_pattern.cursorPosition() == 9


def test_remove_takes_the_token_under_the_cursor_back_out(qtbot, monkeypatch):
    _fake_plotter(monkeypatch, [])
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg.ui.sheet_pattern.setText("S-$NUMBER/")
    dlg.ui.sheet_pattern.setCursorPosition(9)

    dlg._remove_pattern_token()

    assert dlg.ui.sheet_pattern.text() == "S-/"


def test_the_pattern_reaches_the_plotter(qtbot, monkeypatch):
    """Typing a pattern must change what is written, not just the field."""
    used = {}

    class _Plotter:
        drawing_name = "plan.dwg"
        block_ids = [1]

        def open_drawing_names(self):
            return ["plan.dwg"]

        def block_names_by_frequency(self):
            return []

        @contextmanager
        def on_this_thread(self):
            yield self

        def number_blocks(self, **kwargs):
            used.update(kwargs)
            return 1

    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter",
        lambda *_a, **_k: _Plotter(),
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.BusyDialog",
        _InstantBusy,
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.information",
        lambda *_a, **_k: None,
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg.ui.sheet_pattern.setText("S-$NUMBER/$TOTALPAGE")
    dlg._auto_numbering()

    assert used["pattern"] == "S-$NUMBER/$TOTALPAGE"


def test_picking_the_position_sets_the_offset_numbering_uses(qtbot, monkeypatch):
    """The picked point is stored as a block offset; the default stays 5, 5."""
    created = []

    def _make(*_a, **_k):
        created.append(_ThreadBoundPlotter())
        return created[-1]

    warnings, errors = [], []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter", _make
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.BusyDialog", _InstantBusy
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.information",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.warning",
        lambda *args, **_k: warnings.append(args[2]),
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.critical",
        lambda *args, **_k: errors.append(args[2]),
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    plotter = created[0]
    assert "default" in dlg.ui.position_label.text()

    dlg._auto_numbering()
    assert plotter.worker.calls[-1][1]["attribute_offset"] is None

    plotter.picked_offset = (12.5, -3.0)
    dlg._pick_attribute_position()

    assert errors == []
    assert warnings == []
    assert plotter.pick_calls == 1
    assert dlg._attribute_offset == (12.5, -3.0)
    assert "(12.50, -3.00)" in dlg.ui.position_label.text()

    dlg._auto_numbering()
    assert plotter.worker.calls[-1][1]["attribute_offset"] == (12.5, -3.0)


def test_pick_position_warns_when_it_cannot_be_used(qtbot, monkeypatch):
    from civiltools.dxf.autocad_plot import PlotError

    created = []

    def _make(*_a, **_k):
        created.append(_ThreadBoundPlotter(block_ids=[]))
        return created[-1]

    warnings = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter", _make
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.warning",
        lambda *args, **_k: warnings.append(args[2]),
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    plotter = created[0]

    dlg._pick_attribute_position()
    assert plotter.pick_calls == 0
    assert len(warnings) == 1

    plotter.block_ids = [1]
    plotter.pick_error = PlotError(
        "The picked point is not inside any of the selected blocks."
    )
    dlg._pick_attribute_position()

    assert len(warnings) == 2
    assert dlg._attribute_offset is None


class _ThreadBoundPlotter:
    """Stands in for AutoCAD's COM objects: usable only on the thread that made it."""

    drawing_name = "plan.dwg"

    def __init__(self, block_ids=(1, 2)):
        self.block_ids = list(block_ids)
        self.owner = threading.current_thread()
        self.calls: list[tuple[str, dict]] = []
        self.picked_offset: tuple[float, float] | None = None
        self.pick_error: Exception | None = None
        self.pick_calls = 0

    def open_drawing_names(self):
        return ["plan.dwg"]

    def block_names_by_frequency(self):
        return []

    def pick_attribute_offset(self, prompt="Pick"):
        self._check_thread()
        self.pick_calls += 1
        if self.pick_error is not None:
            raise self.pick_error
        return self.picked_offset

    @contextmanager
    def on_this_thread(self):
        worker = _ThreadBoundPlotter(self.block_ids)
        self.worker = worker
        yield worker

    def _check_thread(self):
        if threading.current_thread() is not self.owner:
            raise RuntimeError("RPC_E_WRONG_THREAD")

    def number_blocks(self, **kwargs):
        self._check_thread()
        self.calls.append(("number", kwargs))
        return len(self.block_ids)

    def export(self, **kwargs):
        self._check_thread()
        self.calls.append(("export", kwargs))
        progress = kwargs.get("progress")
        for index in range(1, len(self.block_ids) + 1):
            if progress is not None:
                progress(index, len(self.block_ids))
        return Path("E:/out/plan.pdf")


def test_auto_numbering_connects_on_the_worker_thread(qtbot, monkeypatch):
    """AutoCAD is apartment-threaded: BusyDialog.run uses a new thread.

    Calling the dialog's plotter there raised RPC_E_WRONG_THREAD, so the
    dialog must ask for a connection that belongs to the worker thread and
    carry the selected block ids across.
    """
    created = []

    def _make(*_a, **_k):
        created.append(_ThreadBoundPlotter())
        return created[-1]

    errors = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter", _make
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.BusyDialog", _ThreadedBusy
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.information",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.critical",
        lambda *args, **_k: errors.append(args[2]),
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg._auto_numbering()

    assert errors == []
    main_plotter = created[0]
    worker_plotter = main_plotter.worker
    assert worker_plotter is not main_plotter
    assert worker_plotter.owner is not main_plotter.owner
    assert worker_plotter.block_ids == main_plotter.block_ids
    assert main_plotter.calls == []
    assert [name for name, _ in worker_plotter.calls] == ["number"]


def test_export_connects_on_the_worker_thread(qtbot, monkeypatch):
    created = []

    def _make(*_a, **_k):
        created.append(_ThreadBoundPlotter())
        return created[-1]

    errors = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter", _make
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.BusyDialog", _ThreadedBusy
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.information",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.critical",
        lambda *args, **_k: errors.append(args[2]),
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg._export()

    assert errors == []
    main_plotter = created[0]
    worker_plotter = main_plotter.worker
    assert worker_plotter is not main_plotter
    assert worker_plotter.owner is not main_plotter.owner
    assert main_plotter.calls == []
    assert [name for name, _ in worker_plotter.calls] == ["export"]


def test_export_offers_to_open_the_pdf_after_finishing(qtbot, monkeypatch):
    """The original always opened the result; the box controls that now."""
    created = []
    opened = []

    def _make(*_a, **_k):
        created.append(_ThreadBoundPlotter())
        return created[-1]

    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter", _make
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.BusyDialog", _ThreadedBusy
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.information",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog._open_pdf",
        lambda path: opened.append(str(path)),
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    assert dlg.ui.open_pdf_checkbox.isChecked()

    dlg._export()
    assert opened == [str(Path("E:/out/plan.pdf"))]

    opened.clear()
    dlg.ui.open_pdf_checkbox.setChecked(False)
    dlg._export()
    assert opened == []


def test_export_shows_which_sheet_is_being_plotted(qtbot, monkeypatch):
    created = []
    statuses = []

    def _make(*_a, **_k):
        created.append(_ThreadBoundPlotter())
        return created[-1]

    class _Busy(_ThreadedBusy):
        def set_status(self, text):
            statuses.append(text)

    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.AutocadPlotter", _make
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.BusyDialog", _Busy
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.information",
        lambda *_a, **_k: None,
    )
    errors = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.critical",
        lambda *args, **_k: errors.append(args[2]),
    )
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    dlg._export()

    assert errors == []
    assert statuses == ["Plotting sheet 1 of 2…", "Plotting sheet 2 of 2…"]


class _InstantBusy:
    """BusyDialog without the thread, for the test above."""

    def __init__(self, *_args, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def set_status(self, text):
        pass

    def run(self, func):
        return func()


class _ThreadedBusy(_InstantBusy):
    """BusyDialog.run as the real one works: on a thread of its own."""

    def run(self, func):
        result, errors = [], []

        def worker():
            try:
                result.append(func())
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t = threading.Thread(target=worker, name="busy-worker")
        t.start()
        t.join(10)
        if errors:
            raise errors[0]
        return result[0]


# ── output PDF pre-check ───────────────────────────────────────────────
class _PdfPlotter(_ThreadBoundPlotter):
    """Plotter whose output PDF path is known before plotting starts."""

    def __init__(self, target, block_ids=(1, 2)):
        super().__init__(block_ids=block_ids)
        self.target = target

    def output_pdf_path(self):
        return self.target


def _dialog_for_export(qtbot, monkeypatch, plotter):
    from civiltools.gui.dialogs import dwg_to_pdf_dialog as module
    from civiltools.gui.dialogs.dwg_to_pdf_dialog import DwgToPdfDialog

    created = []

    def make(*_args, **_kwargs):
        created.append(plotter)
        return plotter

    monkeypatch.setattr(module, "AutocadPlotter", make)
    monkeypatch.setattr(module, "BusyDialog", _ThreadedBusy)
    dlg = DwgToPdfDialog()
    qtbot.addWidget(dlg)
    return dlg, created


def test_export_asks_before_plotting_when_the_pdf_is_locked(
    qtbot, monkeypatch, tmp_path
):
    from PySide6.QtWidgets import QMessageBox

    from civiltools.dxf import autocad_plot

    target = tmp_path / "plan.pdf"
    target.write_bytes(b"%PDF-1.4\n")
    plotter = _PdfPlotter(target)
    dlg, _created = _dialog_for_export(qtbot, monkeypatch, plotter)
    monkeypatch.setattr(autocad_plot, "output_file_problem", lambda _p: "locked")
    monkeypatch.setattr(
        autocad_plot,
        "file_holders",
        lambda _p: [autocad_plot.FileHolder(77, "Acrobat.exe")],
    )
    freed = []
    monkeypatch.setattr(
        autocad_plot, "free_output_file", lambda p: freed.append(p)
    )
    questions = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.question",
        lambda *args, **kwargs: (
            questions.append(args),
            QMessageBox.StandardButton.No,
        )[1],
    )
    errors = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.critical",
        lambda *args, **kwargs: errors.append(args[2]),
    )

    dlg._export()

    assert len(questions) == 1
    text = questions[0][2]
    assert "Acrobat.exe" in text
    assert str(target) in text
    assert freed == []
    assert errors == []
    assert plotter.calls == []
    assert "export" not in [call[0] for call in plotter.calls]


def test_export_frees_the_pdf_and_continues_after_confirmation(
    qtbot, monkeypatch, tmp_path
):
    from PySide6.QtWidgets import QMessageBox

    from civiltools.dxf import autocad_plot

    target = tmp_path / "plan.pdf"
    target.write_bytes(b"%PDF-1.4\n")
    plotter = _PdfPlotter(target)
    dlg, _created = _dialog_for_export(qtbot, monkeypatch, plotter)
    monkeypatch.setattr(autocad_plot, "output_file_problem", lambda _p: "locked")
    monkeypatch.setattr(
        autocad_plot,
        "file_holders",
        lambda _p: [autocad_plot.FileHolder(77, "Acrobat.exe")],
    )
    freed = []
    monkeypatch.setattr(
        autocad_plot, "free_output_file", lambda p: freed.append(p)
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.information",
        lambda *args, **kwargs: None,
    )
    errors = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.critical",
        lambda *args, **kwargs: errors.append(args[2]),
    )

    dlg._export()

    assert freed == [target]
    assert errors == []
    assert [call[0] for call in plotter.worker.calls] == ["export"]
    assert dlg.result is not None and dlg.result.ok


def test_export_asks_to_make_a_readonly_pdf_writable(
    qtbot, monkeypatch, tmp_path
):
    from PySide6.QtWidgets import QMessageBox

    from civiltools.dxf import autocad_plot

    target = tmp_path / "plan.pdf"
    target.write_bytes(b"%PDF-1.4\n")
    plotter = _PdfPlotter(target)
    dlg, _created = _dialog_for_export(qtbot, monkeypatch, plotter)
    monkeypatch.setattr(
        autocad_plot, "output_file_problem", lambda _p: "readonly"
    )
    freed = []
    monkeypatch.setattr(
        autocad_plot, "free_output_file", lambda p: freed.append(p)
    )
    questions = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.question",
        lambda *args, **kwargs: (
            questions.append(args),
            QMessageBox.StandardButton.No,
        )[1],
    )

    dlg._export()

    assert len(questions) == 1
    assert "read-only" in questions[0][2]
    assert freed == []
    assert plotter.calls == []


def test_export_reports_a_missing_output_folder_before_plotting(
    qtbot, monkeypatch, tmp_path
):
    from civiltools.dxf import autocad_plot

    target = tmp_path / "missing" / "plan.pdf"
    plotter = _PdfPlotter(target)
    dlg, _created = _dialog_for_export(qtbot, monkeypatch, plotter)
    monkeypatch.setattr(
        autocad_plot, "output_file_problem", lambda _p: "folder"
    )
    errors = []
    monkeypatch.setattr(
        "civiltools.gui.dialogs.dwg_to_pdf_dialog.QMessageBox.critical",
        lambda *args, **kwargs: errors.append(args[2]),
    )

    dlg._export()

    assert len(errors) == 1
    assert str(target.parent) in errors[0]
    assert plotter.calls == []

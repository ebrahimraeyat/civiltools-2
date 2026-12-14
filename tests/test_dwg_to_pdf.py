"""Tests for the DWG-to-PDF dialog and command.

Ported from civilTools/py_widget/import_export/export_dwg_to_pdf.py.
"""

from __future__ import annotations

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
def test_command_is_registered_under_tools_and_needs_no_etabs():
    from civiltools.commands import REGISTRY

    assert "dwg_to_pdf" in REGISTRY
    cmd = REGISTRY["dwg_to_pdf"]
    assert cmd.menu_path == "Tools"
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

"""Tests for the fast listofer dialog and its command registration."""

from __future__ import annotations

from pathlib import Path

from civiltools.gui.dialogs.fast_listofer_dialog import FastListoferDialog


class _FakeExtractor:
    def __init__(self) -> None:
        self.block_counts = {"REBAR-COL": 2, "POS": 1}
        self.unit = "cm"
        self.text_height = None
        self.calls: list[tuple] = []
        self.renumber_entries: list = []
        self.renumber_start = None
        self.parsed_entries: list = []
        self.draw_args = None
        self.draw_kwargs: dict = {}
        self.summary_flags: list[bool] = []
        self.dxf_open_flags: list[bool] = []
        self.scan_calls = 0
        self.selection: set[str] = set()

    def scan_blocks(self):
        self.scan_calls += 1
        return [{"id": 1}, {"id": 2}, {"id": 3}]

    def block_summary(self):
        return sorted(self.block_counts.items(), key=lambda item: (-item[1], item[0]))

    def entries_for_blocks(self, names):
        self.calls.append(("entries_for_blocks", list(names)))
        return [
            {"id": 1, "handle": "F1", "attrs": {"PO": "2"}},
            {"id": 2, "handle": "F2", "attrs": {"PO": "5"}},
        ]

    def select_blocks_lisp(self):
        self.calls.append(("select_blocks_lisp",))
        return {name.upper() for name in self.selection}

    def pick_point(self):
        self.calls.append(("pick_point",))
        return (10.0, 20.0)

    def apply_renumber(self, entries, start=1):
        self.calls.append(("apply_renumber", start))
        self.renumber_entries = entries
        self.renumber_start = start
        return len(entries)

    def parse_entries(self, entries):
        self.calls.append(("parse_entries", len(entries)))
        self.parsed_entries = entries
        return entries

    def draw_tables(self, point, summary=True, **kwargs):
        self.calls.append(("draw_tables", point, summary))
        self.draw_args = (point, summary)
        self.draw_kwargs = dict(kwargs)
        return {"full_rows": 0, "pos_rows": 2}

    def export_excel(self, summary=True):
        self.calls.append(("export_excel", summary))
        self.summary_flags.append(summary)
        return Path("C:/drawings/Drawing1.xlsx")

    def export_dxf(self, summary=True, **kwargs):
        self.calls.append(("export_dxf", summary))
        self.summary_flags.append(summary)
        self.dxf_open_flags.append(bool(kwargs.get("open_file", False)))
        return Path("C:/drawings/Drawing1.dxf")


def test_dialog_lists_found_block_types_and_selects_them(qapp):
    fake = _FakeExtractor()
    dlg = FastListoferDialog(extractor=fake)
    assert "Found 3 valid position blocks in 2 different types" in dlg.lb_found.text()
    assert dlg.lst_valid.count() == 2
    assert dlg.selected_block_names() == []

    dlg.btn_add_all.click()
    assert dlg.selected_block_names() == ["REBAR-COL", "POS"]
    assert dlg.lst_valid.count() == 0          # moved out of the left list
    dlg.lst_selected.setCurrentRow(1)
    dlg.btn_remove.click()
    assert dlg.selected_block_names() == ["REBAR-COL"]
    assert dlg.lst_valid.count() == 1          # returned to the left list
    assert dlg.lst_valid.item(0).text().startswith("POS")
    dlg.btn_remove_all.click()
    assert dlg.selected_block_names() == []
    assert dlg.lst_valid.count() == 2
    # Selecting one item on the left moves only that one.
    dlg.lst_valid.setCurrentRow(0)
    dlg.btn_add.click()
    assert dlg.selected_block_names() == ["REBAR-COL"]
    assert dlg.lst_valid.count() == 1
    assert dlg.lst_selected.count() == 1


def test_dialog_refresh_rescans_and_keeps_selection(qapp):
    fake = _FakeExtractor()
    dlg = FastListoferDialog(extractor=fake)
    dlg.btn_add_all.click()
    assert fake.scan_calls == 1
    dlg._on_refresh()
    assert fake.scan_calls == 2
    assert dlg.selected_block_names() == ["REBAR-COL", "POS"]
    assert dlg.lst_valid.count() == 0
    assert dlg.btn_end.isEnabled()
    assert dlg.btn_refresh.isEnabled()


def test_dialog_end_renumbers_draws_and_exports(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        "civiltools.gui.dialogs.fast_listofer_dialog.DRAW_IN_AUTOCAD", True
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    fake = _FakeExtractor()
    dlg = FastListoferDialog(extractor=fake)
    dlg.btn_add_all.click()
    dlg.rb_mm.setChecked(True)
    dlg.cb_renumber.setChecked(True)
    dlg.sp_start.setValue(10)
    dlg.sp_text_height.setValue(0.35)
    dlg.cb_summary.setChecked(False)

    dlg._on_end()

    assert dlg.result is not None and dlg.result.ok
    assert fake.unit == "mm"
    assert fake.text_height == 0.35
    assert fake.renumber_start == 10
    assert fake.draw_args == ((10.0, 20.0), False)
    assert fake.draw_kwargs == {"draw_full": False}
    assert fake.summary_flags == [False, False]
    assert fake.dxf_open_flags == [True]
    assert [c[0] for c in fake.calls] == [
        "entries_for_blocks", "select_blocks_lisp", "pick_point",
        "apply_renumber", "parse_entries", "draw_tables", "export_excel",
        "export_dxf",
    ]


def test_dialog_end_skips_autocad_drawing_and_opens_the_dxf(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        "civiltools.gui.dialogs.fast_listofer_dialog.DRAW_IN_AUTOCAD", False
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    fake = _FakeExtractor()
    dlg = FastListoferDialog(extractor=fake)
    dlg.btn_add_all.click()

    dlg._on_end()

    assert dlg.result is not None and dlg.result.ok
    assert fake.draw_args is None
    assert fake.dxf_open_flags == [True]
    assert [c[0] for c in fake.calls] == [
        "entries_for_blocks", "select_blocks_lisp", "parse_entries",
        "export_excel", "export_dxf",
    ]


def test_dialog_end_filters_blocks_by_autocad_object_selection(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        "civiltools.gui.dialogs.fast_listofer_dialog.DRAW_IN_AUTOCAD", True
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    fake = _FakeExtractor()
    fake.selection = {"f2"}
    dlg = FastListoferDialog(extractor=fake)
    dlg.btn_add_all.click()

    dlg._on_end()

    assert [e["handle"] for e in fake.parsed_entries] == ["F2"]
    assert fake.draw_args == ((10.0, 20.0), True)
    assert fake.draw_kwargs == {"draw_full": False}


def test_dialog_end_warns_when_selected_objects_match_no_chosen_block(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(
        QMessageBox, "warning",
        lambda parent, title, text, *a, **k: warnings.append(text),
    )
    fake = _FakeExtractor()
    fake.selection = {"ZZZZ"}
    dlg = FastListoferDialog(extractor=fake)
    dlg.btn_add_all.click()

    dlg._on_end()

    assert warnings and "None of the selected objects" in warnings[0]
    assert "pick_point" not in [c[0] for c in fake.calls]
    assert dlg.result is None


def test_dialog_new_sequence_renumbers_even_without_checkbox(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    fake = _FakeExtractor()
    dlg = FastListoferDialog(extractor=fake)
    dlg.btn_add_all.click()
    dlg.rb_new.setChecked(True)
    dlg.sp_start.setValue(1)
    dlg.cb_renumber.setChecked(False)

    dlg._on_end()

    assert ("apply_renumber", 1) in fake.calls


def test_dialog_is_shown_before_connecting_and_scanning(qtbot, monkeypatch):
    import civiltools.gui.dialogs.fast_listofer_dialog as dialog_module

    fake = _FakeExtractor()
    created: list[object] = []

    def make_extractor():
        created.append(fake)
        return fake

    monkeypatch.setattr(dialog_module, "FastListoferExtractor", make_extractor)
    dlg = FastListoferDialog()
    qtbot.addWidget(dlg)
    # Nothing slow has run yet: the window can be painted immediately.
    assert created == []
    assert dlg.extractor is None
    assert not dlg.btn_end.isEnabled()
    assert "Scanning" in dlg.lb_found.text()

    qtbot.waitUntil(lambda: dlg.extractor is fake, timeout=2000)
    assert dlg.lst_valid.count() == 2
    assert "Found 3 valid position blocks" in dlg.lb_found.text()
    assert dlg.btn_end.isEnabled()


def test_dialog_returns_to_front_when_point_pick_is_cancelled(qapp, monkeypatch):
    monkeypatch.setattr(
        "civiltools.gui.dialogs.fast_listofer_dialog.DRAW_IN_AUTOCAD", True
    )
    fake = _FakeExtractor()
    fake.pick_point = lambda: (fake.calls.append(("pick_point",)), None)[1]
    dlg = FastListoferDialog(extractor=fake)
    dlg.show()
    dlg.btn_add_all.click()
    dlg._on_end()
    assert dlg.isVisible()
    assert "draw_tables" not in [call[0] for call in fake.calls]

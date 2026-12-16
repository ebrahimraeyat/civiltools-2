"""Tests for the two rebar check dialogs in Tools -> Listofer."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QMessageBox

from civiltools.building import listofer_checks
from civiltools.gui.dialogs.rebar_check_dialog import (
    CheckRebarDrawingDialog,
    ColumnListoferCheckDialog,
)


def test_check_rebar_drawing_dialog_runs_checker_and_builds_result(qapp, monkeypatch):
    from civiltools.building import rebar_drawing_checker

    captured: dict = {}

    def fake_run(**kwargs):
        captured.update(kwargs)
        return {
            "issues": [
                listofer_checks.RebarIssue(
                    kind="TO", check="length", severity="error",
                    message="drawn length disagrees with L=", pos="3",
                    block_xy=(10.0, 20.0),
                )
            ],
        }

    monkeypatch.setattr(rebar_drawing_checker, "run", fake_run)
    dlg = CheckRebarDrawingDialog()
    dlg.sp_scale.setValue(50)
    dlg.cmb_unit.setCurrentText("mm")
    dlg.cb_pos.setChecked(True)

    dlg.btn_run.click()

    assert captured == {
        "drawing_scale": 50.0,
        "unit": "mm",
        "verbose": False,
        "mark": True,
        "pos_listofer": True,
        "draw_in_file": False,
    }
    assert dlg.result is not None
    assert dlg.result.ok is False
    assert dlg.result.headers == ["POS", "Kind", "Check", "Severity", "Message", "XY"]
    assert dlg.result.rows == [
        ["3", "TO", "length", "error", "drawn length disagrees with L=", "(10, 20)"]
    ]
    assert "1 error(s)" in dlg.result.summary


def test_check_rebar_drawing_dialog_reports_no_issues(qapp, monkeypatch):
    from civiltools.building import rebar_drawing_checker

    monkeypatch.setattr(rebar_drawing_checker, "run", lambda **kwargs: {"issues": []})
    dlg = CheckRebarDrawingDialog()

    dlg.btn_run.click()

    assert dlg.result is not None and dlg.result.ok is True
    assert dlg.result.rows == [["-", "-", "-", "-", "No drawing mistake found.", ""]]
    assert dlg.result.summary == "No drawing mistake found."


def test_column_listofer_dialog_runs_column_checker_and_builds_result(qapp, monkeypatch):
    from civiltools.building import column_rebar_listofer

    captured: dict = {}

    class _FakeExtractor:
        def warning_rows(self):
            rd = SimpleNamespace(column="C1", pos="2", des1="4T20")
            return [(rd, "N disagrees with DES1", 1)]

    def fake_run(**kwargs):
        captured.update(kwargs)
        return {
            "errors": 1,
            "infos": 0,
            "excel": Path("C:/drawings/plan.xlsx"),
            "dxf": Path("C:/drawings/plan.dxf"),
            "extractor": _FakeExtractor(),
        }

    monkeypatch.setattr(column_rebar_listofer, "run", fake_run)
    dlg = ColumnListoferCheckDialog()
    dlg.sp_scale.setValue(40)
    dlg.cb_pos.setChecked(False)
    dlg.cb_open_dxf.setChecked(True)

    dlg.btn_run.click()

    assert captured == {
        "drawing_scale": 40.0,
        "unit": "cm",
        "verbose": False,
        "pos_listofer": False,
        "open_dxf": True,
        "draw_in_file": False,
    }
    assert dlg.result is not None
    assert dlg.result.ok is False
    assert dlg.result.headers == ["Severity", "Column", "POS", "DES1", "Message"]
    assert dlg.result.rows == [["Error", "C1", "2", "4T20", "N disagrees with DES1"]]
    assert "1 error(s)" in dlg.result.summary
    assert "plan.xlsx" in dlg.result.summary


def test_check_dialog_shows_error_and_stays_open_when_autocad_fails(qapp, monkeypatch):
    from civiltools.building import rebar_drawing_checker

    messages: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "critical",
        lambda parent, title, text, *a, **k: messages.append(text),
    )

    def boom(**kwargs):
        raise RuntimeError("AutoCAD is not running")

    monkeypatch.setattr(rebar_drawing_checker, "run", boom)
    dlg = CheckRebarDrawingDialog()

    dlg.btn_run.click()

    assert dlg.result is None
    assert messages and "AutoCAD is not running" in messages[0]
    assert dlg.isVisible()

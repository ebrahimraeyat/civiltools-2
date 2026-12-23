"""Tests for the Export Steel Frame Plan to DXF command and dialog."""

from __future__ import annotations

import importlib
from pathlib import Path

from PySide6.QtWidgets import QMainWindow

from civiltools.commands import REGISTRY
from civiltools.gui.dialogs.export_steel_frame_plan_to_dxf_dialog import (
    ExportSteelFramePlanToDxfDialog,
    default_steel_plan_path,
    story_names,
)

DRAWING_COMMANDS = [
    "export_plans_to_dxf",
    "export_rebar_plans_to_dxf",
    "export_steel_frame_plan_to_dxf",
    "slab_rebar_plan",
    "dwg_to_pdf",
]


class _FakeStory:
    def __init__(self, stories: dict[str, float]):
        self._stories = stories

    def storyname_and_levels(self):
        return dict(self._stories)


class _FakeEtabs:
    def __init__(
        self,
        filename: Path | str | None = Path("C:/models/building.EDB"),
        stories: dict[str, float] | None = None,
        new_name: Path | None = None,
    ) -> None:
        self._filename = filename
        self._new_name = new_name or Path(
            "C:/models/plan/building_export_plans_to_dxf.EDB"
        )
        self.story = _FakeStory(stories or {"St-2": 6.0, "St-1": 3.0})
        self.created_folders: list[tuple[str, str]] = []

    def get_filename(self):
        if isinstance(self._filename, Exception):
            raise self._filename
        return Path(self._filename) if self._filename else None

    def get_new_filename_in_folder_and_add_name(self, folder: str, name: str):
        self.created_folders.append((folder, name))
        return Path(self._filename), self._new_name


def test_default_path_uses_the_plan_folder_and_dxf_suffix():
    etabs = _FakeEtabs()
    path = default_steel_plan_path(etabs)

    assert path == Path("C:/models/plan/building_export_plans_to_dxf.dxf")
    assert etabs.created_folders == [("plan", "export_plans_to_dxf")]


def test_default_path_is_none_for_an_unsaved_model():
    assert default_steel_plan_path(_FakeEtabs(filename=None)) is None


def test_default_path_falls_back_to_the_model_dxf_path():
    class _NoFolderHelper:
        def get_filename(self):
            return Path("C:/models/building.EDB")

    assert default_steel_plan_path(_NoFolderHelper()) == Path("C:/models/building.dxf")


def test_default_path_survives_a_failing_helper():
    class _Broken(_FakeEtabs):
        def get_new_filename_in_folder_and_add_name(self, folder, name):
            raise RuntimeError("cannot create folder")

    assert default_steel_plan_path(_Broken()) == Path("C:/models/building.dxf")


def test_story_names_returns_the_story_list():
    etabs = _FakeEtabs(stories={"St-3": 9.0, "St-2": 6.0, "St-1": 3.0})
    assert story_names(etabs) == ["St-3", "St-2", "St-1"]


def test_story_names_is_empty_without_a_story_api():
    assert story_names(object()) == []


def test_command_is_registered_under_drawing():
    assert "export_steel_frame_plan_to_dxf" in REGISTRY
    cmd = REGISTRY["export_steel_frame_plan_to_dxf"]
    assert cmd.menu_path == "Drawing"
    assert cmd.label == "Export Steel Frame Plan to DXF"
    module_path, class_name = cmd.dialog_class.rsplit(".", 1)
    cls = getattr(importlib.import_module(module_path), class_name)
    assert cls is ExportSteelFramePlanToDxfDialog


def test_drawing_menu_holds_the_drawing_commands(qapp):
    class _Owner:
        def __init__(self) -> None:
            self._window = QMainWindow()
            self.help_panel = None
            self.triggered: list[str] = []

        def menuBar(self):  # noqa: N802 - Qt API name
            return self._window.menuBar()

        def _run_command(self, command_id: str) -> None:
            self.triggered.append(command_id)

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    owner = _Owner()
    from civiltools.gui.main_window import MainWindow

    MainWindow._create_menus(owner)

    mb = owner.menuBar()
    top_actions = mb.actions()
    menus = {
        action.text().replace("&", ""): action.menu()
        for action in top_actions
        if action.menu() is not None
    }
    assert "Drawing" in menus

    drawing_actions = menus["Drawing"].actions()
    assert [action.text() for action in drawing_actions] == [
        REGISTRY[command_id].label for command_id in DRAWING_COMMANDS
    ]
    assert all(action.menu() is None for action in drawing_actions)
    assert all(
        REGISTRY[command_id].menu_path == "Drawing" for command_id in DRAWING_COMMANDS
    )
    tools = menus["Tools"]
    tools_texts = {action.text() for action in tools.actions()}
    assert not any(REGISTRY[cid].label in tools_texts for cid in DRAWING_COMMANDS)


def test_dialog_loads_ui_prefills_path_and_selects_all_stories(qtbot, tmp_path):
    etabs = _FakeEtabs(
        filename=tmp_path / "building.EDB",
        new_name=tmp_path / "plan" / "building_export_plans_to_dxf.EDB",
        stories={"St-2": 6.0, "St-1": 3.0},
    )
    dlg = ExportSteelFramePlanToDxfDialog(etabs)
    qtbot.addWidget(dlg)

    assert dlg.windowTitle() == "Export Steel Frame Plan to DXF"
    assert dlg.ui.filename.text() == str(
        tmp_path / "plan" / "building_export_plans_to_dxf.dxf"
    )
    assert dlg.ui.stories.count() == 2
    assert [item.text() for item in dlg.ui.stories.selectedItems()] == ["St-2", "St-1"]
    assert dlg.ui.trim_intersections.isChecked()
    assert dlg.ui.open_checkbox.isChecked()
    assert not dlg.ui.draw_centerline.isChecked()
    assert not dlg.ui.draw_column_labels.isChecked()


def test_dialog_forwards_options_and_selected_stories(qtbot, tmp_path, monkeypatch):
    import civiltools.gui.dialogs.export_steel_frame_plan_to_dxf_dialog as module

    calls: list[tuple] = []
    monkeypatch.setattr(
        module,
        "_export_steel_frame_plan",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    etabs = _FakeEtabs(
        filename=tmp_path / "building.EDB",
        new_name=tmp_path / "plan" / "building_export_plans_to_dxf.EDB",
        stories={"St-2": 6.0, "St-1": 3.0},
    )
    dlg = ExportSteelFramePlanToDxfDialog(etabs)
    qtbot.addWidget(dlg)

    # All stories selected: the exporter's own "all stories" default is used.
    dlg._export()
    args, kwargs = calls[0]
    assert args[0] is etabs
    assert args[1] == tmp_path / "plan" / "building_export_plans_to_dxf.dxf"
    assert kwargs == {
        "open_file": True,
        "stories": None,
        "trim_intersections": True,
        "draw_centerline": False,
        "draw_column_labels": False,
    }
    assert dlg.result is not None
    assert dlg.result.ok is True
    assert str(tmp_path / "plan" / "building_export_plans_to_dxf.dxf") in dlg.result.summary

    # Only one story selected: it is passed explicitly.
    dlg.ui.stories.clearSelection()
    dlg.ui.stories.item(0).setSelected(True)
    dlg.ui.trim_intersections.setChecked(False)
    dlg.ui.draw_centerline.setChecked(True)
    dlg.ui.draw_column_labels.setChecked(True)
    dlg.ui.open_checkbox.setChecked(False)
    dlg._export()
    args, kwargs = calls[1]
    assert kwargs == {
        "open_file": False,
        "stories": ["St-2"],
        "trim_intersections": False,
        "draw_centerline": True,
        "draw_column_labels": True,
    }


def test_dialog_requires_a_story_when_the_list_is_shown(qtbot, tmp_path, monkeypatch):
    import civiltools.gui.dialogs.export_steel_frame_plan_to_dxf_dialog as module

    warnings: list[str] = []
    calls: list[tuple] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )
    monkeypatch.setattr(
        module, "_export_steel_frame_plan", lambda *args, **kwargs: calls.append(args)
    )
    etabs = _FakeEtabs(
        filename=tmp_path / "building.EDB",
        new_name=tmp_path / "plan" / "building_export_plans_to_dxf.EDB",
    )
    dlg = ExportSteelFramePlanToDxfDialog(etabs)
    qtbot.addWidget(dlg)

    dlg.ui.stories.clearSelection()
    dlg._export()

    assert calls == []
    assert warnings and "story" in warnings[0].lower()


def test_dialog_requires_an_output_file(qtbot, monkeypatch):
    import civiltools.gui.dialogs.export_steel_frame_plan_to_dxf_dialog as module

    warnings: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2]),
    )
    dlg = ExportSteelFramePlanToDxfDialog(None)
    qtbot.addWidget(dlg)

    dlg.ui.filename.clear()
    dlg._export()

    assert warnings and "output file" in warnings[0].lower()


def test_export_helper_calls_the_library_exporter(monkeypatch, tmp_path):
    import etabs_api.etabs_api_export as export_pkg

    from civiltools.gui.dialogs.export_steel_frame_plan_to_dxf_dialog import (
        _export_steel_frame_plan,
    )

    calls: list[dict] = []
    monkeypatch.setattr(
        export_pkg,
        "export_steel_frame_plan_to_dxf",
        lambda **kwargs: calls.append(kwargs),
    )
    etabs = object()
    target = tmp_path / "out" / "plan.dxf"
    _export_steel_frame_plan(
        etabs,
        target,
        open_file=True,
        stories=["St-1"],
        trim_intersections=True,
        draw_centerline=False,
        draw_column_labels=True,
    )

    assert calls == [
        {
            "etabs": etabs,
            "filename": target,
            "Open_file": True,
            "stories": ["St-1"],
            "trim_intersections": True,
            "draw_centerline": False,
            "draw_column_labels": True,
        }
    ]


def test_dialog_reports_export_error(qtbot, tmp_path, monkeypatch):
    import civiltools.gui.dialogs.export_steel_frame_plan_to_dxf_dialog as module

    errors: list[str] = []
    monkeypatch.setattr(
        module.QMessageBox,
        "critical",
        lambda *args, **kwargs: errors.append(args[2]),
    )

    def _fail(*args, **kwargs):
        raise RuntimeError("bridge layer error")

    monkeypatch.setattr(module, "_export_steel_frame_plan", _fail)
    etabs = _FakeEtabs(
        filename=tmp_path / "building.EDB",
        new_name=tmp_path / "plan" / "building_export_plans_to_dxf.EDB",
    )
    dlg = ExportSteelFramePlanToDxfDialog(etabs)
    qtbot.addWidget(dlg)

    dlg._export()

    assert errors == ["bridge layer error"]
    assert dlg.result is None

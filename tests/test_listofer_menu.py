"""Tools -> Listofer submenu holds the two existing and two check commands."""

from __future__ import annotations

import importlib

from PySide6.QtWidgets import QMainWindow

from civiltools.commands import REGISTRY
from civiltools.gui.icons import COMMAND_ICONS
from civiltools.gui.main_window import MainWindow

LISTOFER_COMMANDS = [
    "extract_rebars",
    "fast_listofer",
    "check_rebar_drawing",
    "column_listofer",
]


def test_four_listofer_commands_are_registered_in_the_submenu():
    for command_id in LISTOFER_COMMANDS:
        cmd = REGISTRY[command_id]
        assert cmd.menu_path == "Tools/Listofer"
        assert cmd.requires_etabs is False
        assert command_id in COMMAND_ICONS
        module_path, class_name = cmd.dialog_class.rsplit(".", 1)
        cls = getattr(importlib.import_module(module_path), class_name)
        assert cls.__name__ == class_name


def test_tools_menu_builds_the_listofer_submenu_with_all_four_commands(qapp):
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
            # Other menu callbacks are not exercised by this test.
            return lambda *args, **kwargs: None

    owner = _Owner()
    MainWindow._create_menus(owner)

    # Keep the menu bar and action wrappers alive while walking the menus
    # (PySide garbage-collects menu wrappers returned from action.menu()).
    mb = owner.menuBar()
    top_actions = mb.actions()
    menus = {
        action.text().replace("&", ""): action.menu()
        for action in top_actions
        if action.menu() is not None
    }
    assert "Tools" in menus
    tools = menus["Tools"]
    tools_actions = tools.actions()
    submenus = {
        action.text().replace("&", ""): action.menu()
        for action in tools_actions
        if action.menu() is not None
    }
    assert "Listofer" in submenus
    listofer_actions = submenus["Listofer"].actions()
    actions = listofer_actions
    assert [action.text() for action in actions] == [
        REGISTRY[command_id].label for command_id in LISTOFER_COMMANDS
    ]
    assert actions[0].menu() is None

    actions[2].trigger()
    assert owner.triggered == ["check_rebar_drawing"]

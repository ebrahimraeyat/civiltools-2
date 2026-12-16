"""Rebar drawing check commands in the Tools -> Listofer submenu."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class CheckRebarDrawingCommand(BaseCommand):
    command_id = "check_rebar_drawing"
    label = "Check Rebar Drawing"
    menu_path = "Tools/Listofer"
    tooltip = (
        "Check the open AutoCAD rebar drawing (U-bars and closed stirrups) "
        "against the annotation blocks and mark the mistakes"
    )
    dialog_class = (
        "civiltools.gui.dialogs.rebar_check_dialog.CheckRebarDrawingDialog"
    )
    requires_etabs = False

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title=cls.label, ok=True)


@register
class ColumnListoferCheckCommand(BaseCommand):
    command_id = "column_listofer"
    label = "Column Listofer (Check)"
    menu_path = "Tools/Listofer"
    tooltip = (
        "Read the open AutoCAD column drawing, check its rebar annotations "
        "against the drawing and export the column listofer (Excel + DXF)"
    )
    dialog_class = (
        "civiltools.gui.dialogs.rebar_check_dialog.ColumnListoferCheckDialog"
    )
    requires_etabs = False

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title=cls.label, ok=True)

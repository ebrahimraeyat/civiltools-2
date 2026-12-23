"""Export beam rebar plans to DXF command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class ExportRebarPlansToDxfCommand(BaseCommand):
    command_id = "export_rebar_plans_to_dxf"
    label = "Export Rebar Plans to DXF"
    menu_path = "Drawing"
    tooltip = "Draw beam rebar plans with the design moments and write them to a DXF"
    dialog_class = (
        "civiltools.gui.dialogs.export_rebar_plans_to_dxf_dialog."
        "ExportRebarPlansToDxfDialog"
    )

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Export Rebar Plans to DXF", ok=True)

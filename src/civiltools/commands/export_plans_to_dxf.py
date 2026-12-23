"""Export story plans to DXF command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class ExportPlansToDxfCommand(BaseCommand):
    command_id = "export_plans_to_dxf"
    label = "Export Plans to DXF"
    menu_path = "Drawing"
    tooltip = "Draw every story plan and write it to a single DXF file"
    dialog_class = (
        "civiltools.gui.dialogs.export_plans_to_dxf_dialog.ExportPlansToDxfDialog"
    )

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Export Plans to DXF", ok=True)

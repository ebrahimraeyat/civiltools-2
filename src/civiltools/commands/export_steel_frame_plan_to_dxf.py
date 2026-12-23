"""Export steel frame plan to DXF command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class ExportSteelFramePlanToDxfCommand(BaseCommand):
    command_id = "export_steel_frame_plan_to_dxf"
    label = "Export Steel Frame Plan to DXF"
    menu_path = "Drawing"
    tooltip = (
        "Draw the steel frame plan (hatched main beams, secondary beams, columns "
        "and connections) and write it to a DXF file"
    )
    dialog_class = (
        "civiltools.gui.dialogs.export_steel_frame_plan_to_dxf_dialog."
        "ExportSteelFramePlanToDxfDialog"
    )

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Export Steel Frame Plan to DXF", ok=True)

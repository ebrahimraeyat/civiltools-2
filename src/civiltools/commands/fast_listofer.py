"""Fast listofer command registration (AutoCAD-only, no ETABS needed)."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class FastListoferCommand(BaseCommand):
    command_id = "fast_listofer"
    label = "Listofer (No Check)"
    menu_path = "Tools/Listofer"
    tooltip = (
        "Read the rebar annotation blocks and draw the listofer table "
        "without checking the drawing; save same-name Excel and DXF files"
    )
    dialog_class = "civiltools.gui.dialogs.fast_listofer_dialog.FastListoferDialog"
    requires_etabs = False

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Fast Listofer", ok=True)

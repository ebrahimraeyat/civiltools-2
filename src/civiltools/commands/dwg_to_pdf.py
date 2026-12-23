"""DWG to PDF command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class DwgToPdfCommand(BaseCommand):
    command_id = "dwg_to_pdf"
    label = "DWG to PDF"
    menu_path = "Drawing"
    tooltip = "Plot the selected AutoCAD title blocks to one merged PDF"
    dialog_class = "civiltools.gui.dialogs.dwg_to_pdf_dialog.DwgToPdfDialog"
    # AutoCAD, not ETABS: the command must work with no model connected.
    requires_etabs = False

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="DWG to PDF", ok=True)

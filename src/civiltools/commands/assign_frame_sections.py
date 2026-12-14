"""Assign frame sections command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class AssignFrameSectionsCommand(BaseCommand):
    command_id = "assign_frame_sections"
    label = "Assign Frame Sections"
    menu_path = "Assign"
    tooltip = "Assign an existing frame section to the selected beams or columns"
    dialog_class = (
        "civiltools.gui.dialogs.assign_frame_sections_dialog.AssignFrameSectionsDialog"
    )

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Assign Frame Sections", ok=True)

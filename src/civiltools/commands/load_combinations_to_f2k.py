"""Add load combinations to a SAFE .F2K file command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class LoadCombinationsToF2kCommand(BaseCommand):
    command_id = "load_combinations_to_f2k"
    label = "Load Combinations to F2K"
    menu_path = "Define"
    tooltip = "Append the selected load combinations to an existing SAFE .F2K file"
    dialog_class = (
        "civiltools.gui.dialogs.load_combinations_to_f2k_dialog."
        "LoadCombinationsToF2kDialog"
    )

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Load Combinations to F2K", ok=True)

"""Create load combinations for nonlinear deflection command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class NonlinearDeflectionCombinationsCommand(BaseCommand):
    command_id = "nonlinear_deflection_combinations"
    label = "Load Combinations for Nonlinear Deflection"
    menu_path = "Define"
    tooltip = "Create the nonlinear load cases and the deflection1/deflection2 combos"
    dialog_class = (
        "civiltools.gui.dialogs.nonlinear_deflection_combinations_dialog."
        "NonlinearDeflectionCombinationsDialog"
    )

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(
            title="Load Combinations for Nonlinear Deflection", ok=True
        )

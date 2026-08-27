"""Concrete member optimization command — opens the Optimization dialog."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class ConcreteOptimizationCommand(BaseCommand):
    command_id = "optimization"
    label = "Concrete Optimization"
    menu_path = "Tools"
    tooltip = (
        "Optimize beam/column sections and rebar against live ETABS analysis "
        "and concrete design results"
    )
    table_model = "PandasModel"
    dialog_class = "civiltools.gui.dialogs.optimization_dialog.OptimizationDialog"

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        # The dialog runs the optimization and assembles the final CommandResult.
        return CommandResult(title="Concrete Optimization", ok=True)

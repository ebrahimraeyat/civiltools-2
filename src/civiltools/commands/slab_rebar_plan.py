"""Slab Rebar Plan command — generate DXF plans with optimized reinforcement.

Command registration for "Slab Rebar Plan" under the Drawing menu.
"""

from __future__ import annotations

from typing import Any

from civiltools.commands.base import BaseCommand, CommandResult
from civiltools.commands import register


@register
class SlabRebarPlanCommand(BaseCommand):
    """Generate DXF floor plans with optimized slab rebar layout."""

    command_id = "slab_rebar_plan"
    label = "Slab Rebar Plan"
    menu_path = "Drawing"
    tooltip = (
        "Optimize slab reinforcement from ETABS design data, export DXF plans "
        "and the station summary table"
    )
    table_model = "PandasModel"  # Station summary table returned by the dialog
    dialog_class = "civiltools.gui.dialogs.slab_rebar_plan_dialog.SlabRebarPlanDialog"
    requires_etabs = True

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        """Execute is a no-op; dialog handles all logic and returns result on accept."""
        return CommandResult(title="Slab Rebar Plan", ok=True)

"""Slab deflection control command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class SlabDeflectionCommand(BaseCommand):
    command_id = "slab_deflection"
    label = "Slab Deflection"
    menu_path = "Control"
    tooltip = "Check one floor's deflection with cracked-section nonlinear analysis"
    dialog_class = "civiltools.gui.dialogs.slab_deflection_dialog.SlabDeflectionDialog"

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Slab Deflection", ok=True)

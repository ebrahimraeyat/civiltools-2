"""Create a push load combination command."""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class CreatePushLoadCombinationCommand(BaseCommand):
    command_id = "create_push_load_combination"
    label = "Create Push Combo"
    menu_path = "Define"
    tooltip = "Create a pushover load combination from the model's combinations"
    dialog_class = (
        "civiltools.gui.dialogs.push_load_combination_dialog.PushLoadCombinationDialog"
    )

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Create Push Load Combination", ok=True)

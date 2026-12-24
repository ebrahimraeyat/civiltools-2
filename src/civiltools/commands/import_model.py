"""Import ETABS model into the 3D viewer (and export IFC).

Ported from py_widget/import_model.py.
"""

from __future__ import annotations

from typing import Any

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandResult


@register
class ImportModelCommand(BaseCommand):
    command_id = "import_model"
    label = "Import ETABS Model"
    menu_path = "Tools"
    tooltip = "Import ETABS model elements into the 3D viewer and export IFC"
    dialog_class = "civiltools.gui.dialogs.import_model_dialog.ImportModelDialog"

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        return CommandResult(title="Import ETABS Model", ok=True)

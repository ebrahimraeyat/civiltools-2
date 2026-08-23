"""Zip files command — bundle EDB/DWG/FDB/PDF files from a folder into a zip archive."""

from __future__ import annotations

from typing import Any

from civiltools.commands.base import BaseCommand, CommandResult
from civiltools.commands import register


@register
class ZipFilesCommand(BaseCommand):
    command_id = "zip_files"
    label = "Zip Files"
    menu_path = "Tools"
    tooltip = "Zip EDB/DWG/FDB/PDF (or custom extension) files from a folder"
    dialog_class = "civiltools.gui.dialogs.zip_files_dialog.ZipFilesDialog"

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        # Interaction happens entirely inside the dialog; never called directly.
        return CommandResult(title="Zip Files", ok=True)

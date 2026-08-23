"""
Zip files dialog.

Lets the user pick a folder (defaulting to the current ETABS model's
folder), choose which file extensions to look for (EDB/DWG/FDB/PDF by
default, editable), select the matching files, and zip them with an
optional prefix/suffix via ``etabs_api.python_functions.zip_files``.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from etabs_api.python_functions import zip_files

from civiltools.commands.base import CommandResult

DEFAULT_EXTENSIONS = ["EDB", "DWG", "FDB", "PDF"]


class ZipFilesDialog(QDialog):
    """Select files by extension from a folder and zip them."""

    def __init__(self, etabs, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._result: CommandResult | None = None
        self._last_output: Path | None = None

        self.setWindowTitle("Zip Files")
        self.resize(460, 560)

        layout = QVBoxLayout(self)

        # ── Folder ────────────────────────────────────────────────
        layout.addWidget(QLabel("Folder:"))
        folder_row = QHBoxLayout()
        self._folder_edit = QLineEdit(self._default_folder())
        self._folder_edit.editingFinished.connect(self._refresh_files)
        self._browse_button = QPushButton("Browse…")
        self._browse_button.clicked.connect(self._browse_folder)
        folder_row.addWidget(self._folder_edit)
        folder_row.addWidget(self._browse_button)
        layout.addLayout(folder_row)

        self._recursive_check = QCheckBox("Include subfolders (recursive)")
        self._recursive_check.setChecked(True)
        self._recursive_check.toggled.connect(self._refresh_files)
        layout.addWidget(self._recursive_check)

        self._preserve_structure_check = QCheckBox("Preserve folder structure in zip")
        self._preserve_structure_check.setChecked(True)
        layout.addWidget(self._preserve_structure_check)

        # ── Extensions ────────────────────────────────────────────
        layout.addWidget(QLabel("File extensions (checked ones are searched for):"))
        self._ext_list = QListWidget()
        self._ext_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._ext_list.setMaximumHeight(110)
        for ext in DEFAULT_EXTENSIONS:
            self._add_extension_item(ext)
        self._ext_list.itemChanged.connect(self._refresh_files)
        layout.addWidget(self._ext_list)

        ext_row = QHBoxLayout()
        self._new_ext_edit = QLineEdit()
        self._new_ext_edit.setPlaceholderText("Add extension, e.g. DOCX")
        self._add_ext_button = QPushButton("Add")
        self._add_ext_button.clicked.connect(self._on_add_extension)
        self._remove_ext_button = QPushButton("Remove Selected")
        self._remove_ext_button.clicked.connect(self._on_remove_extension)
        ext_row.addWidget(self._new_ext_edit)
        ext_row.addWidget(self._add_ext_button)
        ext_row.addWidget(self._remove_ext_button)
        layout.addLayout(ext_row)

        # ── Matching files ────────────────────────────────────────
        files_header_row = QHBoxLayout()
        files_header_row.addWidget(QLabel("Matching files (checked ones are zipped):"))
        files_header_row.addStretch()
        self._refresh_button = QPushButton("Refresh")
        self._refresh_button.clicked.connect(self._refresh_files)
        files_header_row.addWidget(self._refresh_button)
        layout.addLayout(files_header_row)
        self._files_list = QListWidget()
        layout.addWidget(self._files_list)

        # ── Prefix / suffix ───────────────────────────────────────
        prefix_row = QHBoxLayout()
        prefix_row.addWidget(QLabel("Prefix:"))
        self._prefix_edit = QLineEdit()
        prefix_row.addWidget(self._prefix_edit)
        prefix_row.addWidget(QLabel("Suffix:"))
        self._suffix_edit = QLineEdit(f"_{date.today():%Y%m%d}")
        prefix_row.addWidget(self._suffix_edit)
        layout.addLayout(prefix_row)

        # ── Actions ───────────────────────────────────────────────
        self._zip_button = QPushButton("Zip Selected Files")
        self._zip_button.clicked.connect(self._zip_selected)
        layout.addWidget(self._zip_button)

        bbox = QDialogButtonBox()
        bbox.addButton("Close", QDialogButtonBox.ButtonRole.AcceptRole)
        bbox.accepted.connect(self._on_close)
        layout.addWidget(bbox)

        self._refresh_files()

    # ── Helpers ───────────────────────────────────────────────────

    def _default_folder(self) -> str:
        if self._etabs is not None:
            try:
                return str(self._etabs.get_filepath())
            except Exception:
                pass
        return ""

    def _add_extension_item(self, ext: str, checked: bool = True) -> None:
        item = QListWidgetItem(ext.strip().upper())
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._ext_list.addItem(item)

    def _folder_path(self) -> Path | None:
        text = self._folder_edit.text().strip()
        return Path(text) if text else None

    def _archive_stem(self, folder: Path) -> str:
        if self._etabs is not None:
            try:
                return self._etabs.get_file_name_without_suffix()
            except Exception:
                pass
        return folder.name

    def _checked_extensions(self) -> set[str]:
        exts = set()
        for i in range(self._ext_list.count()):
            item = self._ext_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                exts.add(item.text().strip().upper())
        return exts

    def _refresh_files(self) -> None:
        self._files_list.clear()
        folder = self._folder_path()
        exts = self._checked_extensions()
        if folder is None or not folder.is_dir() or not exts:
            return

        if self._recursive_check.isChecked():
            candidates = list(folder.rglob("*"))
        else:
            candidates = list(folder.iterdir())
            # Always surface the backups folder too, even outside recursive search.
            for entry in folder.iterdir():
                if entry.is_dir() and entry.name.lower().startswith("backup"):
                    candidates.extend(entry.rglob("*"))

        names = sorted(
            str(p.relative_to(folder)) for p in candidates
            if p.is_file() and p.suffix.lstrip(".").upper() in exts
        )
        for name in names:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            is_backup = any(part.lower().startswith("backup") for part in Path(name).parts[:-1])
            item.setCheckState(Qt.CheckState.Unchecked if is_backup else Qt.CheckState.Checked)
            self._files_list.addItem(item)

    # ── Slots ─────────────────────────────────────────────────────

    def _browse_folder(self) -> None:
        start = self._folder_edit.text() or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "Select Folder", start)
        if d:
            self._folder_edit.setText(d)
            self._refresh_files()

    def _on_add_extension(self) -> None:
        text = self._new_ext_edit.text().strip().lstrip(".").upper()
        if not text:
            return
        existing = {self._ext_list.item(i).text() for i in range(self._ext_list.count())}
        if text in existing:
            QMessageBox.information(self, "Extension Exists", f"'{text}' is already in the list.")
            return
        self._add_extension_item(text)
        self._new_ext_edit.clear()
        self._refresh_files()

    def _on_remove_extension(self) -> None:
        for item in self._ext_list.selectedItems():
            self._ext_list.takeItem(self._ext_list.row(item))
        self._refresh_files()

    def _zip_selected(self) -> None:
        folder = self._folder_path()
        if folder is None or not folder.is_dir():
            QMessageBox.warning(self, "Invalid Folder", "Select a valid folder first.")
            return
        checked_names = [
            self._files_list.item(i).text()
            for i in range(self._files_list.count())
            if self._files_list.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not checked_names:
            QMessageBox.information(self, "Nothing Selected", "Select at least one file to zip.")
            return

        prefix = self._prefix_edit.text().strip()
        suffix = self._suffix_edit.text().strip()
        # Always archive into the searched folder itself, even for files found in subfolders.
        output_path = folder / f"{prefix}{self._archive_stem(folder)}{suffix}.zip"

        try:
            output_file = zip_files(
                filenames=[folder / name for name in checked_names],
                etabs=self._etabs,
                output_path=output_path,
                preserve_structure=self._preserve_structure_check.isChecked(),
            )
        except Exception as exc:
            QMessageBox.critical(self, "Zip Failed", str(exc))
            return

        self._last_output = output_file
        QMessageBox.information(self, "Zip Created", f"Created:\n{output_file}")

    def _on_close(self) -> None:
        self._result = CommandResult(
            title="Zip Files",
            ok=True,
            summary=f"Created {self._last_output.name}" if self._last_output else "No archive created.",
        )
        self.accept()

    @property
    def result(self) -> CommandResult | None:
        return self._result

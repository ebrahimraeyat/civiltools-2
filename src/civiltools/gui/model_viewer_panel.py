"""Main-window 3D model viewer panel.

Hosts the OCC viewer for models imported from ETABS (the FreeCAD original
showed the imported model in the FreeCAD main window after its options dialog
closed).  Provides view presets and IFC export next to the model.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from civiltools.core import BuildingModel


class ModelViewerPanel(QWidget):
    """Tab widget showing an imported BuildingModel in 3D."""

    _is_model_viewer = True

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._model: BuildingModel | None = None
        self._ifc_path: Path | None = None
        self._viewer = None
        self._pending_load = False

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        self._status = QLabel("No model imported.")
        self._status.setWordWrap(True)
        bar.addWidget(self._status, 1)

        self.btn_fit = QPushButton("Fit")
        self.btn_fit.setToolTip("Fit the model in the view")
        self.btn_fit.clicked.connect(lambda: self._with_viewer("view_fit"))
        bar.addWidget(self.btn_fit)

        self.btn_iso = QPushButton("Iso")
        self.btn_iso.setToolTip("Isometric view")
        self.btn_iso.clicked.connect(lambda: self._with_viewer("view_iso"))
        bar.addWidget(self.btn_iso)

        self.btn_top = QPushButton("Top")
        self.btn_top.setToolTip("Top view")
        self.btn_top.clicked.connect(lambda: self._with_viewer("view_top"))
        bar.addWidget(self.btn_top)

        self.btn_front = QPushButton("Front")
        self.btn_front.setToolTip("Front view")
        self.btn_front.clicked.connect(lambda: self._with_viewer("view_front"))
        bar.addWidget(self.btn_front)

        self.btn_wireframe = QPushButton("Wireframe")
        self.btn_wireframe.setCheckable(True)
        self.btn_wireframe.setToolTip("Toggle wireframe / shaded display")
        self.btn_wireframe.clicked.connect(self._on_wireframe)
        bar.addWidget(self.btn_wireframe)

        self.btn_export_ifc = QPushButton("Export IFC…")
        self.btn_export_ifc.setToolTip("Save the imported model as an IFC4 file")
        self.btn_export_ifc.setEnabled(False)
        self.btn_export_ifc.clicked.connect(self._on_export_ifc)
        bar.addWidget(self.btn_export_ifc)
        root.addLayout(bar)

        self._host = QWidget(self)
        self._viewer_layout = QVBoxLayout(self._host)
        self._viewer_layout.setContentsMargins(0, 0, 0, 0)
        self._placeholder = QLabel("Import a model to preview it here.")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._viewer_layout.addWidget(self._placeholder)
        root.addWidget(self._host, 1)

        self.setMinimumSize(640, 420)

    # ── Public API ───────────────────────────────────────────────────

    @property
    def model(self) -> BuildingModel | None:
        return self._model

    @property
    def viewer(self):
        return self._viewer

    def show_model(self, model: BuildingModel) -> None:
        """Display *model* in the main-window viewer tab."""
        self._model = model
        self._pending_load = True
        self._update_status(model)
        self.btn_export_ifc.setEnabled(True)
        QTimer.singleShot(0, self._load_model)

    def export_ifc_to(self, path: Path | str) -> Path:
        if self._model is None:
            raise RuntimeError("No model imported.")
        from civiltools.core.ifc_export import export_ifc

        exported = export_ifc(self._model, path)
        self._ifc_path = exported
        self._status.setText(f"IFC exported: {exported}")
        return exported

    # ── Qt events ────────────────────────────────────────────────────

    def showEvent(self, event):  # noqa: N802 - Qt API name
        super().showEvent(event)
        if self._pending_load:
            QTimer.singleShot(0, self._load_model)

    # ── Viewer lifecycle ─────────────────────────────────────────────

    def _ensure_viewer(self):
        if self._viewer is not None:
            return self._viewer
        try:
            from civiltools.viewer.occ_widget import OccViewerWidget
        except Exception as exc:  # noqa: BLE001 - OCC may be unavailable
            self._placeholder.setText(f"3D viewer unavailable: {exc}")
            return None
        self._viewer_layout.removeWidget(self._placeholder)
        self._placeholder.hide()
        self._viewer = OccViewerWidget(self._host)
        self._viewer_layout.addWidget(self._viewer)
        self._viewer.show()
        return self._viewer

    def _load_model(self):
        if not self._pending_load or self._model is None:
            return
        if not self.isVisible():
            return
        viewer = self._ensure_viewer()
        if viewer is None:
            self._pending_load = False
            return
        try:
            if not viewer.is_initialized:
                viewer.init_viewer()
            viewer.load_model(self._model)
        except Exception as exc:  # noqa: BLE001 - surfaced in the panel
            self._placeholder.setText(f"3D viewer unavailable: {exc}")
            self._placeholder.show()
        self._pending_load = False

    def _with_viewer(self, action: str):
        viewer = self._viewer
        if viewer is not None and viewer.is_initialized:
            getattr(viewer, action)()

    def _on_wireframe(self, checked: bool):
        viewer = self._viewer
        if viewer is not None and viewer.is_initialized:
            state = viewer.toggle_wireframe()
            self.btn_wireframe.setChecked(bool(state))
        else:
            self.btn_wireframe.setChecked(False)

    # ── Status / export ──────────────────────────────────────────────

    def _update_status(self, model: BuildingModel):
        counts: dict[str, int] = {}
        for element in model.elements:
            counts[element.element_type] = counts.get(element.element_type, 0) + 1
        parts = ", ".join(f"{count} {kind}" for kind, count in sorted(counts.items()))
        name = model.project_name or "ETABS model"
        if parts:
            self._status.setText(f"Imported {name}: {parts}.")
        else:
            self._status.setText(
                f"No elements imported from {name} "
                "(check the element types and ETABS selection)."
            )

    def _on_export_ifc(self):
        if self._model is None:
            return
        default_name = f"{self._model.project_name or 'model'}.ifc"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export IFC", default_name, "IFC Files (*.ifc)",
        )
        if not path:
            return
        if not path.lower().endswith(".ifc"):
            path += ".ifc"
        try:
            self.export_ifc_to(path)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QMessageBox.critical(self, "Export IFC", str(exc))

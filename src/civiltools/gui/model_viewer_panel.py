"""Main-window 3D model viewer panel.

Hosts the OCC viewer for models imported from ETABS (the FreeCAD original
showed the imported model in the FreeCAD main window after its options dialog
closed).  Provides view presets and IFC export next to the model, plus the
wall-drawing workflow ported from ``py_widget/assign/wall_load_on_frames.py``:

* a storey plan view beside the 3D view (storey navigation, beam selection
  with AutoCAD window/crossing box rules);
* wall options (load pattern, interior/facade mass, opening ratio, auto /
  override height, parapet, none-beam height, segment distances);
* drawing walls on the selected beams and transferring their loads to ETABS.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from civiltools.config import Settings
from civiltools.core import BeamWall, BuildingModel
from civiltools.core.wall_loads import (
    DEFAULT_MASS_FACADE,
    DEFAULT_MASS_INTERIOR,
    DEFAULT_NONE_BEAM_H,
    DEFAULT_OPENING_RATIO,
    DEFAULT_PARAPET,
    DEFAULT_USER_HEIGHT,
    WallDrawOptions,
    draw_walls_on_beams,
    remove_walls,
    set_wall_height,
    wall_indices_on_floors,
)
from civiltools.gui.plan_view_widget import PlanViewWidget


class ModelViewerPanel(QWidget):
    """Tab widget showing an imported BuildingModel in 3D and plan."""

    _is_model_viewer = True

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._model: BuildingModel | None = None
        self._ifc_path: Path | None = None
        self._viewer = None
        self._pending_load = False
        self._etabs = None
        self._story_names: list[str] = []
        self._selected: list[str] = []
        self._selected_walls: list[int] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # ── Top toolbar ─────────────────────────────────────────────
        bar = QHBoxLayout()
        self._status = QLabel("No model imported.")
        self._status.setWordWrap(True)
        bar.addWidget(self._status, 1)

        self.btn_fit = QPushButton("Fit")
        self.btn_fit.setToolTip("Fit the model in the views")
        self.btn_fit.clicked.connect(self._on_fit)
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

        self.btn_wall_mode = QPushButton("Wall Mode")
        self.btn_wall_mode.setCheckable(True)
        self.btn_wall_mode.setToolTip(
            "Wall drawing mode (on by default): left click / drag selects beams "
            "and drawn walls in the plan and 3D view; right-click a wall in 3D "
            "to change its height; Delete removes selected walls; right-drag "
            "rotates in 3D, middle-drag pans, wheel zooms. Uncheck to rotate "
            "with the left button."
        )
        self.btn_wall_mode.toggled.connect(self._on_wall_mode)
        bar.addWidget(self.btn_wall_mode)

        self.btn_export_ifc = QPushButton("Export IFC…")
        self.btn_export_ifc.setToolTip("Save the imported model as an IFC4 file")
        self.btn_export_ifc.setEnabled(False)
        self.btn_export_ifc.clicked.connect(self._on_export_ifc)
        bar.addWidget(self.btn_export_ifc)
        root.addLayout(bar)

        # ── Split: 3D view | storey plan ────────────────────────────
        splitter = QSplitter(Qt.Orientation.Horizontal, self)

        self._host = QWidget(splitter)
        self._viewer_layout = QVBoxLayout(self._host)
        self._viewer_layout.setContentsMargins(0, 0, 0, 0)
        self._placeholder = QLabel("Import a model to preview it here.")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._viewer_layout.addWidget(self._placeholder)
        splitter.addWidget(self._host)

        plan_side = QWidget(splitter)
        plan_layout = QVBoxLayout(plan_side)
        plan_layout.setContentsMargins(0, 0, 0, 0)
        plan_layout.setSpacing(4)

        nav = QHBoxLayout()
        nav.addWidget(QLabel("Storey:"))
        self.btn_prev_story = QPushButton("<")
        self.btn_prev_story.setToolTip("Previous storey")
        self.btn_prev_story.setFixedWidth(28)
        self.btn_prev_story.clicked.connect(lambda: self._step_story(-1))
        nav.addWidget(self.btn_prev_story)
        self.story_combo = QComboBox()
        self.story_combo.setMinimumWidth(110)
        self.story_combo.currentTextChanged.connect(self._on_story_changed)
        nav.addWidget(self.story_combo, 1)
        self.btn_next_story = QPushButton(">")
        self.btn_next_story.setToolTip("Next storey")
        self.btn_next_story.setFixedWidth(28)
        self.btn_next_story.clicked.connect(lambda: self._step_story(1))
        nav.addWidget(self.btn_next_story)
        plan_layout.addLayout(nav)

        self.plan_view = PlanViewWidget(plan_side)
        self.plan_view.selectionChanged.connect(self._on_plan_selection)
        self.plan_view.storyChanged.connect(self._on_plan_story_changed)
        plan_layout.addWidget(self.plan_view, 1)
        splitter.addWidget(plan_side)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)

        # ── Wall options ────────────────────────────────────────────
        root.addWidget(self._build_wall_options())

        # ── Footer: selection count ─────────────────────────────────
        footer = QHBoxLayout()
        self.selection_label = QLabel("Selected beams: 0")
        footer.addWidget(self.selection_label, 1)
        self.walls_label = QLabel("Walls drawn: 0")
        footer.addWidget(self.walls_label)
        root.addLayout(footer)

        self.setMinimumSize(640, 420)
        self._update_story_buttons()
        self._update_wall_buttons()
        # Beam selection is the main interaction in this tab: start in wall mode.
        self.btn_wall_mode.setChecked(True)

    def _build_wall_options(self) -> QGroupBox:
        box = QGroupBox("Wall on selected beams")
        grid = QGridLayout(box)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)

        self.wall_loadpat_combo = QComboBox()
        self.wall_loadpat_combo.setEditable(True)
        self.wall_loadpat_combo.setMinimumWidth(110)
        self.wall_loadpat_combo.setToolTip(
            "ETABS load pattern the wall gravity load is assigned to"
        )
        grid.addWidget(QLabel("Load pattern"), 0, 0)
        grid.addWidget(self.wall_loadpat_combo, 0, 1)

        self.radio_interior = QRadioButton("Interior wall")
        self.radio_interior.setChecked(True)
        self.radio_facade = QRadioButton("Facade wall")
        self.interior_mass_spin = QDoubleSpinBox()
        self.interior_mass_spin.setRange(0.1, 5000.0)
        self.interior_mass_spin.setDecimals(1)
        self.interior_mass_spin.setSingleStep(5.0)
        self.interior_mass_spin.setValue(DEFAULT_MASS_INTERIOR)
        self.interior_mass_spin.setToolTip("Interior wall mass per area (kg/m²)")
        self.facade_mass_spin = QDoubleSpinBox()
        self.facade_mass_spin.setRange(0.1, 5000.0)
        self.facade_mass_spin.setDecimals(1)
        self.facade_mass_spin.setSingleStep(5.0)
        self.facade_mass_spin.setValue(DEFAULT_MASS_FACADE)
        self.facade_mass_spin.setToolTip("Facade wall mass per area (kg/m²)")
        self.opening_spin = QDoubleSpinBox()
        self.opening_spin.setRange(0.0, 0.95)
        self.opening_spin.setDecimals(2)
        self.opening_spin.setSingleStep(0.05)
        self.opening_spin.setValue(DEFAULT_OPENING_RATIO)
        self.opening_spin.setToolTip("Opening ratio of facade walls")

        grid.addWidget(self.radio_interior, 0, 2)
        grid.addWidget(self.interior_mass_spin, 0, 3)
        grid.addWidget(QLabel("kg/m²"), 0, 4)
        grid.addWidget(self.radio_facade, 1, 2)
        grid.addWidget(self.facade_mass_spin, 1, 3)
        grid.addWidget(QLabel("kg/m²"), 1, 4)
        grid.addWidget(QLabel("Opening ratio"), 1, 5)
        grid.addWidget(self.opening_spin, 1, 6)

        self.radio_auto_height = QRadioButton("Auto height")
        self.radio_auto_height.setChecked(True)
        self.radio_auto_height.setToolTip(
            "Height from the beam top to the beam above, or the parapet on top"
        )
        self.radio_override_height = QRadioButton("Override")
        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(0.1, 100.0)
        self.height_spin.setDecimals(2)
        self.height_spin.setSingleStep(0.1)
        self.height_spin.setValue(DEFAULT_USER_HEIGHT)
        self.height_spin.setSuffix(" m")
        grid.addWidget(self.radio_auto_height, 2, 0)
        grid.addWidget(self.radio_override_height, 2, 1)
        grid.addWidget(QLabel("Height"), 2, 2)
        grid.addWidget(self.height_spin, 2, 3)

        self.chk_height_from_below = QCheckBox("From below storey")
        self.chk_height_from_below.setToolTip(
            "Auto height = (storey height - beam depth) / 2"
        )
        grid.addWidget(self.chk_height_from_below, 2, 5, 1, 3)

        self.parapet_spin = QDoubleSpinBox()
        self.parapet_spin.setRange(0.0, 20.0)
        self.parapet_spin.setDecimals(2)
        self.parapet_spin.setSingleStep(0.1)
        self.parapet_spin.setValue(DEFAULT_PARAPET)
        self.parapet_spin.setSuffix(" m")
        self.none_beam_spin = QDoubleSpinBox()
        self.none_beam_spin.setRange(0.0, 5.0)
        self.none_beam_spin.setDecimals(2)
        self.none_beam_spin.setSingleStep(0.05)
        self.none_beam_spin.setValue(DEFAULT_NONE_BEAM_H)
        self.none_beam_spin.setSuffix(" m")
        grid.addWidget(QLabel("Parapet"), 3, 0)
        grid.addWidget(self.parapet_spin, 3, 1)
        grid.addWidget(QLabel("None-beam height"), 3, 2)
        grid.addWidget(self.none_beam_spin, 3, 3)

        self.dist1_spin = QDoubleSpinBox()
        self.dist1_spin.setRange(0.0, 1.0)
        self.dist1_spin.setDecimals(3)
        self.dist1_spin.setSingleStep(0.05)
        self.dist1_spin.setValue(0.0)
        self.dist2_spin = QDoubleSpinBox()
        self.dist2_spin.setRange(0.0, 1.0)
        self.dist2_spin.setDecimals(3)
        self.dist2_spin.setSingleStep(0.05)
        self.dist2_spin.setValue(1.0)
        self.chk_relative = QCheckBox("Relative")
        self.chk_relative.setChecked(True)
        grid.addWidget(QLabel("Dist 1"), 3, 5)
        grid.addWidget(self.dist1_spin, 3, 6)
        grid.addWidget(QLabel("Dist 2"), 3, 7)
        grid.addWidget(self.dist2_spin, 3, 8)
        grid.addWidget(self.chk_relative, 3, 9)

        self.chk_replace = QCheckBox("Replace existing wall")
        self.chk_replace.setChecked(True)

        self.floors_list = QListWidget()
        self.floors_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.floors_list.setMaximumHeight(68)
        self.floors_list.setToolTip(
            "Floors to draw walls on. When floors are selected, walls are drawn "
            "on those floors along the selected beams' lines, independent of the "
            "selected beam's floor. Leave empty to draw only on the selected beams."
        )
        grid.addWidget(QLabel("Floors\n(none = selected beams)"), 4, 0)
        grid.addWidget(self.floors_list, 4, 1, 1, 2)
        grid.addWidget(self.chk_replace, 4, 3, 1, 3)

        self.btn_draw_walls = QPushButton("Draw Walls on Selected")
        self.btn_draw_walls.clicked.connect(self._on_draw_walls)
        self.btn_transfer_walls = QPushButton("Transfer Wall Loads to ETABS")
        self.btn_transfer_walls.clicked.connect(self._on_transfer_walls)
        grid.addWidget(self.btn_draw_walls, 5, 0, 1, 5)
        grid.addWidget(self.btn_transfer_walls, 5, 5, 1, 5)

        self.radio_interior.toggled.connect(self._on_wall_type_changed)
        self.radio_facade.toggled.connect(self._on_wall_type_changed)
        self.radio_auto_height.toggled.connect(self._on_height_mode_changed)
        self.chk_relative.toggled.connect(self._on_relative_toggled)
        self._wall_type_group = QButtonGroup(box)
        self._wall_type_group.setExclusive(True)
        self._wall_type_group.addButton(self.radio_interior)
        self._wall_type_group.addButton(self.radio_facade)
        self._height_mode_group = QButtonGroup(box)
        self._height_mode_group.setExclusive(True)
        self._height_mode_group.addButton(self.radio_auto_height)
        self._height_mode_group.addButton(self.radio_override_height)
        self._on_wall_type_changed()
        self._on_height_mode_changed()
        return box

    # ── Public API ───────────────────────────────────────────────────

    @property
    def model(self) -> BuildingModel | None:
        return self._model

    @property
    def viewer(self):
        return self._viewer

    @property
    def etabs(self):
        return self._etabs

    @property
    def selected_uids(self) -> list[str]:
        return list(self._selected)

    @property
    def selected_wall_indices(self) -> list[int]:
        return list(self._selected_walls)

    def selected_floors(self) -> list[str]:
        """Floors ticked in the wall options list (empty = selected beams)."""
        return [item.text() for item in self.floors_list.selectedItems()]

    def refresh_walls(self) -> None:
        """Refresh the wall display after an external change to the model."""
        self._selected_walls = []
        self._update_selection_label()
        self._refresh_walls_display()
        self._update_wall_count()

    def set_etabs(self, etabs) -> None:
        """Give the panel the ETABS connection used to transfer wall loads."""
        self._etabs = etabs
        if self._model is not None:
            self._populate_load_patterns(self._model)

    def show_model(self, model: BuildingModel) -> None:
        """Display *model* in the main-window viewer tab."""
        self._model = model
        self._pending_load = True
        self._update_status(model)
        self.btn_export_ifc.setEnabled(True)
        self._populate_stories(model)
        self._populate_load_patterns(model)
        self._selected_walls = []
        self._set_selected([])
        self._update_wall_count()
        QTimer.singleShot(0, self._load_model)

    def export_ifc_to(self, path: Path | str) -> Path:
        if self._model is None:
            raise RuntimeError("No model imported.")
        from civiltools.core.ifc_export import export_ifc

        exported = export_ifc(self._model, path)
        self._ifc_path = exported
        self._status.setText(f"IFC exported: {exported}")
        return exported

    def wall_options(self) -> WallDrawOptions:
        """Read the wall settings currently shown in the panel."""
        if self.radio_facade.isChecked():
            mass = float(self.facade_mass_spin.value())
            opening = float(self.opening_spin.value())
        else:
            mass = float(self.interior_mass_spin.value())
            opening = 0.0
        auto_height = self.radio_auto_height.isChecked()
        return WallDrawOptions(
            loadpat=self.wall_loadpat_combo.currentText().strip(),
            mass_per_area=mass,
            opening_ratio=opening,
            auto_height=auto_height,
            user_height=None if auto_height else float(self.height_spin.value()),
            parapet=float(self.parapet_spin.value()),
            none_beam_h=float(self.none_beam_spin.value()),
            height_from_below=self.chk_height_from_below.isChecked(),
            dist1=float(self.dist1_spin.value()),
            dist2=float(self.dist2_spin.value()),
            relative=self.chk_relative.isChecked(),
            replace=self.chk_replace.isChecked(),
        )

    def draw_walls_on_selected(self) -> tuple[list[BeamWall], list[str]]:
        """Create wall records for the selected beams.

        Raises ``RuntimeError`` when no model is loaded and ``ValueError`` when
        the selection or the wall options are not valid.
        """
        if self._model is None:
            raise RuntimeError("No model imported.")
        if not self._selected:
            raise ValueError("Select at least one beam first.")
        options = self.wall_options()
        added, skipped = draw_walls_on_beams(
            self._model,
            self._selected,
            options,
            stories=self.selected_floors(),
        )
        self._refresh_walls_display()
        self._update_wall_count()
        message = f"Walls drawn on {len(added)} beam(s)"
        if skipped:
            message += f", {len(skipped)} skipped"
        self._status.setText(message + ".")
        return added, skipped

    def transfer_walls_to_etabs(self) -> dict:
        """Assign the drawn walls' gravity loads to ETABS frames."""
        if self._model is None:
            raise RuntimeError("No model imported.")
        if not self._model.beam_walls:
            raise ValueError("Draw at least one wall before transferring loads.")
        if self._etabs is None:
            raise RuntimeError("ETABS is not connected.")
        from civiltools.etabs.wall_assign import assign_walls_to_etabs

        result = assign_walls_to_etabs(self._etabs, self._model)
        message = f"Wall loads transferred: {result['applied']} applied"
        if result["skipped"]:
            message += f", {result['skipped']} skipped"
        self._status.setText(message + ".")
        return result

    def set_wall_height(self, index: int, height: float) -> BeamWall:
        """Change one wall's height (manual override) and refresh the views."""
        if self._model is None:
            raise RuntimeError("No model imported.")
        wall = set_wall_height(self._model, index, height)
        self.refresh_walls()
        self._status.setText(f"Wall height set to {wall.height:g} m.")
        return wall

    def delete_walls(self, indices=None) -> list[BeamWall]:
        """Delete selected walls (or *indices*), restricted to ticked floors.

        Returns the removed walls (empty when the user cancels).
        """
        if self._model is None:
            raise RuntimeError("No model imported.")
        source = (
            list(self._selected_walls) if indices is None else list(indices)
        )
        if not source:
            raise ValueError("Select at least one wall first.")
        floors = self.selected_floors()
        targets = wall_indices_on_floors(self._model, source, floors)
        if not targets:
            if floors:
                raise ValueError(
                    "None of the selected walls are on the selected floors."
                )
            raise ValueError("Select at least one wall first.")
        if not self._confirm_delete_walls(len(targets)):
            return []
        removed = remove_walls(self._model, targets)
        self._selected_walls = []
        self._update_selection_label()
        self.refresh_walls()
        self._status.setText(f"{len(removed)} wall(s) deleted.")
        return removed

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
        for name, slot in (
            ("selectionChanged", self._on_viewer_selection),
            ("wallSelectionChanged", self._on_viewer_wall_selection),
            ("wallDeleteRequested", self._on_wall_delete_requested),
            ("wallHeightEditRequested", self._on_wall_height_requested),
        ):
            signal = getattr(self._viewer, name, None)
            if signal is not None:
                try:
                    signal.connect(slot)
                except Exception:  # noqa: BLE001 - fakes may not expose a signal
                    pass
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
            setter = getattr(viewer, "set_selection_enabled", None)
            if callable(setter):
                setter(self.btn_wall_mode.isChecked())
            sync = getattr(viewer, "set_selected_uids", None)
            if callable(sync):
                sync(self._selected)
        except Exception as exc:  # noqa: BLE001 - surfaced in the panel
            self._placeholder.setText(f"3D viewer unavailable: {exc}")
            self._placeholder.show()
        self._pending_load = False

    def _with_viewer(self, action: str):
        viewer = self._viewer
        if viewer is not None and viewer.is_initialized:
            getattr(viewer, action)()

    def _on_fit(self):
        self._with_viewer("view_fit")
        self.plan_view.fit_view()

    def _on_wireframe(self, checked: bool):
        viewer = self._viewer
        if viewer is not None and viewer.is_initialized:
            state = viewer.toggle_wireframe()
            self.btn_wireframe.setChecked(bool(state))
        else:
            self.btn_wireframe.setChecked(False)

    # ── Storey navigation ────────────────────────────────────────────

    def _populate_stories(self, model: BuildingModel):
        self.plan_view.set_model(model)
        self._story_names = [story.name for story in model.stories]
        self.story_combo.blockSignals(True)
        self.story_combo.clear()
        self.story_combo.addItems(self._story_names)
        current = self.plan_view.story
        if current:
            self.story_combo.setCurrentText(current)
        self.story_combo.blockSignals(False)
        self._update_story_buttons()
        self.floors_list.blockSignals(True)
        self.floors_list.clear()
        self.floors_list.addItems(self._story_names)
        self.floors_list.clearSelection()
        self.floors_list.blockSignals(False)

    def _update_story_buttons(self):
        idx = self.story_combo.currentIndex()
        count = self.story_combo.count()
        self.btn_prev_story.setEnabled(idx > 0)
        self.btn_next_story.setEnabled(0 <= idx < count - 1)

    def _step_story(self, delta: int):
        if self.story_combo.count() == 0:
            return
        idx = self.story_combo.currentIndex()
        new = idx + delta
        if 0 <= new < self.story_combo.count():
            self.story_combo.setCurrentIndex(new)

    def _on_story_changed(self, name: str):
        if name:
            self.plan_view.set_story(name)
        self._update_story_buttons()

    def _on_plan_story_changed(self, name: str):
        if self.story_combo.currentText() != name:
            self.story_combo.blockSignals(True)
            self.story_combo.setCurrentText(name)
            self.story_combo.blockSignals(False)
        self._update_story_buttons()

    # ── Load pattern / options widgets ───────────────────────────────

    def _load_pattern_names(self, model: BuildingModel) -> list[str]:
        names: list[str] = []
        if self._etabs is not None:
            try:
                names = list(self._etabs.load_patterns.get_load_patterns())
            except Exception:  # noqa: BLE001 - ETABS may be disconnected
                names = []
        if not names:
            names = [lc.name for lc in model.load_cases if lc.name]
        return names

    def _populate_load_patterns(self, model: BuildingModel):
        combo = self.wall_loadpat_combo
        names = self._load_pattern_names(model)
        combo.blockSignals(True)
        current = combo.currentText().strip()
        combo.clear()
        combo.addItems(names)
        saved = next((w.loadpat for w in model.beam_walls if w.loadpat), "")
        if current and (current in names or not names):
            combo.setCurrentText(current)
        elif saved and saved in names:
            combo.setCurrentText(saved)
        elif names:
            combo.setCurrentIndex(0)
        else:
            combo.setCurrentText("")
        combo.blockSignals(False)

    def _on_wall_type_changed(self, *_args):
        facade = self.radio_facade.isChecked()
        self.interior_mass_spin.setEnabled(not facade)
        self.facade_mass_spin.setEnabled(facade)
        self.opening_spin.setEnabled(facade)

    def _on_height_mode_changed(self, *_args):
        auto = self.radio_auto_height.isChecked()
        self.height_spin.setEnabled(not auto)
        self.parapet_spin.setEnabled(auto)
        self.none_beam_spin.setEnabled(auto)

    def _on_relative_toggled(self, relative: bool):
        suffix = "" if relative else " m"
        maximum = 1.0 if relative else 1000.0
        self.dist1_spin.setSuffix(suffix)
        self.dist2_spin.setSuffix(suffix)
        self.dist1_spin.setMaximum(maximum)
        self.dist2_spin.setMaximum(maximum)

    # ── Wall mode / selection sync ───────────────────────────────────

    def _on_wall_mode(self, checked: bool):
        self.btn_wall_mode.setText("Wall Mode: ON" if checked else "Wall Mode: OFF")
        self.plan_view.set_selection_enabled(checked)
        viewer = self._viewer
        setter = getattr(viewer, "set_selection_enabled", None)
        if callable(setter):
            setter(checked)
        if not checked:
            self._set_selected([])
            self._set_selected_walls([])

    def _on_plan_selection(self, uids):
        self._apply_selection(uids, source="plan")

    def _on_viewer_selection(self, uids):
        self._apply_selection(uids, source="viewer")

    def _on_viewer_wall_selection(self, indices):
        model = self._model
        count = len(model.beam_walls) if model is not None else 0
        self._selected_walls = [
            int(i) for i in dict.fromkeys(indices) if 0 <= int(i) < count
        ]
        self._update_selection_label()

    def _update_selection_label(self):
        text = f"Selected beams: {len(self._selected)}"
        if self._selected_walls:
            text += f", walls: {len(self._selected_walls)}"
        self.selection_label.setText(text)

    def _apply_selection(self, uids, source: str):
        new = [uid for uid in dict.fromkeys(uids) if uid]
        self._selected = new
        self._update_selection_label()
        if source != "plan":
            self.plan_view.set_selected_uids(new)
        if source != "viewer" and self._viewer is not None:
            setter = getattr(self._viewer, "set_selected_uids", None)
            if callable(setter):
                setter(new)

    def _set_selected(self, uids):
        self._selected = list(dict.fromkeys(uids))
        self._update_selection_label()
        self.plan_view.set_selected_uids(self._selected)
        if self._viewer is not None:
            setter = getattr(self._viewer, "set_selected_uids", None)
            if callable(setter):
                setter(self._selected)

    def _set_selected_walls(self, indices):
        self._selected_walls = [int(i) for i in indices]
        self._update_selection_label()
        if self._viewer is not None:
            setter = getattr(self._viewer, "set_selected_walls", None)
            if callable(setter):
                setter(self._selected_walls)

    # ── Wall actions ─────────────────────────────────────────────────

    def _update_wall_count(self):
        count = len(self._model.beam_walls) if self._model is not None else 0
        self.walls_label.setText(f"Walls drawn: {count}")
        self._update_wall_buttons()

    def _update_wall_buttons(self):
        has_model = self._model is not None
        self.btn_draw_walls.setEnabled(has_model)
        self.btn_transfer_walls.setEnabled(
            has_model and bool(self._model.beam_walls)
        )

    def _refresh_walls_display(self):
        viewer = self._viewer
        refresh = getattr(viewer, "refresh_walls", None)
        if callable(refresh):
            try:
                refresh(self._model)
            except Exception:  # noqa: BLE001 - view refresh is cosmetic
                pass
        self.plan_view.refresh_walls()

    def _on_draw_walls(self):
        try:
            added, skipped = self.draw_walls_on_selected()
        except (RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Draw Walls", str(exc))
            return
        if skipped:
            QMessageBox.information(
                self,
                "Draw Walls",
                f"{len(skipped)} beam(s) were skipped because no wall height "
                "could be computed.",
            )

    def _on_transfer_walls(self):
        try:
            result = self.transfer_walls_to_etabs()
        except (RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Transfer Wall Loads", str(exc))
            return
        text = f"{result['applied']} wall load(s) assigned to ETABS."
        if result["skipped"]:
            text += f"\n{result['skipped']} skipped."
        if result["errors"]:
            text += "\n" + "\n".join(result["errors"][:10])
        QMessageBox.information(self, "Transfer Wall Loads", text)

    def _on_wall_delete_requested(self, indices):
        try:
            self.delete_walls(indices)
        except (RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Delete Walls", str(exc))

    def _on_wall_height_requested(self, index):
        if self._model is None or not 0 <= index < len(self._model.beam_walls):
            return
        current = float(self._model.beam_walls[index].height)
        new_height = self._prompt_wall_height(current)
        if new_height is None:
            return
        try:
            self.set_wall_height(index, new_height)
        except (RuntimeError, ValueError, IndexError) as exc:
            QMessageBox.warning(self, "Wall Height", str(exc))

    def _prompt_wall_height(self, current: float) -> float | None:
        value, ok = QInputDialog.getDouble(
            self,
            "Wall Height",
            "Wall height (m):",
            float(current),
            0.01,
            100.0,
            3,
        )
        return float(value) if ok else None

    def _confirm_delete_walls(self, count: int) -> bool:
        """Ask before deleting walls unless the preference turned this off."""
        settings = Settings()
        if not settings.get("confirm_delete_walls", True):
            return True
        confirmed, remember = self._ask_delete_walls(count)
        if confirmed and remember:
            settings.set("confirm_delete_walls", False)
        return confirmed

    def _ask_delete_walls(self, count: int) -> tuple[bool, bool]:
        """Show the confirmation box; returns (confirmed, dont_show_again)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Delete Walls")
        box.setText(f"Delete {count} selected wall(s)?")
        checkbox = QCheckBox("Don't show this message again")
        box.setCheckBox(checkbox)
        box.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        box.setDefaultButton(QMessageBox.StandardButton.No)
        reply = box.exec()
        return reply == QMessageBox.StandardButton.Yes, checkbox.isChecked()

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

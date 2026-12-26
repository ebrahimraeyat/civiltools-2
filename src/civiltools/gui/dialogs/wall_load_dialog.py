"""
Wall load on frames dialog — draw walls on beams and assign gravity loads.

Ported from civilTools ``py_widget/assign/wall_load_on_frames.py`` and
``freecad_py/assign/wall_loads.py`` (``add_wall_on_beams``).

Two workflows, chosen by whether a model is imported in the main-window
``ETABS Model`` tab, following the FreeCAD *Apply To* choices:

* **Imported model:** *civilTools* (draw walls on the model on the selected
  beams/floors, or on the ETABS-selected beams when *From ETABS* is ticked),
  *ETABS Directly* (assign straight to the ETABS-selected beams and ticked
  floors), and *Transfer to ETABS* (assign the drawn walls' gravity loads to
  ETABS).  When no floor is ticked, only the selected beams are used.
* **No imported model:** *ETABS Directly* only — beams are selected in ETABS
  and loads are applied straight through
  ``etabs_api.frame_obj.assign_gravity_load_to_selfs_and_above_beams``.

The original *Refresh* button (reading the wall distance from an ETABS
selection of one beam and two points) has been removed.  All wall-height
settings live together in the *Wall Height* group.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFile
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QButtonGroup, QDialog, QMessageBox, QVBoxLayout

from civiltools.commands.base import CommandResult
from civiltools.core import BuildingModel
from civiltools.core.wall_loads import (
    WallDrawOptions,
    draw_walls_on_beams,
    etabs_label_of,
)
from civiltools.gui.helpers import set_dialog_icon

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"


class WallLoadDialog(QDialog):
    """Draw walls on beams and assign their gravity loads to ETABS frames."""

    def __init__(self, etabs, parent=None):
        super().__init__(parent)
        self._etabs = etabs
        self._model: BuildingModel | None = None
        self._panel = None
        self._result: CommandResult | None = None

        loader = QUiLoader()
        ui_file = QFile(str(_UI_DIR / "assign" / "wall_load_on_frames.ui"))
        ui_file.open(QFile.OpenModeFlag.ReadOnly)
        self.ui = loader.load(ui_file)
        ui_file.close()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setWindowTitle("Wall Load on Frames")
        self.resize(self.ui.size())
        set_dialog_icon(self, "wall_load.svg")

        # The refresh button was removed from the .ui; hide an old copy too.
        refresh_btn = getattr(self.ui, "refresh_button", None)
        if refresh_btn is not None:
            refresh_btn.setVisible(False)

        self._setup_groups()
        self._connect_signals()

        self._populate_load_patterns(None)
        self._populate_stories(None)
        self._on_wall_type_changed()
        self._on_height_mode_changed()
        self._on_relative_toggled(self.ui.relative.isChecked())
        self._configure_mode()

    # ── Public API (used by MainWindow and tests) ────────────────────

    def set_existing_model(self, model) -> None:
        """Tell the dialog whether a model is imported in the viewer tab."""
        self._model = model
        self._populate_stories(model)
        self._populate_load_patterns(model)
        self._configure_mode()

    def set_model_viewer_panel(self, panel) -> None:
        """Use *panel* for the beam selection and for refreshing the view."""
        self._panel = panel
        if panel is None:
            return
        model = getattr(panel, "model", None)
        if model is not None and model is not self._model:
            self.set_existing_model(model)

    @property
    def result(self) -> CommandResult | None:
        return self._result

    # ── Setup ────────────────────────────────────────────────────────

    def _setup_groups(self) -> None:
        """Explicit exclusive groups so the .ui radios always toggle."""
        self._wall_type_group = QButtonGroup(self)
        self._wall_type_group.setExclusive(True)
        self._wall_type_group.addButton(self.ui.interior_wall_radiobutton)
        self._wall_type_group.addButton(self.ui.facade_wall_radiobutton)

        self._height_mode_group = QButtonGroup(self)
        self._height_mode_group.setExclusive(True)
        self._height_mode_group.addButton(self.ui.auto_height)
        self._height_mode_group.addButton(self.ui.override_height)

        self._apply_group = QButtonGroup(self)
        self._apply_group.setExclusive(True)
        self._apply_group.addButton(self.ui.etabs_button)
        self._apply_group.addButton(self.ui.freecad_button)
        self._apply_group.addButton(self.ui.etabs_from_freecad_button)

    def _connect_signals(self) -> None:
        self.ui.assign_button.clicked.connect(self._run)
        self.ui.cancel_button.clicked.connect(self.reject)
        self.ui.auto_height.toggled.connect(self._on_height_mode_changed)
        self.ui.override_height.toggled.connect(self._on_height_mode_changed)
        self.ui.relative.toggled.connect(self._on_relative_toggled)
        self.ui.interior_wall_radiobutton.toggled.connect(
            self._on_wall_type_changed
        )
        self.ui.facade_wall_radiobutton.toggled.connect(
            self._on_wall_type_changed
        )
        self.ui.etabs_button.toggled.connect(self._on_apply_type_changed)
        self.ui.freecad_button.toggled.connect(self._on_apply_type_changed)
        self.ui.etabs_from_freecad_button.toggled.connect(
            self._on_apply_type_changed
        )

    def _populate_load_patterns(self, model) -> None:
        names: list[str] = []
        if self._etabs is not None:
            try:
                names = list(self._etabs.load_patterns.get_load_patterns())
            except Exception:  # noqa: BLE001 - ETABS may be disconnected
                names = []
        if not names and model is not None:
            names = [lc.name for lc in model.load_cases if lc.name]
        combo = getattr(self.ui, "loadpat", None)
        if combo is None:
            return
        combo.blockSignals(True)
        current = combo.currentText().strip()
        combo.clear()
        combo.addItems([str(name) for name in names])
        saved = ""
        if model is not None:
            saved = next((w.loadpat for w in model.beam_walls if w.loadpat), "")
        if current and current in names:
            combo.setCurrentText(current)
        elif saved and saved in names:
            combo.setCurrentText(saved)
        elif names:
            combo.setCurrentIndex(0)
        else:
            combo.setCurrentText("")
        combo.blockSignals(False)

    def _populate_stories(self, model) -> None:
        names: list[str] = []
        if model is not None:
            names = [story.name for story in model.stories]
        elif self._etabs is not None:
            try:
                names = list(
                    self._etabs.story.get_sorted_story_name(
                        reverse=False, include_base=False
                    )
                )
            except Exception:  # noqa: BLE001 - fall back to the ETABS table
                try:
                    names = list(self._etabs.SapModel.Story.GetNameList()[1])
                except Exception:  # noqa: BLE001 - ETABS may be disconnected
                    names = []
        stories_w = getattr(self.ui, "stories", None)
        if stories_w is None:
            return
        stories_w.blockSignals(True)
        stories_w.clear()
        stories_w.addItems([str(name) for name in names if name])
        stories_w.clearSelection()
        stories_w.blockSignals(False)

    # ── Mode / widget state ──────────────────────────────────────────

    def _apply_mode(self) -> str:
        """``"civiltools"``, ``"transfer"`` or ``"etabs"`` (direct)."""
        if self._model is None:
            return "etabs"
        etabs_btn = getattr(self.ui, "etabs_button", None)
        if etabs_btn is not None and etabs_btn.isChecked():
            return "etabs"
        transfer_btn = getattr(self.ui, "etabs_from_freecad_button", None)
        if transfer_btn is not None and transfer_btn.isChecked():
            return "transfer"
        return "civiltools"

    def _configure_mode(self) -> None:
        has_model = self._model is not None
        ui = self.ui
        freecad_btn = getattr(ui, "freecad_button", None)
        transfer_btn = getattr(ui, "etabs_from_freecad_button", None)
        etabs_btn = getattr(ui, "etabs_button", None)
        from_etabs = getattr(ui, "get_from_etabs_draw_on_freecad", None)
        selected_wall = getattr(ui, "selected_wall", None)

        if freecad_btn is not None:
            freecad_btn.setText("civilTools")
        if transfer_btn is not None:
            transfer_btn.setText("Transfer to ETABS")
        if selected_wall is not None:
            selected_wall.setVisible(False)
            selected_wall.setEnabled(False)
        if has_model:
            if freecad_btn is not None:
                freecad_btn.setVisible(True)
            if transfer_btn is not None:
                transfer_btn.setVisible(True)
            if etabs_btn is not None:
                etabs_btn.setVisible(True)
            if from_etabs is not None:
                from_etabs.setVisible(True)
            checked = any(
                btn is not None and btn.isChecked()
                for btn in (freecad_btn, transfer_btn)
            )
            if not checked and freecad_btn is not None:
                freecad_btn.setChecked(True)
        else:
            if freecad_btn is not None:
                freecad_btn.setVisible(False)
            if transfer_btn is not None:
                transfer_btn.setVisible(False)
            if from_etabs is not None:
                from_etabs.setVisible(False)
                from_etabs.setEnabled(False)
                from_etabs.setChecked(False)
            if etabs_btn is not None:
                etabs_btn.setVisible(True)
                if not etabs_btn.isChecked():
                    etabs_btn.setChecked(True)
        self._on_apply_type_changed()

    def _on_apply_type_changed(self, *_args) -> None:
        mode = self._apply_mode()
        from_etabs = getattr(self.ui, "get_from_etabs_draw_on_freecad", None)
        if from_etabs is not None:
            from_etabs.setEnabled(
                mode == "civiltools" and self._model is not None
            )
        btn = getattr(self.ui, "assign_button", None)
        if btn is not None:
            btn.setText(
                {
                    "civiltools": "Draw Walls",
                    "transfer": "Transfer to ETABS",
                    "etabs": "Assign",
                }[mode]
            )

    def _on_wall_type_changed(self, *_args) -> None:
        interior = self.ui.interior_wall_radiobutton.isChecked()
        self.ui.mass.setEnabled(interior)
        self.ui.facade_wall_mass.setEnabled(not interior)
        self.ui.opening_label.setEnabled(not interior)
        self.ui.opening_ratio.setEnabled(not interior)

    def _on_height_mode_changed(self, *_args) -> None:
        auto = self.ui.auto_height.isChecked()
        self.ui.none_beam_h.setEnabled(auto)
        self.ui.none_beam_label.setEnabled(auto)
        self.ui.parapet_wall_height.setEnabled(auto)
        self.ui.parapet_wall_height_label.setEnabled(auto)
        self.ui.user_height.setEnabled(not auto)

    def _on_relative_toggled(self, relative: bool) -> None:
        suffix = "" if relative else " m"
        maximum = 1.0 if relative else 30.0
        self.ui.dist1.setSuffix(suffix)
        self.ui.dist2.setSuffix(suffix)
        self.ui.dist1.setMaximum(maximum)
        self.ui.dist2.setMaximum(maximum)

    # ── Reading the widgets ──────────────────────────────────────────

    def _wall_values(self) -> dict:
        if self.ui.interior_wall_radiobutton.isChecked():
            mass = float(self.ui.mass.value())
            opening = 0.0
        else:
            mass = float(self.ui.facade_wall_mass.value())
            opening = float(self.ui.opening_ratio.value())
        auto = bool(self.ui.auto_height.isChecked())
        return {
            "loadpat": self.ui.loadpat.currentText().strip(),
            "mass_per_area": mass,
            "opening_ratio": opening,
            "auto_height": auto,
            "user_height": None if auto else float(self.ui.user_height.value()),
            "parapet": float(self.ui.parapet_wall_height.value()),
            "none_beam_h": float(self.ui.none_beam_h.value()),
            "height_from_below": bool(self.ui.height_from_below.isChecked()),
            "dist1": float(self.ui.dist1.value()),
            "dist2": float(self.ui.dist2.value()),
            "relative": bool(self.ui.relative.isChecked()),
            "replace": bool(self.ui.replace.isChecked()),
        }

    def _selected_stories(self) -> list[str]:
        stories_w = getattr(self.ui, "stories", None)
        if stories_w is None:
            return []
        return [item.text() for item in stories_w.selectedItems()]

    def _selected_etabs_beams(self) -> list[str]:
        """Names of the frame objects selected in ETABS that are beams."""
        if self._etabs is None:
            return []
        try:
            names = list(self._etabs.select_obj.get_selected_obj_type(2))
        except Exception:  # noqa: BLE001 - fall back to the SAP table
            try:
                selected = self._etabs.SapModel.SelectObj.GetSelected()
                types, all_names = selected[1:3]
                names = [
                    name for t, name in zip(types, all_names) if t == 2
                ]
            except Exception:  # noqa: BLE001 - ETABS may be disconnected
                return []
        beams: list[str] = []
        for name in names:
            try:
                is_beam = self._etabs.frame_obj.is_beam(name)
            except Exception:  # noqa: BLE001 - treat unknown frames as non-beams
                is_beam = False
            if is_beam:
                beams.append(name)
        return beams

    def _etabs_label_and_story(self, name: str) -> tuple[str, str]:
        try:
            label, story = self._etabs.frame_obj.get_label_from_name(name)
            return str(label), str(story)
        except Exception:  # noqa: BLE001 - fall back to the SAP table
            pass
        try:
            ret = self._etabs.SapModel.FrameObj.GetLabelFromName(name)
            return str(ret[0]), str(ret[1])
        except Exception:  # noqa: BLE001 - ETABS may be disconnected
            return "", ""

    def _uids_from_etabs_labels(self) -> list[str]:
        """Model beams matching the ETABS-selected beam labels/stories."""
        if self._model is None:
            return []
        beams = [
            elem for elem in self._model.elements
            if elem.element_type == "beam"
        ]
        uids: list[str] = []
        for name in self._selected_etabs_beams():
            label, story = self._etabs_label_and_story(name)
            if not label:
                continue
            match = next(
                (
                    beam
                    for beam in beams
                    if etabs_label_of(beam) == label and beam.story == story
                ),
                None,
            )
            if match is None:
                match = next(
                    (beam for beam in beams if etabs_label_of(beam) == label),
                    None,
                )
            if match is not None and match.uid not in uids:
                uids.append(match.uid)
        return uids

    # ── Actions ──────────────────────────────────────────────────────

    def _warn(self, message: str) -> None:
        QMessageBox.warning(self, "Wall Load", message)

    def _run(self) -> None:
        try:
            mode = self._apply_mode()
            if mode == "etabs":
                self._apply_etabs_directly()
            elif mode == "transfer":
                self._transfer_to_etabs()
            else:
                self._draw_in_civiltools()
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QMessageBox.critical(self, "Wall Load", str(exc))

    def _draw_in_civiltools(self) -> None:
        if self._model is None:
            self._warn("Import the ETABS model first.")
            return
        from_etabs = getattr(self.ui, "get_from_etabs_draw_on_freecad", None)
        if from_etabs is not None and from_etabs.isChecked():
            uids = self._uids_from_etabs_labels()
            if not uids:
                self._warn(
                    "Select at least one beam in ETABS that belongs to the "
                    "imported model."
                )
                return
        else:
            panel = self._panel
            uids = (
                list(getattr(panel, "selected_uids", []) or [])
                if panel is not None
                else []
            )
            if not uids:
                self._warn(
                    "Select at least one beam in the ETABS Model tab, or tick "
                    "'From ETABS'."
                )
                return
        try:
            options = WallDrawOptions(**self._wall_values())
            options.validate()
        except ValueError as exc:
            self._warn(str(exc))
            return
        stories = self._selected_stories()
        added, skipped = draw_walls_on_beams(
            self._model, uids, options, stories=stories,
        )
        panel = self._panel
        refresh = (
            getattr(panel, "refresh_walls", None) if panel is not None else None
        )
        if callable(refresh):
            refresh()
        if not added:
            text = "No walls were drawn."
            if skipped:
                text += (
                    f" {len(skipped)} beam(s) were skipped because no wall "
                    "height could be computed."
                )
            if stories:
                text += (
                    " No beam with the selected line exists on the selected "
                    "floors."
                )
            self._warn(text)
            return
        message = f"Walls drawn on {len(added)} beam(s)"
        if skipped:
            message += f"; {len(skipped)} skipped"
        message += "."
        self._result = CommandResult(
            title="Wall Load", ok=True, summary=message
        )
        QMessageBox.information(self, "Wall Load", message)
        self.accept()

    def _transfer_to_etabs(self) -> None:
        if self._model is None:
            self._warn("Import the ETABS model first.")
            return
        if not self._model.beam_walls:
            self._warn("Draw at least one wall before transferring loads.")
            return
        if self._etabs is None:
            self._warn("ETABS is not connected.")
            return
        from civiltools.etabs.wall_assign import assign_walls_to_etabs

        result = assign_walls_to_etabs(self._etabs, self._model)
        message = (
            f"Wall loads transferred to ETABS: {result['applied']} applied"
        )
        if result["skipped"]:
            message += f", {result['skipped']} skipped"
        message += "."
        if result["errors"]:
            message += "\n" + "\n".join(
                str(err) for err in result["errors"][:10]
            )
        self._result = CommandResult(
            title="Wall Load", ok=True, summary=message
        )
        QMessageBox.information(self, "Wall Load", message)
        self.accept()

    def _apply_etabs_directly(self) -> None:
        if self._etabs is None:
            self._warn("ETABS is not connected.")
            return
        names = self._selected_etabs_beams()
        if not names:
            self._warn("Select at least one beam in ETABS.")
            return
        try:
            values = self._wall_values()
            options = WallDrawOptions(**values)
            options.validate()
        except ValueError as exc:
            self._warn(str(exc))
            return
        stories = self._selected_stories()
        if not stories:
            # No floor ticked: apply to the selected beams' own storeys only.
            for name in names:
                _label, story = self._etabs_label_and_story(name)
                if story and story not in stories:
                    stories.append(story)
        current_units = None
        try:
            current_units = self._etabs.get_current_unit()
        except Exception:  # noqa: BLE001 - units restore is best-effort
            current_units = None
        try:
            self._etabs.frame_obj.assign_gravity_load_to_selfs_and_above_beams(
                loadpat=values["loadpat"],
                mass_per_area=values["mass_per_area"],
                dist1=values["dist1"],
                dist2=values["dist2"],
                names=names,
                stories=stories,
                load_type=1,
                relative=values["relative"],
                replace=values["replace"],
                item_type=0,
                height=values["user_height"],
                none_beam_h=values["none_beam_h"],
                parapet=values["parapet"],
                height_from_below=values["height_from_below"],
                opening_ratio=values["opening_ratio"],
            )
        finally:
            if current_units is not None:
                try:
                    self._etabs.set_current_unit(*current_units)
                except Exception:  # noqa: BLE001 - units restore is best-effort
                    pass
        message = "Wall loads applied in ETABS Model."
        self._result = CommandResult(
            title="Wall Load", ok=True, summary=message
        )
        QMessageBox.information(self, "Wall Load", message)
        self.accept()

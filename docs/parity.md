# Command parity: FreeCAD addon → standalone civilTools

Single source of truth for "is this command ported?". Read this before grepping either tree.

**Original:** `C:\Users\ebrahim\AppData\Roaming\FreeCAD\Mod\civilTools` (FreeCAD 0.x + PySide).
**Port:** `src/civiltools` in this repo (PySide6).
**ETABS library:** original `C:\Users\ebrahim\AppData\Roaming\FreeCAD\Mod\etabs_api`,
current `G:\etabs_api` → installed from `github.com/ebrahimraeyat/etabs_api2`.

Status legend — ✅ ported · ⚠️ partial (behaviour differs from original) · ❌ missing · ➖ FreeCAD-only, not needed.

Last full comparison: 2026-12-14.

## Control

| Original command | Original source | Port | Status | Notes |
|---|---|---|---|---|
| `civil_automatic_drift` | `py_widget/drift.py` | `commands/drift.py` + `gui/dialogs/drift_dialog.py` | ✅ | Fixed in `3671d03`: inputs read strictly, T-file workflow and 2nd-system Cd fallback restored. The limit itself is `etabs_api.get_drifts`'s job — the dialog only supplies correct inputs. |
| `civil_show_torsion` | `py_widget/torsion.py` | `commands/torsion.py` | ✅ | `TorsionModel` colours ≤1.2 / 1.2–1.4 / >1.4. |
| `civil_get_weakness` | `py_widget/get_weakness.py` | `commands/weakness.py` | ✅ | |
| `civil_get_weakness_torsion` | `py_widget/control/get_weakness_torsion.py` | `commands/weakness.py` | ⚠️ | Torsion-weakness variant merged into the generic weakness dialog; verify the torsion output columns still appear. |
| `civil_show_weakness` | `py_widget/show_weakness.py` | `commands/weakness.py` | ✅ | |
| `civil_show_aj` | `py_widget/aj_correction.py` | `commands/aj_correction.py` | ✅ | |
| `civil_story_stiffness` | `py_widget/get_siffness_story_way.py` | `commands/story_stiffness.py` | ✅ | |
| `civil_show_story_stiffness` | `py_widget/show_siffness_story_way.py` | `commands/story_stiffness.py` | ✅ | |
| `civil_show_story_forces` | `py_widget/...` | `commands/story_forces.py` | ✅ | |
| `civil_irregularity_of_mass` | `gui_irregularity_of_mass.py` | `commands/irregularity_of_mass.py` | ✅ | |
| `civil_high_pressure_columns` | `py_widget/control/high_pressure_columns.py` | `commands/high_pressure_columns.py` | ✅ | |
| `civil_earthquake_factor` | `py_widget/earthquake_factor.py` | `commands/earthquake_factor.py` | ✅ | |
| `civil_scale_response_spec` | `py_widget/response_spectrum.py` | `commands/dynamic_scale.py` | ⚠️ | Confirm the angular-spectrum table and scale-factor write-back match. |
| `civilTools_columns_control` | `py_widget/control/columns_control.py` | `commands/columns_control.py` | ✅ | `ColumnsControlModel` + `ColumnsControlDelegate` + legend. |
| `civilTools_control_joint_shear` | `py_widget/control/control_joint_shear.py` | `commands/joint_shear.py` | ✅ | |
| `civilTools_check_deflection_of_beams` | `py_widget/control/control_deflection_of_beams.py` | `commands/beam_deflection.py` | ✅ | |
| `civilTools_check_deflection` | `py_widget/control/control_deflection.py` | — | ❌ | Full deflection check with nonlinear combination creation, equivalent loads, main-file swap. |
| `civilTools_check_deflection_of_slab` | `py_widget/control/control_deflection_of_slab.py` | `commands/slab_deflection.py` | ⚠️ | Runs `etabs_api.area.get_deflection_of_slab` (cracked model, nonlinear cases, analysis) and reopens the main file. The original then drew the deflected mesh in FreeCAD; `viewer/` has no mesh-result layer yet, so the port lists the nodal displacements instead. |
| `civilTools_checklist_pdf_control` | `gui_civiltools/control/gui_checklist_pdf_control.py` | — | ❌ | |
| `civilTools_diaphragm_applied_forces` | `py_widget/control/diaphragm_applied_forces.py` | `commands/diaphragm_forces.py` | ✅ | |
| `civilTools_run_and_design_concrete_frame` | `gui_civiltools/tools/gui_run_design.py` | `commands/design_columns.py` | ✅ | Gradient restored in `e33fb8a`, editable section combo in `6e4c4cd`. |
| `civiltools_100_30` | `py_widget/control/columns_100_30.py` | `commands/columns_100_30.py` | ✅ | |
| `civil_create_period_file` | `gui_create_period_file.py` | `commands/create_period_file.py` | ✅ | |

## Assign

| Original | Port | Status | Notes |
|---|---|---|---|
| `civilTools_assigns` | `commands/assign_commands.py` | ✅ | |
| `civilTools_assign_modifiers` | `commands/assign_commands.py` | ✅ | |
| `civilTools_assign_ev` | `commands/assign_commands.py` | ✅ | |
| `civiltools_wall_load` | `commands/assign_commands.py` | ✅ | |
| `civiltools_update_wall_load_on_frames` | `commands/assign_commands.py` | ✅ | |
| `civilTools_assign_frame_sections` | `py_widget/assign/assign_frame_sections.py` | `commands/assign_frame_sections.py` | ✅ | Section lists from `frame_obj.concrete_section_names` / `other_sections`, assignment via `assign_sections_stories`. |
| `civilTools_update_commands` | — | — | ➖ | Not a registered command; the row was a guess. The only update command there is `CivilToolsUpdateWallLoadOnFrames` (`frame_obj.update_gravity_loads_from_wall`), which is `civiltools_update_wall_load_on_frames` above. |
| `civil_modify_torsion_stiffness` | `commands/beam_j.py` | ✅ | `Beam J Correction`. |
| `civilTools_update_levels` | `gui_civiltools/gui_wall_load_on_frames.py` | — | ➖ | Calls `freecad_py.assign.wall_loads.update_levels`, which moves the FreeCAD document's levels and wall traces onto the ETABS stories. No standalone equivalent — the app reads stories straight from ETABS. |

## Define

| Original | Port | Status | Notes |
|---|---|---|---|
| `civilTools_create_load_combinations` | `commands/define_commands.py` | ✅ | |
| `civilTools_create_materials` | `commands/define_commands.py` | ✅ | |
| `civiltools_create_spectral` | `commands/define_commands.py` | ✅ | |
| `civil_create_section_cuts` | `commands/define_commands.py` | ✅ | |
| `civilTools_define_axis` | `commands/define_axes.py` | ✅ | Grid lines from DXF. |
| `civil_explod_load_patterns` | `commands/explode_seismic.py` | ✅ | |
| `civilTools_create_frame_sections` / `civiltools_frame_sections` | — | ❌ | Frame-section builder (steel/concrete catalogs). |
| `civilTools_create_push_load_combinations` | `py_widget/define/create_load_combination.py` | `commands/create_push_load_combination.py` | ✅ | Envelope combination via `load_combinations.add_load_combination`; the load/design filtering is the same helper the F2K dialog uses. |
| `create_load_combinations_for_nonlinear_deflection` | `py_widget/define/create_load_combinations_for_nonlinear_deflection.py` | `commands/nonlinear_deflection_combinations.py` | ✅ | The combo building moved into `area.create_deflection_combinations` (library commit `38c0eb4`), so it is the same code `get_deflection_of_slab` runs. No analysis. |
| `civiltools_load_combinations_to_f2k` | `py_widget/define/load_combinations_to_f2k.py` | `commands/load_combinations_to_f2k.py` | ✅ | Filtering is `load_combinations.get_load_combinations_of_type` + `database.get_design_load_combinations`; the write is `create_f2k.CreateF2kFile`. The disabled Help button was dropped. |

## Edit / Tools

| Original | Port | Status | Notes |
|---|---|---|---|
| `civiltools_edit_frame_sections_props` | `commands/edit_commands.py` | ✅ | |
| `civiltools_settings` | `commands/settings.py` | ✅ | |
| `civil_delete_backups` / `civil_restore_backups` | `commands/backups.py` | ✅ | |
| `civil_distance_between_two_points` | `commands/tools_commands.py` | ✅ | |
| `civil_offset_beams` | `commands/tools_commands.py` | ✅ | |
| `civil_connect_beam` | `commands/tools_commands.py` | ✅ | |
| `civilTools_match_property` | `commands/tools_commands.py` | ✅ | |
| `expand_area_load_sets` | `commands/tools_commands.py` | ✅ | |
| `civiltools_transfer_loads_between_two_files` | `commands/tools_commands.py` | ✅ | |
| `civiltools_discretize` | `gui_civiltools/tools/gui_discretize.py` | — | ➖ | Splits a `Part.Edge`/wire in the FreeCAD 3D view (ported from Chris_G's addon). No ETABS side, nothing to carry over. |
| `civiltools_import_model` | `py_widget/import_model.py` | `commands/import_model.py`, `gui/dialogs/import_model_dialog.py` | ✅ | Extracts frames/areas/stories through `etabs_api.visualization.extract_model` (units set to metres), converts to `core.BuildingModel` (`core/etabs_model_import.py`); the options dialog closes and MainWindow shows the model in its "ETABS Model" tab (`gui/model_viewer_panel.py`, `viewer.OccViewerWidget`). "Export IFC" in that tab writes IFC4 through `core/ifc_export.py` (`ifcopenshell`), replacing FreeCAD's Arch/IFC export. |
| `civiltools_import_dxf` | `gui_civiltools/import_export/gui_dxf.py` | — | ➖ | Opens a DXF into a FreeCAD document via Draft. Reading grids from DXF is already `commands/define_axes.py`. |
| `wall_load_on_frames` (Wall Mode in the model tab) | `py_widget/assign/wall_load_on_frames.py` | `gui/model_viewer_panel.py`, `gui/plan_view_widget.py`, `gui/dialogs/wall_load_dialog.py`, `core/wall_loads.py`, `core/selection.py`, `etabs/wall_assign.py` | ✅ | Storey plan next to the 3D viewer; beams are picked by single click or box with AutoCAD rules (left→right window, right→left crossing) and highlighted as whole volumes. Wall height comes from the beam above / parapet / below-storey / override as in `freecad_py/assign/wall_loads.py`; loads go to ETABS through `etabs_api.frame_obj.assign_gravity_load_from_wall` and the `beams_wall_loads` settings used by `civiltools_update_wall_load_on_frames`. The *Wall Load on Frames* dialog follows the FreeCAD Apply To logic: with an imported model it offers *civilTools* (draw), *ETABS Directly* and *Transfer to ETABS*; without one it uses *ETABS Directly* (`assign_gravity_load_to_selfs_and_above_beams`). Floors are ticked in the dialog's list (and the panel list): when ticked, walls are drawn/deleted on those floors along the selected beams' lines independent of the selected beam's own floor; when none is ticked, only the selected beams are used. Drawn walls are selectable in the 3D view: Delete removes the selected walls after a confirmation that can be turned off (saved as `confirm_delete_walls` in settings.json), and right-clicking a wall edits that wall's height. The original *Refresh* button is removed; all height settings live in the *Wall Height* group. |
| `civiltools_views` | `viewer/` (no command) | ⚠️ | 3D viewer package is wired to `import_model`; the FreeCAD views command itself is not ported. |
| `civiltoos_dwg_to_pdf` | `py_widget/import_export/export_dwg_to_pdf.py` | `commands/dwg_to_pdf.py` | ⚠️ | Engine in `dxf/autocad_plot.py`: sorts the selected title blocks, plots each to a page and merges with pypdf. The original's raster preview (QtWebEngine + pdf2image) is replaced by a list of the sheets in plot order. Plot order keeps the original's sign convention. Columns are grouped by half a sheet width instead of `int()`. Sheet numbers are padded to the digit count of the total, reversed for RTL text styles, and cleared before each run. |
| `civiltoos_export_plans_to_dxf` | `py_widget/import_export/export_plans_to_dxf.py` | `commands/export_plans_to_dxf.py` | ✅ | Dialog only collects the name and the two options; the drawing is `etabs_api.etabs_api_export.export_plans_to_dxf.export_to_dxf`. |
| `civiltoos_export_rebar_plans_to_dxf` | `py_widget/import_export/export_rebar_plans_to_dxf.py` | `commands/export_rebar_plans_to_dxf.py` | ✅ | Dialog builds the `3~16+2~12` specs, the `plans/` file name and the frame list; the drawing is `etabs_api_export.export_plans_to_dxf.export_to_dxf_beam_rebars`. |
| — (new) | `etabs_api.etabs_api_export.export_steel_frame_plan_to_dxf` | `commands/export_steel_frame_plan_to_dxf.py` | ✅ | Not in the FreeCAD addon. Dialog collects the file name (`plan/` folder), stories and options; the drawing is `etabs_api.etabs_api_export.export_steel_frame_plan_to_dxf`. |
| `civiltoos_aparat_site` | — | ➖ | Opens a website. |

## Shear Wall / Report / Help

| Original | Port | Status | Notes |
|---|---|---|---|
| `civilTools_create_25percent_file` | `commands/shearwall_commands.py` | ✅ | |
| `civilTools_design_shear_walls` | — | ❌ | Includes `qt_models/shear_wall_ratio_model.py` (2nd gradient-coloured table). |
| `civiltools_create_report` | `gui/main_window.py` (Ctrl+R) | ✅ | Not a registered command; lives in the Tools menu. |
| `civil_help` / `Civil_help` | `help/` + Help menu | ✅ | |
| `civil_registe` | `licensing/` | ✅ | Licensing dialogs, not a command. |
| `civiltools_connect_to_software` | `gui/connect_dialog.py` | ✅ | Menu action, not a command. |

## Port-only additions (no FreeCAD original)

`live_load`, `controls_input`, `extract_rebars`, `slab_rebar_plan`, `optimization`,
`rename_concrete_sections`, `copy_elements_between_models`, `zip_files`.

## Known regression classes

1. **Silent engineering defaults.** `d.get("key", <number>)` in dialogs — a missing setting must
   raise, not pick a number. Found in the drift dialog (**fixed** in `3671d03`); audit every
   `.get(` on a seismic key in the remaining dialogs.
2. **Gradient tables flattened to two colours.** Only `ColumnsPMMAll` and `ShearWallsRatio` used a
   gradient in the original. `ColumnsPMMModel` is **fixed** (`e33fb8a`); `ShearWallsRatio` was
   never ported and comes with `civilTools_design_shear_walls`.
3. **Editable cells dropped.** `ColumnsPMMAll` allowed changing `DesignSect` via a combo delegate
   that pushed the new section to ETABS. **Fixed** in `6e4c4cd`.
4. **Table click no longer selects the frame.** The original wired every click to
   `etabs.view.show_frame`, which also calls `RefreshView()`. The port dropped the refresh and
   skipped a repeated click on the same frame, so only the first click was visible; the P-M-M
   table had no handler at all. **Fixed** in `frame_selection.py`.
5. **T-file workflow truncated.** `apply_cfactors_to_edb`, `save_analytical_periods`, and the
   second-system Cd fallback were missing from the drift dialog. **Fixed** in `3671d03`.

## Test bootstrap gotcha

`pip` installed `civiltools` into site-packages as a plain **copy**, not editable. Before
`conftest.py` was added, `pytest` imported that copy and validated code that was not in this
checkout (271 files differed). Never trust a passing test run to reflect the working tree unless
`conftest.py` is present.

## Behaviours moved into `etabs_api`

Both used to be done here because the library had no method for them. They now live upstream
(commit `cdd0c59` in `G:\etabs_api`), and civilTools only calls them.

| Behaviour | Library method | civilTools call site |
|---|---|---|
| Collapse the concrete-column design summary to the governing (max) `PMMRatio` row per column | `design.get_concrete_columns_pmm_summary()` | `commands/design_columns.py` |
| Select a frame without paying for `RefreshView` on every call | `view.show_frame(..., refresh=False)` | `gui/frame_selection.py`, which coalesces the repaint |

When adding a command, check this list before writing a helper: the answer may already be a
library method with a parameter for the difference you need.

## Known defects in `etabs_api`

Found while porting; they belong upstream, not here.

| Defect | Effect | Where |
|---|---|---|
| `export_plans_to_dxf` looks for `etabs_api_export/templates/dxf/TEMPLATE_PLANS_OF_STORIES.dxf`, but the file sits in `templates/templates/dxf/`. | `ezdxf.readfile` raises and the exporter silently falls back to `ezdxf.new('R2010')`, so exported plans lose the template's layers and title block. | `etabs_api/etabs_api_export/export_plans_to_dxf.py` (`export_to_dxf`, `export_to_dxf_beam_rebars`) |

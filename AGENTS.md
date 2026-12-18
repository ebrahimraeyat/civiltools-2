# civilTools — Agent Guide

Standalone structural engineering desktop app (seismic analysis, design checks, report generation, 3D visualization). Python 3.12 + PySide6 GUI, driving ETABS via COM automation.

See [README.md](README.md) for install/build details. Don't duplicate that here.

## Environment & commands

- **Package manager is conda** (env name `civiltools`). `pythonocc-core` is conda-only — **never `pip install` it**; install it via `conda install -c conda-forge pythonocc-core=7.9`.
- Activate with `conda activate civiltools` before running any command below.
- Run app: `python -m civiltools`.
- Tests: `pytest`. Config in [pytest.ini](pytest.ini); `qt_api = pyside6`, tests live in [tests/](tests).
- Lint/format: `ruff` — `line-length = 100`, target `py312`, rules `E,F,W,I,N,UP` (see [pyproject.toml](pyproject.toml)).
- Builds: `python build/build_pyinstaller.py` (dev) or `python build/build_nuitka.py` (source-protected release).
  **Do not build for a normal code change.** Builds are rare and slow; the developer runs the app from source
  with `run.bat`, which imports `src/` directly. Only rebuild when the packaging itself changed (bundled data,
  hidden imports) or when cutting a release.
- `etabs-api` is an **external dependency** installed from `https://github.com/ebrahimraeyat/etabs_api2.git`; `G:\etabs_api\src` is only a local development fallback. ETABS commands need a *running* ETABS instance to execute.

### Development loop

`run.bat` is the normal way to run the app while working. It:

- finds the `civiltools` environment's `python.exe` directly (no `conda run`, which costs ~1.4 s per call),
  and puts the environment's `Library\bin` on `PATH` so numpy/MKL DLLs load without `conda activate`;
- puts `src/` first on `PYTHONPATH`, so `import civiltools` resolves to this checkout;
- points `ETABS_API_PATH` at the local `G:\etabs_api` checkout (override with `ETABS_API_DEV_DIR`), and
  runs `pip install --editable` for it only when the editable link in site-packages is missing;
- compiles `civiltools_rc.py` only when the file is missing.

Icons are loaded from `src/civiltools/gui/icons/` by filename — never from a Qt resource path. Add a command's
icon to `COMMAND_ICONS` in [gui/icons/__init__.py](src/civiltools/gui/icons/__init__.py); a command without an
entry falls back to `<command_id>.svg`, then to the app icon, and `tests/test_command_icons.py` fails if the
result renders blank.


## Architecture

`src/civiltools/` packages, by responsibility:

- `core/` — pure computation, **no GUI imports** (building model, seismic per Standard 2800, sections).
- `commands/` — structural check/action commands (the heart of the app). See pattern below.
- `gui/` — PySide6 dialogs, panels, `main_window.py`, table models, OCC widgets.
- `etabs/` — COM connection wrapper. `EtabsConnection` ([src/civiltools/etabs/connection.py](src/civiltools/etabs/connection.py)) wraps `etabs_obj.EtabsModel` from the external `etabs_api`.
- `viewer/` — PythonOCC (OpenCASCADE) 3D visualization.
- `report/` — PDF (fpdf2) + DOCX (python-docx) + matplotlib plan renderers.
- `building/`, `dxf/`, `wind/`, `db/` — domain helpers (live loads, DWG/DXF read, wind, CSV data).
- `licensing/` — trial + hardware-locked serial keys.

**This app is a GUI over `etabs_api`.** The library owns every ETABS operation —
selecting, reading tables, running analysis, writing sections. civilTools owns
widgets, layout, and orchestration. When a task looks like "do X in ETABS", `X`
is almost certainly already a method on `EtabsModel` or one of its facades
(`etabs.view`, `etabs.frame_obj`, `etabs.story`, `etabs.design`,
`etabs.load_cases`, `etabs.prop_frame`, `etabs.database`, `etabs.analyze`, …).
Find it and call it; do not reimplement it here.

**Entry flow:** [`__main__.py`](src/civiltools/__main__.py) runs the license check *before* heavy imports, then [`app.py`](src/civiltools/app.py) builds `QApplication` + `MainWindow`. Keep GUI/ETABS imports lazy in startup paths.

## Adding a command (most common task)

Commands are auto-registered. To add one ([example](src/civiltools/commands/torsion.py)):

1. Subclass `BaseCommand` ([commands/base.py](src/civiltools/commands/base.py)) and decorate with `@register`.
2. Set class attrs: `command_id`, `label`, `menu_path` (e.g. `"Control"`), `tooltip`, optional `table_model`, `dialog_class`, and `requires_etabs = False` for standalone (e.g. AutoCAD-only) commands.
3. Implement `execute(cls, etabs, params) -> CommandResult` — catch exceptions and return `CommandResult(ok=False, error=...)` rather than raising.
4. Add the module to the import list in [commands/__init__.py](src/civiltools/commands/__init__.py) so it registers on load.
5. Optionally declare user inputs via `parameters()` returning `CommandParam` objects.

`CommandResult` carries `title`, `headers`, `rows`, optional `dataframe`, `summary`, `ok`, `error` — rendered as a table tab in the GUI.

## Conventions

- `from __future__ import annotations` at the top of modules; PEP 604 unions (`X | None`).
- Module docstrings describe purpose and original-source porting notes; keep that style.
- Keep `core/` free of Qt/COM imports so it stays unit-testable headless.
- Note: the directory tree in [README.md](README.md) is partly aspirational — trust the actual `src/civiltools/` layout above.

### AutoCAD / ETABS interaction helpers (keep these centralized)

We use AutoCAD and ETABS heavily, and the same interaction bugs recur across commands
(DWG→PDF plotting, object window/crossing selection, point picking, COM busy retries,
locked-file handling). Fixes for these interactions must live in **one shared,
headless-testable module** (e.g. `civiltools/dxf/autocad_plot.py`'s `com_retry`,
`output_file_problem`, `free_output_file`, or a future `autocad_ops.py`) instead of being
copied into each dialog or written only as AutoLISP inside one command (such as the
listofer block/point selection). When fixing one of these problems:
1. put the reusable logic in the shared module, without Qt GUI imports, and unit-test it
   with fakes (no running AutoCAD needed);
2. make every command (fast listofer, DWG→PDF, numbering, future tools) call that helper;
3. keep LISP snippets as thin wrappers around the shared helpers, not one-off solutions.

The same idea applies to ETABS: shared COM/wrapper behaviour belongs in `etabs_api` / the
`etabs/` wrapper, not duplicated in individual commands.

## Working rules (porting from the FreeCAD original)

The original FreeCAD addon lives at `C:\Users\ebrahim\AppData\Roaming\FreeCAD\Mod\civilTools`
and its ETABS library at `C:\Users\ebrahim\AppData\Roaming\FreeCAD\Mod\etabs_api`.
[`docs/parity.md`](docs/parity.md) is the command-by-command map — read it instead of scanning
both trees.

Hard rules. A change that breaks one of these is not ready to commit.

1. **One commit = one behaviour change + its test.** Never bundle unrelated ports or fixes.
   If a change must be large, land it as a series of small commits, each green on its own.
2. **Read the original before touching a port.** Open the matching file in the FreeCAD addon and
   name it in the commit message (e.g. `Ported from py_widget/drift.py`). A port that was not
   compared against the original is a guess.
3. **Engineering formulas live in `core/`, as pure functions with tests** — unless `etabs_api`
   already owns the rule. In that case call the library and do not restate the formula here; a
   second copy drifts. `core/seismic.py` was removed for exactly this reason: `get_drifts` already
   applies the 0.025/0.02 story-drift rule. Dialogs and commands call these helpers; they never
   carry the formula inline. `core/` stays free of Qt and COM imports.
4. **No silent defaults for engineering quantities.** A missing setting is an explicit error with
   a message naming the fix ("Run Project Settings first"), never `d.get("key", <made-up>)`.
   A wrong default here is a safety bug, not a UX nit.
5. **`pytest -q` must pass before every commit.** Run `ruff check` on the files you touched and do
   not add findings beyond that file's existing count (the repo is not ruff-clean at baseline —
   around 3.5k findings, mostly in legacy modules). Anything that needs a live ETABS instance
   cannot be covered by CI — list it under "Manual check:" in the commit body.
6. **`etabs_api` and `civiltools` never change in the same commit.** They are separate
   repositories with separate release cycles.
7. **Prefer deleting a fallback over adding one.** Ported behaviour that the original had is not
   optional; a fallback invented during the port is.
8. **Never edit generated or vendored trees** — `dist/`, `build_nuitka.build/`, `resources/`,
   `*_rc.py`, and the `section/sectionproperties` style ports. Change the source instead.
9. **Never reimplement what `etabs_api` already does.** Before writing a function that touches
   ETABS — selecting an object, reading a table, running analysis, setting a section, opening a
   file — search the library for it:

   ```
   grep -rn "def <likely_name>" G:\etabs_api\src\etabs_api
   ```

   Call the library method. If the library is missing something, say so and propose the change
   there (a separate commit in the other repository), rather than growing a parallel copy here.
   The only thing civilTools should add around a library call is presentation: when to call it,
   how to show the result, and what the user sees while it runs. `gui/frame_selection.py` is the
   worked example — it delegates to `etabs.view.show_frame` and only adds click coalescing.

### Token discipline

- Read [`docs/parity.md`](docs/parity.md) first; it says whether a command is ported, partial, or
  missing, so you do not need to grep both trees.
- Never read `dist/`, `build_nuitka.build/`, `resources/`, or `*.rc`/`*_rc.py` — they are large
  and generated. `permissions.deny` in `.claude/settings.json` blocks them.
- Read a file in slices (`offset`/`limit`) when you only need one function.
- Use `/audit-command <name>` for a single-command comparison instead of a whole-project sweep.

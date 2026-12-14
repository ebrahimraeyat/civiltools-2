---
name: port-command
description: Port one command from the FreeCAD civilTools addon to the standalone PySide6 app, matching the original's behaviour and adding tests. Use when the user asks to port, migrate, or fix a specific command.
---

# Porting one command

Work on **one command per session**. The goal is a small, verifiable diff — not a sweep.

## 1. Locate the original

Read `docs/parity.md` first. It gives the original source path and the current port path for the
command. If the command is not listed, add a row before starting.

Then open the original file in
`C:\Users\ebrahim\AppData\Roaming\FreeCAD\Mod\civilTools`. Read only the parts you need
(`offset`/`limit`), and read the `.ui` file it loads when the layout matters.

## 2. Build a difference checklist

Write these down before editing anything. Every row is a potential regression.

| Aspect | What to compare |
|---|---|
| Inputs | Which settings keys are read? Which have defaults? Does the original error out when they are missing? |
| Settings source | `civiltools_config.get_settings_from_etabs` vs `civiltools.etabs.config` |
| Table model | Column list, number formatting, `BackgroundRole` colours, gradient, legend |
| Delegate | Editable cells, combo boxes, what gets written back to ETABS |
| Interaction | Double-click → show frame? row click → select? |
| Errors | Message box text, early returns, diaphragm/connectivity warnings |
| Report | `report_params` keys the report renderer expects |
| Side effects | Analysis runs, file saves, load-case run status changes |

## 3. Structure the port

- **Check `etabs_api` before writing anything that touches ETABS.** Selecting,
  reading tables, running analysis, writing sections — the library already has
  it. Search `G:\etabs_api\src\etabs_api` for the method and call it. A parallel
  implementation in this repo is a bug, even if it works.
- Pure engineering math goes in `src/civiltools/core/` as a function taking plain values.
  No Qt, no COM. Write its test first.
- The dialog/command calls that function and only handles Qt wiring.
- No silent default for an engineering quantity. A missing setting raises with a message that
  names the fix ("Run Project Settings first").
- Keep the original's module docstring style: purpose + `Ported from <path>`.

## 4. Test without ETABS

Build a small fake `etabs` object in the test (a plain class with the attributes the command
touches). Most bugs in this port are input-handling bugs, and those are testable headlessly.

At minimum test:
- The formula at its boundary values.
- Missing settings → explicit error, not a number.
- Table colour/format for one representative row.

Anything needing a live ETABS instance goes under `Manual check:` in the commit body.

## 5. Verify and commit

```
conda activate civiltools
pytest -q
ruff check src tests
```

Commit message:

```
<Imperative summary of the behaviour change>

Ported from py_widget/<file>.py.

- <difference fixed>
- <difference fixed>

Manual check: <scenario needing ETABS, or "none">
```

Never touch `G:\etabs_api` in the same commit.

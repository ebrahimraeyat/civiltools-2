---
description: Compare one command between the FreeCAD original and the port, and report the differences. Usage: /audit-command drift
argument-hint: <command_id or original module name>
---

Audit the command named in the arguments: `$ARGUMENTS`

Do not scan the whole project. Keep this to the one command.

## Steps

1. Find the command's row in `docs/parity.md`. If there is no row, add one — that is part of the
   audit.
2. Read the original source listed in the row, from
   `C:\Users\ebrahim\AppData\Roaming\FreeCAD\Mod\civilTools`. Read only the relevant functions
   and the `.ui` file it loads.
3. Read the port in `src/civiltools`.
4. Compare against the checklist in `.claude/skills/port-command/SKILL.md`: inputs, settings
   source, table model and colours, delegate and editability, interaction, error handling,
   report params, side effects.
5. For each difference, decide: **regression** (the original had it, the port lost it),
   **intentional** (documented in the port), or **improvement** (the port is better).

## Output

A short table, most severe first:

| # | Aspect | Original behaviour | Port behaviour | Verdict |

Then:
- **Regressions to fix** — one line each, with the file and line.
- **Tests that would catch each one** — name the test file to add.
- **Needs live ETABS to confirm** — list separately.

Do not edit any file. The user reviews the table before any fix is scheduled.

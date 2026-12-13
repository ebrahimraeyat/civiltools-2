---
name: verify-command
description: Verify a ported command against a live ETABS model and against the original FreeCAD addon's output. Use after porting or fixing a command, when the user can open ETABS.
---

# Verifying a command against ETABS

Headless tests prove the input handling. Only this checklist proves the numbers.

## Before you start

Ask the user for:
- The ETABS model file and its story count.
- The expected answer, if they have one from the original addon.

Never invent expected values. If the user has no reference, run the original addon on the same
model first and save its output table as the baseline.

## Run

```
conda activate civiltools
python -m civiltools
```

Connect to ETABS, open the model, run the command.

## Check list

1. **Numbers.** Compare every column against the baseline table. Note the tolerance
   (drift ratios: 4 decimals; forces: 3 significant figures).
2. **Settings actually read.** Change one setting in Project Settings, re-run, confirm the output
   moves. If it does not, the dialog is using a default.
3. **Missing settings.** Clear the ProjectInfo JSON on a copy of the model and re-run. Expect an
   explicit message box — not a silent run with a made-up value.
4. **Colours.** Confirm the gradient or threshold colours match the original's legend, and that
   the legend panel shows the same labels.
5. **Interaction.** Double-click a cell and confirm ETABS selects/highlights the right frame.
   Edit a cell that should be editable and confirm the model changed.
6. **Report.** Generate the report and confirm the section for this command renders with the
   same numbers as the table tab.
7. **Side effects.** Confirm which load cases were run and whether files were saved or reopened
   (the T-file workflow reopens the main file — check the model name afterwards).

## Report back

State per item: pass, fail, or not checked. A command is not "done" because it ran without an
exception; it is done when the numbers match.

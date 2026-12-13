"""
Story drift check — ported from civilTools/py_widget/drift.py.

Reads drifts from ETABS, compares to allowable limits.
Uses DriftModel for color-coded display.

The GUI path goes through DriftDialog, which resolves the story count and Cd
from the project settings. This ``execute`` is the non-interactive fallback and
follows the same rule: no value is guessed.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from civiltools.commands import register
from civiltools.commands.base import BaseCommand, CommandParam, CommandResult
from civiltools.core.seismic import SeismicInputError, allowable_drift, drift_limit


@register
class DriftCheck(BaseCommand):
    command_id = "drift"
    label = "Story Drift"
    menu_path = "Control"
    tooltip = "Check story drifts against allowable limits"
    table_model = "DriftModel"
    dialog_class = "civiltools.gui.dialogs.drift_dialog.DriftDialog"

    @classmethod
    def parameters(cls) -> list[CommandParam]:
        return [
            CommandParam("no_story", "Number of stories", "int", None,
                         tooltip="Total number of stories (≤5 → limit 0.025, >5 → 0.02)"),
            CommandParam("cdx", "Cd (X direction)", "float", None,
                         tooltip="Deflection amplification factor in X"),
            CommandParam("cdy", "Cd (Y direction)", "float", None,
                         tooltip="Deflection amplification factor in Y"),
        ]

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        params = params or {}
        try:
            no_story = int(params["no_story"])
            cdx = float(params["cdx"])
            cdy = float(params["cdy"])
            # Fail before touching ETABS if the limits cannot be formed.
            allowable_drift(no_story, cdx)
            allowable_drift(no_story, cdy)
        except (KeyError, TypeError, ValueError, SeismicInputError) as exc:
            return CommandResult(
                title="Drift Check",
                ok=False,
                error=(
                    "Story count and Cd are required to pick the allowable drift "
                    f"({exc}).\n\nRun Project Settings first."
                ),
            )

        try:
            result = etabs.get_drifts(no_story, cdx, cdy)
        except Exception as exc:
            return CommandResult(
                title="Drift Check",
                ok=False,
                error=f"Failed to read drift data: {exc}",
            )

        if result is None:
            return CommandResult(
                title="Drift Check",
                ok=False,
                error="No drift data available. Check diaphragm assignment.",
            )

        data, fields = result
        if data is None:
            return CommandResult(
                title="Drift Check",
                ok=False,
                error="Could not compute drifts (check Cd values).",
            )

        # Build DataFrame exactly as the original drift.py does
        df = pd.DataFrame(data, columns=fields)

        # Keep columns matching DriftModel expectations
        keep = ['Story', 'OutputCase', 'Max Drift', 'Avg Drift', 'Allowable Drift']
        available = [c for c in keep if c in df.columns]
        df_display = df[available].copy()

        # Check if any drift exceeds allowable
        all_ok = True
        if 'Max Drift' in df_display.columns and 'Allowable Drift' in df_display.columns:
            try:
                max_drifts = pd.to_numeric(df_display['Max Drift'], errors='coerce')
                allowable = pd.to_numeric(df_display['Allowable Drift'], errors='coerce')
                if (max_drifts > allowable).any():
                    all_ok = False
            except Exception:
                pass

        summary = (
            f"Stories={no_story} → limit {drift_limit(no_story):.3f} | "
            f"Cdx={cdx:g} → {allowable_drift(no_story, cdx):.4f}, "
            f"Cdy={cdy:g} → {allowable_drift(no_story, cdy):.4f}  →  "
            f"{'ALL DRIFTS OK' if all_ok else 'DRIFT EXCEEDS LIMIT'}"
        )

        return CommandResult(
            title="Drift Check",
            headers=list(df_display.columns),
            rows=df_display.values.tolist(),
            dataframe=df_display,
            summary=summary,
            ok=all_ok,
        )

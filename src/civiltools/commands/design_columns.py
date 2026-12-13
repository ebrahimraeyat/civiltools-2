"""
Design columns (PMM) — reads concrete column PMM interaction ratios.

This is the "run concrete design and show PMM ratios" command, NOT the
"columns control" check (which compares adjacent-story column sections).
Uses ColumnsPMMModel for color-coded display.
"""

from __future__ import annotations

from typing import Any

from civiltools.commands.base import BaseCommand, CommandResult
from civiltools.commands import register


@register
class DesignColumnsCheck(BaseCommand):
    command_id = "design_columns"
    label = "Design Columns (PMM)"
    menu_path = "Control"
    tooltip = "Concrete column P-M-M interaction ratios"
    table_model = "ColumnsPMMModel"
    dialog_class = ""  # No dialog — just fetch table from ETABS

    @classmethod
    def execute(cls, etabs, params: dict[str, Any] | None = None) -> CommandResult:
        try:
            df = etabs.design.get_concrete_columns_pmm_table()
        except Exception as exc:
            return CommandResult(
                title="Design Columns (PMM)",
                ok=False,
                error=f"Failed to read column design data: {exc}",
            )

        if df is None or (hasattr(df, "empty") and df.empty):
            return CommandResult(
                title="Design Columns (PMM)",
                ok=False,
                error="No column design data. Run concrete design first.",
            )

        # The raw "Concrete Column Design Summary" table has several rows per
        # column (one per station / governing combo).  Collapse to a single row
        # per column keeping the governing (max) PMM ratio — this matches the
        # original ColumnsPMMAll behaviour; without it the table shows many
        # duplicate rows per column.
        group_cols = [
            c for c in ("Story", "Label", "UniqueName", "DesignSect")
            if c in df.columns
        ]
        if group_cols and "PMMRatio" in df.columns:
            try:
                df["PMMRatio"] = df["PMMRatio"].astype(float)
                idx = df.groupby(group_cols)["PMMRatio"].idxmax()
                df = df.loc[idx].reset_index(drop=True)
            except (ValueError, TypeError, KeyError):
                pass

        # Check max PMM ratio
        pmm_max = 0.0
        if "PMMRatio" in df.columns:
            try:
                pmm_max = df["PMMRatio"].astype(float).max()
            except (ValueError, TypeError):
                pass

        # Section names for the editable DesignSect combo. The original
        # ColumnsPMMAll offered every concrete column section and pushed the
        # pick back to ETABS.
        try:
            sections = list(etabs.frame_obj.concrete_section_names("Column"))
        except Exception:
            sections = []

        ok = pmm_max <= 1.0
        summary = (
            f"Max PMM ratio = {pmm_max:.3f}  →  "
            f"{'ALL COLUMNS OK' if ok else 'COLUMN OVERSTRESSED (PMM > 1.0)'}"
        )

        return CommandResult(
            title="Design Columns (PMM)",
            headers=list(df.columns),
            rows=df.values.tolist(),
            dataframe=df,
            summary=summary,
            ok=ok,
            kwargs={"sections": sections, "etabs": etabs},
        )

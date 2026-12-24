"""Slab Rebar Export — run the optimizer, write DXF plans and the station summary table."""

from __future__ import annotations

import importlib.util
import logging
import os
import site
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from civiltools.excel_header import apply_excel_header

log = logging.getLogger(__name__)

DEFAULT_OPTIMIZER_PARAMS: dict[str, Any] = {
    "continuous_rebar_top": 125,
    "continuous_rebar_bot": 113,
    "region_threshold": 0.0,
    "min_area_threshold": 0.0,
    "extend_length": 0.0,
    "min_bar_length": 0.0,
}


@dataclass
class SlabRebarExportResult:
    """Outcome of a slab rebar run: DXF plans plus the station summary table."""

    dxf_files: list[str] = field(default_factory=list)
    summary: pd.DataFrame | None = None
    excel_path: str | None = None
    text: str = ""


def _ensure_rebars_importable() -> None:
    """Prefer the installed etabs_api dependency; keep local paths for development."""
    if importlib.util.find_spec("rebars") is not None:
        return
    candidates: list[Path] = []
    configured_path = os.environ.get("ETABS_API_PATH")
    if configured_path:
        candidates.append(Path(configured_path).parent)
    candidates.extend(Path(sp) / "etabs_api" for sp in site.getsitepackages())
    candidates.extend([Path(r"g:\etabs_api"), Path(r"g:\etabs_api\src")])
    for candidate in candidates:
        if (candidate / "rebars" / "__init__.py").exists():
            sys.path.insert(0, str(candidate))
            return


def open_path(path: str | Path) -> None:
    """Open a generated file with the OS default application."""
    _ensure_rebars_importable()
    try:
        from etabs_api.python_functions import open_file

        open_file(str(path))
        return
    except Exception:
        pass
    try:
        os.startfile(str(path))
    except Exception as exc:
        log.warning(f"Could not open {path}: {exc}")


class _CachedDatabase:
    """Serve the pre-loaded DataFrame to the optimizer instead of re-reading ETABS."""

    def __init__(self, df: pd.DataFrame):
        self._df = df

    def get_slab_rebars_for_drawing(
        self,
        stories=None,
        strip_objects=None,
        layers=None,
        top_bottom="both",
        statuses=None,
    ) -> pd.DataFrame:
        result = self._df.copy()
        if stories:
            result = result[result["Story"].isin(stories)]
        if strip_objects:
            result = result[result["StripObject"].isin(strip_objects)]
        if layers:
            result = result[result["Layer"].isin(layers)]
        if statuses and "Status" in result.columns:
            result = result[result["Status"].isin(statuses)]
        tb = str(top_bottom).strip().lower()
        if tb == "top":
            result = result[result["Face"] == "TOP"]
        elif tb == "bot":
            result = result[result["Face"] == "BOT"]
        return result.reset_index(drop=True)


def run_slab_rebar_export(
    etabs: Any,
    data: pd.DataFrame,
    output_file: str | Path,
    layers: list[str] | None = None,
    separate_layers: bool = False,
    top: bool = True,
    bottom: bool = True,
    optimizer_params: dict[str, Any] | None = None,
    write_dxf: bool = True,
    write_summary: bool = True,
    open_output: bool = True,
) -> SlabRebarExportResult:
    """Run the slab rebar optimizer and write DXF plans and/or the summary table.

    Args:
        etabs: ETABS COM object (used for floor-plan geometry and story order)
        data: Raw slab rebar dataframe from ETABS
        output_file: Base output path (folder or filename); used as template
        layers: List of layers to include (e.g. ["A", "B"]), or None for all
        separate_layers: If True, one DXF per layer; if False, merge layers
        top: Include top rebar
        bottom: Include bottom rebar
        optimizer_params: Overrides for ``rebars.OptimizerParams`` fields
            (continuous rebar, bar sizes, 90° hook settings, ...)
        write_dxf: Write the DXF plan(s)
        write_summary: Build the station summary table and write it to Excel
        open_output: Open the generated file(s) when finished

    Returns:
        SlabRebarExportResult with file paths, the summary DataFrame and a report text
    """
    if data is None or data.empty:
        raise ValueError("No data to export.")
    if not (write_dxf or write_summary):
        raise ValueError("Nothing to generate: enable DXF export or the summary table.")

    params = dict(DEFAULT_OPTIMIZER_PARAMS)
    params.update(optimizer_params or {})

    output_file = Path(output_file)

    _ensure_rebars_importable()
    try:
        from rebars import RebarOptimizer
    except ImportError as e:
        raise RuntimeError(
            f"etabs_api/rebars not available: {e}. "
            "Ensure etabs_api package is installed and rebars package is importable."
        )

    # Prepare output directory and filename template
    output_dir = output_file.parent if output_file.suffix == ".dxf" else output_file
    output_dir.mkdir(parents=True, exist_ok=True)
    base_name = output_file.stem if output_file.suffix == ".dxf" else "slab_rebar_plan"

    # Prepare layer list and top_bottom filter from the cached data
    export_layers = layers if layers else sorted(data["Layer"].unique().tolist())
    if top and bottom:
        export_top_bottom = "both"
    elif top:
        export_top_bottom = "top"
    elif bottom:
        export_top_bottom = "bot"
    else:
        raise ValueError("At least one of top or bottom must be True.")

    cached_db = _CachedDatabase(data)
    optimizer = RebarOptimizer(params=params)
    result = SlabRebarExportResult()
    summaries: list[pd.DataFrame] = []

    # Save original ETABS unit (needed for floor-plan geometry, not for rebar data)
    try:
        orig_force, orig_len = etabs.get_current_unit()
    except Exception:
        orig_force, orig_len = "kgf", "mm"

    try:
        etabs.set_current_unit("N", "mm")

        def _run_group(layer_filter: list[str], dxf_path: Path | None):
            """Optimize one layer group, optionally writing its DXF plan."""
            bridge = optimizer.run_from_etabs_slab(
                database=cached_db,
                layers=layer_filter,
                top_bottom=export_top_bottom,
            )
            if dxf_path is not None:
                optimizer.export_etabs_slab_to_dxf(
                    etabs=etabs,
                    bridge_result=bridge,
                    output_path=str(dxf_path),
                    top_color=5,
                    bot_color=3,
                    story_note_label="Slab Reinforcement",
                )
                result.dxf_files.append(str(dxf_path))
                log.info(f"Exported layer(s) {'/'.join(layer_filter)} to {dxf_path}")
            if write_summary:
                table = optimizer.generate_etabs_slab_summary_table(bridge)
                if table is not None and not table.empty:
                    summaries.append(table)

        if separate_layers:
            for layer in export_layers:
                dxf_path = output_dir / f"{base_name}_{layer.lower()}.dxf" if write_dxf else None
                _run_group([layer], dxf_path)
        else:
            dxf_path = output_dir / f"{base_name}.dxf" if write_dxf else None
            _run_group(export_layers, dxf_path)

        if summaries:
            summary = pd.concat(summaries, ignore_index=True)
            result.summary = summary.sort_values(
                ["Story", "StripObject", "Layer", "Station"]
            ).reset_index(drop=True)
            excel_path = output_dir / f"{base_name}_summary.xlsx"
            try:
                result.summary.to_excel(excel_path, index=False, sheet_name="Station Summary")
                apply_excel_header(excel_path)
                result.excel_path = str(excel_path)
                log.info(f"Wrote station summary table to {excel_path}")
            except Exception as exc:
                log.warning(f"Could not write summary Excel file: {exc}")

        if open_output:
            for path in result.dxf_files[:1] + ([result.excel_path] if result.excel_path else []):
                open_path(path)

        lines: list[str] = []
        if result.dxf_files:
            lines.append(f"\u2713 Exported {len(result.dxf_files)} DXF file(s):")
            lines.extend(f"  \u2022 {Path(f).name}" for f in result.dxf_files)
        if result.excel_path:
            rows = 0 if result.summary is None else len(result.summary)
            lines.append(
                f"\u2713 Station summary table: {Path(result.excel_path).name} ({rows} stations)"
            )
        elif write_summary:
            lines.append("No station summary rows were produced.")
        lines.append(f"\nLocation: {output_dir.resolve()}")
        result.text = "\n".join(lines)
        return result

    finally:
        try:
            etabs.set_current_unit(orig_force, orig_len)
            log.info(f"Restored ETABS unit: {orig_force}, {orig_len}")
        except Exception:
            pass

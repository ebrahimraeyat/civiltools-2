"""Slab Rebar Service — read from ETABS, cache, and prepare for export."""

from __future__ import annotations

import logging
import math
from typing import Any

import pandas as pd

log = logging.getLogger(__name__)


def compute_minimum_rebar_area(fc: float, fy: float, bw: float, d: float) -> float:
    """Minimum flexural rebar area (mm²) per Mabhas 9 (concrete code) §9-11-5-1.

    fc, fy in MPa; bw, d in cm (converted to mm internally).
    """
    bw_mm = bw * 10.0
    d_mm = d * 10.0
    return max(
        0.25 * math.sqrt(fc) / fy * bw_mm * d_mm,
        1.4 * bw_mm * d_mm / fy,
    )


def build_optimizer_params(
    continuous_rebar_top: float = 150.0,
    continuous_rebar_bot: float = 300.0,
    region_threshold: float = 0.0,
    min_area_threshold: float = 0.0,
    extend_length: float = 0.0,
    min_bar_length: float = 0.0,
    max_bars_per_point: int = 4,
    allowed_bar_sizes: list[str] | None = None,
    bar_priority: list[str] | None = None,
    single_size_only: bool = True,
    auto_hook_at_boundary: bool = True,
    hook_length: float | None = None,
    cover: float = 25.0,
    d_effective: float | None = None,
    support_zone: float = 300.0,
) -> dict[str, Any]:
    """Assemble a `rebars.OptimizerParams` kwargs dict from UI values.

    `hook_length=None` lets the optimizer derive the 90° hook leg from the
    largest bar of each region (12 x max db); `d_effective=None` means auto.
    """
    return {
        "continuous_rebar_top": continuous_rebar_top,
        "continuous_rebar_bot": continuous_rebar_bot,
        "region_threshold": region_threshold,
        "min_area_threshold": min_area_threshold,
        "extend_length": extend_length,
        "min_bar_length": min_bar_length,
        "max_bars_per_point": max_bars_per_point,
        "allowed_bar_sizes": allowed_bar_sizes,
        "bar_priority": bar_priority,
        "single_size_only": single_size_only,
        "auto_hook_at_boundary": auto_hook_at_boundary,
        "hook_length": hook_length,
        "cover": cover,
        "d_effective": d_effective,
        "support_zone": support_zone,
    }


class SlabRebarService:
    """Isolate ETABS I/O and data transformation for slab rebar operations."""

    def __init__(self, etabs: Any):
        """Initialize service with ETABS connection."""
        self.etabs = etabs
        self._cache: pd.DataFrame | None = None

    def read_slab_rebars(
        self,
        stories: list[str] | None = None,
        strip_objects: list[str] | None = None,
        layers: list[str] | None = None,
        top_bottom: str = "both",
    ) -> pd.DataFrame:
        """Read slab rebar data from ETABS database.
        
        Args:
            stories: Filter by story names, or None for all
            strip_objects: Filter by strip object names, or None for all
            layers: Filter by layer names (A, B, Other), or None for all
            top_bottom: "top", "bot", or "both"
        
        Returns:
            DataFrame with slab rebar data; may contain columns like:
            Story, StripObject, Layer, TopBot, Station, Region, Area, etc.
        """
        try:
            # Call etabs_api database function
            df = self.etabs.database.get_slab_rebars_for_drawing(
                stories=stories,
                strip_objects=strip_objects,
                layers=layers,
                top_bottom=top_bottom,
                statuses=None,
            )
            
            if df is None or df.empty:
                raise ValueError(
                    "No slab rebar data found in ETABS. "
                    "Ensure: 1) slab design has been run, "
                    "2) Design Results table exists and is populated, "
                    "3) Filters are correct."
                )
            
            log.info(f"Read {len(df)} slab rebar rows from ETABS")
            self._cache = df.copy()
            return df
        
        except AttributeError as e:
            raise RuntimeError(
                f"ETABS database method 'get_slab_rebars_for_drawing' not available: {e}. "
                "Ensure etabs_api is installed and up-to-date."
            )
        except Exception as e:
            raise RuntimeError(f"Failed to read slab rebars: {e}")

    def get_cached_data(self) -> pd.DataFrame | None:
        """Return the cached dataframe, or None if not yet read."""
        return self._cache.copy() if self._cache is not None else None

    def clear_cache(self):
        """Clear the cache."""
        self._cache = None

    def transform_to_groups(
        self,
        data: pd.DataFrame,
        separate_layers: bool = False,
    ) -> list[dict[str, Any]]:
        """Transform raw data into grouped plans.
        
        When separate_layers=True, group by (Story, Layer, TopBot).
        When separate_layers=False, group by (Story, TopBot) (merge layers).
        
        Args:
            data: Raw slab rebar dataframe
            separate_layers: If True, one group per layer; if False, merge layers
        
        Returns:
            List of dicts with keys:
              - key: str (group identifier)
              - data: DataFrame (rows for this group)
              - story: str
              - layer: str or "All"
              - side: "top" or "bottom"
        """
        if data is None or data.empty:
            return []
        
        if separate_layers:
            # Group by (Story, Layer, TopBot)
            key_cols = ["Story", "Layer", "TopBot"]
        else:
            # Group by (Story, TopBot), merge all layers
            key_cols = ["Story", "TopBot"]
            data = data.copy()
            data["Layer"] = "All"  # Override to merge
        
        groups = []
        for group_key, group_df in data.groupby(key_cols):
            # Unpack tuple key
            if separate_layers:
                story, layer, side = group_key
            else:
                story, side = group_key
                layer = "All"
            
            key_str = f"{story}_{layer}_{side}".replace(" ", "_").lower()
            groups.append({
                "key": key_str,
                "data": group_df.reset_index(drop=True),
                "story": story,
                "layer": layer,
                "side": side,
            })
        
        log.info(f"Transformed into {len(groups)} export groups")
        return groups

    def get_optimizer_params(self) -> dict[str, float]:
        """Return default optimizer parameters."""
        return {
            "continuous_rebar_top": 150,
            "continuous_rebar_bot": 300,
            "region_threshold": 0.0,
            "min_area_threshold": 0.0,
            "extend_length": 0.0,
            "min_bar_length": 0.0,
        }

    @staticmethod
    def apply_minimum_reinforcement(
        data: pd.DataFrame,
        fc: float = 30.0,
        fy: float = 340.0,
        bw: float = 12.0,
        d: float = 27.0,
        area_col: str = "Area",
        exception_factor: float = 1.33,
    ) -> pd.DataFrame:
        """Bump each row's required area up to the code minimum (Mabhas 9 §9-11-5-1).

        Per §3-1-5-11-9, the minimum is skipped where `exception_factor * As_calc`
        is already below it — the requirement is then capped at that value instead.
        """
        if data is None or data.empty:
            return data

        as_min = compute_minimum_rebar_area(fc, fy, bw, d)
        result = data.copy()
        as_calc = result[area_col].astype(float)
        as_min_applied = (exception_factor * as_calc).clip(upper=as_min)
        result[area_col] = as_calc.clip(lower=as_min_applied)

        n_bumped = int((result[area_col] > as_calc).sum())
        log.info(f"Minimum reinforcement applied: {n_bumped}/{len(result)} rows bumped up")
        return result

"""Per-model run configuration for the Concrete Optimization command.

Mirrors ``report/report_config.py``'s ``ReportConfig`` pattern: a full
snapshot dataclass saved as JSON next to the ETABS model, so re-running the
optimization on the same model restores every previous choice (member
selection, catalog tolerances, detailing, cost, controls, algorithm).
"""

from __future__ import annotations

import copy
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

OPTIMIZATION_CONFIG_SCHEMA_VERSION = 1
OPTIMIZATION_SETTING_SECTIONS = (
    "catalog",
    "detailing",
    "cost",
    "controls",
    "geometric",
    "algorithm",
)


def _deep_merge(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(defaults)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


@dataclass
class OptimizationRunConfig:
    schema_version: int = OPTIMIZATION_CONFIG_SCHEMA_VERSION

    # ── Per-model member selection ──────────────────────────────────
    use_all_members: bool = True
    beam_names: list[str] = field(default_factory=list)
    column_names: list[str] = field(default_factory=list)
    roof_column_exclusions: list[str] = field(default_factory=list)
    catalog_json_path: str = ""

    # ── Snapshot of every tunable setting (seeded from global defaults) ─
    catalog: dict[str, Any] = field(default_factory=dict)
    detailing: dict[str, Any] = field(default_factory=dict)
    cost: dict[str, Any] = field(default_factory=dict)
    controls: dict[str, Any] = field(default_factory=dict)
    geometric: dict[str, Any] = field(default_factory=dict)
    algorithm: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_global_defaults(cls) -> OptimizationRunConfig:
        """Seed a new run config from the shared (all-models) defaults JSON."""
        from civiltools.commands.optimization_settings import load_optimization_settings

        settings = load_optimization_settings()
        return cls(
            catalog=copy.deepcopy(settings["catalog"]),
            detailing=copy.deepcopy(settings["detailing"]),
            cost=copy.deepcopy(settings["cost"]),
            controls=copy.deepcopy(settings["controls"]),
            geometric=copy.deepcopy(settings["geometric"]),
            algorithm=copy.deepcopy(settings["algorithm"]),
        )

    @classmethod
    def for_model(cls, model_path: Path | str) -> OptimizationRunConfig:
        """Seed from current global defaults, then overlay this model's saved snapshot."""
        run_config = cls.from_global_defaults()
        existing = cls.load_for_model(model_path)
        if existing is None:
            return run_config

        run_config.use_all_members = existing.use_all_members
        run_config.beam_names = copy.deepcopy(existing.beam_names)
        run_config.column_names = copy.deepcopy(existing.column_names)
        run_config.roof_column_exclusions = copy.deepcopy(existing.roof_column_exclusions)
        run_config.catalog_json_path = existing.catalog_json_path

        for section in OPTIMIZATION_SETTING_SECTIONS:
            defaults = getattr(run_config, section)
            overrides = getattr(existing, section)
            if isinstance(defaults, dict) and isinstance(overrides, dict):
                setattr(run_config, section, _deep_merge(defaults, overrides))
            else:
                setattr(run_config, section, copy.deepcopy(overrides))
        return run_config

    # ── Serialization ─────────────────────────────────────────────────

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> OptimizationRunConfig:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in known})

    def save(self, filepath: Path | str) -> None:
        Path(filepath).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, filepath: Path | str) -> OptimizationRunConfig:
        data = json.loads(Path(filepath).read_text(encoding="utf-8"))
        return cls.from_dict(data)

    @staticmethod
    def default_config_path(model_path: Path | str) -> Path:
        """Convention: ``<model_stem>_optimization_config.json``."""
        p = Path(model_path)
        return p.parent / f"{p.stem}_optimization_config.json"

    @classmethod
    def load_for_model(cls, model_path: Path | str) -> OptimizationRunConfig | None:
        path = cls.default_config_path(model_path)
        if not path.exists():
            return None
        try:
            return cls.load(path)
        except (OSError, json.JSONDecodeError):
            return None

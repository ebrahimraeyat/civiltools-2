# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Background worker that runs a concrete optimization search (COM/STA-safe).

Mirrors the ``ControlWorker``/``CopyWorker`` pattern used elsewhere in the
app: ETABS COM calls happen inside ``run()`` on a dedicated ``QThread`` while
Qt signals report progress back to the dialog on the GUI thread.
"""

from __future__ import annotations

import traceback
from typing import Any

from PySide6.QtCore import QThread, Signal

from civiltools.building.optimization_builder import build_optimization_objects
from civiltools.building.optimization_config import OptimizationRunConfig

__all__ = ["OptimizationWorker"]


class OptimizationWorker(QThread):
    """Runs ``run_concrete_optimization`` in a background thread."""

    #: One ``EvaluationRecord.as_dict()`` per candidate evaluated.
    evaluation = Signal(dict)
    #: Emitted with the final ``ConcreteOptimizationResult`` on success.
    finished_ok = Signal(object)
    #: Emitted with a formatted traceback on unexpected failure.
    failed = Signal(str)
    #: Emitted when the run stopped early because ``cancel()`` was called.
    cancelled = Signal()

    def __init__(self, run_config: OptimizationRunConfig, etabs: Any, parent=None):
        super().__init__(parent)
        self.run_config = run_config
        self.etabs = etabs
        self._cancel_requested = False
        self.setTerminationEnabled(True)

    def cancel(self) -> None:
        """Request a graceful stop before the next ETABS evaluation."""
        self._cancel_requested = True

    def _is_cancel_requested(self) -> bool:
        return self._cancel_requested

    def run(self) -> None:
        import inspect

        from etabs_api.optimization import (
            OptimizationCancelled,
            build_property_groups_from_catalog_file,
            run_concrete_optimization,
        )

        from civiltools.building.optimization_builder import get_current_design

        try:
            config, evaluator, algorithm, settings, dgbm_settings = build_optimization_objects(
                self.run_config,
                self.etabs,
                cancel_requested=self._is_cancel_requested,
            )

            # Try to seed the population with the current ETABS design
            seed_design = None
            try:
                _, property_groups = build_property_groups_from_catalog_file(
                    self.run_config.catalog_json_path
                )
                seed_design = get_current_design(self.etabs, config, property_groups)
            except Exception:
                pass  # Seeding is optional

            # Check if run_concrete_optimization supports seed_design parameter
            sig = inspect.signature(run_concrete_optimization)
            supports_seed = "seed_design" in sig.parameters

            kwargs = {
                "algorithm": algorithm,
                "settings": settings,
                "dgbm_settings": dgbm_settings,
                "evaluation_callback": lambda record: self.evaluation.emit(record.as_dict()),
            }

            if supports_seed and seed_design:
                kwargs["seed_design"] = seed_design

            result = run_concrete_optimization(
                config,
                evaluator,
                **kwargs,
            )
            self.finished_ok.emit(result)
        except OptimizationCancelled:
            self.cancelled.emit()
        except Exception:
            self.failed.emit(traceback.format_exc())

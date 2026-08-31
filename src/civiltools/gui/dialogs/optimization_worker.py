# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Background worker that runs a concrete optimization search (COM/STA-safe).

Mirrors the ``ControlWorker``/``CopyWorker`` pattern used elsewhere in the
app: ETABS COM calls happen inside ``run()`` on a dedicated ``QThread`` while
Qt signals report progress back to the dialog on the GUI thread.
"""

from __future__ import annotations

import time
import traceback
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from civiltools.building.optimization_builder import build_optimization_objects
from civiltools.building.optimization_config import OptimizationRunConfig

__all__ = ["OptimizationWorker", "save_as_working_model"]


def save_as_working_model(etabs: Any, *, folder_name: str = "optimization_results") -> Path:
    """Save the live ETABS model under a new, related name and return that path.

    Uses ``File.SaveAs`` so the running session switches to the new file; since it
    never writes to the original path, the original ``.edb`` on disk is untouched.
    """
    try:
        source = getattr(etabs, "etabs", etabs)
        model_path = source.SapModel.GetModelFilename()
    except Exception:
        return Path()

    source_path = Path(model_path).resolve()
    if not source_path.exists() or source_path.suffix.lower() != ".edb":
        return Path()
    if source_path.parent.name == folder_name:
        return source_path

    target_dir = source_path.parent / folder_name
    target_dir.mkdir(parents=True, exist_ok=True)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    target_path = target_dir / f"{source_path.stem}_opt_{stamp}.edb"
    counter = 1
    while target_path.exists():
        target_path = target_dir / f"{source_path.stem}_opt_{stamp}_{counter}.edb"
        counter += 1

    source.SapModel.File.SaveAs(str(target_path))
    return target_path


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

    def __init__(
        self,
        run_config: OptimizationRunConfig,
        etabs: Any,
        parent=None,
    ):
        super().__init__(parent)
        self.run_config = run_config
        self.source_etabs = etabs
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
            original_path = self.source_etabs.SapModel.GetModelFilename()
        except Exception:
            original_path = ""

        # The seeded first candidate (see below) evaluates this exact design, so the
        # original model is effectively scored before anything is saved elsewhere.
        working_path = save_as_working_model(self.source_etabs)
        if not working_path or not working_path.exists():
            self.failed.emit(
                "Could not save a working copy of the ETABS model — aborting so the "
                "original file is never touched."
            )
            return

        try:
            config, evaluator, algorithm, settings, dgbm_settings = build_optimization_objects(
                self.run_config,
                self.source_etabs,
                cancel_requested=self._is_cancel_requested,
            )

            # Seed the population with the design that was just saved as the
            # working copy (identical to the original at this point).
            seed_design = None
            try:
                members, property_groups = build_property_groups_from_catalog_file(
                    self.run_config.catalog_json_path
                )
                seed_design = get_current_design(self.source_etabs, members, property_groups)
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
        finally:
            if original_path:
                try:
                    self.source_etabs.SapModel.File.OpenFile(str(original_path))
                except Exception:
                    pass

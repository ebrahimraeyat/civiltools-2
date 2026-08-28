# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""Background worker that runs a concrete optimization search (COM/STA-safe).

Mirrors the ``ControlWorker``/``CopyWorker`` pattern used elsewhere in the
app: ETABS COM calls happen inside ``run()`` on a dedicated ``QThread`` while
Qt signals report progress back to the dialog on the GUI thread.
"""

from __future__ import annotations

import shutil
import time
import traceback
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from civiltools.building.optimization_builder import build_optimization_objects
from civiltools.building.optimization_config import OptimizationRunConfig

__all__ = ["OptimizationWorker", "prepare_working_model"]


def prepare_working_model(etabs: Any, *, folder_name: str = "optimization_results") -> Path:
    """Duplicate the active ETABS model to a separate file on disk.

    Only reads ``GetModelFilename`` and copies bytes on disk — it never calls into the
    live ETABS session (no ``OpenFile``/``Save``), so the original model stays open and
    unmodified. The optimization run opens the copy in its own isolated ETABS process.
    """
    try:
        source = getattr(etabs, "etabs", etabs)
        model_path = source.SapModel.GetModelFilename()
    except Exception:
        return Path()

    source_path = Path(model_path).resolve()
    if not source_path.exists() or source_path.suffix.lower() != ".edb":
        return source_path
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

    shutil.copy2(source_path, target_path)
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
        working_model_path: Path | str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.run_config = run_config
        self.source_etabs = etabs
        self.etabs = etabs
        self.working_model_path = Path(working_model_path) if working_model_path else None
        self._cancel_requested = False
        self.setTerminationEnabled(True)

    def cancel(self) -> None:
        """Request a graceful stop before the next ETABS evaluation."""
        self._cancel_requested = True

    def _is_cancel_requested(self) -> bool:
        return self._cancel_requested

    def run(self) -> None:
        import inspect

        from etabs_api import etabs_obj
        from etabs_api.optimization import (
            OptimizationCancelled,
            build_property_groups_from_catalog_file,
            run_concrete_optimization,
        )

        from civiltools.building.optimization_builder import get_current_design

        working_path = self.working_model_path
        if working_path is None:
            working_path = prepare_working_model(self.source_etabs)
            self.working_model_path = working_path

        if not working_path or not working_path.exists():
            self.failed.emit(
                "Could not create a working copy of the ETABS model — aborting so the "
                "original file is never touched."
            )
            return

        # Run in a fully separate ETABS process; never call into the live session
        # that owns the original file (that was previously overwriting it).
        try:
            working_etabs = etabs_obj.EtabsModel(
                attach_to_instance=False,
                backup=False,
                software=getattr(self.source_etabs, "software", "ETABS"),
                model_path=str(working_path),
            )
        except Exception:
            working_etabs = None

        if working_etabs is None or not getattr(working_etabs, "success", False):
            self.failed.emit(
                "Could not open an isolated ETABS instance for the working copy — "
                "aborting so the original model is never touched."
            )
            return

        self.etabs = working_etabs

        try:
            config, evaluator, algorithm, settings, dgbm_settings = build_optimization_objects(
                self.run_config,
                working_etabs,
                cancel_requested=self._is_cancel_requested,
            )

            # Try to seed the population with the current ETABS design,
            # while keeping the original model untouched.
            seed_design = None
            try:
                _, property_groups = build_property_groups_from_catalog_file(
                    self.run_config.catalog_json_path
                )
                seed_design = get_current_design(self.source_etabs, config, property_groups)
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
            try:
                working_etabs.etabs.ApplicationExit(False)
            except Exception:
                pass

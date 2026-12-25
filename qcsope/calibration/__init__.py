"""校正流程（spec §12.5，CP7）與文獻校準資料（spec §22）。

Calibration routines (spec §12.5, CP7) and literature calibration data (spec §22).

主要入口 / main entry points::

    from qcsope.calibration import run_calibration
    cal = run_calibration(lab.drivers, model, "all")      # → CalibrationSet
    model = model.with_calibration(cal.to_overlay(model))
"""

from qcsope.calibration.calset import (
    DEFAULT_ORDER,
    CalibrationSet,
    overlay_from_entries,
    routine_names,
    run_calibration,
)
from qcsope.calibration.fitting import CountFit, FitError, fit_counts, multinomial_fit
from qcsope.calibration.routines import ROUTINES, CalibrationError, Parameter, RoutineResult
from qcsope.calibration.session import Counts, LabSession

__all__ = [
    "DEFAULT_ORDER",
    "ROUTINES",
    "CalibrationError",
    "CalibrationSet",
    "CountFit",
    "Counts",
    "FitError",
    "LabSession",
    "Parameter",
    "RoutineResult",
    "fit_counts",
    "multinomial_fit",
    "overlay_from_entries",
    "routine_names",
    "run_calibration",
]

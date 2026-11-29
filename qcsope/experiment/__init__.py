"""故障注入與實驗模式（spec §18，CP13）。

Fault injection and experiment mode (spec §18, CP13).

* :class:`Experiment`：``set_temperature``、``inject``、``sweep``、``run``、``reset``。
* :data:`EFFECTS`：§18 效果 → 元件參數 / §18 effects → component parameters.
* :mod:`qcsope.experiment.presets`：預設實驗 E1–E8，各附趨勢方向 / preset experiments E1–E8.
"""

from qcsope.experiment.effects import EFFECTS, ENVIRONMENT, Effect, ExperimentError, Target, effect_names
from qcsope.experiment.experiment import Experiment, Injection, ParamChange, SweepResult

__all__ = [
    "EFFECTS",
    "ENVIRONMENT",
    "Effect",
    "Experiment",
    "ExperimentError",
    "Injection",
    "ParamChange",
    "SweepResult",
    "Target",
    "effect_names",
]

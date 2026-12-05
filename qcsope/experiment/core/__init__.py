"""實驗模式核心：``Experiment``、§18 效果表與注入（spec §18、§19.1）。

Experiment-mode core: ``Experiment``, the §18 effect table and injection (spec §18, §19.1).

本套件只透過傳入的後端物件的公開方法回呼後端，從不匯入 ``qcsope.backends``，因此位於後端之下，
``backend.experiment()`` 可直接匯入它（spec §19.1 的分層，不需要 ``ignore_imports``）。
This package calls back into a backend only through the public methods of the backend object it is
given and never imports ``qcsope.backends``, so it sits below the backends and ``backend.experiment()``
may import it directly (spec §19.1 layering, no ``ignore_imports``).
"""

from qcsope.experiment.core.effects import EFFECTS, ENVIRONMENT, Effect, ExperimentError, Target, effect_names
from qcsope.experiment.core.experiment import (
    Experiment,
    InjectableBackend,
    Injection,
    ParamChange,
    SweepResult,
)

__all__ = [
    "EFFECTS",
    "ENVIRONMENT",
    "Effect",
    "Experiment",
    "ExperimentError",
    "InjectableBackend",
    "Injection",
    "ParamChange",
    "SweepResult",
    "Target",
    "effect_names",
]

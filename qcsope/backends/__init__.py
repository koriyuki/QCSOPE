"""後端（spec §12）。CP3：T0 虛擬後端；真實（抽象）與 MockLab 後端於 CP7 加入。

Backends (spec §12). CP3: the T0 virtual backend; real (abstract) and MockLab backends arrive in CP7.
物理層合約：不得匯入理想閘 / must not import ideal gates.
"""

from qcsope.backends.executor import BatchPhysics, ExecutionSettings, batch_physics, exact_outcomes
from qcsope.backends.virtual import BackendCapabilities, Job, VirtualBackend

__all__ = [
    "BackendCapabilities",
    "BatchPhysics",
    "ExecutionSettings",
    "Job",
    "VirtualBackend",
    "batch_physics",
    "exact_outcomes",
]

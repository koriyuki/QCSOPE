"""後端（spec §12）：T0 虛擬後端、經由驅動的真實（抽象）後端、模擬實驗室與 MockLab。

Backends (spec §12): the T0 virtual backend, the real (abstract) backend operating through drivers,
the simulated lab and MockLab (a lab with hidden true parameters, CP7).
物理層合約：不得匯入理想閘 / must not import ideal gates.
"""

from qcsope.backends.drivers import DriverSet, apply_control, apply_pir
from qcsope.backends.executor import BatchPhysics, ExecutionSettings, batch_physics, exact_outcomes
from qcsope.backends.lab import SimulatedLab
from qcsope.backends.longrun import resume, run_resumable
from qcsope.backends.mocklab import HiddenSpec, MockLab
from qcsope.backends.real import RealBackend
from qcsope.backends.virtual import BackendCapabilities, Job, VirtualBackend

__all__ = [
    "BackendCapabilities",
    "BatchPhysics",
    "DriverSet",
    "ExecutionSettings",
    "HiddenSpec",
    "Job",
    "MockLab",
    "RealBackend",
    "SimulatedLab",
    "VirtualBackend",
    "apply_control",
    "apply_pir",
    "batch_physics",
    "exact_outcomes",
    "resume",
    "run_resumable",
]

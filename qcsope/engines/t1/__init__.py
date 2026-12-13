"""T1 qubit 軌跡引擎（spec §8.3，CP8）。物理層：不得匯入理想閘。

T1 qubit trajectory engine (spec §8.3, CP8). Physical tier: must not import ideal gates.
"""

from qcsope.engines.t1.engine import (
    AssemblyStep,
    ExecutablePattern,
    FuseStep,
    MeasStep,
    Outcome,
    PauliFrame,
    PrepStep,
    T1Engine,
    T1Result,
    TrajectoryState,
)

__all__ = [
    "AssemblyStep",
    "ExecutablePattern",
    "FuseStep",
    "MeasStep",
    "Outcome",
    "PauliFrame",
    "PrepStep",
    "T1Engine",
    "T1Result",
    "TrajectoryState",
]

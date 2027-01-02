"""T2 stabilizer / Pauli-frame 引擎（spec §8.4，CP11）。抽象層：只有 Clifford 記帳。

T2 stabilizer / Pauli-frame engine (spec §8.4, CP11). Abstract tier: Clifford bookkeeping only.

計算由 Stim 進行（spec §23.6 PR-2）/ Stim does the computing (spec §23.6 PR-2).
"""

from qcsope.engines.t2.frame import (
    CliffordLayer,
    FrameSimulator,
    joint_error_lines,
    pack_bits,
    stim_seed,
    unpack_bits,
)
from qcsope.engines.t2.tableau import PauliString, Tableau

__all__ = [
    "CliffordLayer",
    "FrameSimulator",
    "PauliString",
    "Tableau",
    "joint_error_lines",
    "pack_bits",
    "stim_seed",
    "unpack_bits",
]

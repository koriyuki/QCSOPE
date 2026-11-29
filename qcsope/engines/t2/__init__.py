"""T2 stabilizer / Pauli-frame 引擎（spec §8.4，CP11）。抽象層：只有 Clifford 記帳。

T2 stabilizer / Pauli-frame engine (spec §8.4, CP11). Abstract tier: Clifford bookkeeping only.
"""

from qcsope.engines.t2.frame import CliffordLayer, FrameSimulator, pack_bits, unpack_bits
from qcsope.engines.t2.tableau import PauliString, Tableau

__all__ = ["CliffordLayer", "FrameSimulator", "PauliString", "Tableau", "pack_bits", "unpack_bits"]

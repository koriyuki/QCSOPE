"""07 — Noise budget：哪個物理效應造成多少誤差（ablation／Shapley）。

07 — Noise budget: how much each physical effect contributes (ablation / Shapley).

**[中]** 依序把每一群物理效應理想化並重算，所有群組都理想化時等於理想結果（自洽檢查）。
**[EN]** Each group of effects is idealized in turn and the circuit recomputed; idealizing every group
reproduces the ideal result (a self-consistency check).
"""

from __future__ import annotations

from _common import DEVICES

from qcsope.analysis import noise_budget
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.results import Result

qc = QuantumCircuit(1, 1, name="h")
qc.h(0)
qc.measure(0, 0)
vb = VirtualBackend(DEVICES / "photonic/p1_single_qubit.qhdl.yaml", preset="literature_2026", seed=3)


def accepted(r: Result) -> float:
    """Metric on the whole Result (SPEC-EXP-001) / 以整個 Result 計算的指標。"""
    return float(r.accepted_fraction)


nb = noise_budget(vb, qc, accepted, shots=None, metric_name="accepted fraction")
print(nb.show())
print("largest contribution:", nb.ranked()[0][0])

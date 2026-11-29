"""08 — 校正迴圈：RealBackend + MockLab（隱藏真值）與數位分身（測試 C）。

08 — The calibration loop: RealBackend on a MockLab (hidden truth) and the digital twin (Test C).

**[中]** MockLab 是「真實實驗室」的模擬：它的製程抽樣與偏移對 RealBackend 隱藏。校正流程只用量測
資料修正模型；校正後數位分身與實驗量測的 TVD 下降。
**[EN]** The MockLab simulates a real lab whose fabrication draw and offsets are hidden from the
RealBackend. Calibration corrects the model from measurements only; afterwards the twin's TVD to the
lab measurements drops.
"""

from __future__ import annotations

from _common import DEVICES, shots

from qcsope.backends import MockLab, RealBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device


def ry(theta: float) -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.ry(theta, 0)
    qc.measure(0, 0)
    return qc


def tvd(a: dict[str, float], b: dict[str, float]) -> float:
    return 0.5 * sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in set(a) | set(b))


device = load_device(DEVICES / "photonic/p1_single_qubit.qhdl.yaml", preset="literature_2026")
lab = MockLab(device, seed=3)
rb = RealBackend(device, lab.drivers)


def twin_tvd() -> float:
    prog = rb.compile(ry(1.2))
    meas = rb.run(prog, shots(100_000, 2_000)).result().probabilities(include_rejected=True)
    return tvd(meas, rb.twin().exact(prog))


print(f"TVD(lab, twin) before calibration: {twin_tvd():.4f}")
cal = rb.calibrate("all")
print("routines:", [r.routine for r in cal.results])
print(f"TVD(lab, twin) after calibration:  {twin_tvd():.4f}")

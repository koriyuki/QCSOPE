"""09 — 實驗模式：故障注入、溫度旋鈕與參數掃描。

09 — Experiment mode: fault injection, the temperature knob and parameter sweeps.

**[中]** 注入寫在 ``experiment`` 來源層，控制器看不到；物理引擎重算結果，``changes()`` 列出每個參數
的前後值與來源層。
**[EN]** Injections live in the ``experiment`` source layer, invisible to the controller; the physics
recomputes the result and ``changes()`` lists before/after values and source layers.
"""

from __future__ import annotations

from _common import DEVICES, shots

from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit

vb = VirtualBackend(DEVICES / "photonic/p1_single_qubit.qhdl.yaml", preset="literature_2026")
exp = vb.experiment()
exp.inject("qd0", "source_dephasing", 2.0, mode="scale")
LOSS_DB_CM = [0.0, 1.0, 3.0]
exp.sweep("waveguide", "waveguide_loss", LOSS_DB_CM, unit="dB/cm")
qc = QuantumCircuit(1, 1)
qc.h(0)
qc.measure_all()
sw = exp.run(qc, shots(2_000, 200), seed=1)
# sw.values 已換算成 SI（Np/m）/ sw.values are stored in SI units (Np/m)
for db, si, r in zip(LOSS_DB_CM, sw.values, sw.results, strict=True):
    print(f"waveguide loss {db:.1f} dB/cm ({si:.2f} Np/m) → accepted fraction {r.accepted_fraction:.3f}")
for c in exp.changes()[:5]:
    print(c)

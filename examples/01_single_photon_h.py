"""01 — 單光子 dual-rail qubit 上的 H 閘（T0）。

01 — An H gate on a single-photon dual-rail qubit (T0).

**[中]** 編譯器把 H 轉成晶片上的 MZI 相位設定（只用控制系統的模型），T0 物理引擎由量子點光源、波導、
MZI 與 SNSPD 的物理參數算出結果。`ideal` preset 是全部 L0（應得到 50/50），`literature_2026` 有光源效率、
損耗與探測器暗計數，所以會有被拒絕（沒有光子）的 shot。
**[EN]** The compiler turns H into MZI phase settings using the control system's model only; the T0
engine computes the result from the physics of the quantum-dot source, waveguides, MZIs and SNSPDs.
``ideal`` is all-L0 (50/50); ``literature_2026`` loses photons, so some shots are rejected.
"""

from __future__ import annotations

from _common import DEVICES, shots

from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit

qc = QuantumCircuit(1, 1, name="h")
qc.h(0)
qc.measure(0, 0)

for preset in ("ideal", "literature_2026"):
    vb = VirtualBackend(DEVICES / "photonic/p1_single_qubit.qhdl.yaml", preset=preset, seed=1)
    prog = vb.compile(qc)
    res = vb.run(prog, shots(10_000, 500), seed=1).result()
    print(
        f"{preset:16s} P(0|acc) = {res.probabilities().get('0', 0.0):.3f}  accepted = {res.accepted_fraction:.3f}"
    )
    print("  exact:", {k: round(v, 4) for k, v in vb.exact(prog).items()})

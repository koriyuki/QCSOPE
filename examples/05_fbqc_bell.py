"""05 — FBQC 上的 Bell 態（MBQC 編譯 + T1 引擎）。

05 — A Bell state with fusion-based quantum computing (MBQC compilation + the T1 engine).

**[中]** 多 qubit 電路在 P2 FBQC 裝置上編譯成 GHZ-3 資源態與 fusion 網路；T1 以 T0 萃取的 instrument
執行。沒有 QEC 時每個 fusion 都必須成功，manifest 的 ``sampling`` 會說明是否使用重要性抽樣。
**[EN]** On the P2 FBQC device multi-qubit circuits compile to GHZ-3 resource states and a fusion
network; T1 runs with instruments extracted by T0. Without QEC every fusion must succeed, and the
manifest's ``sampling`` field says whether importance sampling was used.
"""

from __future__ import annotations

from _common import DEVICES, shots

from qcsope.backends import VirtualBackend
from qcsope.compiler.compile import CompileOptions
from qcsope.frontend import QuantumCircuit

qc = QuantumCircuit(2, 2, name="bell")
qc.h(0)
qc.cx(0, 1)
qc.measure(0, 0)
qc.measure(1, 1)

vb = VirtualBackend(DEVICES / "photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026", tier="T1", seed=3)
prog = vb.compile(qc, CompileOptions(multiplexing=64))
res = vb.run(prog, shots(10_000, 200), seed=1).result()
print("probabilities:", {k: round(v, 3) for k, v in res.probabilities().items()})
summary = prog.summary()
print("sampling:", res.manifest["sampling"])
print(f"fusions = {summary['fusions']}  resource states = {summary['resource_states']}")
print(f"predicted shot success = {prog.predicted_shot_success:.3e}")

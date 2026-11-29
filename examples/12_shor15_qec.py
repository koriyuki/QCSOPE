"""12 — 有 QEC 的 Shor-15（T3：邏輯錯誤模型由同一裝置的記憶實驗推導）。

12 — Shor-15 with QEC (T3: the logical error model is derived from memory experiments on the same device).

**[中]** ``LogicalErrorModel`` 的每個通道都追溯到一個 run bundle；T3 以理想邏輯動作 ∘ 邏輯錯誤通道執行
（``abstraction_level = "logical"``），manifest 列出光子、光源、fusion 與機器時間等資源。
**[EN]** Every channel of the ``LogicalErrorModel`` traces back to a run bundle; T3 runs ideal logical
action ∘ logical error channel and the manifest lists photons, sources, fusions and machine time.
"""

from __future__ import annotations

import tempfile

from _common import DEVICES, shots

from qcsope.algorithms import shor_circuit, shor_success_keys
from qcsope.backends import VirtualBackend
from qcsope.compiler import QECOptions
from qcsope.hardware import load_device

below = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}
dev = load_device(DEVICES / "photonic/p2_fbqc_small.qhdl.yaml", preset="ideal", overrides=below)
run_dir = tempfile.mkdtemp(prefix="qcsope-ex12-")
vb = VirtualBackend(dev, tier="T3", qec=QECOptions(d=3, shots=shots(4_000, 800), run_dir=run_dir))
res = vb.run(shor_circuit(15, 7, "iterative"), shots(2_000, 200)).result()
keys = set(shor_success_keys(3, 15, 7))
print("P(success) =", round(float(res.success_probability(lambda k: k in keys)), 4))
print("warnings:", res.manifest["warnings"])
print("resources:", {k: v for k, v in list(res.manifest["resources"].items())[:6]})

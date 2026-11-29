"""02 — 同一個電路在偏振編碼平台（B1：波片與 PBS）上執行。

02 — The same circuit on the polarization-encoded platform (B1: wave plates and a PBS).

**[中]** 前端電路與架構無關；換成 B1 裝置時，編譯器改用半波片／四分之一波片角度實現旋轉，偏振
encoding 的 manifest 會標示 ``encoding = polarization``。B1 用 SPDC 預告光源，文獻參數下大多數
shot 因未預告（``aborted_herald``）而被丟棄；這是光源物理，不是錯誤，所以這裡同時列出精確機率。
**[EN]** The front-end circuit is architecture-neutral; on B1 the compiler realizes rotations with
half- and quarter-wave-plate angles and the manifest reports the polarization encoding. B1 uses a heralded SPDC source, so with literature
parameters most shots abort for lack of a herald (``aborted_herald``); that is source physics, so the
exact outcome probabilities are printed as well.
"""

from __future__ import annotations

from _common import DEVICES, shots

from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit

qc = QuantumCircuit(1, 1, name="ry")
qc.ry(1.0, 0)
qc.measure(0, 0)

for name in ("p1_single_qubit", "b1_polarization"):
    vb = VirtualBackend(DEVICES / f"photonic/{name}.qhdl.yaml", preset="literature_2026", seed=2)
    prog = vb.compile(qc)
    res = vb.run(prog, shots(10_000, 500), seed=2).result()
    ex = vb.exact(prog)
    p1 = ex["1"] / max(ex["0"] + ex["1"], 1e-300)
    print(
        f"{name:16s} encoding = {vb.capabilities.encoding:12s} exact P(1|acc) = {p1:.3f}"
        f"  accepted = {res.accepted_fraction:.4f}  (ideal sin²(0.5) = 0.230)"
    )

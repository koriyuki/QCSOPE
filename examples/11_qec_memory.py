"""11 — FBQC 表面碼記憶實驗（T2，d = 3 與 d = 5）與閾值判斷。

11 — FBQC surface-code memory experiments (T2, d = 3 and d = 5) and the threshold verdict.

**[中]** 每個 fusion 的錯誤與 erasure 由裝置物理（fusion instrument）推導；低於閾值時 d = 5 的邏輯
錯誤率低於 d = 3。這裡把 SNSPD 效率設為 99.5 %（低於閾值的情境）。
**[EN]** Fusion errors and erasures come from the device physics; below threshold d = 5 beats d = 3.
Here the SNSPD efficiency is set to 99.5 % (a below-threshold scenario).
"""

from __future__ import annotations

from _common import DEVICES, shots

from qcsope.hardware import load_device
from qcsope.qec import memory_experiment
from qcsope.qec.experiment import device_qec_model

below = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}
rd = load_device(DEVICES / "photonic/p2_fbqc_small.qhdl.yaml", preset="ideal", overrides=below).realize(
    seed=1
)
model = device_qec_model(rd)
for d in (3, 5):
    res = memory_experiment(rd, d, d, shots(20_000, 300), model=model, seed=1)
    print(f"d = {d}: p_L = {float(res.p_logical):.4f}  (unencoded fusions p = {float(res.p_unencoded):.4f})")

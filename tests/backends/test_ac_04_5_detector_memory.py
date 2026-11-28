"""AC-04.5／AC-04.7：探測器 reset 記憶在端到端執行中跨 shot 生效（spec §7.12、§7.16）。

AC-04.5 / AC-04.7: detector reset memory acts across shots in an end-to-end run.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from cp3_helpers import backend, circuit

from qcsope.results.events import CAUSE_AFTERPULSE

L2_DET = {"det_r0.fidelity": "L2", "det_r1.fidelity": "L2"}


def _clicks_per_shot(overrides: dict[str, object], shots: int) -> tuple[float, float]:
    b = backend("p1", seed=4, overrides=overrides)
    res = b.run(circuit(("x", ())), shots=shots, seed=9).result()
    ev = res.events
    assert ev is not None
    j = ev.detector_table.index("det_r1")
    return float(np.sum(ev.detector == j)) / shots, float(res.manifest["shot_period_s"])


@pytest.mark.platform_p1
def test_ac_04_5_snspd_reset_memory_lowers_click_rate_as_renewal_model() -> None:
    """L2 SNSPD（τ_reset = 40 ns、80 MHz）：每 shot 點擊率等於更新過程解析值（5σ）。
    With τ_reset = 40 ns at 80 MHz the per-shot click rate equals the renewal prediction."""
    shots = 40_000
    tau = {"det_r1.design.reset_time": {"value": 40, "unit": "ns"}}
    c, period = _clicks_per_shot(tau, shots)  # L1：無記憶 / no memory
    m, _ = _clicks_per_shot({**tau, **L2_DET}, shots)
    # 更新過程：上次點擊後第 k 個 shot 的點擊機率 h_k = c (1 − e^{−kT/τ}) / renewal hazard
    surv, mean_k = 1.0, 0.0
    for k in range(1, 400):
        mean_k += surv
        surv *= 1.0 - c * (1.0 - math.exp(-k * period / 40e-9))
    expect = 1.0 / mean_k
    sigma = math.sqrt(expect * (1 - expect) / shots) + math.sqrt(c * (1 - c) / shots)
    assert m < c - 0.05
    assert abs(m - expect) < 5 * sigma


@pytest.mark.platform_b1
def test_ac_04_5_spad_afterpulses_appear_in_events() -> None:
    """L2 SPAD 的 afterpulse 以 true_cause = 2 出現在事件中 / afterpulses are tagged in events."""
    ov = {
        "det_h.fidelity": "L2",
        "det_v.fidelity": "L2",
        "det_herald.fidelity": "L2",
        "det_h.design.afterpulse_probability": 0.2,
        "det_v.design.afterpulse_probability": 0.2,
    }
    b = backend("b1", seed=1, overrides=ov)
    res = b.run(circuit(("h", ())), shots=5_000, seed=2).result()
    assert res.events is not None
    assert int(np.sum(res.events.true_cause == CAUSE_AFTERPULSE)) > 0

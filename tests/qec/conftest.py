"""CP11 測試共用的裝置 / shared devices for the CP11 tests."""

from __future__ import annotations

from functools import cache
from typing import Any

from fbqc_helpers import p2_device

from qcsope.hardware import RealizedDevice

# 理想裝置 + boosted fusion 的 SNSPD 以 L1、效率 0.995 求值：未編碼 6-ring（每個結果 erasure ≈ 15 %）
# 高於閾值、(2,2) 編碼低於閾值 / ideal device with the boosted-fusion SNSPDs at L1 and 99.5 %
# efficiency: the unencoded 6-ring network (≈ 15 % erasure per outcome) is above threshold, the
# (2,2)-encoded one below
NEAR_THRESHOLD = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}


@cache
def near_threshold_device(delay_l1: bool = False) -> RealizedDevice:
    ov: dict[str, Any] = dict(NEAR_THRESHOLD)
    if delay_l1:
        ov["dl_*.fidelity"] = "L1"  # 光纖延遲線損耗 2 dB/km（§5.2）/ fiber delay loss 2 dB/km (§5.2)
    return p2_device("ideal", overrides=ov)


def _pump(doc: dict[str, Any], std: float) -> None:
    doc["environment"]["pump_drift"] = {"std": std, "correlation_time": {"value": 1.0, "unit": "s"}}


@cache
def pump_drift_device(std: float = 0.1, near_threshold: bool = False) -> RealizedDevice:
    """量子點泵浦功率漂移（§7.16 共享 OU 過程）；量子點以 L1 求值、效率鏈理想 / pump drift on the QD
    sources (L1 with an ideal efficiency chain) so the π-pulse area follows the shared pump factor."""
    ov: dict[str, Any] = {
        "qd_gen.fidelity": "L1",
        "qd_gen.beta_factor": 1.0,
        "qd_gen.cavity_outcoupling_efficiency": 1.0,
        "qd_gen.fiber_coupling_efficiency": 1.0,
        "qd_gen.pure_dephasing_rate_0K": {"value": 0.0, "unit": "1/ns"},
        # §5.2 的聲子耦合與漏光也歸零：效率鏈理想，只留泵浦漂移 / phonons and leakage off as well
        "qd_gen.phonon.alpha": {"value": 0.0, "unit": "ps^2"},
        "qd_gen.laser_leakage_fraction": 0.0,
    }
    if near_threshold:
        ov.update(NEAR_THRESHOLD)
    return p2_device("ideal", edit=lambda d: _pump(d, std), overrides=ov)

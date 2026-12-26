"""R2-F-03、F-04、F-06、F-08、F-11：閾值依資源態、預告機率 0、超過閾值的警告、每個參數各自的交點，以及沒有作用的
掃描與覆寫。

R2-F-03, F-04, F-06, F-08, F-11: thresholds per resource state, zero herald probability, the above-threshold
warning, one crossing per swept parameter, and sweeps and overrides without effect.
"""

from __future__ import annotations

import numpy as np
import pytest
from conftest import near_threshold_device
from fbqc_helpers import bell, p2_backend, p2_device

from qcsope.backends import ExecutionSettings
from qcsope.qec import device_qec_model, memory_experiment
from qcsope.qec.errors import ASSEMBLY_ASSUMED_IDEAL
from qcsope.qec.experiment import (
    ERASURE_THRESHOLDS,
    SweepPoint,
    erasure_only_threshold,
    memory_warnings,
    threshold_verdict,
)
from qcsope.qec.graph import cubic_graph
from qcsope.results import Estimate


# ------------------------------------------------------------------------------------- F-03
def test_r2_f_03_the_verdict_uses_the_threshold_of_the_resource() -> None:
    """RHG 是立方晶格的鍵滲流（閾值 0.2488）：平均邊 erasure 0.18 高於 6-ring 的閾值，低於 RHG 的 / RHG is bond
    percolation on the cubic lattice; 0.18 is above the 6-ring threshold and below the RHG one."""
    pl = {3: Estimate.proportion(0, 200), 5: Estimate.proportion(0, 200)}  # 零失敗：由 erasure 判定
    assert threshold_verdict(pl, 0.18, (3, 5), "rhg") == "inconclusive"
    assert threshold_verdict(pl, 0.18, (3, 5), "ring6_encoded22") == "above"
    assert threshold_verdict(pl, 0.26, (3, 5), "rhg") == "above"


def test_r2_f_03_rhg_threshold_from_our_own_decoder() -> None:
    """獨立於文獻值：以純 erasure 模擬 RHG 的 syndrome 圖求閾值 / independent of the literature value: the
    pure-erasure threshold of the RHG syndrome graph, simulated."""
    thr, _ = erasure_only_threshold(cubic_graph, (4, 8), (0.21, 0.23, 0.25, 0.27, 0.29), 1500, seed=3)
    assert thr is not None
    # 有限尺寸的交點略有偏移：10 % 以內，遠離 6-ring 的 0.12 / finite-size crossings shift slightly
    assert thr.value == pytest.approx(ERASURE_THRESHOLDS["rhg"], rel=0.10)


# ------------------------------------------------------------------------------------- F-04
def _no_photons() -> dict[str, dict[str, float]]:
    rd = p2_device("literature_2026")
    return {
        cid: {"beta_factor": 0.0}
        for cid, c in rd.device.components.items()
        if c.type == "qd_single_photon_source"
    }


def test_r2_f_04_sources_without_photons_erase_everything() -> None:
    """預告機率 0：以前拋出 ZeroDivisionError / a herald probability of 0 raised ZeroDivisionError."""
    ov = _no_photons()
    assert ov
    rd = p2_device("literature_2026")
    mdl = device_qec_model(rd, overrides=ov)
    assert mdl.summary["herald_prob"] == 0.0
    assert mdl.eta_upstream == 0.0
    res = memory_experiment(rd, 3, 2, 50, model=mdl)
    assert res.physical_summary["mean_p_erase"] == pytest.approx(1.0, abs=1e-12)
    assert res.warnings[0].startswith("QEC-W001")
    # 每個切面的奇偶是公平的銅板 / the parity of every cut is a fair coin
    assert res.p_logical.value > 0.5


# ------------------------------------------------------------------------------------- F-06
def test_r2_f_06_memory_warnings() -> None:
    over, note = memory_warnings(0.13, "ring6_encoded22")
    assert over.startswith("QEC-W001: above threshold")
    assert "0.13" in over
    assert "0.1198" in over
    assert note == ASSEMBLY_ASSUMED_IDEAL
    assert memory_warnings(0.11, "ring6") == (ASSEMBLY_ASSUMED_IDEAL,)
    assert memory_warnings(0.13, "rhg") == (ASSEMBLY_ASSUMED_IDEAL,)


# ------------------------------------------------------------------------------------- F-08
def test_r2_f_08_one_crossing_per_parameter(monkeypatch: pytest.MonkeyPatch) -> None:
    """以前只留下最後一個參數的交點，也不說是哪一個。曲線用已知交點的直線：d = 3 為 0.2，d = 5 為 0.4·(1 − x/2) →
    x = 1 / only the last parameter's crossing used to be kept, without saying whose it was. The curves are
    lines with a known crossing: 0.2 at d = 3 and 0.4·(1 − x/2) at d = 5, hence x = 1."""
    clock, det = "decoder.f_clk_scale", "bf_d40.system_efficiency"

    def point(name: str, value: float, *_: object) -> SweepPoint:
        far = 0.4 * (1.0 - value / 2.0) if name == clock else 0.4  # det：沒有交點 / no crossing
        pl = {3: Estimate.proportion(2000, 10000), 5: Estimate.proportion(round(1e4 * far), 10000)}
        return SweepPoint(name, value, pl, 0.0, 0.0)

    monkeypatch.setattr("qcsope.qec.experiment._sweep_point", point)
    rd = near_threshold_device()
    one = memory_experiment(rd, 2, 2, 400, sweep={clock: [0.5, 0.8, 1.6]})
    two = memory_experiment(rd, 2, 2, 400, sweep={clock: [0.5, 0.8, 1.6], det: [0.9, 1.0]})
    assert one.threshold_estimate is not None
    assert one.threshold_estimate.value == pytest.approx(1.0)
    assert dict(one.threshold_estimates) == {clock: one.threshold_estimate}
    assert dict(two.threshold_estimates) == {clock: one.threshold_estimate, det: None}
    assert two.threshold_estimate is None  # 不說是哪個參數的數字沒有意義 / a number of no named parameter
    assert two.to_json()["threshold_estimates"] == {clock: one.threshold_estimate.to_json(), det: None}


# ------------------------------------------------------------------------------------- F-11
def test_r2_f_11_a_sweep_that_changes_nothing_is_refused() -> None:
    """ideal preset 的 SNSPD 在 L0，不讀 system_efficiency：以前兩點給出相同的 p_L / SNSPDs of the ideal preset
    are at L0 and do not read system_efficiency; both points used to give the same p_L."""
    rd = p2_device("ideal")
    with pytest.raises(ValueError, match=r"bf_d40.*L0.*fidelity"):
        memory_experiment(rd, 3, 2, 5, sweep={"bf_d40.system_efficiency": [0.5, 1.0]})


def test_r2_f_11_sweeps_of_parameters_in_use_still_run() -> None:
    rd = near_threshold_device()
    res = memory_experiment(
        rd, 2, 2, 5, sweep={"bf_d40.system_efficiency": [0.5, 0.995]}, sweep_distances=(2, 3)
    )
    a, b = res.sweep
    assert a.p_erase > b.p_erase
    # 只有名義值的掃描不是「沒有作用」/ a sweep of the nominal value alone is not "without effect"
    memory_experiment(rd, 2, 2, 5, sweep={"bf_d40.system_efficiency": [0.995]}, sweep_distances=(2, 3))


def test_r2_f_11_ignored_overrides_are_reported() -> None:
    ov = {f"bf_d{i}": {"system_efficiency": 0.9} for i in (30, 40)}
    ideal = p2_device("ideal")
    mdl = device_qec_model(ideal, overrides=ov)
    (line,) = mdl.warnings
    assert line.startswith("[override] snspd.system_efficiency")
    assert "bf_d40" in line
    assert "bf_d30" in line
    assert np.array_equal(mdl.fusion.joint, device_qec_model(ideal).fusion.joint)
    assert device_qec_model(near_threshold_device(), overrides=ov).warnings == ()
    # 執行也相同（spec §8.5 的覆寫）；單次提高層級後不再警告 / the same for runs; no warning once the run
    # raises the level
    b = p2_backend("ideal")
    ov1 = {"bf_d40": {"system_efficiency": 0.9}}
    lines = b.run(bell(), 5, settings=ExecutionSettings(overrides=ov1)).result().manifest["warnings"]
    assert any(w.startswith("[override] snspd.system_efficiency") for w in lines)
    assert not any(str(w).startswith("[override]") for w in b.run(bell(), 5).result().manifest["warnings"])

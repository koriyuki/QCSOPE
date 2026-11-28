"""AC-04.5：探測器（spec §7.12 全部測試）與 SNSPD／SPAD 飽和曲線（< 2 %）。

AC-04.5: detectors (all spec §7.12 tests) and SNSPD / SPAD saturation curves (< 2 %).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.physics.base import DetectorResponse
from qcsope.physics.detectors import SNSPD, SPAD
from qcsope.physics.detectors.dynamics import (
    apply_memory,
    count_rate,
    count_rate_non_paralyzable,
    count_rate_paralyzable,
    count_rate_recovery,
    simulate_poisson_clicks,
)
from qcsope.physics.environment import EnvironmentSample

ENV = EnvironmentSample()


def _resp(**kw: object) -> DetectorResponse:
    base: dict[str, object] = {
        "efficiency": 0.8,
        "dark_count_rate_hz": 0.0,
        "jitter_sigma_s": 0.0,
        "component_id": "d",
        "fidelity": "L2",
        "effects": (),
    }
    base.update(kw)
    return DetectorResponse(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize("eta", [0.3, 0.9])
@pytest.mark.parametrize("r_dc", [0.0, 1e5])
def test_ac_04_5_threshold_povm_sums_to_identity_and_click_law(eta: float, r_dc: float) -> None:
    """Σ POVM = I；P(click | n) = 1 − (1 − p_d)(1 − η)^n。"""
    resp = _resp(efficiency=eta, dark_count_rate_hz=r_dc)
    off, on = resp.povm_diagonal(10, 5e-9)
    assert np.allclose(off + on, 1.0, atol=1e-15)
    p_d = -math.expm1(-r_dc * 5e-9)
    for n in range(11):
        assert resp.click_probability(n, 5e-9) == pytest.approx(1 - (1 - p_d) * (1 - eta) ** n, abs=1e-15)
        assert on[n] == pytest.approx(resp.click_probability(n, 5e-9), abs=1e-15)


@pytest.mark.parametrize("levels", [1, 2, 4])
def test_ac_04_5_pnr_povm(levels: int) -> None:
    """PNR：Σ_k Π_k = I；無暗計數時 Π_k(n) 為二項式 / PNR POVM sums to I and is binomial."""
    resp = _resp(efficiency=0.7, pnr=True, pnr_levels=levels, dark_count_rate_hz=2e5)
    pk = resp.pnr_povm(8, 10e-9)
    assert np.allclose(pk.sum(axis=0), 1.0, atol=1e-14)
    assert np.all(pk >= -1e-15)
    clean = _resp(efficiency=0.7, pnr=True, pnr_levels=8).pnr_povm(8, 10e-9)
    for n in range(9):
        for k in range(n + 1):
            assert clean[k, n] == pytest.approx(math.comb(n, k) * 0.7**k * 0.3 ** (n - k), abs=1e-14)
    # 「關」元素與門檻式一致 / the zero-click element equals the threshold Π_off
    off, _ = resp.povm_diagonal(8, 10e-9)
    assert np.allclose(pk[0], off, atol=1e-15)


@pytest.mark.parametrize(
    ("memory", "tau"),
    [("recovery", 20e-9), ("non_paralyzable", 50e-9), ("paralyzable", 50e-9)],
)
@pytest.mark.parametrize("rate", [1e6, 1e7, 3e7, 1e8])
def test_ac_04_5_saturation_matches_analytic(memory: str, tau: float, rate: float) -> None:
    """dead-time / reset 模擬的飽和曲線與解析模型一致（< 2 %）/ saturation within 2 %."""
    resp = _resp(memory=memory, recovery_time_s=tau)
    rng = np.random.default_rng(7)
    duration = 1.5e5 / (rate * resp.efficiency)
    clicks = simulate_poisson_clicks(resp, rate, duration, rng)
    measured = clicks.size / duration
    assert abs(measured / count_rate(resp, rate) - 1.0) < 0.02


def test_ac_04_5_analytic_models_limits() -> None:
    """低率 → r；高率：非癱瘓 → 1/τ，癱瘓 → 0，恢復曲線介於兩者 / limiting behaviour."""
    tau = 50e-9
    assert count_rate_non_paralyzable(1e3, tau) == pytest.approx(1e3, rel=1e-4)
    assert count_rate_paralyzable(1e3, tau) == pytest.approx(1e3, rel=1e-4)
    assert count_rate_recovery(1e3, tau) == pytest.approx(1e3, rel=1e-3)
    assert count_rate_non_paralyzable(1e12, tau) == pytest.approx(1 / tau, rel=1e-3)
    assert count_rate_paralyzable(1e9, tau) < 1.0
    hi = count_rate_recovery(1e10, tau)
    assert hi > 1 / tau  # 部分恢復即可點擊 / partial recovery already clicks


def test_ac_04_5_snspd_and_spad_models_build_l2_responses() -> None:
    """L2 SNSPD → recovery；L2 SPAD → dead time + afterpulse；L1 無記憶 / model wiring."""
    snspd = SNSPD("d0", "L2", {}).derive_dynamics(
        params(system_efficiency=0.9, reset_time=30e-9, timing_jitter_fwhm=20e-12), ENV, 925e-9
    )
    assert snspd.memory == "recovery"
    assert snspd.recovery_time_s == pytest.approx(30e-9)
    assert "dead_time_memory" in snspd.effects
    spad = SPAD("d1", "L2", {"dead_time_model": "paralyzable"}).derive_dynamics(
        params(
            system_efficiency=0.6,
            dead_time=40e-9,
            afterpulse_probability=0.02,
            afterpulse_time_constant=80e-9,
        ),
        ENV,
        810e-9,
    )
    assert (spad.memory, spad.afterpulse_probability) == ("paralyzable", 0.02)
    l1 = SNSPD("d0", "L1", {}).derive_dynamics(params(system_efficiency=0.9, reset_time=30e-9), ENV, 925e-9)
    assert l1.memory == "none"
    assert snspd.recovery(np.array([0.0, 30e-9]))[1] == pytest.approx(1 - math.exp(-1), rel=1e-12)


def test_ac_04_5_afterpulse_rate() -> None:
    """低計數率：afterpulse 比例 ≈ p_ap / at low rate the afterpulse fraction ≈ p_ap."""
    resp = _resp(
        memory="non_paralyzable", recovery_time_s=20e-9, afterpulse_probability=0.05, afterpulse_time_s=50e-9
    )
    rng = np.random.default_rng(3)
    cand = np.sort(rng.random(40_000) * 40e-3)  # 1 MHz
    keep, ap = apply_memory(cand, resp, rng)
    frac = ap.size / keep.sum()
    assert frac == pytest.approx(0.05 * (1 + 0.05), rel=0.06)


def test_ac_04_5_jitter_gaussian_core_and_tail() -> None:
    """抖動：σ = FWHM/2.355，指數尾使平均位移 w τ_tail / Gaussian core plus exponential tail."""
    resp = _resp(jitter_sigma_s=10e-12, jitter_tail_weight=0.1, jitter_tail_time_s=50e-12)
    d = resp.sample_jitter(np.random.default_rng(1), 200_000)
    assert float(np.mean(d)) == pytest.approx(0.1 * 50e-12, rel=0.03)
    core = _resp(jitter_sigma_s=10e-12).sample_jitter(np.random.default_rng(2), 200_000)
    assert float(np.std(core)) == pytest.approx(10e-12, rel=0.01)
    snspd = SNSPD("d0", "L1", {}).derive_dynamics(
        params(system_efficiency=0.9, timing_jitter_fwhm=23.548e-12), ENV, 925e-9
    )
    assert snspd.jitter_sigma_s == pytest.approx(10e-12, rel=1e-4)


def test_ac_04_5_snspd_cryo_dark_count_knob() -> None:
    """R_dc = R0 exp((ε − ε0)/T_s)；未給 T_s 時關閉 / the cryo knob is off without T_s."""
    det = SNSPD("d0", "L1", {})
    base = params(system_efficiency=0.9, dark_count_rate=10.0)
    assert (
        det.derive_dynamics(base, EnvironmentSample.of({"cryo_temperature": 10.0}), 925e-9).dark_count_rate_hz
        == 10.0
    )
    knob = params(
        system_efficiency=0.9,
        dark_count_rate=10.0,
        dark_count_temperature_scale=0.5,
        dark_count_reference_temperature=1.0,
    )
    rates = [
        det.derive_dynamics(knob, EnvironmentSample.of({"cryo_temperature": e}), 925e-9).dark_count_rate_hz
        for e in (1.0, 2.0, 3.0)
    ]
    assert rates[0] == pytest.approx(10.0)
    assert rates[1] == pytest.approx(10.0 * math.e**2, rel=1e-12)
    assert rates[0] < rates[1] < rates[2]

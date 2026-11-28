"""AC-04.4：SPDC 的 Schmidt 分解、純度、熱分布多對事件與 heralded g2（spec §7.11）。

AC-04.4: SPDC Schmidt decomposition, purity, thermal multi-pair statistics and heralded g2.
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from phys_helpers import params

from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.spdc import (
    SPDCSource,
    heralded_g2,
    joint_spectral_amplitude,
    multimode_pair_distribution,
    thermal_distribution,
)

PPKTP_1550 = {"pump_wavelength": 775e-9, "crystal_length": 10e-3, "pump_bandwidth": 0.44 / 2e-12}


def _spdc(level: str = "L2", **settings: str) -> SPDCSource:
    base = {"crystal": "ppktp", "phase_matching": "type_ii", "apodization": "none"}
    base.update(settings)
    return SPDCSource("spdc0", level, base)


@pytest.mark.parametrize("apod", ["none", "gaussian"])
@pytest.mark.parametrize("filt", [None, 100e9])
def test_ac_04_4_schmidt_number_at_least_one(apod: str, filt: float | None) -> None:
    """K = 1/P ≥ 1，Σλ = 1，λ 遞減 / K ≥ 1, Σλ = 1, λ descending."""
    kw = dict(PPKTP_1550, pump_power=1e-3)
    if filt:
        kw["filter_bandwidth"] = filt
    js = _spdc(apodization=apod).spectrum(params(**kw))
    assert js.schmidt_number >= 1.0 - 1e-12
    assert float(np.sum(js.schmidt)) == pytest.approx(1.0, abs=1e-12)
    assert np.all(np.diff(js.schmidt) <= 1e-15)
    d = js.omega_s[1] - js.omega_s[0]
    assert float(np.sum(np.abs(js.jsa) ** 2)) * d * d == pytest.approx(1.0, rel=1e-12)


def test_ac_04_4_separable_jsa_is_pure() -> None:
    """dk = 0（相位匹配不限制）且濾波器遠窄於泵浦 → JSA 近似可分離，P → 1。
    With no phase-matching constraint and filters far narrower than the pump the JSA separates."""
    js = joint_spectral_amplitude(1e14, 1e-3, 0.0, 0.0, filter_sigma=1e11)
    assert js.purity == pytest.approx(1.0, abs=1e-3)


def test_ac_04_4_filtering_and_apodization_raise_purity() -> None:
    """窄濾波器與高斯 apodization 提高純度 / narrow filters and apodization raise purity."""
    p_sinc = _spdc().spectrum(params(**PPKTP_1550)).purity
    p_gauss = _spdc(apodization="gaussian").spectrum(params(**PPKTP_1550)).purity
    p_filt = _spdc().spectrum(params(**PPKTP_1550, filter_bandwidth=100e9)).purity
    assert p_sinc < p_gauss
    assert p_sinc < p_filt
    assert 0.0 < p_sinc < 1.0


@pytest.mark.parametrize("mu", [0.1, 0.5, 1.5])
def test_ac_04_4_single_mode_high_gain_is_thermal(mu: float) -> None:
    """單模（K = 1）時，高增益多對事件比例與熱分布一致 / single mode: thermal statistics."""
    probs, _ = multimode_pair_distribution(mu, np.array([1.0]), 60)
    ref, _ = thermal_distribution(mu, 60)
    assert np.allclose(probs, ref, atol=1e-14)
    x = mu / (1 + mu)
    # 多對比例 P(n ≥ 2)/P(n ≥ 1) = x / multi-pair fraction
    assert sum(probs[2:]) / sum(probs[1:]) == pytest.approx(x, rel=1e-3)


def test_ac_04_4_multimode_reduces_multi_pair_bunching() -> None:
    """K 個等權模式：分布趨向泊松，g2(unheralded, 總對數) = 1 + 1/K / multimode statistics."""
    mu = 0.05
    for k in (1, 2, 4, 8):
        probs, _ = multimode_pair_distribution(mu, np.full(k, 1.0 / k), 10)
        n = np.arange(11)
        p = np.asarray(probs)
        g2 = float(np.sum(n * (n - 1) * p) / np.sum(n * p) ** 2)
        assert g2 == pytest.approx(1 + 1 / k, rel=2e-3)
        assert float(np.sum(n * p)) == pytest.approx(mu, rel=1e-6)


def test_ac_04_4_heralded_g2_linear_in_pump_power() -> None:
    """低增益：heralded g2 與泵浦功率成正比 / low gain: heralded g2 ∝ pump power."""
    src = _spdc()
    powers = [1e-4, 3e-4, 1e-3, 3e-3]
    g2 = [
        src.heralded_g2(params(**PPKTP_1550, pump_power=pw, pair_generation_efficiency=1.0), 0.5)
        for pw in powers
    ]
    slopes = [g / pw for g, pw in zip(g2, powers, strict=True)]
    assert max(slopes) / min(slopes) < 1.01
    assert all(a < b for a, b in itertools.pairwise(g2))


def test_ac_04_4_heralded_g2_definition() -> None:
    """g2_h = Σ n(n−1) P_h / (Σ n P_h)²，P_h ∝ p(n)[1 − (1 − p_d)(1 − η)^n]."""
    p = [0.7, 0.2, 0.08, 0.02]
    eta, pd = 0.6, 0.01
    ph = [pn * (1 - (1 - pd) * (1 - eta) ** n) for n, pn in enumerate(p)]
    m1 = sum(n * x for n, x in enumerate(ph))
    m2 = sum(n * (n - 1) * x for n, x in enumerate(ph))
    assert heralded_g2(p, eta, pd) == pytest.approx(m2 * sum(ph) / m1**2, rel=1e-12)


def test_ac_04_4_l2_emission_carries_purity() -> None:
    """L2 發射分布（對數相同）與 internal 純度 / L2 emission with pair numbers and purity."""
    src = _spdc()
    p = params(**PPKTP_1550, pump_power=10e-3)
    em = src.derive_dynamics(p, EnvironmentSample(), 1550e-9)
    assert all(a == b for a, b in em.distribution)
    assert em.internal["purity"] == pytest.approx(src.spectrum(p).purity, rel=1e-12)
    assert em.internal["schmidt_number"] >= 1.0
    assert em.mean_photon_number(0) == pytest.approx(0.01, rel=1e-3)


def test_ac_04_4_schmidt_converges_with_grid() -> None:
    """網格加密時純度收斂（< 1e-3）/ purity converges with the grid."""
    args = (2 * np.pi * 0.44 / 2e-12 / 2.3548, 10e-3, 2.0e-10, -1.0e-10)
    coarse = joint_spectral_amplitude(*args, n_grid=121).purity
    fine = joint_spectral_amplitude(*args, n_grid=241).purity
    assert abs(coarse - fine) < 1e-3

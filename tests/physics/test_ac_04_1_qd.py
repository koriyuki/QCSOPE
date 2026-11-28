"""AC-04.1、AC-04.2：量子點 L1 解析模型與 L2 主方程式（spec §7.10 MUST 測試 (1)–(4)）。

AC-04.1, AC-04.2: the QD L1 analytic model and the L2 master equation (spec §7.10 tests (1)–(4)).
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.qd import QuantumDotSource, phonon_zpl_fraction
from qcsope.physics.sources.qd_master import solve_pulsed_two_level

TAU = 150e-12
PHONON = {"phonon__alpha": 2.7e-26, "phonon__omega_c": 2.2e12}


def _qd(level: str, **settings: str) -> QuantumDotSource:
    return QuantumDotSource("qd0", level, settings)


def _p(**kw: float) -> dict:
    base = {"radiative_lifetime": TAU}
    base.update(kw)
    return params(**base)


# ------------------------------------------------------------------------------ AC-04.1 (L1)
@pytest.mark.parametrize("level", ["L1", "L2"])
def test_ac_04_1_unity_indistinguishability_without_dephasing(level: str) -> None:
    """(1) γ* = 0、無頻譜擴散、無聲子 → M = 1 / no dephasing, no diffusion → M = 1."""
    p = _p(**{"excitation__pulse_fwhm": 0.05e-12})
    m = _qd(level).properties(p).indistinguishability
    tol = 1e-12 if level == "L1" else 1e-3  # L2：再激發造成極小偏差 / tiny re-excitation effect
    assert m == pytest.approx(1.0, abs=tol)


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_ac_04_1_indistinguishability_falls_with_temperature(level: str) -> None:
    """(2) M 隨 ε（溫度）單調下降 / M decreases monotonically with ε."""
    p = _p(pure_dephasing_rate_0K=5e7, pure_dephasing_temperature_coefficient=1e7, **PHONON)
    qd = _qd(level)
    temps = [0.01, 0.5, 1.5, 4.0, 8.0, 15.0, 20.0]
    ms = [qd.properties(p, EnvironmentSample.of({"cryo_temperature": t})).indistinguishability for t in temps]
    assert all(a > b for a, b in itertools.pairwise(ms))


@pytest.mark.parametrize("g_star", [1e6, 1e7, 5e7])
def test_ac_04_1_l2_matches_l1_in_weak_dephasing_limit(g_star: float) -> None:
    """(3) 弱 γ* 極限 L2 與 L1 相符（< 1 %）/ L2 equals L1 for weak γ* (< 1 %)."""
    p = _p(pure_dephasing_rate_0K=g_star, **{"excitation__pulse_fwhm": 0.1e-12})
    m1 = _qd("L1").properties(p).indistinguishability_zpl
    m2 = _qd("L2").properties(p).indistinguishability_zpl
    assert abs(m2 - m1) / m1 < 0.01
    assert m1 == pytest.approx((1 / TAU) / (1 / TAU + 2 * g_star), rel=1e-12)


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_ac_04_1_g2_rises_with_pulse_width(level: str) -> None:
    """(4) g2 隨脈寬增加 / g2 increases with pulse width."""
    qd = _qd(level)
    g2 = [qd.g2(_p(**{"excitation__pulse_fwhm": w})) for w in (1e-12, 3e-12, 6e-12, 12e-12, 20e-12)]
    assert all(a < b for a, b in itertools.pairwise(g2))
    assert g2[0] > 0


def test_ac_04_1_l1_reexcitation_coefficient_matches_l2() -> None:
    """L1 預設 c_re 由 L2 推得：短脈衝時兩者 g2 相差 < 10 % / the L1 default c_re comes from L2."""
    for w in (2e-12, 5e-12, 10e-12):
        p = _p(**{"excitation__pulse_fwhm": w})
        g1, g2 = _qd("L1").g2(p), _qd("L2").g2(p)
        assert abs(g1 - g2) / g2 < 0.1


def test_ac_04_1_phonon_zpl_fraction() -> None:
    """B²(0) = exp(−α ω_c²/2)，隨溫度下降；α = 0 時為 1 / Debye–Waller factor."""
    a, wc = PHONON["phonon__alpha"], PHONON["phonon__omega_c"]
    assert phonon_zpl_fraction(a, wc, 0.0) == pytest.approx(math.exp(-a * wc * wc / 2), rel=1e-6)
    vals = [phonon_zpl_fraction(a, wc, t) for t in (0.01, 1.0, 4.0, 10.0, 20.0)]
    assert all(x > y for x, y in itertools.pairwise(vals))
    assert phonon_zpl_fraction(0.0, wc, 10.0) == 1.0


def test_ac_04_1_psb_filter_trades_efficiency_for_indistinguishability() -> None:
    """濾掉聲子邊帶：η × B²、M = M_ZPL；不濾：M = B⁴ M_ZPL / filtering the sideband."""
    p = _p(beta_factor=0.9, **PHONON)
    env = EnvironmentSample.of({"cryo_temperature": 4.0})
    open_ = _qd("L1").properties(p, env)
    filt = _qd("L1", psb_filter="true").properties(p, env)
    b2 = open_.zpl_fraction
    assert filt.efficiency == pytest.approx(open_.efficiency * b2, rel=1e-12)
    assert open_.indistinguishability == pytest.approx(b2 * b2 * open_.indistinguishability_zpl, rel=1e-12)
    assert filt.indistinguishability == pytest.approx(filt.indistinguishability_zpl, rel=1e-12)


def test_ac_04_1_efficiency_chain_and_emission() -> None:
    """η_total = p_exc β η_out η_fiber η_filter；p(1)、p(2) 依 spec §7.10 / efficiency chain."""
    p = _p(
        beta_factor=0.95,
        cavity_outcoupling_efficiency=0.8,
        fiber_coupling_efficiency=0.85,
        filter_efficiency=0.9,
        **{"excitation__pulse_area": 0.8 * math.pi},
    )
    qd = _qd("L1")
    eta = math.sin(0.4 * math.pi) ** 2 * 0.95 * 0.8 * 0.85 * 0.9
    assert qd.efficiency(p) == pytest.approx(eta, rel=1e-12)
    em = qd.derive_dynamics(p, EnvironmentSample(), 925e-9)
    p2 = qd.g2(p) * eta * eta / 2
    assert em.distribution[(2,)] == pytest.approx(p2, rel=1e-12)
    assert em.distribution[(1,)] == pytest.approx(eta * (1 - p2), rel=1e-12)
    assert em.internal["indistinguishability"] == pytest.approx(qd.indistinguishability(p), rel=1e-12)


def test_ac_04_1_spectral_diffusion_rate() -> None:
    """γ_sd = σ_ω²(1 − e^{−Δt/τ_sd})/γ；Δt ≪ τ_sd 時趨近 0 / vanishes for Δt ≪ τ_sd."""
    p = _p(spectral_diffusion_std=0.2e9, spectral_diffusion_correlation_time=1e-6)
    qd = _qd("L1")
    sw = 2 * math.pi * 0.2e9
    for dt in (1e-9, 1e-6, 1e-4):
        expect = sw * sw * (1 - math.exp(-dt / 1e-6)) * TAU
        assert qd.properties(p, delay_s=dt).spectral_diffusion_rate == pytest.approx(expect, rel=1e-12)
    m = [qd.indistinguishability(p, delay_s=dt) for dt in (1e-9, 1e-7, 1e-6, 1e-5)]
    assert all(a > b for a, b in itertools.pairwise(m))


def test_ac_04_1_shared_process_keys_drive_emission() -> None:
    """閃爍暗態不發光；泵浦功率漂移改變 p_exc / blink-off emits nothing; pump drift moves p_exc."""
    p = _p(**{"excitation__pulse_area": math.pi})
    qd = _qd("L1")
    dark = qd.derive_dynamics(p, EnvironmentSample.of({"qd0.blink_state": 0.0}), 925e-9)
    assert dark.distribution == {(0,): 1.0}
    weak = qd.properties(p, EnvironmentSample.of({"qd0.pump_power_factor": 0.81}))
    assert weak.excitation_probability == pytest.approx(math.sin(0.9 * math.pi / 2) ** 2, rel=1e-12)


# ------------------------------------------------------------------------------ AC-04.2 (L2)
@pytest.mark.parametrize(
    ("g_star", "area", "fwhm"), [(0.0, math.pi, 5e-12), (2e9, math.pi, 10e-12), (5e8, 2.5, 3e-12)]
)
def test_ac_04_2_lindblad_trace_and_positivity(g_star: float, area: float, fwhm: float) -> None:
    """ρ(t) 的 trace = 1、Hermitian、半正定 / ρ(t) keeps unit trace, hermiticity and positivity."""
    res = solve_pulsed_two_level(TAU, g_star, area, fwhm, return_states=True)
    assert res.states is not None
    tr = np.trace(res.states, axis1=1, axis2=2)
    assert float(np.max(np.abs(tr - 1.0))) < 1e-12
    herm = res.states - np.conj(np.transpose(res.states, (0, 2, 1)))
    assert float(np.max(np.abs(herm))) < 1e-12
    eig = np.linalg.eigvalsh(res.states)
    assert float(eig.min()) > -1e-12


def test_ac_04_2_pi_pulse_inverts_and_rabi_oscillates() -> None:
    """π 脈衝幾乎完全反轉；2π 脈衝幾乎回到基態 / π inverts, 2π returns."""
    pi = solve_pulsed_two_level(TAU, 0.0, math.pi, 0.2e-12)
    two_pi = solve_pulsed_two_level(TAU, 0.0, 2 * math.pi, 0.2e-12)
    assert pi.emission_probability == pytest.approx(1.0, abs=5e-3)
    assert two_pi.emission_probability < 0.02


def test_ac_04_2_l2_dephasing_matches_analytic() -> None:
    """瞬時激發極限：M = γ/(γ + 2γ*)（< 1e-3）/ instantaneous-pulse limit."""
    for g_star in (1e8, 1e9, 5e9):
        res = solve_pulsed_two_level(TAU, g_star, math.pi, 0.05e-12)
        g = 1 / TAU
        assert res.indistinguishability == pytest.approx(g / (g + 2 * g_star), abs=1e-3)


def test_ac_04_2_g2_rises_with_pulse_width() -> None:
    """L2：g2 隨脈寬上升（spec AC-04.2）/ L2 g2 rises with pulse width."""
    g2 = [solve_pulsed_two_level(TAU, 0.0, math.pi, w).g2 for w in (1e-12, 4e-12, 8e-12, 16e-12)]
    assert all(a < b for a, b in itertools.pairwise(g2))

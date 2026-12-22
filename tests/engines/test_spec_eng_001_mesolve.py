"""SPEC-ENG-001（spec §8.2）：``mesolve``（自適應 RK45 與分段 expm）、``correlation_2op`` 與 SIM-E002。
MUST 測試：trace 保持 < 1e-9、正定性、與二能階解析阻尼 Rabi 解一致。

SPEC-ENG-001 (spec §8.2): ``mesolve`` (adaptive RK45 and piecewise expm), ``correlation_2op`` and
SIM-E002. MUST tests: trace preserved to < 1e-9, positivity, agreement with the analytic damped
two-level Rabi solution.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.engines.lindblad import correlation_2op, evolve_density, mesolve
from qcsope.errors import SimulationError

SM = np.array([[0, 1], [0, 0]], dtype=complex)  # σ− = |g⟩⟨e|，基底 (g, e) / basis (g, e)
SX = np.array([[0, 1], [1, 0]], dtype=complex)
G = np.diag([1.0, 0.0]).astype(complex)
E = np.diag([0.0, 1.0]).astype(complex)


def _torrey(t: np.ndarray, omega: float, gamma: float) -> np.ndarray:
    """共振驅動、只有輻射衰減的激發態布居（Torrey 1949）/ resonant drive, radiative decay only."""
    lam = math.sqrt(omega**2 - gamma**2 / 16.0)
    pref = omega**2 / (2 * omega**2 + gamma**2)
    damp = np.exp(-3 * gamma * t / 4)
    return pref * (1 - damp * (np.cos(lam * t) + 3 * gamma / (4 * lam) * np.sin(lam * t)))


@pytest.mark.parametrize(
    ("method", "as_callable"),
    [("rk45", False), ("rk45", True), ("expm_piecewise", False), ("expm_piecewise", True)],
)
def test_spec_eng_001_damped_rabi_matches_analytic(method: str, as_callable: bool) -> None:
    omega, gamma = 2 * math.pi * 1.0e9, 2 * math.pi * 0.3e9
    t = np.linspace(0.0, 5e-9, 41)
    h0 = 0.5 * omega * SX
    # callable 形式走時變路徑（expm_piecewise 的 Magnus 片段）/ the callable form takes the time-dependent path
    h = (lambda _t: h0) if as_callable else h0
    rho = mesolve(h, G, [math.sqrt(gamma) * SM], t, method=method)  # type: ignore[arg-type]
    assert rho.shape == (41, 2, 2)
    np.testing.assert_allclose(rho[:, 1, 1].real, _torrey(t, omega, gamma), atol=1e-7)
    # trace 與正定性 / trace and positivity
    assert np.max(np.abs(np.trace(rho, axis1=1, axis2=2) - 1.0)) < 1e-9
    assert min(float(np.linalg.eigvalsh(0.5 * (r + r.conj().T)).min()) for r in rho) > -1e-9


@pytest.mark.parametrize("method", ["rk45", "expm_piecewise"])
def test_spec_eng_001_time_dependent_pulse_area(method: str) -> None:
    """封閉系統的高斯脈衝：P_e = sin²(A/2)，A = ∫Ω dt / Gaussian pulse: P_e = sin²(A/2)."""
    sigma, t_c, area = 50e-12, 300e-12, 0.8 * math.pi
    amp = area / (sigma * math.sqrt(2 * math.pi))

    def h(t: float) -> np.ndarray:
        return 0.5 * amp * math.exp(-0.5 * ((t - t_c) / sigma) ** 2) * SX

    t = np.array([0.0, 600e-12])
    rho = mesolve(h, G, [], t, method=method)  # type: ignore[arg-type]
    full = area * 0.5 * (1 + math.erf(t_c / (sigma * math.sqrt(2))))  # 0..600 ps 內的面積 / area inside
    assert rho[-1, 1, 1].real == pytest.approx(math.sin(full / 2) ** 2, abs=1e-8)


def test_spec_eng_001_agrees_with_exact_liouvillian_steps() -> None:
    rng = np.random.default_rng(3)
    a = rng.normal(size=(4, 4)) + 1j * rng.normal(size=(4, 4))
    h = 1e9 * (a + a.conj().T)
    cs = [3e4 * (rng.normal(size=(4, 4)) + 1j * rng.normal(size=(4, 4))) for _ in range(2)]
    psi = rng.normal(size=4) + 1j * rng.normal(size=4)
    rho0 = np.outer(psi, psi.conj()) / np.vdot(psi, psi).real
    t = np.array([0.0, 2e-9])
    exact = evolve_density(rho0, [(h, 2e-9)], cs)
    for method in ("rk45", "expm_piecewise"):
        got = mesolve(h, rho0, cs, t, method=method)[-1]  # type: ignore[arg-type]
        assert np.max(np.abs(got - exact)) < 1e-7, method


def test_spec_eng_001_correlation_2op_quantum_regression() -> None:
    """自發輻射：⟨σ+(t0+τ) σ−(t0)⟩ = e^{−γ t0} e^{−γτ/2} / spontaneous emission."""
    gamma = 1e9
    taus = np.linspace(0.0, 3e-9, 13)
    t0 = 0.7e-9
    g1 = correlation_2op(np.zeros((2, 2)), E, [math.sqrt(gamma) * SM], SM.conj().T, SM, taus, t0)
    np.testing.assert_allclose(g1, np.exp(-gamma * t0) * np.exp(-gamma * taus / 2), atol=1e-9)
    # τ = 0：⟨σ+σ−⟩ = 激發態布居 / the excited population
    assert g1[0].real == pytest.approx(math.exp(-gamma * t0), abs=1e-9)


def test_spec_eng_001_failure_raises_sim_e002() -> None:
    def bad(t: float) -> np.ndarray:
        return SX * (math.nan if t > 0.5e-9 else 1e9)

    with pytest.raises(SimulationError) as e:
        mesolve(bad, G, [], np.array([0.0, 1e-9]))
    assert e.value.code == "SIM-E002"
    with pytest.raises(SimulationError) as e:
        mesolve(bad, G, [], np.array([0.0, 1e-9]), method="expm_piecewise")
    assert e.value.code == "SIM-E002"


def test_spec_eng_001_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError, match="t_eval"):
        mesolve(SX, G, [], np.array([1.0, 0.0]))
    with pytest.raises(ValueError, match="method"):
        mesolve(SX, G, [], np.array([0.0, 1.0]), method="euler")  # type: ignore[arg-type]


def test_spec_eng_001_output_is_checked_for_trace_and_positivity() -> None:
    """spec §8.2：mesolve 檢查輸出 ρ(t) 的 trace、Hermitian 與正定性，違反時 SIM-E002（例如非 Hermitian
    的 H 讓演化不是 CPTP）/ mesolve checks the output's trace, Hermiticity and positivity."""
    rho0 = np.diag([1.0, 0.0]).astype(np.complex128)
    bad_h = np.array([[0.0, 1.0], [0.0, 0.0]], dtype=np.complex128)  # 非 Hermitian / not Hermitian
    with pytest.raises(SimulationError, match="SIM-E002"):
        mesolve(bad_h, rho0, [], np.linspace(0.0, 1.0, 5))


def test_spec_eng_001_qd_master_uses_the_engine_propagator(monkeypatch: pytest.MonkeyPatch) -> None:
    """QD 的 L2 主方程式經 physics.master 使用引擎的傳播子（不自帶求解器）/ the QD L2 master equations
    use the engine's propagator through physics.master."""
    from qcsope.engines import lindblad
    from qcsope.physics import master
    from qcsope.physics.sources import qd_master

    calls: list[int] = []

    def spy(h, c_ops, dt):  # type: ignore[no-untyped-def]
        calls.append(1)
        return lindblad.segment_propagator(h, c_ops, dt)

    monkeypatch.setattr(master, "_SOLVER", [spy])
    r = qd_master.solve_pulsed_two_level(1e-9, 0.0, np.pi, 5e-12)
    assert calls
    assert 0.9 < r.emission_probability < 1.2
    # 列優先傳播子 = exp(L_C Δt)：與 F 順序在轉置下一致 / row-major propagator consistent with F order
    rng = np.random.default_rng(1)
    h = rng.normal(size=(3, 3)) + 1j * rng.normal(size=(3, 3))
    h = h + h.conj().T
    c = [0.3 * (rng.normal(size=(3, 3)) + 1j * rng.normal(size=(3, 3)))]
    rho = np.diag([0.5, 0.3, 0.2]).astype(np.complex128)
    pc = lindblad.segment_propagator(h, c, 0.7)
    want = mesolve(h, rho, c, np.array([0.0, 0.7]), method="expm_piecewise")[-1]
    assert np.allclose((pc @ rho.ravel()).reshape(3, 3), want, atol=1e-10)

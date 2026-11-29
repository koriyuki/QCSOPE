"""CP15 Lindblad 引擎：解析解比對、兩種積分路徑一致、跡與正定性。

CP15 Lindblad engine: analytic checks, agreement of the two integration paths, trace and positivity.
"""

from __future__ import annotations

import math

import numpy as np

from qcsope.engines.lindblad import SUPEROP_MAX_DIM, evolve_density, evolve_unitary, liouvillian, step_unitary

SX = np.array([[0, 1], [1, 0]], dtype=np.complex128)
SZ = np.array([[1, 0], [0, -1]], dtype=np.complex128)
SM = np.array([[0, 1], [0, 0]], dtype=np.complex128)  # |0⟩⟨1|：|1⟩ 衰減到 |0⟩ / |1⟩ decays to |0⟩


def _rand_h(d: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(d, d)) + 1j * rng.normal(size=(d, d))
    return 0.5 * (a + a.conj().T)


def test_cp15_step_unitary_is_unitary_and_matches_rabi() -> None:
    om = 2 * math.pi * 1e6
    u = step_unitary(0.5 * om * SX, 0.25e-6)  # π/2 脈衝 / a π/2 pulse
    assert np.allclose(u.conj().T @ u, np.eye(2), atol=1e-13)
    assert math.isclose(abs(u[1, 0]) ** 2, 0.5, abs_tol=1e-12)
    total = evolve_unitary([(0.5 * om * SX, 0.125e-6)] * 2, 2)
    assert np.allclose(total, u, atol=1e-12)


def test_cp15_amplitude_damping_is_exponential() -> None:
    g = 1e4
    rho = np.diag([0.0, 1.0]).astype(np.complex128)
    out = evolve_density(rho, [(np.zeros((2, 2), dtype=np.complex128), 1e-4)], [math.sqrt(g) * SM])
    assert math.isclose(float(np.real(out[1, 1])), math.exp(-1.0), rel_tol=1e-10)


def test_cp15_pure_dephasing_decays_coherence() -> None:
    g = 2e3
    plus = 0.5 * np.ones((2, 2), dtype=np.complex128)
    out = evolve_density(plus, [(np.zeros((2, 2), dtype=np.complex128), 1e-3)], [math.sqrt(0.5 * g) * SZ])
    assert math.isclose(abs(out[0, 1]), 0.5 * math.exp(-g * 1e-3), rel_tol=1e-10)


def test_cp15_rk4_path_matches_liouvillian_path() -> None:
    """d > SUPEROP_MAX_DIM 的 RK4 與 Liouvillian 指數一致 / RK4 agrees with exp(L dt)."""
    d = SUPEROP_MAX_DIM + 2
    h = _rand_h(d, 1) * 1e6
    rng = np.random.default_rng(2)
    cs = [1e2 * (rng.normal(size=(d, d)) + 1j * rng.normal(size=(d, d))) for _ in range(2)]
    psi = rng.normal(size=d) + 1j * rng.normal(size=d)
    psi /= np.linalg.norm(psi)
    rho = np.outer(psi, psi.conj())
    dt = 3e-7
    rk = evolve_density(rho, [(h, dt)], cs)
    from scipy.linalg import expm

    ex = (expm(liouvillian(h, cs) * dt) @ rho.reshape(-1, order="F")).reshape(d, d, order="F")
    assert np.max(np.abs(rk - ex)) < 2e-8
    assert math.isclose(float(np.real(np.trace(rk))), 1.0, abs_tol=1e-10)
    assert np.min(np.linalg.eigvalsh(0.5 * (rk + rk.conj().T))) > -1e-9


def test_cp15_closed_density_path_is_exact_unitary() -> None:
    h = _rand_h(4, 3)
    rho = np.diag([1.0, 0, 0, 0]).astype(np.complex128)
    u = step_unitary(h, 0.7)
    out = evolve_density(rho, [(h, 0.7)])
    assert np.allclose(out, u @ rho @ u.conj().T, atol=1e-13)

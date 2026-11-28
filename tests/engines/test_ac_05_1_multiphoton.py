"""AC-05.1、AC-05.2、AC-05.4、AC-05.5：T0 多光子引擎（spec §8.1）。

AC-05.1 (§8.1 tests 1–4), AC-05.2 (HOM delay-scan shape), AC-05.4 (three-photon triad phase,
Menssen et al. 2017) and AC-05.5 (performance) for the T0 multi-photon engine.
"""

from __future__ import annotations

import cmath
import itertools
import math
import time
from collections import defaultdict

import numpy as np
import pytest
from scipy.optimize import brentq
from scipy.stats import unitary_group

from qcsope.engines.t0.fock import (
    FockEngine,
    LinearOpticalNetwork,
    MixedInput,
    distinguishability_branches,
    internal_coordinates,
)
from qcsope.engines.t0.wavepacket import ExponentialWavepacket, GaussianWavepacket, gram_matrix, overlap
from qcsope.kernels import permanent_glynn, permanent_ryser

S2 = 1 / math.sqrt(2)
BS = np.array([[S2, 1j * S2], [1j * S2, S2]], dtype=np.complex128)
ZETA = cmath.exp(2j * math.pi / 3)
TRITTER = np.array([[1, 1, 1], [1, ZETA**2, ZETA], [1, ZETA, ZETA**2]], dtype=np.complex128) / math.sqrt(3)


def _net(s: np.ndarray) -> LinearOpticalNetwork:
    m_out, m_in = s.shape
    return LinearOpticalNetwork(s, tuple(f"i{k}" for k in range(m_in)), tuple(f"o{k}" for k in range(m_out)))


def _ports(n: int, m: int) -> list[np.ndarray]:
    eye = np.eye(m, dtype=np.complex128)
    return [eye[k] for k in range(n)]


# ------------------------------------------------------------------------------ (1) HOM
def test_ac_05_1_hom_identical_photons() -> None:
    dist = FockEngine().output_distribution(_net(BS), _ports(2, 2))
    assert dist.get((1, 1), 0.0) < 1e-12


@pytest.mark.parametrize("m_overlap", [0.0, 0.3, 0.75, 0.95, 1.0])
def test_ac_05_1_hom_partial_overlap(m_overlap: float) -> None:
    """|⟨ξ_a|ξ_b⟩|² = M → P(1,1) = (1 − M)/2，以相干 Gram 矩陣或正交雜質模型皆成立。"""
    r = math.sqrt(m_overlap)
    g = np.array([[1, r * cmath.exp(0.7j)], [r * cmath.exp(-0.7j), 1]], dtype=np.complex128)
    p11 = FockEngine().output_distribution(_net(BS), _ports(2, 2), g).get((1, 1), 0.0)
    assert p11 == pytest.approx((1 - m_overlap) / 2, abs=1e-12)
    # 正交雜質：x_a x_b = M / orthogonal impurity with x_a x_b = M
    x = math.sqrt(m_overlap)
    branches = distinguishability_branches(MixedInput(1.0, tuple(_ports(2, 2))), [x, x])
    dist, trunc = FockEngine().mixed_output_distribution(_net(BS), branches)
    assert trunc == 0.0
    assert dist.get((1, 1), 0.0) == pytest.approx((1 - x * x) / 2, abs=1e-12)


def test_ac_05_1_internal_coordinates_reproduce_gram() -> None:
    """Gram–Schmidt：A†A = G，K_eff = rank(G) / internal coordinates reproduce the Gram matrix."""
    rng = np.random.default_rng(3)
    vecs = rng.normal(size=(2, 4)) + 1j * rng.normal(size=(2, 4))  # 4 個光子在 2 維內部空間 / rank 2
    vecs /= np.linalg.norm(vecs, axis=0)
    g = vecs.conj().T @ vecs
    a = internal_coordinates(g)
    assert a.shape[0] == 2
    assert np.allclose(a.conj().T @ a, g, atol=1e-12)


# ------------------------------------------------------------------------------ (2) Glynn vs Ryser
@pytest.mark.parametrize("seed", range(5))
def test_ac_05_1_glynn_matches_ryser_6x6(seed: int) -> None:
    rng = np.random.default_rng(100 + seed)
    a = rng.normal(size=(6, 6)) + 1j * rng.normal(size=(6, 6))
    ref = permanent_ryser(a)
    assert abs(permanent_glynn(a) - ref) < 1e-10 * max(1.0, abs(ref))


# ------------------------------------------------------------------------------ (3) state vector
def _state_vector_distribution(
    u_full: np.ndarray, inputs: list[int], internal: np.ndarray, m_sys: int
) -> dict[tuple[int, ...], float]:
    """獨立的截斷 Fock 狀態向量法：展開 Π_j (Σ_{i,k} U_{i,s_j} c_{k,j} a†_{i,k}) |0⟩。
    Independent truncated Fock state-vector method (polynomial expansion of creation operators)."""
    m_full = u_full.shape[0]
    k_int = internal.shape[0]
    poly: dict[tuple[int, ...], complex] = {(): 1.0 + 0j}
    for j, s_j in enumerate(inputs):
        nxt: dict[tuple[int, ...], complex] = defaultdict(complex)
        for mono, coef in poly.items():
            for i in range(m_full):
                for k in range(k_int):
                    amp = u_full[i, s_j] * internal[k, j]
                    if amp != 0:
                        nxt[tuple(sorted((*mono, i * k_int + k)))] += coef * amp
        poly = dict(nxt)
    probs: dict[tuple[int, ...], float] = defaultdict(float)
    for mono, coef in poly.items():
        counts = np.bincount(np.asarray(mono, dtype=int), minlength=m_full * k_int)
        p = abs(coef) ** 2 * math.prod(math.factorial(int(c)) for c in counts)
        spatial = counts.reshape(m_full, k_int).sum(axis=1)
        probs[tuple(int(c) for c in spatial[:m_sys])] += p
    total = sum(probs.values())
    return {k: v / total for k, v in probs.items()}


@pytest.mark.parametrize("lossy", [False, True])
@pytest.mark.parametrize("seed", [0, 1])
def test_ac_05_1_matches_state_vector_method(lossy: bool, seed: int) -> None:
    """與狀態向量法一致（含部分可區分性與損耗）/ agrees with the state-vector method."""
    m = 3
    big = unitary_group.rvs(2 * m if lossy else m, random_state=seed)
    s = big[:m, :m]
    rng = np.random.default_rng(seed)
    internal = rng.normal(size=(2, 3)) + 1j * rng.normal(size=(2, 3))
    internal /= np.linalg.norm(internal, axis=0)
    gram = internal.conj().T @ internal
    inputs = [0, 1, 1]
    photons = [np.eye(m, dtype=np.complex128)[i] for i in inputs]
    got = FockEngine().output_distribution(_net(s), photons, gram)
    ref = _state_vector_distribution(big, inputs, internal, m)
    for key in set(got) | set(ref):
        assert got.get(key, 0.0) == pytest.approx(ref.get(key, 0.0), abs=1e-12), key


# ------------------------------------------------------------------------------ (4) normalization
def test_ac_05_1_probabilities_sum_to_one_minus_truncation() -> None:
    eng = FockEngine(max_photons=3, w_min=1e-5)
    ph = tuple(_ports(2, 3))
    g = np.array([[1, 0.5], [0.5, 1]], dtype=np.complex128)
    inputs = [MixedInput(0.7, ph, g), MixedInput(0.3 - 2e-6, ph[:1]), MixedInput(2e-6, ph)]
    dist, trunc = eng.mixed_output_distribution(_net(0.8 * TRITTER), inputs)
    assert trunc == pytest.approx(2e-6)
    assert sum(dist.values()) == pytest.approx(1 - 2e-6, abs=1e-12)


# ------------------------------------------------------------------------------ AC-05.2
def test_ac_05_2_hom_delay_scan_is_two_sided_exponential() -> None:
    """Lorentzian（指數衰減）波包：P(1,1)(Δ) = (1 − e^{−|Δ|/τ})/2，dip 寬度 = τ_rad（< 2 %）。"""
    tau = 150e-12
    gamma = 1 / tau

    def p11(delay: float) -> float:
        g = gram_matrix([ExponentialWavepacket(gamma, 0.0), ExponentialWavepacket(gamma, delay)])
        return FockEngine().output_distribution(_net(BS), _ports(2, 2), g).get((1, 1), 0.0)

    delays = np.linspace(-1e-9, 1e-9, 41)
    vals = np.array([p11(d) for d in delays])
    assert np.allclose(vals, vals[::-1], atol=1e-12)  # 對稱 / symmetric
    assert np.allclose(vals, (1 - np.exp(-np.abs(delays) / tau)) / 2, atol=1e-12)
    width = brentq(lambda d: p11(d) - (1 - math.exp(-1)) / 2, 1e-13, 1e-9)
    assert abs(width / tau - 1) < 0.02


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (ExponentialWavepacket(1 / 150e-12, 0.0, 0.0), ExponentialWavepacket(1 / 100e-12, 40e-12, 2e9)),
        (ExponentialWavepacket(1 / 80e-12, 20e-12, -3e9), ExponentialWavepacket(1 / 80e-12, 0.0, 1e9)),
        (GaussianWavepacket(2e-12, 0.0, 0.0), GaussianWavepacket(3e-12, 1e-12, 4e11)),
    ],
)
def test_ac_05_2_wavepacket_overlap_matches_numerical_integral(a: object, b: object) -> None:
    """解析重疊與數值積分一致 / analytic overlaps equal numerical integration."""

    def field(w: object, t: np.ndarray) -> np.ndarray:
        if isinstance(w, ExponentialWavepacket):
            env = np.where(t >= w.t0_s, np.sqrt(w.gamma) * np.exp(-w.gamma * (t - w.t0_s) / 2), 0.0)
        else:
            assert isinstance(w, GaussianWavepacket)
            env = (2 * math.pi * w.sigma_t_s**2) ** -0.25 * np.exp(
                -((t - w.t0_s) ** 2) / (4 * w.sigma_t_s**2)
            )
        return env * np.exp(-1j * w.omega * t)

    t = np.linspace(-60e-12, 3e-9, 2_000_001)
    num = np.trapezoid(np.conj(field(a, t)) * field(b, t), t)
    assert abs(overlap(a, b) - num) < 2e-4  # type: ignore[arg-type]


# ------------------------------------------------------------------------------ AC-05.4
def _menssen_p111(r12: float, r23: float, r31: float, phi: float) -> float:
    return (2 + 4 * r12 * r23 * r31 * math.cos(phi) - r12**2 - r23**2 - r31**2) / 9


@pytest.mark.parametrize("phi", [0.0, 0.6, math.pi / 2, 2.0, math.pi])
@pytest.mark.parametrize("rs", [(0.5, 0.5, 0.5), (0.45, 0.5, 0.4)])
def test_ac_05_4_triad_phase_three_photon_interference(phi: float, rs: tuple[float, float, float]) -> None:
    """三光子 tritter：P111 依 triad phase φ 改變，與 Menssen et al. Eq. (4) 一致（< 1e-12）。
    Pairwise overlaps fixed, P111 follows the triad phase exactly as Menssen et al. Eq. (4)."""
    r12, r23, r31 = rs
    # ⟨φ1|φ2⟩ = r12 e^{iφ}，其餘為實數 / only the 1–2 product carries the phase
    g = np.array(
        [[1, r12 * cmath.exp(1j * phi), r31], [r12 * cmath.exp(-1j * phi), 1, r23], [r31, r23, 1]],
        dtype=np.complex128,
    )
    assert np.linalg.eigvalsh(g).min() > -1e-12  # 物理的 Gram 矩陣 / a physical Gram matrix
    dist = FockEngine().output_distribution(_net(TRITTER), _ports(3, 3), g)
    assert dist.get((1, 1, 1), 0.0) == pytest.approx(_menssen_p111(r12, r23, r31, phi), abs=1e-12)
    assert sum(dist.values()) == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize("r", [0.0, 0.4, 1.0])
def test_ac_05_4_two_photon_tritter(r: float) -> None:
    """兩光子 tritter：P011 = (2 − r²)/9（Menssen Eq. (5)）/ two photons in a tritter."""
    g = np.array([[1, r], [r, 1]], dtype=np.complex128)
    photons = [np.eye(3, dtype=np.complex128)[1], np.eye(3, dtype=np.complex128)[2]]
    dist = FockEngine().output_distribution(_net(TRITTER), photons, g)
    for key in ((0, 1, 1), (1, 0, 1), (1, 1, 0)):
        assert dist.get(key, 0.0) == pytest.approx((2 - r * r) / 9, abs=1e-12)


# ------------------------------------------------------------------------------ AC-05.5
@pytest.mark.perf
@pytest.mark.parametrize("loss", [1.0, 0.9])
def test_ac_05_5_six_photons_twelve_modes_within_30_s(loss: float) -> None:
    """6 光子 12 模式完整輸出分布 ≤ 30 s（無損與有損）/ full distribution within 30 s.

    標記 ``perf``：CI 在獨立步驟中序列執行、不計覆蓋率，量到的牆鐘時間才代表 §24.6 預算。
    Marked ``perf``: CI runs it in its own serial step without coverage, so the wall-clock
    time reflects the §24.6 budget rather than contention with parallel workers.
    """
    u = unitary_group.rvs(12, random_state=4) * loss
    t0 = time.perf_counter()
    dist = FockEngine().output_distribution(_net(u), _ports(6, 12))
    elapsed = time.perf_counter() - t0
    assert elapsed <= 30.0
    assert sum(dist.values()) == pytest.approx(1.0, abs=1e-10)
    n_out = math.comb(12 + 6 - 1, 6)
    if loss == 1.0:
        assert len(dist) == n_out
        assert all(sum(k) == 6 for k in dist)


def test_ac_05_1_permanent_symmetry_sanity() -> None:
    """排列不變 / permanent invariant under row and column permutations."""
    rng = np.random.default_rng(9)
    a = rng.normal(size=(5, 5)) + 1j * rng.normal(size=(5, 5))
    for perm in itertools.islice(itertools.permutations(range(5)), 5):
        assert permanent_glynn(a[list(perm)]) == pytest.approx(permanent_glynn(a), rel=1e-12)

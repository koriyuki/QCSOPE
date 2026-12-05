"""SPEC-ENG-008（spec §8.1）：``FockEngine`` 的 ``max_modes``／SIM-E001、``w_min = 1e-7``、``PhotonInput``、
``LinearOpticalNetwork.internal_phase``、``conditional_state``、``sample`` 與 ``t0_truncated_weight``。

SPEC-ENG-008 (spec §8.1): ``FockEngine`` ``max_modes``/SIM-E001, ``w_min = 1e-7``, ``PhotonInput``,
``LinearOpticalNetwork.internal_phase``, ``conditional_state``, ``sample`` and the manifest key
``t0_truncated_weight``.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from cp3_helpers import backend, h_circuit

from qcsope.engines.t0.fock import (
    FockEngine,
    LinearOpticalNetwork,
    MixedInput,
    PhotonInput,
)
from qcsope.errors import SimulationError
from qcsope.physics.base import DetectorPOVM
from qcsope.results.events import CAUSE_DARK, CAUSE_MULTI, CAUSE_PHOTON

S2 = 1 / math.sqrt(2)
BS = np.array([[S2, 1j * S2], [1j * S2, S2]], dtype=np.complex128)


def _net(
    s: np.ndarray, phase: np.ndarray | None = None, delays: np.ndarray | None = None
) -> LinearOpticalNetwork:
    m_out, m_in = s.shape
    return LinearOpticalNetwork(
        np.asarray(s, dtype=np.complex128),
        tuple(f"i{k}" for k in range(m_in)),
        tuple(f"o{k}" for k in range(m_out)),
        delays_s=np.zeros(m_out) if delays is None else delays,
        internal_phase=phase,
    )


def _povm(eta: float = 1.0, dark_hz: float = 0.0, jitter: float = 0.0, pnr: bool = False) -> DetectorPOVM:
    return DetectorPOVM(eta, dark_hz, jitter, "det", "L1", (), pnr=pnr, pnr_levels=3 if pnr else 1)


def _gaussian_spectrum(k: int, sigma: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    w = np.linspace(-6 * sigma, 6 * sigma, k)
    xi = np.exp(-0.25 * (w / sigma) ** 2).astype(np.complex128)
    return w, xi / np.linalg.norm(xi)


def test_spec_eng_008_defaults() -> None:
    eng = FockEngine()
    assert (eng.max_photons, eng.max_modes, eng.w_min) == (8, 64, 1e-7)


def test_spec_eng_008_max_modes_raises_sim_e001() -> None:
    eye = np.eye(3, dtype=np.complex128)
    tri = np.fft.fft(np.eye(3)) / math.sqrt(3)
    gram = np.eye(3, dtype=np.complex128)  # 三個完全可區分的光子 → K_eff = 3 / three distinguishable photons
    with pytest.raises(SimulationError) as e:
        FockEngine(max_modes=8).output_distribution(_net(tri), list(eye), gram)
    assert e.value.code == "SIM-E001"
    assert "max_modes" in str(e.value)
    dist = FockEngine(max_modes=9).output_distribution(_net(tri), list(eye), gram)
    assert sum(dist.values()) == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize("overlap", [1.0, 0.64, 0.25, 0.0])
def test_spec_eng_008_photon_input_hom(overlap: float) -> None:
    """|⟨ξ_a|ξ_b⟩|² = M → P(1,1) = (1 − M)/2，與 Gram 路徑一致 / matches the Gram path."""
    c = math.sqrt(overlap)
    a = PhotonInput(0, np.array([1.0, 0.0], dtype=np.complex128))
    b = PhotonInput(1, np.array([c, math.sqrt(1 - overlap)], dtype=np.complex128), t_emit_s=0.0)
    inp = MixedInput.from_photons(1.0, [a, b], 2)
    eng = FockEngine()
    dist = eng.output_distribution(_net(BS), inp.photons, internal=inp.internal)
    assert dist.get((1, 1), 0.0) == pytest.approx((1 - overlap) / 2, abs=1e-12)
    gram = np.array([[1, c], [c, 1]], dtype=np.complex128)
    via_gram = eng.output_distribution(_net(BS), inp.photons, gram)
    for key in set(dist) | set(via_gram):
        assert dist.get(key, 0.0) == pytest.approx(via_gram.get(key, 0.0), abs=1e-12)


def test_spec_eng_008_internal_phase_delay_makes_photons_distinguishable() -> None:
    """延遲 τ 在頻率基底上為 e^{iωτ}；P(1,1) = (1 − |⟨ξ|e^{iωτ}ξ⟩|²)/2（HOM 凹陷）。
    A delay τ is e^{iωτ} on the frequency basis; the HOM dip follows the spectral overlap."""
    w, xi = _gaussian_spectrum(41)
    # 41 維光譜基底經 Gram–Schmidt 縮為 K_eff ≤ 2，所以 2 × 2 = 4 個模式就夠
    # the 41-point spectral basis reduces to K_eff ≤ 2, so 2 × 2 = 4 modes suffice
    eng = FockEngine(max_modes=4)
    for tau in (0.0, 0.5, 1.5, 4.0):
        phase = np.ones((2, w.size), dtype=np.complex128)
        phase[1] = np.exp(1j * w * tau)
        inp = MixedInput.from_photons(1.0, [PhotonInput(0, xi), PhotonInput(1, xi)], 2)
        p11 = eng.output_distribution(_net(BS, phase), inp.photons, internal=inp.internal).get((1, 1), 0.0)
        m = abs(np.vdot(xi, phase[1] * xi)) ** 2
        assert p11 == pytest.approx((1 - m) / 2, abs=1e-12)
        # 高斯光譜（σ_ω = 1）的解析重疊 e^{−σ²τ²} / analytic Gaussian overlap
        assert m == pytest.approx(math.exp(-(tau**2)), abs=1e-6)


def test_spec_eng_008_internal_phase_validation() -> None:
    with pytest.raises(ValueError, match="unit-modulus"):
        _net(BS, np.full((2, 3), 0.5, dtype=np.complex128))
    with pytest.raises(ValueError, match="m_in"):
        _net(BS, np.ones((3, 3), dtype=np.complex128))
    eye = np.eye(2, dtype=np.complex128)
    with pytest.raises(ValueError, match="explicit internal"):
        FockEngine().output_distribution(_net(BS, np.ones((2, 3), dtype=np.complex128)), [eye[0], eye[1]])
    with pytest.raises(ValueError, match="normalized"):
        PhotonInput(0, np.array([1.0, 1.0], dtype=np.complex128))


# -- conditional_state ---------------------------------------------------------------------------
def _brute_force_conditional(
    u: np.ndarray, vx: np.ndarray, k: int, herald: int, out: int, f_of_n: list[float], cutoff: int
) -> tuple[float, dict[tuple[tuple[int, ...], tuple[int, ...]], complex]]:
    """截斷 Fock 狀態向量法：∏_j a†((U⊗I)x_j)|0⟩，預示投影後 trace out / truncated state-vector method."""
    n_modes = u.shape[0] * k
    d = cutoff + 1
    a = np.diag(np.sqrt(np.arange(1, d)), -1)  # a† 單模 / single-mode creation
    eye = np.eye(d)

    def create(vec: np.ndarray) -> np.ndarray:
        op = np.zeros((d**n_modes, d**n_modes), dtype=np.complex128)
        for mode, c in enumerate(vec):
            if c == 0:
                continue
            mats = [eye] * n_modes
            mats[mode] = a
            term = mats[0]
            for mm in mats[1:]:
                term = np.kron(term, mm)
            op += c * term
        return op

    psi = np.zeros(d**n_modes, dtype=np.complex128)
    psi[0] = 1.0
    w = np.kron(u, np.eye(k)) @ vx
    for j in range(w.shape[1]):
        psi = create(w[:, j]) @ psi
    psi /= np.linalg.norm(psi)
    occs = list(itertools.product(range(d), repeat=n_modes))
    rho: dict[tuple[tuple[int, ...], tuple[int, ...]], complex] = {}
    groups: dict[tuple[int, ...], dict[tuple[int, ...], complex]] = {}
    for occ, amp in zip(occs, psi, strict=True):
        if abs(amp) < 1e-14:
            continue
        o = np.array(occ).reshape(-1, k)
        n_h = int(o[herald].sum())
        f = f_of_n[n_h]
        mask = np.ones(o.shape[0], dtype=bool)
        mask[out] = False
        rest = tuple(o[mask].reshape(-1))
        key = tuple(int(x) for x in o[out])
        groups.setdefault(rest, {})[key] = math.sqrt(f) * amp
    for vec in groups.values():
        for k1, a1 in vec.items():
            for k2, a2 in vec.items():
                rho[(k1, k2)] = rho.get((k1, k2), 0.0) + a1 * np.conj(a2)
    p = sum(v for (k1, k2), v in rho.items() if k1 == k2).real
    return float(p), {key: v / p for key, v in rho.items()}


@pytest.mark.parametrize("theta", [0.2, 0.9, math.pi / 2])
def test_spec_eng_008_conditional_state_matches_state_vector(theta: float) -> None:
    """部分可區分的光子進 30:70 分光器，模式 0 以 PNR = 1 預示；模式 1 的單光子條件態（含內部相干）
    與截斷 Fock 狀態向量法一致。
    Partly distinguishable photons on a 30:70 splitter heralded on one photon in mode 0; the
    single-photon state of mode 1 (internal coherence included) matches the state-vector method."""
    r, t = math.sqrt(0.3), math.sqrt(0.7)
    bs = np.array([[t, 1j * r], [1j * r, t]], dtype=np.complex128)
    xa = np.array([1.0, 0.0], dtype=np.complex128)
    xb = np.array([math.cos(theta), math.sin(theta)], dtype=np.complex128)
    inp = MixedInput.from_photons(1.0, [PhotonInput(0, xa), PhotonInput(1, xb)], 2)
    p, st = FockEngine().conditional_state(_net(bs), [inp], [0], [1], [1], {})
    assert st.n_internal == 2
    assert st.internal_basis is not None
    assert np.trace(st.rho).real == pytest.approx(1.0, abs=1e-12)
    vx = np.stack([np.kron(np.eye(2)[0], xa), np.kron(np.eye(2)[1], xb)], axis=1)
    p_ref, rho_ref = _brute_force_conditional(bs, vx, 2, 0, 1, [0.0, 1.0, 0.0], 2)
    assert p == pytest.approx(p_ref, abs=1e-12)
    # 單光子態：基底態 k ↔ 內部模式 k；轉回呼叫者基底 / single photon: basis state ↔ internal mode
    k_of = [occ.index(1) for occ in st.basis]
    rho_k = np.zeros((2, 2), dtype=np.complex128)
    for i, ki in enumerate(k_of):
        for j, kj in enumerate(k_of):
            rho_k[ki, kj] = st.rho[i, j]
    q = st.internal_basis
    got = q @ rho_k @ q.conj().T
    ref = np.array(
        [
            [rho_ref.get(((1, 0), (1, 0)), 0), rho_ref.get(((1, 0), (0, 1)), 0)],
            [rho_ref.get(((0, 1), (1, 0)), 0), rho_ref.get(((0, 1), (0, 1)), 0)],
        ]
    )
    np.testing.assert_allclose(got, ref, atol=1e-12)
    if theta < math.pi / 2:
        assert abs(ref[0, 1]) > 1e-3  # 確實有內部相干 / a real internal coherence
    assert st.spatial_populations() == pytest.approx({(1,): 1.0})


def test_spec_eng_008_conditional_state_threshold_detector_analytic() -> None:
    """單光子進 50:50，模式 0 以 η = 0.5 的 threshold 探測器預示 / single photon, η = 0.5 herald.

    點擊：P = 0.25，模式 1 為真空；不點擊：P = 0.75，ρ = diag(1/3, 2/3)。
    Click: P = 0.25, mode 1 in vacuum; no click: P = 0.75, ρ = diag(1/3, 2/3).
    """
    inp = MixedInput(1.0, (np.array([1.0, 0.0], dtype=np.complex128),))
    eng = FockEngine()
    p1, st1 = eng.conditional_state(_net(BS), [inp], [0], [1], [1], {0: _povm(0.5)})
    assert p1 == pytest.approx(0.25, abs=1e-12)
    assert st1.basis == ((0,),)
    p0, st0 = eng.conditional_state(_net(BS), [inp], [0], [0], [1], {0: _povm(0.5)})
    assert p0 == pytest.approx(0.75, abs=1e-12)
    assert st0.basis == ((0,), (1,))
    np.testing.assert_allclose(st0.rho, np.diag([1 / 3, 2 / 3]), atol=1e-12)


def test_spec_eng_008_conditional_state_traces_out_loss_and_mixes_inputs() -> None:
    """有損光路（環境被 trace out）與光源組態的混合 / lossy network and a mixture of source configurations."""
    s = 0.9 * BS  # 每個輸出 19% 損耗 / 19% loss
    one = MixedInput(0.7, (np.array([1.0, 0.0], dtype=np.complex128),))
    vac = MixedInput(0.3, ())
    tiny = MixedInput(1e-9, (np.array([0.0, 1.0], dtype=np.complex128),))
    p, st = FockEngine().conditional_state(_net(s), [one, vac, tiny], [0], [0], [1], {})
    # 不預示到光子：真空輸入 0.3 + 光子不在模式 0（1 − 0.405）× 0.7 / no photon in mode 0
    assert p == pytest.approx(0.3 + 0.7 * (1 - 0.81 * 0.5), abs=1e-12)
    pop = st.spatial_populations()
    assert pop[(1,)] == pytest.approx(0.7 * 0.81 * 0.5 / p, abs=1e-12)
    assert not np.any(np.abs(st.rho - np.diag(np.diag(st.rho))) > 1e-15)


def test_spec_eng_008_conditional_state_rejects_bad_requests() -> None:
    eng = FockEngine()
    inp = MixedInput(1.0, (np.array([1.0, 0.0], dtype=np.complex128),))
    with pytest.raises(ValueError, match="distinct"):
        eng.conditional_state(_net(BS), [inp], [0], [1], [0], {})
    with pytest.raises(ValueError, match="length"):
        eng.conditional_state(_net(BS), [inp], [0], [1, 0], [1], {})
    with pytest.raises(ValueError, match="0 or 1"):
        eng.conditional_state(_net(BS), [inp], [0], [2], [1], {0: _povm()})
    with pytest.raises(ValueError, match="zero probability"):
        eng.conditional_state(_net(BS), [inp], [0], [2], [1], {})
    g1 = MixedInput(0.5, (np.eye(2, dtype=complex)[0], np.eye(2, dtype=complex)[1]), np.eye(2, dtype=complex))
    g2 = MixedInput(0.5, g1.photons, np.ones((2, 2), dtype=complex))
    with pytest.raises(ValueError, match="internal basis"):
        eng.conditional_state(_net(BS), [g1, g2], [0], [1], [1], {})


# -- sample --------------------------------------------------------------------------------------
def test_spec_eng_008_sample_single_photon_and_hom() -> None:
    rng = np.random.default_rng(11)
    eng = FockEngine()
    one = MixedInput(1.0, (np.array([1.0, 0.0], dtype=np.complex128),))
    dets = {0: _povm(), 1: _povm()}
    ev = eng.sample(_net(BS), [one], dets, 20000, rng)
    assert ev.n_shots == 20000
    assert ev.detector_table == ("o0", "o1")
    assert len(ev) == 20000  # 每個 shot 恰一次點擊 / exactly one click per shot
    assert np.bincount(ev.shot, minlength=20000).max() == 1
    assert np.mean(ev.detector == 0) == pytest.approx(0.5, abs=4 * 0.5 / math.sqrt(20000))
    assert set(ev.true_cause.tolist()) == {CAUSE_PHOTON}
    # HOM：兩個相同光子永不同時觸發兩個探測器 / identical photons never click both detectors
    two = MixedInput(1.0, (np.eye(2, dtype=complex)[0], np.eye(2, dtype=complex)[1]))
    ev2 = eng.sample(_net(BS), [two], dets, 5000, rng)
    assert np.bincount(ev2.shot, minlength=5000).max() == 1
    assert set(ev2.true_cause.tolist()) == {CAUSE_MULTI}


def test_spec_eng_008_sample_efficiency_dark_counts_and_timing() -> None:
    rng = np.random.default_rng(5)
    eng = FockEngine()
    one = MixedInput.from_photons(
        1.0, [PhotonInput(0, np.array([1.0], dtype=np.complex128), t_emit_s=2e-9)], 1
    )
    net = _net(np.eye(1, dtype=np.complex128), delays=np.array([3e-9]))
    eta, rate, win = 0.6, 2e6, 100e-9
    p_d = 1 - math.exp(-rate * win)
    n = 40000
    ev = eng.sample(net, [one], {0: _povm(eta, rate, jitter=50e-12)}, n, rng, window_s=win, slot_s=1e-6)
    p_click = 1 - (1 - eta) * (1 - p_d)
    assert len(ev) / n == pytest.approx(p_click, abs=4 * math.sqrt(p_click * (1 - p_click) / n))
    dark = np.mean(ev.true_cause == CAUSE_DARK) * len(ev) / n
    assert dark == pytest.approx((1 - eta) * p_d, abs=4 * math.sqrt(p_d / n))
    rel = ev.t_click_s - ev.shot * 1e-6
    assert rel.mean() == pytest.approx(5e-9, abs=4 * 50e-12 / math.sqrt(len(ev)))
    assert rel.std() == pytest.approx(50e-12, rel=0.05)


def test_spec_eng_008_sample_refuses_mixed_emission_times() -> None:
    xi = np.array([1.0], dtype=np.complex128)
    inp = MixedInput.from_photons(1.0, [PhotonInput(0, xi, 0.0), PhotonInput(1, xi, 1e-9)], 2)
    with pytest.raises(ValueError, match="emission time"):
        FockEngine().sample(_net(BS), [inp], {0: _povm()}, 10, np.random.default_rng(0))


def test_spec_eng_008_manifest_reports_t0_truncated_weight() -> None:
    res = backend("p1", seed=1).run(h_circuit(), shots=50).result()
    assert "t0_truncated_weight" in res.manifest
    assert "truncated_weight" not in res.manifest
    assert 0.0 <= res.manifest["t0_truncated_weight"] < 1e-3

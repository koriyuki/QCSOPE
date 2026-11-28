"""T0 振幅層與批次永久式（CP6）/ T0 amplitude layer and the batched permanent (CP6)."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.stats import unitary_group

from qcsope.engines.t0.amplitudes import amplitude_terms, isometry_extension
from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, internal_coordinates
from qcsope.kernels import get_kernel, permanent_glynn, permanent_glynn_batch
from qcsope.provenance.trace import ApproximationStep, ProvenanceTrace


def _lossy(m: int, seed: int, scale: float = 0.85) -> np.ndarray:
    u = unitary_group.rvs(m + 2, random_state=seed)
    return np.asarray(u[:m, :m] * scale, dtype=np.complex128)


@pytest.mark.parametrize("n", [0, 1, 2, 3, 5, 7])
def test_batch_permanent_matches_scalar(n: int) -> None:
    rng = np.random.default_rng(n)
    a = rng.normal(size=(9, n, n)) + 1j * rng.normal(size=(9, n, n))
    ref = np.array([permanent_glynn(x) for x in a])
    assert np.max(np.abs(permanent_glynn_batch(a) - ref), initial=0.0) < 1e-12 * max(
        1.0, np.max(np.abs(ref), initial=1.0)
    )
    assert get_kernel("permanent_glynn_batch", backend="numpy") is permanent_glynn_batch
    assert permanent_glynn_batch(np.zeros((0, n, n), dtype=np.complex128)).shape == (0,)


def test_isometry_extension() -> None:
    s = _lossy(4, 1)
    u, r = isometry_extension(s)
    assert r == 4
    assert np.allclose(u.conj().T @ u, np.eye(4), atol=1e-12)
    uni = unitary_group.rvs(3, random_state=2)
    u2, r2 = isometry_extension(uni)
    assert r2 == 0
    assert u2.shape == (3, 3)


def test_identical_photon_probabilities_match_fock_engine() -> None:
    """|A|² 對環境求和 = FockEngine 的輸出分布 / matches the Fock engine."""
    s = _lossy(4, 3)
    u, _ = isometry_extension(s)
    inputs = [(0, 1, 1), (0, 2, 3)]
    terms = amplitude_terms(u, inputs, [0, 0, 0])
    assert np.allclose(terms.norms(), 1.0, atol=1e-12)
    net = LinearOpticalNetwork(s, tuple("abcd"), tuple("wxyz"), np.zeros(4))
    eye = np.eye(4, dtype=np.complex128)
    for i, modes in enumerate(inputs):
        ref = FockEngine(4).output_distribution(net, [eye[m] for m in modes])
        got: dict[tuple[int, ...], float] = {}
        for occ, a in zip(terms.spatial, terms.amplitudes[:, i], strict=True):
            k = tuple(int(x) for x in occ[:4])
            got[k] = got.get(k, 0.0) + abs(a) ** 2
        for k in set(ref) | set(got):
            assert got.get(k, 0.0) == pytest.approx(ref.get(k, 0.0), abs=1e-12)


def test_partially_distinguishable_probabilities_match_fock_engine() -> None:
    """一般 Gram 矩陣（座標路徑）與 FockEngine 一致 / general Gram matrix matches the Fock engine."""
    s = _lossy(3, 4)
    u, _ = isometry_extension(s)
    g = np.array([[1.0, 0.8, 0.3j], [0.8, 1.0, 0.5], [-0.3j, 0.5, 1.0]], dtype=np.complex128)
    terms = amplitude_terms(u, [(0, 1, 2)], coords=internal_coordinates(g))
    net = LinearOpticalNetwork(s, tuple("abc"), tuple("xyz"), np.zeros(3))
    eye = np.eye(3, dtype=np.complex128)
    ref = FockEngine(4).output_distribution(net, [eye[0], eye[1], eye[2]], g)
    got: dict[tuple[int, ...], float] = {}
    for occ, a in zip(terms.spatial, terms.amplitudes[:, 0], strict=True):
        k = tuple(int(x) for x in occ[:3])
        got[k] = got.get(k, 0.0) + abs(a) ** 2
    for k in set(ref) | set(got):
        assert got.get(k, 0.0) == pytest.approx(ref.get(k, 0.0), abs=1e-12)


def test_labels_equal_one_hot_coordinates() -> None:
    """正交標籤（分組列舉）= one-hot 座標（擴展模式列舉）/ grouped enumeration equals extended modes."""
    u, _ = isometry_extension(_lossy(3, 5))
    inputs = [(0, 1, 2), (1, 2, 0)]
    a = amplitude_terms(u, inputs, [0, 1, 0])
    b = amplitude_terms(u, inputs, coords=np.array([[1, 0, 1], [0, 1, 0]], dtype=np.complex128))
    da = {occ.tobytes(): amp for occ, amp in zip(a.occupations.astype(np.int64), a.amplitudes, strict=True)}
    db = {occ.tobytes(): amp for occ, amp in zip(b.occupations.astype(np.int64), b.amplitudes, strict=True)}
    assert set(da) == set(db)
    for k, v in da.items():
        assert np.max(np.abs(v - db[k])) < 1e-13


def test_environment_merge_preserves_reduced_state() -> None:
    """合併環境列不改變輸出模式的約化密度矩陣 / merging environment rows keeps the reduced state."""
    s = _lossy(4, 6, 0.7)
    u, r = isometry_extension(s)
    env = tuple(range(4, 4 + r))
    protect = (2, 3)

    def reduced(terms) -> np.ndarray:
        # 以 (列 0、1 與環境佔據) 為 Kraus 指標、列 2、3 的佔據為輸出基底 / reduced state on rows 2, 3
        out: dict[bytes, dict[tuple[int, int], complex]] = {}
        for occ, a in zip(terms.occupations, terms.amplitudes[:, 0], strict=True):
            sp = occ.sum(axis=1)
            key = np.concatenate([occ[:2].ravel(), occ[4:].ravel()]).astype(np.int64).tobytes()
            out.setdefault(key, {})[(int(sp[2]), int(sp[3]))] = a
        basis = sorted({b for d in out.values() for b in d})
        rho = np.zeros((len(basis), len(basis)), dtype=np.complex128)
        for d in out.values():
            v = np.array([d.get(b, 0.0) for b in basis])
            rho += np.outer(v, v.conj())
        return rho

    full = amplitude_terms(u, [(0, 1, 2)], [0, 0, 0])
    merged = amplitude_terms(u, [(0, 1, 2)], [0, 0, 0], merge_rows=env, protect_rows=protect)
    assert merged.occupations.shape[0] < full.occupations.shape[0]
    assert np.max(np.abs(reduced(full) - reduced(merged))) < 1e-12


def test_provenance_trace_rules() -> None:
    """discarded 不得為空；'none' 需理由；近似鏈必須連續 / trace rules (spec §9.5)."""
    with pytest.raises(ValueError, match="empty"):
        ApproximationStep("T0", "T1", "x", ())
    with pytest.raises(ValueError, match="justification"):
        ApproximationStep("T0", "T1", "x", ("none",))
    with pytest.raises(ValueError, match="undefined"):
        ApproximationStep("T0", "T1", "x", ("not_a_term",))
    a = ApproximationStep("T0", "T1", "instrument_extraction", ("internal_spectral_modes",), 1e-3)
    b = ApproximationStep("T2", "T3", "logical_channel", ("syndrome_history",))
    with pytest.raises(ValueError, match="contiguous"):
        ProvenanceTrace(None, "op", (), "p", (), (), (), (), (a, b), (), "V1")
    ok = ProvenanceTrace(None, "op", ("c",), "p", (), ("waveguide_loss",), (), ("sha256:x",), (a,), (), "V1")
    assert ok.tiers() == ("T0", "T1")
    assert "T0 → T1" in ok.render("en")

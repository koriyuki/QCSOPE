"""CP16 kernel 語意：與獨立寫法（Kronecker 積、FrameSimulator、Ryser、解析式）比較，並做隨機交叉驗證。

CP16 kernel semantics: checks against independent formulations, plus randomized cross-backend checks.
"""

from __future__ import annotations

import math
from functools import reduce

import numpy as np
import pytest

from qcsope.engines.t2.frame import FrameSimulator, pack_bits, unpack_bits
from qcsope.kernels import (
    available_backends,
    default_registry,
    frame_cz_layer,
    frame_inject,
    get_kernel,
    lindblad_rhs,
    permanent_ryser,
    sv_apply_1q,
    sv_apply_2q,
    sv_measure_project,
    uf_decode,
)

BACKENDS = [b for b in available_backends()]
I2 = np.eye(2, dtype=np.complex128)


def _crand(rng: np.random.Generator, *shape: int) -> np.ndarray:
    return rng.normal(size=shape) + 1j * rng.normal(size=shape)


def _kron(*ops: np.ndarray) -> np.ndarray:
    return reduce(np.kron, ops)


@pytest.mark.parametrize("backend", BACKENDS)
def test_cp16_sv_apply_1q_matches_kronecker(backend: str) -> None:
    f = get_kernel("sv_apply_1q", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(1)
    n = 4
    psi = _crand(rng, 2**n)
    k = _crand(rng, 2, 2)
    for q in range(n):
        full = _kron(*[k if j == q else I2 for j in range(n)])
        assert np.allclose(f(psi, q, k), full @ psi, atol=1e-12)


@pytest.mark.parametrize("backend", BACKENDS)
def test_cp16_sv_apply_2q_matches_permuted_kronecker(backend: str) -> None:
    f = get_kernel("sv_apply_2q", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(2)
    n = 3
    psi = _crand(rng, 2**n)
    k = _crand(rng, 4, 4)
    # (0, 1)：K ⊗ I；(1, 0)：SWAP·(K ⊗ I)·SWAP 作用在前兩個 qubit
    swap = np.eye(4)[[0, 2, 1, 3]]
    assert np.allclose(f(psi, 0, 1, k), np.kron(k, I2) @ psi, atol=1e-12)
    assert np.allclose(f(psi, 1, 0, k), np.kron(swap @ k @ swap, I2) @ psi, atol=1e-12)
    assert np.allclose(f(psi, 1, 2, k), np.kron(I2, k) @ psi, atol=1e-12)


@pytest.mark.parametrize("backend", BACKENDS)
def test_cp16_sv_measure_project(backend: str) -> None:
    f = get_kernel("sv_measure_project", backend)  # type: ignore[arg-type]
    bell = np.array([1, 0, 0, 1], dtype=np.complex128) / math.sqrt(2)
    out, p = f(bell, 0, np.array([[0, 1], [0, 0]], dtype=np.complex128))  # Z = 1 on qubit 0
    assert math.isclose(p, 0.5, abs_tol=1e-15)
    assert np.allclose(out, [0, 1])
    out, p = f(bell, 1, np.array([[1, 1], [0, 0]], dtype=np.complex128) / math.sqrt(2))  # X = + on qubit 1
    assert math.isclose(p, 0.5, abs_tol=1e-15)
    assert np.allclose(out, np.array([1, 1]) / math.sqrt(2))


def test_cp16_frame_kernels_match_frame_simulator() -> None:
    rng = np.random.default_rng(3)
    n, shots = 5, 200
    sim = FrameSimulator(n, shots)
    sim.fx[:] = pack_bits(rng.random((n, shots)) < 0.5)
    sim.fz[:] = pack_bits(rng.random((n, shots)) < 0.5)
    x, z = sim.fx.copy(), sim.fz.copy()
    pairs = np.array([[0, 1], [2, 4], [1, 3]], dtype=np.int64)
    for a, b in pairs:
        sim.apply("cz", (int(a), int(b)))
    frame_cz_layer(x, z, pairs)
    assert np.array_equal(x, sim.fx)
    assert np.array_equal(z, sim.fz)


def test_cp16_frame_inject_statistics() -> None:
    rng = np.random.default_rng(4)
    n, w = 2, 400
    x = np.zeros((n, w), dtype=np.uint64)
    z, e = x.copy(), x.copy()
    probs = np.array([[0.1, 0.05, 0.2, 0.0], [0.0, 0.0, 0.0, 0.4]])
    frame_inject(x, z, e, probs, rng.integers(0, 2**64, size=(n, w, 4), dtype=np.uint64))
    s = 64 * w
    bx, bz, be = (unpack_bits(v, s) for v in (x, z, e))
    assert abs(bx[0].mean() - 0.15) < 0.01
    assert abs(bz[0].mean() - 0.25) < 0.01
    assert not be[0].any()
    assert abs(be[1].mean() - 0.4) < 0.01
    assert abs(bx[1][be[1]].mean() - 0.5) < 0.02  # 抹除後均勻 Pauli / uniform Pauli on erasure


@pytest.mark.parametrize("backend", BACKENDS)
def test_cp16_uf_correction_matches_syndrome(backend: str) -> None:
    f = get_kernel("uf_decode", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(5)
    rows, cols = 7, 7
    nv = rows * cols + 2
    edges = []
    for r in range(rows):
        for c in range(cols):
            v = r * cols + c
            if c + 1 < cols:
                edges.append((v, v + 1))
            if r + 1 < rows:
                edges.append((v, v + cols))
        edges += [(nv - 2, r * cols), (r * cols + cols - 1, nv - 1)]
    e = np.array(edges, dtype=np.int64)
    bnd = np.zeros(nv, dtype=bool)
    bnd[-2:] = True
    for _ in range(30):
        err = rng.random(len(e)) < 0.07
        er = rng.random(len(e)) < 0.1
        err |= er & (rng.random(len(e)) < 0.5)
        syn = np.zeros(nv, dtype=bool)
        np.logical_xor.at(syn, e[err].ravel(), True)
        syn[bnd] = False
        corr = np.asarray(f(e, er, syn, bnd))
        got = np.zeros(nv, dtype=bool)
        np.logical_xor.at(got, e[corr].ravel(), True)
        assert np.array_equal(got[~bnd], syn[~bnd])
    empty = np.asarray(f(e, np.zeros(len(e), bool), np.zeros(nv, bool), bnd))
    assert not empty.any()


def test_cp16_uf_only_erasures_corrects_inside_erasure() -> None:
    """全部錯誤在 erasure 內時，修正也只在 erasure 內 / pure erasure decoding stays inside the erasure."""
    edges = np.array([(0, 1), (1, 2), (2, 3), (3, 4)], dtype=np.int64)
    er = np.array([False, True, True, False])
    syn = np.array([False, True, False, True, False])
    corr = uf_decode(edges, er, syn, np.array([True, False, False, False, True]))
    assert corr.tolist() == [False, True, True, False]


def test_cp16_uf_raises_when_unsolvable() -> None:
    with pytest.raises(ValueError, match="odd cluster"):
        uf_decode(
            np.array([(0, 1)], dtype=np.int64), np.zeros(1, bool), np.array([True, False]), np.zeros(2, bool)
        )


@pytest.mark.parametrize("backend", BACKENDS)
def test_cp16_lindblad_rhs_matches_superoperator(backend: str) -> None:
    from qcsope.engines.lindblad import liouvillian

    f = get_kernel("lindblad_rhs", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(6)
    d = 4
    h = _crand(rng, d, d)
    h = h + h.conj().T
    ls = _crand(rng, 2, d, d)
    rho = _crand(rng, d, d)
    rho = rho @ rho.conj().T
    vec = liouvillian(h, list(ls)) @ rho.reshape(-1, order="F")
    assert np.allclose(np.asarray(f(rho, h, ls)), vec.reshape(d, d, order="F"), atol=1e-10)
    assert np.allclose(lindblad_rhs(rho, h, np.zeros((0, d, d))), -1j * (h @ rho - rho @ h))


@pytest.mark.parametrize("backend", BACKENDS)
def test_cp16_permanent_matches_ryser(backend: str) -> None:
    f = get_kernel("permanent_glynn", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(7)
    for n in (3, 6, 10, 13):
        a = _crand(rng, n, n)
        ref = permanent_ryser(a)
        assert abs(f(a) - ref) <= 1e-9 * max(1.0, abs(ref))


@pytest.mark.skipif("cpp" not in available_backends(), reason="C++ 擴充未安裝 / C++ extension not installed")
def test_cp16_cpp_matches_numpy_on_random_inputs() -> None:
    rng = np.random.default_rng(8)
    for _ in range(20):
        n = int(rng.integers(1, 9))
        psi = _crand(rng, 2**n)
        k = _crand(rng, 2, 2)
        q = int(rng.integers(0, n))
        assert np.allclose(get_kernel("sv_apply_1q", "cpp")(psi, q, k), sv_apply_1q(psi, q, k), atol=1e-12)
        k1 = np.outer(k[:, 0], k[0].conj())  # 秩 1 / rank 1
        out_c, p_c = get_kernel("sv_measure_project", "cpp")(psi, q, k1)
        out_n, p_n = sv_measure_project(psi, q, k1)
        assert np.allclose(out_c, out_n, atol=1e-12)
        assert math.isclose(p_c, p_n, rel_tol=1e-12)
        if n >= 2:
            q0, q1 = (int(v) for v in rng.choice(n, 2, replace=False))
            k4 = _crand(rng, 4, 4)
            assert np.allclose(
                get_kernel("sv_apply_2q", "cpp")(psi, q0, q1, k4), sv_apply_2q(psi, q0, q1, k4)
            )
    assert set(default_registry.names("cpp")) <= set(default_registry.names("numpy"))


def test_cp16_kernel_inputs_are_not_modified() -> None:
    rng = np.random.default_rng(9)
    psi = _crand(rng, 8)
    k = _crand(rng, 2, 2)
    before = psi.copy()
    for b in BACKENDS:
        get_kernel("sv_apply_1q", b)(psi, 1, k)  # type: ignore[arg-type]
        get_kernel("sv_measure_project", b)(psi, 1, np.outer(k[:, 0], k[0]))  # type: ignore[arg-type]
    assert np.array_equal(psi, before)


@pytest.mark.parametrize("backend", BACKENDS)
def test_edr_sv_measure_project_full_projector(backend: str) -> None:
    """DEF-PHYS-010.5：投影算符 |1⟩⟨1| 與 |−⟩⟨−| 不再靜默得到機率 0；秩 2 拒絕。
    Projectors |1⟩⟨1| and |−⟩⟨−| no longer silently give probability 0; rank 2 is rejected."""
    f = get_kernel("sv_measure_project", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(11)
    psi = rng.normal(size=8) + 1j * rng.normal(size=8)
    psi /= np.linalg.norm(psi)
    minus = np.array([1, -1], dtype=np.complex128) / math.sqrt(2)
    for proj in (np.diag([0, 1]).astype(np.complex128), np.outer(minus, minus.conj())):
        for q in range(3):
            out, p = f(psi, q, proj)
            full = np.moveaxis((proj @ np.moveaxis(psi.reshape(2, 2, 2), q, 0).reshape(2, 4)), 0, 0)
            assert math.isclose(p, float(np.vdot(full, full).real), rel_tol=1e-12)
            assert p > 0.0
            # 剩餘態與投影後的 qubit 狀態相乘還原 (P ⊗ I)ψ / reconstructs (P ⊗ I)ψ up to phase
            u = proj[:, 1] if abs(proj[1, 1]) > 0 else proj[:, 0]
            u = u / np.linalg.norm(u)
            rec = np.moveaxis(np.tensordot(u, out.reshape(2, 2), axes=0) * math.sqrt(p), 0, q).reshape(-1)
            ref = np.moveaxis(full.reshape(2, 2, 2), 0, q).reshape(-1)
            ph = np.vdot(rec, ref)
            assert abs(abs(ph) - p) < 1e-10
    with pytest.raises(ValueError, match="rank 1"):
        f(psi, 0, np.eye(2, dtype=np.complex128))

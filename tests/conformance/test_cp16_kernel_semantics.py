"""CP16 kernel 語意：與獨立寫法（Kronecker 積、Ryser、解析式）比較，並做隨機交叉驗證。

CP16 kernel semantics: checks against independent formulations, plus randomized cross-backend checks.
"""

from __future__ import annotations

import math
from functools import reduce

import numpy as np
import pytest

from qcsope.kernels import (
    available_backends,
    get_kernel,
    permanent_ryser,
)

I2 = np.eye(2, dtype=np.complex128)


def _crand(rng: np.random.Generator, *shape: int) -> np.ndarray:
    return rng.normal(size=shape) + 1j * rng.normal(size=shape)


def _kron(*ops: np.ndarray) -> np.ndarray:
    return reduce(np.kron, ops)


@pytest.mark.parametrize("backend", available_backends("sv_apply_1q"))
def test_cp16_sv_apply_1q_matches_kronecker(backend: str) -> None:
    f = get_kernel("sv_apply_1q", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(1)
    n = 4
    psi = _crand(rng, 2**n)
    k = _crand(rng, 2, 2)
    for q in range(n):
        full = _kron(*[k if j == q else I2 for j in range(n)])
        assert np.allclose(f(psi, q, k), full @ psi, atol=1e-12)


@pytest.mark.parametrize("backend", available_backends("sv_apply_2q"))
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


@pytest.mark.parametrize("backend", available_backends("sv_measure_project"))
def test_cp16_sv_measure_project(backend: str) -> None:
    f = get_kernel("sv_measure_project", backend)  # type: ignore[arg-type]
    bell = np.array([1, 0, 0, 1], dtype=np.complex128) / math.sqrt(2)
    out, p = f(bell, 0, np.array([[0, 1], [0, 0]], dtype=np.complex128))  # Z = 1 on qubit 0
    assert math.isclose(p, 0.5, abs_tol=1e-15)
    assert np.allclose(out, [0, 1])
    out, p = f(bell, 1, np.array([[1, 1], [0, 0]], dtype=np.complex128) / math.sqrt(2))  # X = + on qubit 1
    assert math.isclose(p, 0.5, abs_tol=1e-15)
    assert np.allclose(out, np.array([1, 1]) / math.sqrt(2))


@pytest.mark.parametrize("backend", available_backends("permanent_glynn"))
def test_cp16_permanent_matches_ryser(backend: str) -> None:
    f = get_kernel("permanent_glynn", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(7)
    for n in (3, 6, 10, 13):
        a = _crand(rng, n, n)
        ref = permanent_ryser(a)
        assert abs(f(a) - ref) <= 1e-9 * max(1.0, abs(ref))


@pytest.mark.parametrize("backend", available_backends("permanent_glynn"))
def test_cp16_permanents_of_unitary_blocks(backend: str) -> None:
    """隨機么正矩陣的子方塊（|perm| ≤ 1，就是光學振幅）：所有後端與 Ryser 相差 ≤ 1e-12 / blocks of random
    unitaries (|perm| ≤ 1, the optical amplitudes): every backend agrees with Ryser within 1e-12."""
    rng = np.random.default_rng(8)
    one, batch = get_kernel("permanent_glynn", backend), get_kernel("permanent_glynn_batch", backend)  # type: ignore[arg-type]
    ryser = get_kernel("permanent_ryser", backend)  # type: ignore[arg-type]
    for n in range(1, 9):
        u = np.linalg.qr(_crand(rng, 2 * n, 2 * n))[0]
        blocks = np.stack(
            [u[np.ix_(rng.permutation(2 * n)[:n], rng.permutation(2 * n)[:n])] for _ in range(4)]
        )
        ref = np.array([permanent_ryser(x) for x in blocks])
        assert np.max(np.abs(batch(blocks) - ref)) <= 1e-12
        assert max(abs(one(x) - r) for x, r in zip(blocks, ref, strict=True)) <= 1e-12
        assert max(abs(ryser(x) - r) for x, r in zip(blocks, ref, strict=True)) <= 1e-12


@pytest.mark.parametrize("backend", available_backends("permanent_glynn"))
def test_cp16_permanents_of_integer_matrices_are_exact(backend: str) -> None:
    """小整數矩陣的永久式以整數算出，跨過分塊的大小（n = 12、13、14）/ permanents of small integer matrices
    against exact integers, on both sides of the block size (n = 12, 13, 14)."""
    rng = np.random.default_rng(9)
    f = get_kernel("permanent_glynn", backend)  # type: ignore[arg-type]
    for n in (3, 7, 12, 13, 14):
        a = rng.integers(0, 2, size=(n, n))
        masks = {0: 1}  # 已用的欄 → 方法數 / columns used → ways
        for row in a.tolist():
            new: dict[int, int] = {}
            for m, ways in masks.items():
                for j, x in enumerate(row):
                    if x and not m >> j & 1:
                        new[m | 1 << j] = new.get(m | 1 << j, 0) + ways
            masks = new
        exact = sum(masks.values())
        assert abs(f(a.astype(np.complex128)) - exact) <= 1e-12 * max(1, exact)


def test_cp16_kernel_inputs_are_not_modified() -> None:
    rng = np.random.default_rng(9)
    psi = _crand(rng, 8)
    k = _crand(rng, 2, 2)
    before = psi.copy()
    for b in available_backends("sv_apply_1q"):
        get_kernel("sv_apply_1q", b)(psi, 1, k)
        get_kernel("sv_measure_project", b)(psi, 1, np.outer(k[:, 0], k[0]))
    assert np.array_equal(psi, before)


@pytest.mark.parametrize("backend", available_backends("sv_measure_project"))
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

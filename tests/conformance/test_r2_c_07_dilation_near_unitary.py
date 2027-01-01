"""C-07：接近么正的 S 的擴張仍在 SPEC.md 的 1e-12 內么正，且補塊等於已知的 √(1 − σ²)（spec §8.6）。

C-07: the dilation of a nearly unitary S is unitary within the 1e-12 of SPEC.md on every backend, and its
complement equals the known √(1 − σ²) as far as the conditioning of that root allows (spec §8.6).
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.kernels import available_backends, get_kernel

BACKENDS = available_backends("dilate_lossy")
EPS = float(np.finfo(np.float64).eps)
#: 1 − σ² ≤ 64 ε 視為無損（SPEC.md）/ counted as lossless
UNIT_GAP = 64.0 * EPS


def _haar(rng: np.random.Generator, m: int) -> np.ndarray:
    q, r = np.linalg.qr(rng.normal(size=(m, m)) + 1j * rng.normal(size=(m, m)))
    ph = np.diagonal(r) / np.abs(np.diagonal(r))
    return np.asarray(q * ph, dtype=np.complex128)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("loss", [0.0, 1e-15, 1e-14, 1e-13, 1e-12, 1e-10, 1e-8, 1e-6, 1e-3])
def test_r2_c_07_near_unitary_transfer(backend: str, loss: float) -> None:
    f = get_kernel("dilate_lossy", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(707)
    for m in (1, 2, 4, 9):
        for spread in (False, True):
            # 相同或不同的損失（簡併與非簡併的奇異值）/ equal or different losses per singular vector
            gaps = loss * (rng.uniform(0.2, 1.0, size=m) if spread else np.ones(m))
            w, v = _haar(rng, m), _haar(rng, m)
            s = np.asarray((w * np.sqrt(1.0 - gaps)) @ v.conj().T, dtype=np.complex128)
            u = f(s)
            assert np.max(np.abs(u @ u.conj().T - np.eye(2 * m))) <= 1e-12, (m, spread)
            assert np.max(np.abs(u.conj().T @ u - np.eye(2 * m))) <= 1e-12, (m, spread)
            assert np.array_equal(u[:m, :m], s)
            assert np.array_equal(u[m:, m:], -s.conj().T)
            # D = √(1 − σ²)：S 的捨入 δ ~ mε 使 D 改變至多 ~ min(δ/D, √(2δ))；另加無損截斷 √(64 ε) /
            # rounding δ ~ mε of S changes D by at most ~ min(δ/D, √(2δ)); plus the lossless cut-off
            d = np.sqrt(gaps)
            delta = 20.0 * m * EPS
            tol = 1e-13 + np.sqrt(2.0 * delta)
            if np.min(gaps) > 100.0 * UNIT_GAP:
                tol = 1e-13 + float(delta / np.min(d))
            elif np.min(gaps) <= 2.0 * UNIT_GAP:
                tol += np.sqrt(2.0 * UNIT_GAP)
            assert np.max(np.abs(u[:m, m:] - (w * d) @ w.conj().T)) <= tol, (m, spread)
            assert np.max(np.abs(u[m:, :m] - (v * d) @ v.conj().T)) <= tol, (m, spread)


@pytest.mark.parametrize("backend", BACKENDS)
def test_r2_c_07_rank_deficient_transfer(backend: str) -> None:
    """完全損失的模式：D = 1 於 S 的零空間 / fully lost modes: D = 1 on the null space of S."""
    f = get_kernel("dilate_lossy", backend)  # type: ignore[arg-type]
    rng = np.random.default_rng(708)
    w, v = _haar(rng, 5), _haar(rng, 5)
    sig = np.array([1.0, 0.8, 1e-9, 0.0, 0.0])
    s = np.asarray((w * sig) @ v.conj().T, dtype=np.complex128)
    u = f(s)
    d = np.sqrt(1.0 - sig**2)
    assert np.max(np.abs(u @ u.conj().T - np.eye(10))) <= 1e-12
    # σ = 1 的 D 只準到 √(64 ε)（見上）/ the D of σ = 1 is exact only to √(64 ε), see above
    assert np.max(np.abs(u[:5, 5:] - (w * d) @ w.conj().T)) <= np.sqrt(2.0 * UNIT_GAP)
    assert np.max(np.abs(u[5:, :5] - (v * d) @ v.conj().T)) <= np.sqrt(2.0 * UNIT_GAP)
    assert f(np.zeros((3, 3), dtype=np.complex128)).tolist() == np.kron([[0, 1], [1, 0]], np.eye(3)).tolist()


@pytest.mark.parametrize("backend", BACKENDS)
def test_r2_c_07_gain_is_refused(backend: str) -> None:
    """σ_max 超過 1 的量在捨入範圍內可接受，更大就是增益：拒絕 / σ_max above 1 within rounding is accepted,
    anything more is gain and is refused."""
    f = get_kernel("dilate_lossy", backend)  # type: ignore[arg-type]
    w = _haar(np.random.default_rng(709), 3)
    assert np.max(np.abs(f(w * (1.0 + 1e-13))[:3, 3:])) == 0.0
    with pytest.raises(ValueError, match="amplify"):
        f(w * (1.0 + 1e-11))

"""物質系統的主方程式積分（spec §5.5、§6.5 ``Hamiltonian``；CP15）。

Master-equation integration for matter systems (spec §5.5, the §6.5 ``Hamiltonian`` action; CP15).

    dρ/dt = −i[H(t), ρ] + Σ_k (L_k ρ L_k† − ½{L_k† L_k, ρ})          （ħ = 1，角頻率 / angular frequency）

H(t) 以分段常數近似：呼叫端給出 (H_j, Δt_j) 序列（通常是脈衝包絡在時間步中點的取樣）。
H(t) is piecewise constant: the caller supplies (H_j, Δt_j) steps (typically the pulse envelope
sampled at mid-step).

* 沒有 Lindblad 算符：每步 exp(−iHΔt)（Hermitian 特徵分解，精確）/ no jump operators: exact
  exp(−iHΔt) per step via the Hermitian eigendecomposition.
* 有 Lindblad 算符且 d ≤ ``SUPEROP_MAX_DIM``：每步取 Liouvillian 的矩陣指數（精確，對分段常數 H）/
  with jump operators and small d: the exact exponential of the Liouvillian per step.
* 較大的系統：每步 4 階 Runge–Kutta 子步 / larger systems: 4th-order Runge–Kutta sub-steps.

這裡只有通用的數值方法：沒有任何架構、閘或理想矩陣。
Only generic numerics live here: no architecture, gate or ideal matrix.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm

__all__ = [
    "SUPEROP_MAX_DIM",
    "evolve_density",
    "evolve_unitary",
    "liouvillian",
    "step_unitary",
]

ComplexArray = NDArray[np.complex128]
Step = tuple[ComplexArray, float]

#: 以 Liouvillian 指數積分的最大 Hilbert 維度 / largest Hilbert dimension integrated via exp(L Δt)
SUPEROP_MAX_DIM = 12


def step_unitary(h: ComplexArray, dt: float) -> ComplexArray:
    """exp(−i H Δt)（H Hermitian）/ exp(−i H Δt) for Hermitian H."""
    hh = 0.5 * (h + h.conj().T)
    w, v = np.linalg.eigh(hh)
    return np.asarray((v * np.exp(-1j * w * dt)) @ v.conj().T, dtype=np.complex128)


def evolve_unitary(steps: Iterable[Step], dim: int) -> ComplexArray:
    """封閉系統的傳播子 U = Π_j exp(−i H_j Δt_j) / the closed-system propagator."""
    u = np.eye(dim, dtype=np.complex128)
    for h, dt in steps:
        u = step_unitary(h, dt) @ u
    return u


def liouvillian(h: ComplexArray, c_ops: Sequence[ComplexArray]) -> ComplexArray:
    """列堆疊 vec(ρ) 的 Liouvillian / the Liouvillian for column-stacked vec(ρ).

    vec(AρB) = (Bᵀ ⊗ A) vec(ρ).
    """
    d = h.shape[0]
    eye = np.eye(d, dtype=np.complex128)
    out = -1j * (np.kron(eye, h) - np.kron(h.T, eye))
    for c in c_ops:
        cdc = c.conj().T @ c
        out += np.kron(c.conj(), c) - 0.5 * np.kron(eye, cdc) - 0.5 * np.kron(cdc.T, eye)
    return np.asarray(out, dtype=np.complex128)


def _drho(rho: ComplexArray, h: ComplexArray, c_ops: Sequence[ComplexArray]) -> ComplexArray:
    out = -1j * (h @ rho - rho @ h)
    for c in c_ops:
        cd = c.conj().T
        out += c @ rho @ cd - 0.5 * (cd @ c @ rho + rho @ cd @ c)
    return np.asarray(out, dtype=np.complex128)


def evolve_density(
    rho: ComplexArray,
    steps: Iterable[Step],
    c_ops: Sequence[ComplexArray] = (),
    max_substep: float | None = None,
) -> ComplexArray:
    """把密度矩陣沿分段常數的 H 積分 / integrate a density matrix along piecewise-constant H.

    Args:
        rho: 初始 ρ / initial state.
        steps: (H_j, Δt_j)。
        c_ops: Lindblad 算符（含 √γ）/ jump operators (√γ included).
        max_substep: RK4 子步上限（秒；預設由 ‖H‖ 決定）/ RK4 sub-step cap (default from ‖H‖).
    """
    out = np.array(rho, dtype=np.complex128, copy=True)
    d = out.shape[0]
    cs = [np.asarray(c, dtype=np.complex128) for c in c_ops]
    for h, dt in steps:
        if dt <= 0.0:
            continue
        if not cs:
            u = step_unitary(h, dt)
            out = u @ out @ u.conj().T
        elif d <= SUPEROP_MAX_DIM:
            p = expm(liouvillian(h, cs) * dt)
            out = (p @ out.reshape(-1, order="F")).reshape(d, d, order="F")
        else:
            scale = float(np.max(np.abs(np.linalg.eigvalsh(0.5 * (h + h.conj().T))))) + sum(
                float(np.linalg.norm(c, 2)) ** 2 for c in cs
            )
            cap = max_substep if max_substep is not None else 0.05 / max(scale, 1e-300)
            n = max(1, math.ceil(dt / cap))
            sub = dt / n
            for _ in range(n):
                k1 = _drho(out, h, cs)
                k2 = _drho(out + 0.5 * sub * k1, h, cs)
                k3 = _drho(out + 0.5 * sub * k2, h, cs)
                k4 = _drho(out + sub * k3, h, cs)
                out = out + (sub / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4)
        out = 0.5 * (out + out.conj().T)
    return np.asarray(out, dtype=np.complex128)

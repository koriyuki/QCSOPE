"""量子點 L2：脈衝激發二能階系統的 Lindblad 主方程式（spec §7.10）。

Quantum-dot L2: Lindblad master equation of a pulsed two-level system (spec §7.10).

::

    H(t) = (Ω(t)/2)(σ⁺ + σ⁻),     ∫ Ω dt = A（脈衝面積 / pulse area）
    L₁ = √γ σ⁻,   L₂ = √(2γ*) σ⁺σ⁻         （相干項衰減率 γ/2 + γ* / coherence decay γ/2 + γ*）
    N   = ∫ γ ρ_ee dt                                       （發射機率 / emission probability）
    g2  = 2 ∫∫_{τ>0} γ² ⟨σ⁺(t)σ⁺σ⁻(t+τ)σ⁻(t)⟩ dt dτ / N²   （量子迴歸定理 / quantum regression）
    M   = 2 ∫∫_{τ>0} γ² |⟨σ⁺(t+τ)σ⁻(t)⟩|² dt dτ / N²        （波包不可區分性 / wavepacket indistinguishability）

雙時間關聯以量子迴歸定理計算（Kiraz, Atatüre & Imamoğlu, PRA 69, 032305 (2004)；
Fischer et al., New J. Phys. 18, 113053 (2016)）：在每個起點 t 把 σ⁻ρ(t)（或 σ⁻ρ(t)σ⁺）
以同一個時變 Liouvillian 向前傳播。時間網格在脈衝附近加密，之後 Liouvillian 為常數，
傳播子只需算一次。不含雙激子（L2 選項，未實作）。

Two-time correlations follow the quantum regression theorem: σ⁻ρ(t) (or σ⁻ρ(t)σ⁺) is propagated
forward from every start time t with the same time-dependent Liouvillian. The grid is fine around
the pulse; afterwards the Liouvillian is constant and one propagator suffices. The biexciton is not
included.

實作只用 NumPy 與 scipy.linalg.expm（4×4），可直接移植到 C++ / Mojo。
Only NumPy and a 4×4 matrix exponential: straightforward to port to C++ / Mojo.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm

__all__ = ["QDMasterResult", "solve_pulsed_two_level"]

_FWHM_TO_SIGMA = 1.0 / (2.0 * math.sqrt(2.0 * math.log(2.0)))

# 二能階算符（基底 |g⟩, |e⟩）/ two-level operators in the basis |g⟩, |e⟩
_SM = np.array([[0.0, 1.0], [0.0, 0.0]], dtype=np.complex128)  # σ⁻ = |g⟩⟨e|
_SP = _SM.conj().T
_SX = _SM + _SP
_PE = _SP @ _SM  # |e⟩⟨e|
_I2 = np.eye(2, dtype=np.complex128)


@dataclass(frozen=True, slots=True)
class QDMasterResult:
    """L2 主方程式結果 / L2 master-equation result.

    Attributes:
        emission_probability: N = ∫γρ_ee dt（可大於 1，因為再激發）/ may exceed 1 by re-excitation.
        g2: 脈衝 g2(0) / pulsed g2(0).
        indistinguishability: 波包不可區分性 M / wavepacket indistinguishability M.
        n_steps: 時間步數 / number of time steps.
        times_s: 時間網格（``return_states`` 時）/ time grid when ``return_states``.
        states: ρ(t)，形狀 (n+1, 2, 2)（``return_states`` 時）/ density matrices on the grid.
    """

    emission_probability: float
    g2: float
    indistinguishability: float
    n_steps: int
    times_s: NDArray[np.float64] | None = None
    states: NDArray[np.complex128] | None = None


def _liouvillian(h: NDArray[np.complex128], ops: list[NDArray[np.complex128]]) -> NDArray[np.complex128]:
    """列優先向量化：vec(AρB) = (A ⊗ Bᵀ) vec(ρ) / row-major vectorization."""
    out = -1j * (np.kron(h, _I2) - np.kron(_I2, h.T))
    for c in ops:
        cdc = c.conj().T @ c
        out += np.kron(c, c.conj()) - 0.5 * np.kron(cdc, _I2) - 0.5 * np.kron(_I2, cdc.T)
    return out


def _time_grid(sigma_omega: float, tau_rad: float, n_fine: int, n_coarse: int) -> NDArray[np.float64]:
    """脈衝 ±5σ 細網格 + 之後 12 τ_rad 的粗網格 / fine grid over the pulse plus a coarse tail."""
    t0 = -5.0 * sigma_omega
    t1 = 5.0 * sigma_omega
    fine = np.linspace(t0, t1, n_fine + 1)
    t_end = t1 + 12.0 * tau_rad
    coarse = np.linspace(t1, t_end, n_coarse + 1)[1:]
    return np.concatenate([fine, coarse])


def solve_pulsed_two_level(
    radiative_lifetime_s: float,
    pure_dephasing_rate: float,
    pulse_area: float,
    pulse_fwhm_s: float,
    *,
    n_fine: int = 400,
    n_coarse: int = 600,
    return_states: bool = False,
) -> QDMasterResult:
    """解共振高斯脈衝激發的二能階主方程式 / solve the resonantly pulsed two-level master equation.

    Args:
        radiative_lifetime_s: τ_rad = 1/γ.
        pure_dephasing_rate: γ*（1/s）/ pure dephasing rate.
        pulse_area: 脈衝面積 A（rad；π = 反轉）/ pulse area (π inverts).
        pulse_fwhm_s: 強度 FWHM；場振幅 Ω(t) ∝ √I(t) 的 σ 為強度 σ 的 √2 倍 / intensity FWHM.
        n_fine: 脈衝內步數 / steps across the pulse.
        n_coarse: 脈衝後步數 / steps after the pulse.
        return_states: 一併回傳 ρ(t) / also return ρ(t).
    """
    gamma = 1.0 / radiative_lifetime_s
    sigma_i = pulse_fwhm_s * _FWHM_TO_SIGMA
    sigma_o = math.sqrt(2.0) * sigma_i
    t = _time_grid(sigma_o, radiative_lifetime_s, n_fine, n_coarse)
    dt = np.diff(t)
    ops = [math.sqrt(gamma) * _SM]
    if pure_dephasing_rate > 0:
        ops.append(math.sqrt(2.0 * pure_dephasing_rate) * _PE)
    l_free = _liouvillian(np.zeros((2, 2), dtype=np.complex128), ops)
    norm = pulse_area / (math.sqrt(2.0 * math.pi) * sigma_o)
    n = len(dt)
    props = np.empty((n, 4, 4), dtype=np.complex128)
    cache: dict[float, NDArray[np.complex128]] = {}
    for j in range(n):
        tm = 0.5 * (t[j] + t[j + 1])
        omega = norm * math.exp(-0.5 * (tm / sigma_o) ** 2)
        if omega < 1e-9 * gamma:
            key = float(dt[j])
            if key not in cache:
                cache[key] = expm(l_free * dt[j])
            props[j] = cache[key]
        else:
            props[j] = expm(_liouvillian(0.5 * omega * _SX, ops) * dt[j])

    # ρ(t) 在網格上 / ρ(t) on the grid
    rho = np.empty((n + 1, 4), dtype=np.complex128)
    rho[0] = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.complex128)  # |g⟩⟨g|
    for j in range(n):
        rho[j + 1] = (props[j] * rho[j][None, :]).sum(axis=1)
    pop_e = rho[:, 3].real
    w = np.zeros(n + 1)
    w[:-1] += 0.5 * dt
    w[1:] += 0.5 * dt
    n_emit = float(gamma * np.dot(w, pop_e))

    # 量子迴歸：所有起點同時傳播 / quantum regression, every start time at once
    sm_l = np.kron(_SM, _I2)  # σ⁻ρ
    sp_r = np.kron(_I2, _SP.T)  # ρσ⁺
    x1 = (sm_l @ rho.T).astype(np.complex128)  # σ⁻ρ(t_k)，欄 = k / columns = start times
    x2 = (sp_r @ sm_l @ rho.T).astype(np.complex128)  # σ⁻ρ(t_k)σ⁺
    f1_prev = np.abs(x1[1]) ** 2  # Tr[σ⁺ X] = X_ge（列優先 / row-major）
    f2_prev = x2[3].real
    a1 = np.zeros(n + 1)
    a2 = np.zeros(n + 1)
    for j in range(n):
        # 4×4 乘 4×k：以廣播實作，避免多執行緒 BLAS 在小矩陣上的開銷
        # 4×4 times 4×k by broadcasting, avoiding threaded-BLAS overhead on tiny matrices
        pj = props[j][:, :, None]
        x1[:, : j + 1] = (pj * x1[None, :, : j + 1]).sum(axis=1)
        x2[:, : j + 1] = (pj * x2[None, :, : j + 1]).sum(axis=1)
        f1 = np.abs(x1[1, : j + 1]) ** 2  # Tr[σ⁺ X] = X_ge
        f2 = x2[3, : j + 1].real  # Tr[|e⟩⟨e| X] = X_ee
        a1[: j + 1] += 0.5 * (f1_prev[: j + 1] + f1) * dt[j]
        a2[: j + 1] += 0.5 * (f2_prev[: j + 1] + f2) * dt[j]
        f1_prev[: j + 1] = f1
        f2_prev[: j + 1] = f2
    i1 = float(np.dot(w, a1))
    i2 = float(np.dot(w, a2))
    g2 = 2.0 * gamma * gamma * i2 / (n_emit * n_emit)
    m = 2.0 * gamma * gamma * i1 / (n_emit * n_emit)
    if return_states:
        return QDMasterResult(n_emit, g2, m, n, t, rho.reshape(n + 1, 2, 2))
    return QDMasterResult(n_emit, g2, m, n)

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
傳播子只需算一次。雙激子（雙光子共振激發的三能階 G–X–XX）見 :func:`solve_two_photon_biexciton`。

Two-time correlations follow the quantum regression theorem: σ⁻ρ(t) (or σ⁻ρ(t)σ⁺) is propagated
forward from every start time t with the same time-dependent Liouvillian. The grid is fine around
the pulse; afterwards the Liouvillian is constant and one propagator suffices. The biexciton (the
three-level G–X–XX ladder under two-photon resonant excitation) is :func:`solve_two_photon_biexciton`.

實作只用 NumPy 與 scipy.linalg.expm（4×4），可直接移植到 C++ / Mojo。
Only NumPy and a 4×4 matrix exponential: straightforward to port to C++ / Mojo.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm

__all__ = [
    "QDMasterResult",
    "first_rabi_peak",
    "solve_cavity_filtered_pulse",
    "solve_cross_polarized_v",
    "solve_pulsed_two_level",
    "solve_two_photon_biexciton",
]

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


# ------------------------------------------------------------------------------------------------
# 多能階與腔：一般化的脈衝主方程式（L2 激發方案）/ multilevel and cavity: generalized pulsed master
# equations for the L2 excitation schemes
# ------------------------------------------------------------------------------------------------


def _cexpm(x: NDArray[Any]) -> NDArray[np.complex128]:
    """複數矩陣指數（scipy 的型別存根只宣告實數）/ complex matrix exponential (scipy stubs are real)."""
    return np.asarray(expm(cast(Any, x)), dtype=np.complex128)


def _liouvillian_n(h: NDArray[Any], ops: Sequence[NDArray[Any]]) -> NDArray[np.complex128]:
    """任意維度的 Liouvillian（列優先向量化）/ Liouvillian of any dimension (row-major vec)."""
    eye = np.eye(h.shape[0], dtype=np.complex128)
    out: np.ndarray = -1j * (np.kron(h, eye) - np.kron(eye, h.T))
    for c in ops:
        cdc = c.conj().T @ c
        out += np.kron(c, c.conj()) - 0.5 * np.kron(cdc, eye) - 0.5 * np.kron(eye, cdc.T)
    return out


def _correlate(
    props: list[NDArray[np.complex128]],
    rho0: NDArray[np.complex128],
    det: NDArray[Any],
    t: NDArray[np.float64],
) -> tuple[float, float, float, NDArray[np.complex128]]:
    """沿網格傳播 ρ，並以量子迴歸計算偵測通道 ``det``（含速率的跳躍算符）的 N、g2、M。
    Propagate ρ on the grid and compute N, g2 and M of the detection channel ``det`` (a jump operator
    including its rate) by the quantum regression theorem."""
    d = rho0.shape[0]
    dt = np.diff(t)
    n = len(dt)
    rho = np.empty((n + 1, d * d), dtype=np.complex128)
    rho[0] = rho0.ravel()
    for j in range(n):
        rho[j + 1] = props[j] @ rho[j]
    w = np.zeros(n + 1)
    w[:-1] += 0.5 * dt
    w[1:] += 0.5 * dt
    eye = np.eye(d, dtype=np.complex128)
    dd = det.conj().T @ det
    tr_dd = dd.T.ravel()  # Tr[A X] = Σ A_ji X_ij
    tr_ad = det.conj().T.T.ravel()
    n_det = float(np.real(w @ (rho @ tr_dd)))
    x1 = np.kron(det, eye) @ rho.T  # det ρ(t_k)，欄 = 起點 / columns = start times
    x2 = np.kron(eye, det.conj()) @ x1  # det ρ det†
    f1p = np.abs(tr_ad @ x1) ** 2
    f2p = (tr_dd @ x2).real
    a1 = np.zeros(n + 1)
    a2 = np.zeros(n + 1)
    for j in range(n):
        k = j + 1
        x1[:, :k] = props[j] @ x1[:, :k]
        x2[:, :k] = props[j] @ x2[:, :k]
        f1 = np.abs(tr_ad @ x1[:, :k]) ** 2
        f2 = (tr_dd @ x2[:, :k]).real
        a1[:k] += 0.5 * (f1p[:k] + f1) * dt[j]
        a2[:k] += 0.5 * (f2p[:k] + f2) * dt[j]
        f1p[:k] = f1
        f2p[:k] = f2
    if n_det <= 0.0:
        return 0.0, 0.0, 1.0, rho
    g2 = 2.0 * float(w @ a2) / (n_det * n_det)
    m = 2.0 * float(w @ a1) / (n_det * n_det)
    return n_det, g2, m, rho


def _gaussian_field(t: NDArray[np.float64], pulse_area: float, pulse_fwhm_s: float) -> NDArray[np.float64]:
    """面積為 A 的高斯場包絡 Ω(t)（強度 FWHM = t_p）/ Gaussian field envelope with area A."""
    sigma_o = math.sqrt(2.0) * pulse_fwhm_s * _FWHM_TO_SIGMA
    return pulse_area / (math.sqrt(2.0 * math.pi) * sigma_o) * np.exp(-0.5 * (t / sigma_o) ** 2)


def solve_cavity_filtered_pulse(
    *,
    coupling_g: float,
    cavity_kappa: float,
    nonresonant_gamma: float,
    laser_detuning: float,
    filter_detuning: float,
    filter_kappa: float,
    pulse_area: float,
    pulse_fwhm_s: float,
    eid_coefficient_s_per_k: float = 0.0,
    temperature_k: float = 0.0,
    pure_dephasing_rate: float = 0.0,
    n_photons: int = 2,
    n_fine: int = 600,
    n_coarse: int = 300,
    correlations: bool = True,
) -> QDMasterResult:
    """腔中二能階系統被「經偏振正交腔模濾波的失諧脈衝」激發（Tomm et al. 2021 Suppl. VIII）。
    A two-level system in a cavity driven by a detuned pulse filtered through the orthogonally
    polarized cavity mode (Tomm et al. 2021, Supplementary Sec. VIII).

    ::

        H = Δ_L-frame: (Ω(t)/2) σ⁺ + h.c. + g (a† σ⁻ + a σ⁺)      （QD 與收集腔模共振 / QD on resonance
                                                                   with the collection mode）
        Ω(t) = (κ_f/2) ∫ e^{−(κ_f/2 + iΔ_f)s} E(t − s) ds,   E(t) = 高斯場 e^{−iΔ_L t}
        L = √κ a,  √γ σ⁻,  √(2γ*) σ⁺σ⁻,  √(A T / 2) |Ω(t)| σ_z   （激發誘導的聲子去相位 / EID）

    ``pulse_area`` 是抵達量子點的濾波後驅動面積 ∫|Ω(t)| dt（失諧驅動不是 π 脈衝，論文以最大訊號
    定義工作點，見 :func:`first_rabi_peak`）。偵測通道為腔輸出 √κ a；
    ``emission_probability`` 為所有通道（腔 + 非共振）的總發射 = 激發機率。
    ``pulse_area`` is the area ∫|Ω(t)| dt of the filtered drive at the dot (a detuned drive has no
    π pulse; the paper sets the working point at maximum signal, see :func:`first_rabi_peak`). The detection
    channel is the cavity output √κ a; ``emission_probability`` is the total emission over all
    channels (cavity plus non-resonant), i.e. the excitation probability.

    Args:
        coupling_g / cavity_kappa / nonresonant_gamma: g、κ、γ（rad/s；κ 為能量衰減率 / energy decay).
        laser_detuning: Δ_L = ω_L − ω_QD（rad/s）.
        filter_detuning: 濾波腔模相對 QD 的失諧（rad/s）/ detuning of the filtering mode.
        filter_kappa: 濾波腔模的 κ（rad/s）/ κ of the filtering mode.
        eid_coefficient_s_per_k: A（s/K）.
        n_photons: 腔的最大光子數（截斷）/ cavity Fock truncation.
        correlations: 為假時只算發射機率（g2 = 0、M = 1；供 Rabi 峰搜尋）/ when false compute only
            the emission (g2 = 0, M = 1; for the Rabi-peak search).
    """
    nc = n_photons + 1
    d = 2 * nc
    sm2 = np.array([[0.0, 1.0], [0.0, 0.0]], dtype=np.complex128)
    a_c = np.diag(np.sqrt(np.arange(1, nc)), 1).astype(np.complex128)
    i2 = np.eye(2, dtype=np.complex128)
    ic = np.eye(nc, dtype=np.complex128)
    sm = np.kron(sm2, ic)
    a = np.kron(i2, a_c)
    sz = np.kron(np.diag([-1.0, 1.0]).astype(np.complex128), ic)
    pe = sm.conj().T @ sm
    h_jc = coupling_g * (a.conj().T @ sm + a @ sm.conj().T)
    # 濾波後的驅動：在細網格上做因果卷積 / filtered drive by causal convolution on a fine grid
    sigma_o = math.sqrt(2.0) * pulse_fwhm_s * _FWHM_TO_SIGMA
    ring = 12.0 / filter_kappa
    t0 = -6.0 * sigma_o
    t1 = 6.0 * sigma_o + ring
    h_conv = min(sigma_o / 40.0, 0.05 / max(abs(laser_detuning), abs(filter_detuning), filter_kappa, 1.0))
    tc = np.arange(t0, t1 + h_conv, h_conv)
    field = _gaussian_field(tc, pulse_area, pulse_fwhm_s) * np.exp(-1j * laser_detuning * tc)
    resp = 0.5 * filter_kappa * np.exp(-(0.5 * filter_kappa + 1j * filter_detuning) * (tc - tc[0]))
    drive = np.convolve(field, resp)[: len(tc)] * h_conv
    # 以抵達量子點的驅動面積 ∫|Ω| dt 定標（濾波衰減因失諧而異）/ scale to the drive area that reaches
    # the dot, ∫|Ω| dt (the filter attenuation depends on the detuning)
    drive *= pulse_area / max(float(np.sum(np.abs(drive)) * h_conv), 1e-300)

    tau = 1.0 / max(4.0 * coupling_g**2 / (cavity_kappa + 1e-300) + nonresonant_gamma, nonresonant_gamma)
    fine = np.linspace(t0, t1, n_fine + 1)
    coarse = np.linspace(t1, t1 + 15.0 * tau + 10.0 / cavity_kappa, n_coarse + 1)[1:]
    t = np.concatenate([fine, coarse])
    base_ops: list[NDArray[Any]] = [math.sqrt(cavity_kappa) * a, math.sqrt(nonresonant_gamma) * sm]
    if pure_dephasing_rate > 0:
        base_ops.append(math.sqrt(2.0 * pure_dephasing_rate) * pe)
    eid = eid_coefficient_s_per_k * temperature_k / 2.0
    props: list[NDArray[np.complex128]] = []
    free = _cexpm(_liouvillian_n(h_jc, base_ops) * float(coarse[1] - coarse[0])) if n_coarse > 1 else None
    for j in range(len(t) - 1):
        dt = float(t[j + 1] - t[j])
        tm = 0.5 * (t[j] + t[j + 1])
        if tm > t1 and free is not None and abs(dt - float(coarse[1] - coarse[0])) < 1e-9 * dt:
            props.append(free)
            continue
        om = complex(np.interp(tm, tc, drive.real) + 1j * np.interp(tm, tc, drive.imag)) if tm <= t1 else 0j
        h = h_jc + 0.5 * (om * sm.conj().T + np.conj(om) * sm)
        ops = list(base_ops)
        if eid > 0 and abs(om) > 0:
            ops.append(math.sqrt(eid) * abs(om) * sz)
        props.append(_cexpm(_liouvillian_n(h, ops) * dt))
    rho0 = np.zeros((d, d), dtype=np.complex128)
    rho0[0, 0] = 1.0
    w = np.zeros(len(t))
    dts = np.diff(t)
    w[:-1] += 0.5 * dts
    w[1:] += 0.5 * dts
    if correlations:
        _, g2, m, rho = _correlate(props, rho0, math.sqrt(cavity_kappa) * a, t)
    else:
        rho = np.empty((len(t), d * d), dtype=np.complex128)
        rho[0] = rho0.ravel()
        for j, pr in enumerate(props):
            rho[j + 1] = pr @ rho[j]
        g2, m = 0.0, 1.0
    rate = (cavity_kappa * (a.conj().T @ a) + nonresonant_gamma * pe).T.ravel()
    return QDMasterResult(float(np.real(w @ (rho @ rate))), g2, m, len(t) - 1)


def solve_cross_polarized_v(
    *,
    drive_lifetime_s: float,
    detect_lifetime_s: float,
    fine_structure_splitting: float,
    dipole_angle: float,
    pulse_area: float,
    pulse_fwhm_s: float,
    pure_dephasing_rate: float = 0.0,
    n_fine: int = 400,
    n_coarse: int = 500,
) -> QDMasterResult:
    """交叉偏振共振激發的中性激子 V 系統（Somaschi et al. 2016）。
    The neutral-exciton V system under cross-polarized resonant excitation (Somaschi et al. 2016).

    基底 |G⟩、|H⟩、|V⟩（腔偏振）。雷射為 V 偏振，只驅動 |G⟩ ↔ |V⟩；激子本徵偶極軸相對腔軸轉
    ``dipole_angle``，精細結構分裂 δ 使 |V⟩ 旋進為 |H⟩；兩個偏振各以腔增強速率衰減，只偵測 H。
    脈衝期間 |H⟩ 幾乎沒有布居，所以再激發造成的第二個光子多半走 V（被濾掉）——這就是交叉偏振
    激發下 g2 遠低於二能階共振結果的原因。
    Basis |G⟩, |H⟩, |V⟩ (cavity polarizations). The V-polarized laser drives only |G⟩ ↔ |V⟩; the
    exciton eigen-dipoles are rotated by ``dipole_angle`` from the cavity axes, so the fine-structure
    splitting δ precesses |V⟩ into |H⟩; each polarization decays at its cavity-enhanced rate and only
    H is detected. |H⟩ is nearly empty during the pulse, so a re-excitation photon mostly leaves in V
    (filtered out) — why g2 under cross-polarized excitation is far below the resonant two-level value.

    ``emission_probability`` 為 H 通道的光子數（論文的 p_X）/ the H-channel photon number (p_X).
    """
    g_v = 1.0 / drive_lifetime_s
    g_h = 1.0 / detect_lifetime_s
    c, s_ = math.cos(dipole_angle), math.sin(dipole_angle)
    ex = np.array([0.0, c, s_], dtype=np.complex128)
    ey = np.array([0.0, -s_, c], dtype=np.complex128)
    h_fss = 0.5 * fine_structure_splitting * (np.outer(ex, ex) - np.outer(ey, ey))

    def proj(i: int, j: int) -> NDArray[np.complex128]:
        m = np.zeros((3, 3), dtype=np.complex128)
        m[i, j] = 1.0
        return m

    drive_op = proj(2, 0) + proj(0, 2)
    ops = [math.sqrt(g_h) * proj(0, 1), math.sqrt(g_v) * proj(0, 2)]
    if pure_dephasing_rate > 0:
        ops += [math.sqrt(2.0 * pure_dephasing_rate) * proj(k, k) for k in (1, 2)]
    sigma_o = math.sqrt(2.0) * pulse_fwhm_s * _FWHM_TO_SIGMA
    tau = max(drive_lifetime_s, detect_lifetime_s)
    fine = np.linspace(-5.0 * sigma_o, 5.0 * sigma_o, n_fine + 1)
    coarse = np.linspace(5.0 * sigma_o, 5.0 * sigma_o + 12.0 * tau, n_coarse + 1)[1:]
    t = np.concatenate([fine, coarse])
    l_free = _liouvillian_n(h_fss, ops)
    props: list[NDArray[np.complex128]] = []
    cache: dict[float, NDArray[np.complex128]] = {}
    for j in range(len(t) - 1):
        dt = float(t[j + 1] - t[j])
        om = float(_gaussian_field(np.array([0.5 * (t[j] + t[j + 1])]), pulse_area, pulse_fwhm_s)[0])
        if om < 1e-9 * g_v:
            key = round(dt, 18)
            if key not in cache:
                cache[key] = _cexpm(l_free * dt)
            props.append(cache[key])
        else:
            props.append(_cexpm(_liouvillian_n(h_fss + 0.5 * om * drive_op, ops) * dt))
    rho0 = np.zeros((3, 3), dtype=np.complex128)
    rho0[0, 0] = 1.0
    n_h, g2, m, _ = _correlate(props, rho0, math.sqrt(g_h) * proj(0, 1), t)
    return QDMasterResult(n_h, g2, m, len(t) - 1)


def solve_two_photon_biexciton(
    *,
    exciton_lifetime_s: float,
    biexciton_lifetime_s: float,
    binding_energy: float,
    pulse_area: float,
    pulse_fwhm_s: float,
    pure_dephasing_rate: float = 0.0,
    n_fine: int = 400,
    n_coarse: int = 500,
) -> QDMasterResult:
    """雙光子共振激發的三能階（基態 G、激子 X、雙激子 XX）主方程式，偵測 X → G 光子。
    Three-level ladder (ground G, exciton X, biexciton XX) under two-photon resonant excitation; the
    X → G photon is detected.

    雷射頻率在 XX 能量的一半（Jayakumar et al. 2013；Schöll et al. 2019）。旋轉座標下 X 失諧
    Δ = E_b/2（``binding_energy`` 為角頻率 E_b/ħ），XX 共振：
    The laser sits at half the XX energy; in the rotating frame X is detuned by Δ = E_b/2 and XX is
    resonant::

        H(t) = Δ |X⟩⟨X| + (Ω(t)/2)(|G⟩⟨X| + |X⟩⟨XX| + h.c.)
        L = √γ_XX |X⟩⟨XX|,  √γ_X |G⟩⟨X|,  √(2γ*) |X⟩⟨X|,  √(2γ*) |XX⟩⟨XX|

    串聯衰變使 X 光子的發射時間抖動：γ* = 0、短脈衝時 M → γ_XX / (γ_XX + γ_X)（Simon & Poizat,
    PRL 94, 030502 (2005)）；g2 來自脈衝期間的再激發，遠低於共振二能階。
    The cascade jitters the X photon's emission time: with γ* = 0 and a short pulse M → γ_XX/(γ_XX +
    γ_X); g2 comes from re-excitation during the pulse and is far below the resonant two-level value.

    ``emission_probability`` 為 X 光子數 / the X-photon number.
    """
    g_x = 1.0 / exciton_lifetime_s
    g_xx = 1.0 / biexciton_lifetime_s

    def proj(i: int, j: int) -> NDArray[np.complex128]:
        m = np.zeros((3, 3), dtype=np.complex128)
        m[i, j] = 1.0
        return m

    h0 = 0.5 * binding_energy * proj(1, 1)
    drive_op = proj(0, 1) + proj(1, 0) + proj(1, 2) + proj(2, 1)
    ops = [math.sqrt(g_xx) * proj(1, 2), math.sqrt(g_x) * proj(0, 1)]
    if pure_dephasing_rate > 0:
        ops += [math.sqrt(2.0 * pure_dephasing_rate) * proj(k, k) for k in (1, 2)]
    sigma_o = math.sqrt(2.0) * pulse_fwhm_s * _FWHM_TO_SIGMA
    tau = exciton_lifetime_s + biexciton_lifetime_s
    fine = np.linspace(-5.0 * sigma_o, 5.0 * sigma_o, n_fine + 1)
    coarse = np.linspace(5.0 * sigma_o, 5.0 * sigma_o + 12.0 * tau, n_coarse + 1)[1:]
    t = np.concatenate([fine, coarse])
    l_free = _liouvillian_n(h0, ops)
    props: list[NDArray[np.complex128]] = []
    cache: dict[float, NDArray[np.complex128]] = {}
    for j in range(len(t) - 1):
        dt = float(t[j + 1] - t[j])
        om = float(_gaussian_field(np.array([0.5 * (t[j] + t[j + 1])]), pulse_area, pulse_fwhm_s)[0])
        if om < 1e-9 * g_x:
            key = round(dt, 18)
            if key not in cache:
                cache[key] = _cexpm(l_free * dt)
            props.append(cache[key])
        else:
            props.append(_cexpm(_liouvillian_n(h0 + 0.5 * om * drive_op, ops) * dt))
    rho0 = np.zeros((3, 3), dtype=np.complex128)
    rho0[0, 0] = 1.0
    n_x, g2, m, _ = _correlate(props, rho0, math.sqrt(g_x) * proj(0, 1), t)
    return QDMasterResult(n_x, g2, m, len(t) - 1)


def first_rabi_peak(emission: Callable[[float], float], lo: float = 0.2, hi: float = 2.5 * math.pi) -> float:
    """第一個 Rabi 峰的脈衝面積（論文以「最大訊號」定義 π 脈衝）/ the pulse area of the first Rabi
    maximum (the papers define the π pulse as the maximum signal)."""
    grid = np.linspace(lo, hi, 16)
    vals = [emission(float(x)) for x in grid]
    k = next((i for i in range(1, len(vals) - 1) if vals[i] >= vals[i - 1] and vals[i] >= vals[i + 1]), None)
    if k is None:
        k = int(np.argmax(vals))
    a, b = float(grid[max(k - 1, 0)]), float(grid[min(k + 1, len(grid) - 1)])
    gr = (math.sqrt(5.0) - 1.0) / 2.0
    c1, c2 = b - gr * (b - a), a + gr * (b - a)
    f1, f2 = emission(c1), emission(c2)
    for _ in range(22):  # 黃金分割搜尋 / golden-section search
        if f1 >= f2:
            b, c2, f2 = c2, c1, f1
            c1 = b - gr * (b - a)
            f1 = emission(c1)
        else:
            a, c1, f1 = c1, c2, f2
            c2 = a + gr * (b - a)
            f2 = emission(c2)
    return 0.5 * (a + b)

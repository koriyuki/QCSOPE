"""光子內部態（時間／頻率波包）與其重疊（spec §8.1、§7.10）。

Photon internal states (temporal / spectral wavepackets) and their overlaps.

::

    指數衰減（量子點）/ exponential decay (QD):
        ξ(t) = √γ e^{−γ(t − t0)/2} e^{−iω t} Θ(t − t0)
        ⟨ξ_a|ξ_b⟩ = √(γ_a γ_b) e^{(γ_a t_a + γ_b t_b)/2} e^{−(Γ/2 − iΔ) T} / (Γ/2 − iΔ)
        Γ = γ_a + γ_b,  Δ = ω_a − ω_b,  T = max(t_a, t_b)
        相同 γ、ω：|⟨ξ_a|ξ_b⟩|² = e^{−γ|t_a − t_b|}（HOM 雙邊指數 dip，寬度 τ_rad）
        相同 γ、t0：|⟨ξ_a|ξ_b⟩|² = γ² / (γ² + Δ²)

    高斯（SPDC 預告光子、轉換極限脈衝）/ Gaussian (heralded SPDC, transform-limited pulses):
        ξ(t) ∝ exp(−(t − t0)²/(4σ_t²)) e^{−iω t}
        ⟨ξ_a|ξ_b⟩ = √(2σ_aσ_b/(σ_a² + σ_b²)) · exp(−(t_a − t_b)²/(4(σ_a² + σ_b²))
                    − (Δ²σ_a²σ_b²)/(σ_a² + σ_b²)) · e^{iφ}

偏振等其他內部自由度以 ``polarization``（Jones 向量）相乘 / other internal DOFs multiply in.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

__all__ = ["ExponentialWavepacket", "GaussianWavepacket", "Wavepacket", "gram_matrix"]


@dataclass(frozen=True, slots=True)
class ExponentialWavepacket:
    """單邊指數衰減波包 / one-sided exponential wavepacket.

    Attributes:
        gamma: 衰減率 γ = 1/τ_rad（1/s）/ decay rate.
        t0_s: 發射起點 / emission onset.
        omega: 中心角頻率偏移（rad/s）/ centre angular-frequency offset.
        polarization: Jones 向量（內部自由度）/ Jones vector.
    """

    gamma: float
    t0_s: float = 0.0
    omega: float = 0.0
    polarization: tuple[complex, complex] = (1.0 + 0j, 0j)


@dataclass(frozen=True, slots=True)
class GaussianWavepacket:
    """高斯時間波包（強度 σ_t）/ Gaussian temporal wavepacket.

    Attributes:
        sigma_t_s: 強度的時間 σ / temporal σ of the intensity.
        t0_s: 中心時間 / centre time.
        omega: 中心角頻率偏移 / centre angular-frequency offset.
        polarization: Jones 向量 / Jones vector.
    """

    sigma_t_s: float
    t0_s: float = 0.0
    omega: float = 0.0
    polarization: tuple[complex, complex] = field(default=(1.0 + 0j, 0j))


Wavepacket = ExponentialWavepacket | GaussianWavepacket


def _pol(a: Wavepacket, b: Wavepacket) -> complex:
    pa = np.asarray(a.polarization, dtype=complex)
    pb = np.asarray(b.polarization, dtype=complex)
    pa = pa / np.linalg.norm(pa)
    pb = pb / np.linalg.norm(pb)
    return complex(np.vdot(pa, pb))


def _exp_overlap(a: ExponentialWavepacket, b: ExponentialWavepacket) -> complex:
    big = 0.5 * (a.gamma + b.gamma)
    delta = a.omega - b.omega
    t = max(a.t0_s, b.t0_s)
    z = big - 1j * delta
    log_mag = 0.5 * (a.gamma * (a.t0_s - t) + b.gamma * (b.t0_s - t))
    return complex(math.sqrt(a.gamma * b.gamma) * math.exp(log_mag) * cmath.exp(1j * delta * t) / z)


def _gauss_overlap(a: GaussianWavepacket, b: GaussianWavepacket) -> complex:
    sa2, sb2 = a.sigma_t_s**2, b.sigma_t_s**2
    s = sa2 + sb2
    delta = a.omega - b.omega
    dt = a.t0_s - b.t0_s
    mag = math.sqrt(2.0 * a.sigma_t_s * b.sigma_t_s / s) * math.exp(
        -dt * dt / (4.0 * s) - delta * delta * sa2 * sb2 / s
    )
    # 相位：中心時間的加權平均 × 頻差 / phase from the weighted centre time
    t_c = (a.t0_s * sb2 + b.t0_s * sa2) / s
    return complex(mag * cmath.exp(1j * delta * t_c))


def overlap(a: Wavepacket, b: Wavepacket) -> complex:
    """⟨ξ_a|ξ_b⟩（含偏振）/ overlap including polarization."""
    pol = _pol(a, b)
    if isinstance(a, ExponentialWavepacket) and isinstance(b, ExponentialWavepacket):
        return pol * _exp_overlap(a, b)
    if isinstance(a, GaussianWavepacket) and isinstance(b, GaussianWavepacket):
        return pol * _gauss_overlap(a, b)
    if isinstance(a, ExponentialWavepacket) and isinstance(b, GaussianWavepacket):
        return pol * _mixed_overlap(a, b)
    if isinstance(a, GaussianWavepacket) and isinstance(b, ExponentialWavepacket):
        return pol * _mixed_overlap(b, a).conjugate()
    raise TypeError("unknown wavepacket kind / 未知的波包種類")


def _mixed_overlap(e: ExponentialWavepacket, g: GaussianWavepacket) -> complex:
    """⟨ξ_exp|ξ_gauss⟩ 數值積分（振盪權重求積）/ numerical exponential–Gaussian overlap.

    ∫_{t0e}^∞ √γ e^{-γ(t-t0e)/2} (2πσ²)^{-1/4} e^{-(t-t0g)²/(4σ²)} e^{i(ω_e-ω_g)t} dt；
    以 QUADPACK 的 cos/sin 權重處理頻差振盪 / QUADPACK cos/sin weights handle the beat.
    """
    from scipy.integrate import quad

    sig = g.sigma_t_s
    norm = math.sqrt(e.gamma) * (2.0 * math.pi * sig * sig) ** -0.25
    delta = e.omega - g.omega
    lo = max(e.t0_s, g.t0_s - 12.0 * sig)
    hi = max(lo, g.t0_s + 12.0 * sig)
    if hi <= lo:
        return 0j
    # 以 σ 為單位的無因次時間，避免極小步長 / dimensionless time in units of σ

    def env(x: float) -> float:
        t = lo + x * sig
        return float(norm * sig) * math.exp(
            -0.5 * e.gamma * (t - e.t0_s) - (t - g.t0_s) ** 2 / (4.0 * sig * sig)
        )

    span = (hi - lo) / sig
    w = delta * sig
    re = (
        quad(env, 0.0, span, weight="cos", wvar=w, limit=400)[0]
        if w != 0.0
        else quad(env, 0.0, span, limit=400)[0]
    )
    im = quad(env, 0.0, span, weight="sin", wvar=w, limit=400)[0] if w != 0.0 else 0.0
    return complex(re, im) * cmath.exp(1j * delta * lo)


def gram_matrix(packets: Sequence[Wavepacket]) -> NDArray[np.complex128]:
    """G_ij = ⟨ξ_i|ξ_j⟩ / Gram matrix of the wavepackets."""
    n = len(packets)
    g = np.empty((n, n), dtype=np.complex128)
    for i in range(n):
        g[i, i] = 1.0
        for j in range(i + 1, n):
            g[i, j] = overlap(packets[i], packets[j])
            g[j, i] = g[i, j].conjugate()
    return g

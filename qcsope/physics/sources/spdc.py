"""SPDC 光子對源 L0/L1/L2（spec §7.11）/ SPDC pair source, L0/L1/L2.

L1：單一 Schmidt 模式的雙模壓縮真空，對數為熱分布 / single-Schmidt-mode two-mode squeezed vacuum::

    μ = κ · P_pump              （κ = pair_generation_efficiency，每瓦每脈衝平均對數 / pairs per pulse per W）
    p(n) = μ^n / (1 + μ)^{n+1}

L2：聯合頻譜振幅（JSA）與 Schmidt 分解 / joint spectral amplitude and Schmidt decomposition::

    f(Ω_s, Ω_i) = α(Ω_s + Ω_i) · φ(Ω_s, Ω_i) · F(Ω_s) F(Ω_i)
    α           = exp(−(Ω_s + Ω_i)² / 4σ_p²)                       （高斯泵浦包絡 / Gaussian pump）
    φ           = sinc(Δk L / 2)（或高斯 apodization exp(−0.193 (Δk L/2)²)）
    Δk          ≈ (k'_p − k'_s) Ω_s + (k'_p − k'_i) Ω_i            （一階色散；QPM 在中心頻率成立）
    f = Σ_k √λ_k u_k(Ω_s) v_k(Ω_i)       （離散網格上的 SVD / SVD on a grid）
    P = Σ λ_k²,  K = 1/P
    每個 Schmidt 模式：sinh² r_k = μ_k，r_k = B √λ_k，Σ μ_k = μ；p_k(n) = (1 − x_k) x_k^n，x_k = tanh² r_k
    總對數分布 = 各模式分布的摺積 / total pair distribution = convolution over modes

k' = n_g / c 由材料 Sellmeier 資料計算（KTP：type-II 泵浦/信號沿 y、閒置沿 z；type-0 全沿 z）。
k' = n_g / c from the material Sellmeier data. Heralded g2 conditions the signal photon number on a
threshold click of the idler (spec §7.12 POVM)::

    P_h(n) ∝ p(n) [1 − (1 − p_d)(1 − η_h)^n],   g2_h = Σ n(n−1) P_h / (Σ n P_h)²
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import brentq

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ParamMap, PhysicalComponent, SourceEmission
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import get_material

__all__ = [
    "DEFAULT_PAIR_EFFICIENCY",
    "JointSpectrum",
    "SPDCSource",
    "heralded_g2",
    "joint_spectral_amplitude",
    "multimode_pair_distribution",
    "thermal_distribution",
]

C0 = 299_792_458.0
DEFAULT_PAIR_EFFICIENCY = 1.0  # 每瓦每脈衝 1 對（10 mW → μ = 0.01）[verify]
_SINC_GAUSS = 0.193  # 高斯 apodization 與 sinc 主峰同寬 / Gaussian matched to the sinc main lobe

# 晶體 → (材料, {phase_matching: (pump, signal, idler) 軸}) / crystal → material and axes
_CRYSTALS: dict[str, tuple[str, dict[str, tuple[str, str, str]]]] = {
    "ppktp": ("KTP", {"type_ii": ("y", "y", "z"), "type_0": ("z", "z", "z"), "type_i": ("z", "y", "y")}),
    "ppln": ("LiNbO3", {"type_0": ("e", "e", "e"), "type_i": ("e", "o", "o"), "type_ii": ("e", "e", "o")}),
}


def thermal_distribution(mu: float, n_max: int) -> tuple[list[float], float]:
    """熱分布 p(0..n_max) 與截斷權重 / thermal distribution and truncated weight."""
    probs = [mu**n / (1.0 + mu) ** (n + 1) for n in range(n_max + 1)]
    return probs, max(1.0 - sum(probs), 0.0)


@dataclass(frozen=True, slots=True)
class JointSpectrum:
    """離散化的 JSA 與 Schmidt 分解 / discretized JSA and its Schmidt decomposition.

    Attributes:
        omega_s: 信號頻率偏移網格（rad/s）/ signal detuning grid.
        omega_i: 閒置頻率偏移網格（rad/s）/ idler detuning grid.
        jsa: f(Ω_s, Ω_i)，Σ|f|² ΔΩ_s ΔΩ_i = 1 / normalized JSA.
        schmidt: λ_k（遞減，總和 1）/ Schmidt coefficients (descending, sum 1).
    """

    omega_s: NDArray[np.float64]
    omega_i: NDArray[np.float64]
    jsa: NDArray[np.complex128]
    schmidt: NDArray[np.float64]

    @property
    def purity(self) -> float:
        """P = Σ λ_k²."""
        return float(np.sum(self.schmidt**2))

    @property
    def schmidt_number(self) -> float:
        """K = 1/P ≥ 1."""
        return 1.0 / self.purity


def _grid_jsa(
    ws: NDArray[np.float64],
    wi: NDArray[np.float64],
    sigma_p: float,
    length: float,
    dk_s: float,
    dk_i: float,
    apodization: str,
    sigma_f: float | None,
) -> NDArray[np.complex128]:
    s, i = np.meshgrid(ws, wi, indexing="ij")
    pump = np.exp(-((s + i) ** 2) / (4.0 * sigma_p * sigma_p))
    x = 0.5 * length * (dk_s * s + dk_i * i)
    pm: NDArray[np.complex128]
    if apodization == "gaussian":
        pm = np.exp(-_SINC_GAUSS * x * x).astype(np.complex128)
    else:
        pm = (np.sinc(x / math.pi) * np.exp(1j * x)).astype(np.complex128)
    f = pump * pm
    if sigma_f is not None:
        f = f * np.exp(-(s * s + i * i) / (4.0 * sigma_f * sigma_f))
    return np.asarray(f, dtype=np.complex128)


def joint_spectral_amplitude(
    pump_sigma: float,
    crystal_length: float,
    dk_signal: float,
    dk_idler: float,
    *,
    apodization: str = "none",
    filter_sigma: float | None = None,
    n_grid: int = 160,
) -> JointSpectrum:
    """建立 JSA 並做 Schmidt 分解 / build the JSA and its Schmidt decomposition.

    Args:
        pump_sigma: 泵浦強度頻譜的 σ（rad/s）/ pump intensity-spectrum σ.
        crystal_length: L（m）.
        dk_signal: k'_p − k'_s（s/m）.
        dk_idler: k'_p − k'_i（s/m）.
        apodization: ``none``（sinc）或 ``gaussian`` / sinc or Gaussian phase matching.
        filter_sigma: 每臂高斯濾波器強度 σ（rad/s）/ per-arm Gaussian filter σ.
        n_grid: 每軸點數 / grid points per axis.
    """
    widths = [pump_sigma]
    for dk in (dk_signal, dk_idler):
        if dk != 0.0:
            widths.append(2.0 * math.pi / (crystal_length * abs(dk)))
    if filter_sigma is not None:
        widths.append(filter_sigma)
    span = 8.0 * max(widths)
    n_odd = n_grid | 1  # 奇數點，含 Ω = 0 / odd so that Ω = 0 is on the grid
    # 反覆收縮到 |f| > 1e-4 max 的範圍 / shrink repeatedly to the support
    for _ in range(12):
        ws = np.linspace(-span, span, n_odd)
        f = _grid_jsa(ws, ws, pump_sigma, crystal_length, dk_signal, dk_idler, apodization, filter_sigma)
        mag = np.abs(f)
        rows = np.any(mag > 1e-4 * mag.max(), axis=1)
        step = ws[1] - ws[0]
        lim = float(np.max(np.abs(ws[rows]))) + step
        new_span = 1.15 * lim
        if new_span >= 0.9 * span:
            break
        span = new_span
    d = ws[1] - ws[0]
    f = f / math.sqrt(float(np.sum(np.abs(f) ** 2)) * d * d)
    sv = np.linalg.svd(f * d, compute_uv=False)
    lam = sv**2
    lam = lam / lam.sum()
    return JointSpectrum(ws, ws.copy(), f, np.asarray(lam, dtype=float))


def multimode_pair_distribution(
    mean_pairs: float, schmidt: NDArray[np.float64], n_max: int, *, max_modes: int = 64
) -> tuple[list[float], float]:
    """多 Schmidt 模式的總對數分布 p(0..n_max) 與截斷權重 / total pair distribution over modes.

    sinh² r_k = μ_k，r_k = B √λ_k，B 由 Σ sinh²(B√λ_k) = μ 求得 / B from the total mean.
    """
    lam = np.asarray(schmidt, dtype=float)[:max_modes]
    lam = lam[lam > 1e-12]
    if mean_pairs <= 0.0:
        return [1.0] + [0.0] * n_max, 0.0

    def total(b: float) -> float:
        return float(np.sum(np.sinh(b * np.sqrt(lam)) ** 2)) - mean_pairs

    hi = 1.0
    while total(hi) < 0:
        hi *= 2.0
    b = brentq(total, 0.0, hi, xtol=1e-15, rtol=1e-14)
    x = np.tanh(b * np.sqrt(lam)) ** 2
    dist = np.zeros(n_max + 1)
    dist[0] = 1.0
    for xk in x:
        pk = (1.0 - xk) * xk ** np.arange(n_max + 1)
        dist = np.convolve(dist, pk)[: n_max + 1]
    probs = [float(v) for v in dist]
    return probs, max(1.0 - sum(probs), 0.0)


def heralded_g2(pair_probs: list[float], herald_efficiency: float, dark_probability: float = 0.0) -> float:
    """以閒置光子門檻點擊為條件的信號 g2(0) / signal g2(0) conditioned on an idler click."""
    n = np.arange(len(pair_probs), dtype=float)
    p = np.asarray(pair_probs, dtype=float)
    click = 1.0 - (1.0 - dark_probability) * (1.0 - herald_efficiency) ** n
    ph = p * click
    m1 = float(np.sum(n * ph))
    m2 = float(np.sum(n * (n - 1.0) * ph))
    total = float(np.sum(ph))
    if m1 <= 0.0:
        return 0.0
    return m2 * total / (m1 * m1)


@lru_cache(maxsize=64)
def _spectrum(
    crystal: str, phase_matching: str, lam_p: float, length: float, sigma_p: float, apod: str, sigma_f: float
) -> JointSpectrum:
    if crystal not in _CRYSTALS:
        raise PhysicsError(
            "PHYS-E002",
            f"L2 SPDC 沒有晶體 '{crystal}' 的色散資料（可用：{sorted(_CRYSTALS)}）",
            f"L2 SPDC has no dispersion data for crystal '{crystal}' (available: {sorted(_CRYSTALS)})",
        )
    mat_name, axes = _CRYSTALS[crystal]
    ax_p, ax_s, ax_i = axes.get(phase_matching, axes["type_ii"])
    mat = get_material(mat_name)
    lam_s = 2.0 * lam_p
    kp = mat.group_index(lam_p, axis=ax_p) / C0
    ks = mat.group_index(lam_s, axis=ax_s) / C0
    ki = mat.group_index(lam_s, axis=ax_i) / C0
    return joint_spectral_amplitude(
        sigma_p, length, kp - ks, kp - ki, apodization=apod, filter_sigma=sigma_f if sigma_f > 0 else None
    )


def _fwhm_hz_to_sigma(fwhm_hz: float) -> float:
    """強度 FWHM（Hz）→ 強度 σ（rad/s）/ intensity FWHM to intensity σ."""
    return 2.0 * math.pi * fwhm_hz / (2.0 * math.sqrt(2.0 * math.log(2.0)))


class SPDCSource(PhysicalComponent):
    """SPDC 光子對源 / SPDC pair source."""

    type_name: ClassVar[str] = "spdc_source"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("source_inefficiency", "multiphoton_emission"),
        "L2": ("source_inefficiency", "multiphoton_emission"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("每脈衝一對",), assumptions_en=("one pair per pulse",)),
        "L1": ValidityDomain(
            ranges={"pump_power": (0.0, 0.5)},
            assumptions_zh=("泵浦不耗盡", "單一 Schmidt 模式熱統計"),
            assumptions_en=("undepleted pump", "single-Schmidt-mode thermal statistics"),
            references=("Graffitti2018",),
        ),
        "L2": ValidityDomain(
            ranges={"pump_power": (0.0, 0.5)},
            assumptions_zh=("泵浦不耗盡", "一階色散的相位匹配", "高斯泵浦與濾波器", "無時間排序效應"),
            assumptions_en=(
                "undepleted pump",
                "first-order dispersion in the phase matching",
                "Gaussian pump and filters",
                "no time-ordering effects",
            ),
            references=("Graffitti2018", "Christ2011"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("photon_bandwidth",)
    n_max: ClassVar[int] = 3

    def mean_pairs(self, params: ParamMap) -> float:
        """每脈衝平均對數 μ / mean pairs per pulse."""
        kappa = self._opt(params, "pair_generation_efficiency")
        kappa = DEFAULT_PAIR_EFFICIENCY if kappa is None else kappa
        return kappa * (self._opt(params, "pump_power") or 0.0)

    def spectrum(self, params: ParamMap) -> JointSpectrum:
        """L2 JSA 與 Schmidt 分解 / the L2 JSA and Schmidt decomposition."""
        bw = self._opt(params, "pump_bandwidth") or 0.44 / 2e-12  # 2 ps 轉換極限 / transform-limited
        fb = self._opt(params, "filter_bandwidth")
        return _spectrum(
            self.settings.get("crystal", "ppktp"),
            self.settings.get("phase_matching", "type_ii"),
            self._get(params, "pump_wavelength"),
            self._get(params, "crystal_length"),
            _fwhm_hz_to_sigma(bw),
            self.settings.get("apodization", "none"),
            _fwhm_hz_to_sigma(fb) if fb else 0.0,
        )

    def pair_distribution(self, params: ParamMap) -> tuple[list[float], float, float]:
        """(p(n), 截斷, 純度) / pair distribution, truncation and heralded purity."""
        mu = self.mean_pairs(params)
        if self.fidelity == "L2":
            js = self.spectrum(params)
            probs, trunc = multimode_pair_distribution(mu, js.schmidt, self.n_max)
            return probs, trunc, js.purity
        probs, trunc = thermal_distribution(mu, self.n_max)
        return probs, trunc, 1.0

    def heralded_g2(self, params: ParamMap, herald_efficiency: float, dark_probability: float = 0.0) -> float:
        """預告信號光子的 g2(0) / heralded signal g2(0)."""
        mu = self.mean_pairs(params)
        n_max = 8
        if self.fidelity == "L2":
            probs, _ = multimode_pair_distribution(mu, self.spectrum(params).schmidt, n_max)
        else:
            probs, _ = thermal_distribution(mu, n_max)
        return heralded_g2(probs, herald_efficiency, dark_probability)

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> SourceEmission:
        lam_p = self._get(params, "pump_wavelength")
        lam = 2.0 * lam_p
        pol_s = self.settings.get("signal_polarization", "H")
        pol_i = "V" if pol_s == "H" else "H"
        pols = {"signal": pol_s, "idler": pol_i}
        if self.fidelity == "L0":
            return SourceEmission(
                ("signal", "idler"),
                {(1, 1): 1.0},
                pols,
                lam,
                0.0,
                self.id,
                self.fidelity,
                (),
                internal={"purity": 1.0, **self._bandwidth(params)},
            )
        probs, trunc, purity = self.pair_distribution(params)
        dist: dict[tuple[int, ...], float] = {(n, n): p for n, p in enumerate(probs)}
        return SourceEmission(
            ("signal", "idler"),
            dist,
            pols,
            lam,
            0.0,
            self.id,
            self.fidelity,
            self.effects_included(),
            trunc,
            internal={"purity": purity, "schmidt_number": 1.0 / purity, **self._bandwidth(params)},
        )

    def _bandwidth(self, params: ParamMap) -> dict[str, float]:
        """信號光子頻譜的強度 FWHM（Hz）：濾波頻寬，沒有濾波時為泵浦頻寬 / signal intensity FWHM:
        the filter bandwidth, else the pump bandwidth (T0 spectral grid, spec §8.1)."""
        fb = self._opt(params, "filter_bandwidth")
        bw = fb if fb else (self._opt(params, "pump_bandwidth") or 0.44 / 2e-12)
        return {"bandwidth_hz": float(bw)}

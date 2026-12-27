"""SPDC 光子對源 L0/L1/L2（spec §7.11）/ SPDC pair source, L0/L1/L2.

L1：單一 Schmidt 模式的雙模壓縮真空，對數為熱分布 / single-Schmidt-mode two-mode squeezed vacuum::

    μ = κ · P_pump              （κ = pair_generation_efficiency，每瓦每脈衝平均對數 / pairs per pulse per W）
    p(n) = μ^n / (1 + μ)^{n+1}

L2：聯合頻譜振幅（JSA）與 Schmidt 分解 / joint spectral amplitude and Schmidt decomposition::

    f(Ω_s, Ω_i) = α(Ω_s + Ω_i) · φ(Ω_s, Ω_i) · F(Ω_s) F(Ω_i)
    α           = exp(−(Ω_s + Ω_i)² / 4σ_p²)                       （高斯泵浦包絡 / Gaussian pump）
    φ           = sinc(Δk L / 2)（或高斯 apodization exp(−0.193 (Δk L/2)²)）
    Δk          ≈ (k'_p − k'_s) Ω_s + (k'_p − k'_i) Ω_i            （一階色散；QPM 在中心頻率成立）
                  − ½ k''_s Ω_s² − ½ k''_i Ω_i²                    （簡併 type-0/I 才需要 / degenerate type-0/I only）
    f = Σ_k √λ_k u_k(Ω_s) v_k(Ω_i)       （離散網格上的 SVD / SVD on a grid）
    P = Σ λ_k²,  K = 1/P
    每個 Schmidt 模式：sinh² r_k = μ_k，r_k = B √λ_k，Σ μ_k = μ；p_k(n) = (1 − x_k) x_k^n，x_k = tanh² r_k
    總對數分布 = 各模式分布的摺積 / total pair distribution = convolution over modes
    E = ∬ f*(Ω₁, Ω₂) f(Ω₂, Ω₁)           （信號與閒置的交換重疊 / signal–idler exchange overlap）
    P(1,1) = (1 − E)/2                   （同一對在 50:50 分束器後 / one pair behind a 50:50 splitter）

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
from qcsope.hardware import Diagnostic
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
    "phase_matching",
    "thermal_distribution",
]

C0 = 299_792_458.0
_T_DEFAULT_K = 293.15  # QHDL 沒給晶體溫度時 / crystal temperature when QHDL gives none
DEFAULT_PAIR_EFFICIENCY = 1.0  # 每瓦每脈衝 1 對（10 mW → μ = 0.01）[verify]
_GAUSS_CUT = 6.07  # e^{−Ω²/4σ²} = 1e-4 處的 Ω/σ / Ω/σ where the amplitude is 1e-4
_SINC_LOBES = 8  # 每側保留的 sinc 瓣數；捨去 1.3 % 的權重，純度偏高 ≤ 2.6 % / sinc lobes kept per side: drops
# 1.3 % of the weight, so purities are high by at most 2.6 %
#: JSA 每軸網格點數上限 / largest JSA grid per axis
MAX_JSA_GRID = 3001
_SINC_GAUSS = 0.193  # 高斯 apodization 與 sinc 主峰同寬 / Gaussian matched to the sinc main lobe

# 晶體 → (材料, {phase_matching: (pump, signal, idler) 軸}) / crystal → material and axes
_CRYSTALS: dict[str, tuple[str, dict[str, tuple[str, str, str]]]] = {
    "ppktp": ("KTP", {"type_ii": ("y", "y", "z"), "type_0": ("z", "z", "z"), "type_i": ("z", "y", "y")}),
    # 鈮酸鋰的 type-II 用 d₂₄（= d₁₅）：o 泵浦產生 o 與 e；e → e + o 的 d_eff = 0 / LiNbO3 type-II uses d₂₄
    # (= d₁₅): an o pump gives o and e; d_eff = 0 for e → e + o
    "ppln": ("LiNbO3", {"type_0": ("e", "e", "e"), "type_i": ("e", "o", "o"), "type_ii": ("o", "o", "e")}),
    # 雙折射相位匹配（非極化）：e 波的折射率依切角 θ / birefringent (unpoled): the e-wave index depends on θ
    "bbo": ("BBO", {"type_i": ("e", "o", "o"), "type_ii": ("e", "e", "o")}),
}
#: 以切角相位匹配的晶體（其餘為準相位匹配 QPM）/ angle-tuned crystals (the others are quasi-phase-matched)
_BIREFRINGENT = frozenset({"bbo"})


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
        phase_matching_efficiency: Σ|f(Δk₀)|² / Σ|f(0)|²。
        exchange_overlap: E = ∬ f*(Ω₁, Ω₂) f(Ω₂, Ω₁) ∈ [−1, 1]，e^{iΔkL/2}（晶體內信號與閒置的走離）視為已
            補償 / with the walk-off phase e^{iΔkL/2} taken as compensated.
    """

    omega_s: NDArray[np.float64]
    omega_i: NDArray[np.float64]
    jsa: NDArray[np.complex128]
    schmidt: NDArray[np.float64]
    #: 中心相位失配 Δk₀ 造成的對產生效率（相對於 Δk₀ = 0）/ pair-generation efficiency from the central
    #: phase mismatch Δk₀, relative to Δk₀ = 0
    phase_matching_efficiency: float = 1.0
    exchange_overlap: float = 1.0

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
    dk0: float = 0.0,
    gvd: tuple[float, float] = (0.0, 0.0),
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """格點上未正規化的 JSA：(實振幅, Δk L/2) / the unnormalized JSA on the grid: (real amplitude, Δk L/2).

    sinc 相位匹配的複數 JSA 是 振幅 × e^{iΔkL/2}，該相位可分離成 Ω_s 與 Ω_i 兩部分 / with sinc phase matching
    the complex JSA is amplitude × e^{iΔkL/2}, a phase that separates into Ω_s and Ω_i parts.
    """
    s, i = np.meshgrid(ws, wi, indexing="ij")
    x = 0.5 * length * (dk0 + dk_s * s + dk_i * i - 0.5 * gvd[0] * s * s - 0.5 * gvd[1] * i * i)
    f = np.exp(-((s + i) ** 2) / (4.0 * sigma_p * sigma_p))
    f = f * (np.exp(-_SINC_GAUSS * x * x) if apodization == "gaussian" else np.sinc(x / math.pi))
    if sigma_f is not None:
        f = f * np.exp(-(s * s + i * i) / (4.0 * sigma_f * sigma_f))
    return np.asarray(f, dtype=np.float64), np.asarray(x, dtype=np.float64)


def _degenerate(dk_s: float, dk_i: float) -> bool:
    """兩個群速失配相同（簡併 type-0/I）：一階色散不限制 Ω_s − Ω_i，由 k'' 限制 / equal group-velocity
    mismatches (degenerate type-0/I): first-order dispersion does not bound Ω_s − Ω_i, k'' does."""
    return abs(dk_s - dk_i) < 1e-6 * max(abs(dk_s), abs(dk_i), 1e-30)


def _jsa_axes(
    pump_sigma: float,
    length: float,
    dk_s: float,
    dk_i: float,
    apodization: str,
    filter_sigma: float | None,
    n_min: int,
    dk0: float,
    gvd: tuple[float, float],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """信號與閒置的頻率網格：各軸涵蓋自己的支撐範圍，間距解析最窄的特徵 / the signal and idler grids:
    each axis covers its own support and the common step resolves the narrowest feature.

    以 v = Ω_s + Ω_i 與 x = Δk'_s Ω_s + Δk'_i Ω_i 為座標，JSA 的支撐是矩形 |v| < V、|x + Δk₀| < X；換回
    (Ω_s, Ω_i) 得到每軸範圍。間距：|f|² 與 f f* 的取樣誤差在 h ≤ 0.8 σ 時小於 1e-13（高斯的 Poisson 求和），
    sinc 為有限頻寬函數，h < 2π/(L|Δk'|) 時無取樣誤差。
    In the coordinates v and x the support is a rectangle; mapped back it gives each axis' range. For a
    Gaussian of width σ the sampling error (Poisson summation) is below 1e-13 at h ≤ 0.8 σ, and the
    band-limited sinc has none at h < 2π/(L|Δk'|).

    簡併時 x 只含 v，Ω_s − Ω_i = u 由 ¼ k'' u² < X + |Δk₀| + |Δk'| V 限制 / in the degenerate case x depends
    on v only, and ¼ k'' u² < X + |Δk₀| + |Δk'| V bounds u = Ω_s − Ω_i.
    """
    # 振幅 1e-4 處：高斯 e^{−v²/4σ²} → 6.07 σ；高斯 apodization → x L/2 = 6.91；sinc 取 _SINC_LOBES 個瓣
    # amplitude 1e-4: Gaussians at 6.07 σ, Gaussian apodization at x L/2 = 6.91; the sinc keeps _SINC_LOBES
    v_max = _GAUSS_CUT * pump_sigma
    x_max = 2.0 * (6.91 if apodization == "gaussian" else _SINC_LOBES * math.pi) / length
    diff = dk_s - dk_i
    dks = (abs(dk_s), abs(dk_i))
    s0, slope_step = 0.0, 1.8
    if not _degenerate(dk_s, dk_i):
        spans = [(x_max + d * v_max) / abs(diff) for d in reversed(dks)]
        s0 = -dk0 / diff  # 匹配點沿 Ω_s = −Ω_i 移動 / the matched point moves along Ω_s = −Ω_i
    else:
        k2 = 0.5 * abs(gvd[0] + gvd[1])
        u_max = 2.0 * math.sqrt((x_max + abs(dk0) + max(dks) * v_max) / k2) if k2 > 0.0 else math.inf
        spans = [0.5 * (u_max + v_max)] * 2
        if filter_sigma is not None:
            spans = [min(sp, _GAUSS_CUT * filter_sigma) for sp in spans]
        if not math.isfinite(spans[0]):
            raise PhysicsError(
                "PHYS-E004",
                "簡併 type-0/I 的聯合頻譜沒有邊界：群速色散 k'' 為 0，且沒有濾波器",
                "the joint spectrum of degenerate type-0/I phase matching is unbounded: the group-velocity "
                "dispersion k'' is 0 and there is no filter",
                "加上濾波器（filter_bandwidth），或改用 L1",
                "add a filter (filter_bandwidth), or use fidelity L1",
            )
        dks = (dks[0] + abs(gvd[0]) * spans[0], dks[1] + abs(gvd[1]) * spans[1])  # 邊緣的斜率 / edge slope
        # 範圍很寬，用較大的間距；K 與間距減半的差 ≤ 1e-4 / the range is wide, so the step is larger: K differs
        # from that at half the step by ≤ 1e-4
        slope_step = 3.0
    steps = [0.8 * pump_sigma, *(slope_step / (length * d) for d in dks if d != 0.0)]
    centre = s0
    if filter_sigma is not None:
        spans = [min(sp + abs(s0), _GAUSS_CUT * filter_sigma) for sp in spans]
        steps.append(0.8 * filter_sigma)
        centre = 0.0  # 濾波器固定中心 / the filters pin the centre
    step = min(*steps, 2.0 * max(spans) / (n_min | 1))
    half = [math.ceil(sp / step) for sp in spans]
    if 2 * max(half) + 1 > MAX_JSA_GRID:
        raise PhysicsError(
            "PHYS-E004",
            f"聯合頻譜需要每軸 {2 * max(half) + 1} 個頻率點才能解析（上限 {MAX_JSA_GRID}）：相位匹配頻寬相對於"
            "最窄的特徵（泵浦、濾波器或群速失配）太寬",
            f"the joint spectrum needs {2 * max(half) + 1} frequency points per axis (limit {MAX_JSA_GRID}): the "
            "phase-matching bandwidth is too wide for its narrowest feature (pump, filter or group-velocity "
            "mismatch)",
            "增加泵浦頻寬、加窄濾波器，或改用 L1",
            "use a wider pump bandwidth or a narrower filter, or fidelity L1",
        )
    ws, wi = (step * np.arange(-h, h + 1, dtype=np.float64) for h in half)
    return ws + centre, wi - centre


def joint_spectral_amplitude(
    pump_sigma: float,
    crystal_length: float,
    dk_signal: float,
    dk_idler: float,
    *,
    apodization: str = "none",
    filter_sigma: float | None = None,
    n_grid: int = 160,
    dk0: float = 0.0,
    gvd: tuple[float, float] = (0.0, 0.0),
) -> JointSpectrum:
    """建立 JSA 並做 Schmidt 分解 / build the JSA and its Schmidt decomposition.

    網格由 :func:`_jsa_axes` 決定，泵浦很窄（長脈衝）時自動加密。
    The grid comes from :func:`_jsa_axes` and refines itself for narrow pumps (long pulses).

    Args:
        pump_sigma: 泵浦強度頻譜的 σ（rad/s）/ pump intensity-spectrum σ.
        crystal_length: L（m）.
        dk_signal: k'_p − k'_s（s/m）.
        dk_idler: k'_p − k'_i（s/m）.
        apodization: ``none``（sinc）或 ``gaussian`` / sinc or Gaussian phase matching.
        filter_sigma: 每臂高斯濾波器強度 σ（rad/s）/ per-arm Gaussian filter σ.
        n_grid: 較寬軸的最少點數 / minimum number of points on the wider axis.
        dk0: 中心頻率的相位失配 Δk₀（1/m；溫度偏離相位匹配點）/ central phase mismatch (temperature
            away from the phase-matching point).
        gvd: (k''_s, k''_i)（s²/m），群速色散；簡併 type-0/I 沒有濾波器時必須給 / group-velocity dispersion,
            required for degenerate type-0/I without a filter.

    Raises:
        PhysicsError: PHYS-E004，解析 JSA 需要超過 ``MAX_JSA_GRID`` 個點，或簡併時沒有任何條件限制頻寬 / the
            JSA would need more than ``MAX_JSA_GRID`` points per axis, or nothing bounds a degenerate one.
    """
    args = (pump_sigma, crystal_length, dk_signal, dk_idler, apodization, filter_sigma)
    ws, wi = _jsa_axes(*args, n_grid, dk0, gvd)
    g, x = _grid_jsa(ws, wi, *args, dk0, gvd)
    d = ws[1] - ws[0]
    eff = 1.0
    if dk0 != 0.0 and (filter_sigma is not None or _degenerate(dk_signal, dk_idler)):
        # 其他情況 Δk₀ 只平移 JSA，效率不變 / otherwise Δk₀ only translates the JSA: no loss of rate
        eff = float(np.sum(g**2) / np.sum(_grid_jsa(ws, wi, *args, 0.0, gvd)[0] ** 2))
    norm = math.sqrt(float(np.sum(g**2)) * d * d)
    g = g / norm
    f = np.asarray(g if apodization == "gaussian" else g * np.exp(1j * x), dtype=np.complex128)
    # f(Ω_i, Ω_s) 在同一組點上直接由解析式求值（兩軸範圍不同）/ f(Ω_i, Ω_s) at the same points, evaluated
    # from the formula because the two axes have different ranges
    swapped = _grid_jsa(wi, ws, *args, dk0, gvd)[0].T
    exchange = float(np.sum(g * swapped)) * d * d / norm
    # e^{iΔkL/2} 可分離，不影響奇異值：改對實矩陣求 F Fᵀ 的特徵值 / e^{iΔkL/2} separates and leaves the
    # singular values unchanged: take the eigenvalues of the real F Fᵀ instead
    if g.shape[0] > g.shape[1]:
        g = g.T
    lam = np.clip(np.linalg.eigvalsh(g @ g.T)[::-1], 0.0, None)
    lam = lam / lam.sum()
    return JointSpectrum(ws, wi, f, np.asarray(lam, dtype=float), eff, max(-1.0, min(exchange, 1.0)))


def multimode_pair_distribution(
    mean_pairs: float, schmidt: NDArray[np.float64], n_max: int
) -> tuple[list[float], float]:
    """多 Schmidt 模式的總對數分布 p(0..n_max) 與截斷權重 / total pair distribution over modes.

    sinh² r_k = μ_k，r_k = B √λ_k，B 由 Σ sinh²(B√λ_k) = μ 求得 / B from the total mean.
    """
    lam = np.asarray(schmidt, dtype=float)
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


def _index(mat_name: str, axis: str, lam: float, temperature_k: float, theta: float | None) -> float:
    """n(λ, T)；``theta`` 給定時 ``e`` 為切角 θ 的非尋常波 / the e wave at cut angle θ when given."""
    mat = get_material(mat_name)
    if theta is None or axis != "e":
        return mat.n(lam, temperature_k, axis)
    n_o = mat.n(lam, temperature_k, "o")
    n_e = mat.n(lam, temperature_k, "e")
    return 1.0 / math.sqrt((math.cos(theta) / n_o) ** 2 + (math.sin(theta) / n_e) ** 2)


def _k(mat_name: str, axis: str, lam: float, temperature_k: float, theta: float | None) -> float:
    return 2.0 * math.pi * _index(mat_name, axis, lam, temperature_k, theta) / lam


def _k_prime(mat_name: str, axis: str, lam: float, temperature_k: float, theta: float | None) -> float:
    """k' = dk/dω（s/m），中心差分 / group inverse velocity by central differences in ω."""
    w = 2.0 * math.pi * C0 / lam
    h = 1e-4 * w

    def k_of(omega: float) -> float:
        return _k(mat_name, axis, 2.0 * math.pi * C0 / omega, temperature_k, theta)

    return (k_of(w + h) - k_of(w - h)) / (2.0 * h)


def _k_second(mat_name: str, axis: str, lam: float, temperature_k: float, theta: float | None) -> float:
    """k'' = d²k/dω²（s²/m），中心差分 / group-velocity dispersion by central differences in ω."""
    w = 2.0 * math.pi * C0 / lam
    h = 1e-3 * w
    k = [_k(mat_name, axis, 2.0 * math.pi * C0 / x, temperature_k, theta) for x in (w - h, w, w + h)]
    return (k[0] - 2.0 * k[1] + k[2]) / (h * h)


def _mismatch(
    mat_name: str, axes: tuple[str, str, str], lam_p: float, temperature_k: float, theta: float | None
) -> float:
    """k_p − k_s − k_i（簡併，1/m；QPM 的光柵向量另外扣除）/ degenerate mismatch before the grating."""
    ax_p, ax_s, ax_i = axes
    lam_s = 2.0 * lam_p
    return (
        _k(mat_name, ax_p, lam_p, temperature_k, theta)
        - _k(mat_name, ax_s, lam_s, temperature_k, theta)
        - _k(mat_name, ax_i, lam_s, temperature_k, theta)
    )


def phase_matching(
    crystal: str,
    phase_matching_type: str,
    lam_p: float,
    temperature_k: float,
    matched_temperature_k: float,
    cut_angle: float | None = None,
    poling_period: float | None = None,
) -> tuple[float, float, float, float | None]:
    """一階色散的相位匹配 / first-order phase matching.

    回傳 (k'_p − k'_s, k'_p − k'_i, Δk₀, θ)。QPM 晶體給定極化週期 Λ 時 Δk₀ = k_p − k_s − k_i ∓ 2π/Λ
    （取抵消自然失配的一階；在 ``temperature_k``，``matched_temperature_k`` 不用）；未給 Λ 時視為在 ``matched_temperature_k``
    完全匹配。BBO 的切角 θ 未給時取在 ``matched_temperature_k`` 使 Δk₀ = 0 的角度。Δk₀ 是在
    ``temperature_k`` 的中心相位失配（熱光係數 dn/dT）。
    Returns (k'_p − k'_s, k'_p − k'_i, Δk₀, θ). With a poling period Λ a QPM crystal has
    Δk₀ = k_p − k_s − k_i ∓ 2π/Λ (the first order that opposes the natural mismatch) at
    ``temperature_k`` (``matched_temperature_k`` is unused); without Λ
    it is taken as matched at ``matched_temperature_k``. BBO's cut angle defaults to the angle with
    Δk₀ = 0 there. Δk₀ is the central mismatch at ``temperature_k`` (thermo-optic dn/dT).

    Raises:
        PhysicsError: PHYS-E002（沒有該晶體的色散資料，或晶體不支援該相位匹配類型）、PHYS-E004（此波長無法以切角相位匹配）。
    """
    if crystal not in _CRYSTALS:
        raise PhysicsError(
            "PHYS-E002",
            f"SPDC 沒有晶體 '{crystal}' 的色散資料（可用：{sorted(_CRYSTALS)}）",
            f"SPDC has no dispersion data for crystal '{crystal}' (available: {sorted(_CRYSTALS)})",
            "把 design.crystal 改成列出的一種",
            "set design.crystal to one of the listed crystals",
        )
    mat_name, table = _CRYSTALS[crystal]
    axes = table.get(phase_matching_type)
    if axes is None:
        raise PhysicsError(
            "PHYS-E002",
            f"晶體 '{crystal}' 不支援相位匹配類型 '{phase_matching_type}'（可用：{sorted(table)}）",
            f"crystal '{crystal}' does not support phase matching '{phase_matching_type}' "
            f"(available: {sorted(table)})",
            "把 design.phase_matching 改成其中之一，或換晶體",
            "set design.phase_matching to one of them, or change the crystal",
        )
    theta: float | None = None
    if crystal in _BIREFRINGENT:
        if cut_angle is not None:
            theta = cut_angle
        else:

            def at(th: float) -> float:
                return _mismatch(mat_name, axes, lam_p, matched_temperature_k, th)

            if at(0.0) * at(0.5 * math.pi) > 0:
                raise PhysicsError(
                    "PHYS-E004",
                    f"BBO {phase_matching_type} 在 λ_p = {lam_p:.4g} m 無法以切角相位匹配",
                    f"BBO {phase_matching_type} cannot be angle phase-matched at λ_p = {lam_p:.4g} m",
                    "改變 pump_wavelength 或相位匹配類型，或在 design 直接給 cut_angle",
                    "change pump_wavelength or the phase-matching type, or give cut_angle in design",
                )
            theta = float(brentq(at, 0.0, 0.5 * math.pi, xtol=1e-14))
        dk0 = _mismatch(mat_name, axes, lam_p, temperature_k, theta)
    elif poling_period is not None:
        if not poling_period > 0.0:
            raise PhysicsError(
                "PHYS-E004",
                f"極化週期必須為正（得到 {poling_period}）",
                f"the poling period must be positive (got {poling_period})",
                "給正的 poling_period，例如 {value: 10, unit: um}；沒有極化的晶體省略它",
                "give a positive poling_period, e.g. {value: 10, unit: um}, or omit it for an unpoled "
                "crystal",
            )
        # 週期光柵同時提供 ±2π/Λ；相位匹配由抵消自然失配的那一階達成 / a grating supplies both ±2π/Λ;
        # the order that opposes the natural mismatch does the phase matching
        natural = _mismatch(mat_name, axes, lam_p, temperature_k, None)
        dk0 = natural - math.copysign(2.0 * math.pi / poling_period, natural)
        matched_temperature_k = temperature_k
    else:
        dk0 = _mismatch(mat_name, axes, lam_p, temperature_k, None) - _mismatch(
            mat_name, axes, lam_p, matched_temperature_k, None
        )
    lam_s = 2.0 * lam_p
    kp = _k_prime(mat_name, axes[0], lam_p, matched_temperature_k, theta)
    ks = _k_prime(mat_name, axes[1], lam_s, matched_temperature_k, theta)
    ki = _k_prime(mat_name, axes[2], lam_s, matched_temperature_k, theta)
    return kp - ks, kp - ki, dk0, theta


@lru_cache(maxsize=16)  # 每筆可達 MAX_JSA_GRID² 個複數 / an entry can hold MAX_JSA_GRID² numbers
def _spectrum(
    crystal: str,
    phase_matching_type: str,
    lam_p: float,
    length: float,
    sigma_p: float,
    apod: str,
    sigma_f: float,
    temperature_k: float,
    matched_temperature_k: float,
    cut_angle: float | None,
    poling_period: float | None = None,
) -> JointSpectrum:
    dk_s, dk_i, dk0, theta = phase_matching(
        crystal, phase_matching_type, lam_p, temperature_k, matched_temperature_k, cut_angle, poling_period
    )
    gvd = (0.0, 0.0)
    if _degenerate(dk_s, dk_i):
        mat_name, table = _CRYSTALS[crystal]
        t = temperature_k if poling_period is not None else matched_temperature_k
        k2 = [_k_second(mat_name, axis, 2.0 * lam_p, t, theta) for axis in table[phase_matching_type][1:]]
        gvd = (k2[0], k2[1])
    return joint_spectral_amplitude(
        sigma_p,
        length,
        dk_s,
        dk_i,
        apodization=apod,
        filter_sigma=sigma_f if sigma_f > 0 else None,
        dk0=dk0,
        gvd=gvd,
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
        "L1": ("source_inefficiency", "multiphoton_emission", "temperature_drift"),
        "L2": ("source_inefficiency", "multiphoton_emission", "temperature_drift"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("每脈衝一對",), assumptions_en=("one pair per pulse",)),
        "L1": ValidityDomain(
            ranges={"pump_power": (0.0, 0.5)},
            assumptions_zh=(
                "泵浦不耗盡",
                "單一 Schmidt 模式熱統計",
                "溫度失配：有濾波器時為窄頻 sinc²(Δk₀L/2)，否則信號與閒置反向頻移",
                "信號與閒置為兩個獨立的高斯波包",
            ),
            assumptions_en=(
                "undepleted pump",
                "single-Schmidt-mode thermal statistics",
                "temperature mismatch: narrowband sinc²(Δk₀L/2) when filtered, else opposite signal and "
                "idler shifts",
                "signal and idler are two separate Gaussian wavepackets",
            ),
            references=("Graffitti2018",),
        ),
        "L2": ValidityDomain(
            ranges={"pump_power": (0.0, 0.5)},
            assumptions_zh=(
                "泵浦不耗盡",
                "一階色散的相位匹配（簡併 type-0/I 另含信號與閒置的二階色散）",
                "高斯泵浦與濾波器",
                "無時間排序效應",
            ),
            assumptions_en=(
                "undepleted pump",
                "first-order dispersion in the phase matching (degenerate type-0/I: also the second-order "
                "dispersion of signal and idler)",
                "Gaussian pump and filters",
                "no time-ordering effects",
            ),
            references=("Graffitti2018", "Christ2011"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("photon_bandwidth",)
    n_max: ClassVar[int] = 3

    def crystal_temperature(self, params: ParamMap, env: EnvironmentSample | None = None) -> float | None:
        """晶體溫度：環境 ``<id>.temperature`` ≻ runtime ``temperature`` / crystal temperature."""
        if env is not None and env.has(f"{self.id}.temperature"):
            return env.scalar(f"{self.id}.temperature", 0.0)
        return self._opt(params, "temperature")

    def matched_temperature(self, params: ParamMap) -> float | None:
        """相位匹配溫度：``phase_matching_temperature``，否則為 runtime 設定溫度（晶體在其匹配點操作）/
        the phase-matching temperature, else the runtime setpoint (operated at its matched point)."""
        t = self._opt(params, "phase_matching_temperature")
        return t if t is not None else self._opt(params, "temperature")

    def _crystal_known(self, params: ParamMap) -> bool:
        return (
            self.settings.get("crystal", "ppktp") in _CRYSTALS
            and self._opt(params, "crystal_length") is not None
            and self._opt(params, "pump_wavelength") is not None
        )

    def phase_matching_efficiency(self, params: ParamMap, env: EnvironmentSample | None = None) -> float:
        """溫度偏離相位匹配點的對產生效率 / pair-generation efficiency away from the matched temperature.

        L1：有濾波器時為窄頻近似 sinc²(Δk₀ L/2)（未濾波時失配只移動波長，見 ``frequency_offset_hz``）；
        L2：JSA 的 Σ|f(Δk₀)|²/Σ|f(0)|²。沒有晶體資料或溫度時為 1。
        L1: the narrowband sinc²(Δk₀ L/2) when filtered (unfiltered, the mismatch only retunes the
        wavelengths); L2: the JSA ratio. 1 without crystal data or temperatures.
        """
        pm = self._mismatch(params, env)
        if pm is None:
            return 1.0
        if self.fidelity == "L2":
            return self.spectrum(params, env).phase_matching_efficiency
        if not self._opt(params, "filter_bandwidth"):
            return 1.0  # 未濾波：失配只移動信號/閒置波長 / unfiltered: the mismatch only retunes λ_s, λ_i
        x = 0.5 * pm[2] * self._get(params, "crystal_length")
        return float(np.sinc(x / math.pi) ** 2)

    def _temperatures(self, params: ParamMap, env: EnvironmentSample | None) -> tuple[float, float] | None:
        """(晶體溫度, 匹配溫度)；都沒給時為 None（此時以 ``_T_DEFAULT_K`` 計算色散）/ (crystal temperature,
        matched temperature), None when neither is given (dispersion then uses ``_T_DEFAULT_K``)."""
        t = self.crystal_temperature(params, env)
        t_pm = self.matched_temperature(params)
        if t is None and t_pm is None:
            return None
        return (t_pm if t is None else t), (t if t_pm is None else t_pm)  # type: ignore[return-value]

    def _mismatch(
        self, params: ParamMap, env: EnvironmentSample | None
    ) -> tuple[float, float, float, float | None] | None:
        temps = self._temperatures(params, env)
        poling = self._opt(params, "poling_period")
        if not self._crystal_known(params):
            return None
        if temps is None:
            if poling is None:
                return None  # 沒有溫度也沒有 Λ：視為在匹配點 / neither: taken as phase matched
            temps = (_T_DEFAULT_K, _T_DEFAULT_K)
        t, t_pm = temps
        return phase_matching(
            self.settings.get("crystal", "ppktp"),
            self.settings.get("phase_matching", "type_ii"),
            self._get(params, "pump_wavelength"),
            t,
            t_pm,
            self._opt(params, "cut_angle"),
            poling,
        )

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float | None
    ) -> list[Diagnostic]:
        """另外檢查晶體的 Sellmeier 擬合範圍 / also checks the crystal's Sellmeier fit range.

        模型用到色散時（L2；L1 有溫度或極化週期時），泵浦、信號與閒置波長都要在各自偏振軸的擬合範圍內，否則
        折射率是外推值。/ Where the model uses the dispersion (L2; L1 with a temperature or a poling period),
        the pump, signal and idler wavelengths must lie in the fit range of their axes, otherwise the
        indices are extrapolated.
        """
        out = PhysicalComponent.validity_warnings(self, params, env, wavelength_m)
        entry = _CRYSTALS.get(self.settings.get("crystal", "ppktp"))
        axes = entry[1].get(self.settings.get("phase_matching", "type_ii")) if entry else None
        dispersive = self.fidelity == "L2" or (
            self.fidelity == "L1" and self._mismatch(params, env) is not None
        )
        if entry is None or axes is None or not dispersive or not self._crystal_known(params):
            return out
        mat = get_material(entry[0])
        lam_p = self._get(params, "pump_wavelength")
        for wave, axis, lam in zip(
            ("pump", "signal", "idler"), axes, (lam_p, 2 * lam_p, 2 * lam_p), strict=True
        ):
            if mat.in_range(lam, axis):
                continue
            lo, hi = mat.axis(axis).range_m
            out.append(
                Diagnostic(
                    "QHDL-W004",
                    f"{self.id}：{wave} 波長 {lam:.6g} m 超出 {entry[0]} 折射率擬合範圍 [{lo:.6g}, {hi:.6g}] m，"
                    "色散為外推值",
                    f"{self.id}: the {wave} wavelength {lam:.6g} m is outside the {entry[0]} refractive-index fit "
                    f"range [{lo:.6g}, {hi:.6g}] m; the dispersion is extrapolated",
                    f"{self.id}",
                    "相位匹配與光子頻譜只能當成估計；波長移到範圍內即可消除此警告",
                    "treat the phase matching and the photon spectra as estimates; a wavelength inside "
                    "the range removes the warning",
                )
            )
        return out

    def frequency_offset_hz(self, params: ParamMap, env: EnvironmentSample | None = None) -> float:
        """未濾波時晶體溫度失配造成的信號光子頻移（閒置為其負值）/ the signal photon's shift from a
        temperature mismatch (the idler's is its negative).

        沿泵浦中心線 ω_s = −ω_i，一階相位匹配 Δk₀ + (k'_p−k'_s)ω_s + (k'_p−k'_i)ω_i = 0 給出
        ω_s = −Δk₀/(Δk'_s − Δk'_i)（閒置光子反向移動）。有濾波器時中心由濾波器固定（失配改為降低對產生率）；
        type-0/I 的簡併情形一階無頻移。
        Along the pump centre line, first-order phase matching gives ω_s = −Δk₀/(Δk'_s − Δk'_i) (the
        idler moves the other way). A filter pins the centre (the mismatch lowers the rate instead);
        degenerate type-0/I has no first-order shift.
        """
        pm = self._mismatch(params, env)
        if pm is None or self._opt(params, "filter_bandwidth"):
            return 0.0
        dks, dki, dk0, _ = pm
        if dk0 == 0.0 or _degenerate(dks, dki):
            return 0.0
        return float(-dk0 / (dks - dki) / (2.0 * math.pi))

    def mean_pairs(self, params: ParamMap, env: EnvironmentSample | None = None) -> float:
        """每脈衝平均對數 μ = κ P η_pm(T) / mean pairs per pulse."""
        kappa = self._opt(params, "pair_generation_efficiency")
        kappa = DEFAULT_PAIR_EFFICIENCY if kappa is None else kappa
        mu = kappa * (self._opt(params, "pump_power") or 0.0)
        return mu * self.phase_matching_efficiency(params, env) if mu > 0 else mu

    def spectrum(self, params: ParamMap, env: EnvironmentSample | None = None) -> JointSpectrum:
        """L2 JSA 與 Schmidt 分解（含晶體溫度的中心失配）/ the L2 JSA and Schmidt decomposition."""
        bw = self._opt(params, "pump_bandwidth") or 0.44 / 2e-12  # 2 ps 轉換極限 / transform-limited
        fb = self._opt(params, "filter_bandwidth")
        t, t_pm = self._temperatures(params, env) or (_T_DEFAULT_K, _T_DEFAULT_K)
        return _spectrum(
            self.settings.get("crystal", "ppktp"),
            self.settings.get("phase_matching", "type_ii"),
            self._get(params, "pump_wavelength"),
            self._get(params, "crystal_length"),
            _fwhm_hz_to_sigma(bw),
            self.settings.get("apodization", "none"),
            _fwhm_hz_to_sigma(fb) if fb else 0.0,
            t,
            t_pm,
            self._opt(params, "cut_angle"),
            self._opt(params, "poling_period"),
        )

    def pair_distribution(
        self, params: ParamMap, env: EnvironmentSample | None = None
    ) -> tuple[list[float], float, float]:
        """(p(n), 截斷, 純度) / pair distribution, truncation and heralded purity."""
        mu = self.mean_pairs(params, env)
        if self.fidelity == "L2":
            js = self.spectrum(params, env)
            probs, trunc = multimode_pair_distribution(mu, js.schmidt, self.n_max)
            return probs, trunc, js.purity
        probs, trunc = thermal_distribution(mu, self.n_max)
        return probs, trunc, 1.0

    def heralded_g2(
        self,
        params: ParamMap,
        herald_efficiency: float,
        dark_probability: float = 0.0,
        env: EnvironmentSample | None = None,
    ) -> float:
        """預告信號光子的 g2(0) / heralded signal g2(0)."""
        mu = self.mean_pairs(params, env)
        n_max = 8
        if self.fidelity == "L2":
            probs, _ = multimode_pair_distribution(mu, self.spectrum(params, env).schmidt, n_max)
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
        probs, trunc, purity = self.pair_distribution(params, env)
        shift = self.frequency_offset_hz(params, env)
        pair = (
            {"pair_exchange_overlap": self.spectrum(params, env).exchange_overlap}
            if self.fidelity == "L2"
            else {}
        )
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
            internal={
                "purity": purity,
                "schmidt_number": 1.0 / purity,
                "center_frequency_hz": C0 / lam,
                "frequency_offset_hz": shift,
                "frequency_offset_hz.idler": -shift,  # ω_s + ω_i = ω_p
                **pair,
                **self._bandwidth(params),
            },
        )

    def _bandwidth(self, params: ParamMap) -> dict[str, float]:
        """信號光子頻譜的強度 FWHM（Hz）：濾波頻寬，沒有濾波時為泵浦頻寬 / signal intensity FWHM:
        the filter bandwidth, else the pump bandwidth (T0 spectral grid, spec §8.1)."""
        fb = self._opt(params, "filter_bandwidth")
        bw = fb if fb else (self._opt(params, "pump_bandwidth") or 0.44 / 2e-12)
        return {"bandwidth_hz": float(bw)}

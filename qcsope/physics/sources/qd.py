"""量子點單光子源 L0/L1/L2（spec §7.10）/ quantum-dot single-photon source, L0/L1/L2.

L1（解析 / analytic）::

    γ       = 1/τ_rad
    γ*(T)   = γ*_0 + a_ph · T^q_ph                         （純去相位；預設 q_ph = 1 / pure dephasing）
    γ_sd    = σ_ω² (1 − ρ(Δt)) / γ                         （頻譜擴散的等效速率，見下 / spectral diffusion）
    M_ZPL   = γ / (γ + 2γ* + 2γ_sd)
    B²(T)   = exp(−∫ J(ω)/ω² coth(ħω/2k_BT) dω),  J(ω) = α ω³ exp(−ω²/ω_c²)   （ZPL 比例 / ZPL fraction）
    η_total = p_exc · β · η_out · η_fiber · η_filter(B²)     p_exc = sin²(A/2)
    g2(0)   ≈ c_re · t_pulse / τ_rad + 2 f_leak             （再激發 + 雷射漏光 / re-excitation + leakage）
    p(1) = η_total (1 − p2),  p(2) ≈ g2 η_total² / 2,  p(0) = 1 − p(1) − p(2)
    p_b     = g2_qd N / 2 + f_leak                          （額外光子的比例 / share of extra photons）
    V       = M (1 − p_b)² − g2 ≈ M − (1 + M) g2            （HOM 可見度 / HOM visibility）

M 在每個層級都是「單光子重疊」：兩個一般光子的不可區分性，不含 g2 的損失。雙光子發射的額外光子（再激發、
雷射洩漏）與所有光子可區分，佔發射光子的 p_b（N = 平均發射光子數）。
At every level M is the single-photon overlap: the indistinguishability of two regular photons, without
the g2 loss. The extra photon of a two-photon emission (re-excitation, laser leakage) is
distinguishable from every photon; it makes up p_b of the emitted photons (N = mean number emitted).

聲子邊帶：若 ``psb_filter`` 為真，濾波器移除邊帶（η 乘上 B²，M = M_ZPL）；否則邊帶光子保留但
彼此可區分，M = B⁴ · M_ZPL（Iles-Smith et al., Nat. Photon. 11, 521 (2017)）。
Phonon sideband: with ``psb_filter`` the sideband is filtered out (η × B², M = M_ZPL); otherwise
the sideband photons remain but are distinguishable, M = B⁴ · M_ZPL.

頻譜擴散：中心頻率為 OU 過程（std σ_f、相關時間 τ_sd）。相隔 Δt 的兩光子頻差變異數為
2σ_ω²(1 − ρ)，ρ = e^{−Δt/τ_sd}；Lorentzian 波包重疊 γ²/(γ² + Δω²) 的一階展開給出上面的 γ_sd。
未給 τ_sd 時視為快速擴散（ρ = 0）。精確的高斯平均見 :func:`lorentzian_overlap_average`。
Spectral diffusion: the centre frequency is an OU process. Two photons Δt apart differ by a
Gaussian Δω of variance 2σ_ω²(1 − ρ); the first-order expansion of the Lorentzian overlap gives
γ_sd above. Without τ_sd the diffusion is taken as fast (ρ = 0).

L2：脈衝激發二能階主方程式（:mod:`qcsope.physics.sources.qd_master`）給出 N、g2 與所有光子的
M_tot = 2∬|G1|²/N²，去相位速率用 γ* + γ_sd。M_tot 已含額外光子的損失，所以
M_ZPL = M_tot/(1 − p_b)²（π 脈衝時 ≈ M_tot/(1 − g2)）。溫度只經 γ*(T) 與 B²(T) 進入，T = 0 K + ε（spec §7.13）。
L2: the pulsed two-level master equation gives N, g2 and M_tot = 2∬|G1|²/N² of all photons with
dephasing γ* + γ_sd. M_tot already contains the loss by the extra photons, so
M_ZPL = M_tot/(1 − p_b)² (≈ M_tot/(1 − g2) for a π pulse).
Temperature enters only via γ*(T) and B²(T), with T = 0 K + ε.

共享過程（spec §7.16）讀取的環境鍵 / environment keys from shared processes:
``<id>.pump_power_factor``（泵浦功率漂移；A → A√f）、``<id>.blink_state``（1 亮 / 0 暗）、
``<id>.frequency_offset``（Hz，頻譜擴散軌跡）、``<id>.temperature`` 或 ``cryo_temperature``（K）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import ClassVar

import numpy as np
from scipy.special import erfcx

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import C_LIGHT, ParamMap, PhysicalComponent, SourceEmission
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.qd_master import (
    QDMasterResult,
    first_rabi_peak,
    solve_cavity_filtered_pulse,
    solve_cross_polarized_v,
    solve_pulsed_two_level,
    solve_two_photon_biexciton,
)
from qcsope.provenance.vocabulary import check_effects

__all__ = [
    "DEFAULT_CRYO_TEMPERATURE_K",
    "DEFAULT_DIPOLE_ANGLE",
    "DEFAULT_PULSE_FWHM_S",
    "DEFAULT_REEXCITATION",
    "QDPhotonProperties",
    "QuantumDotSource",
    "lorentzian_overlap",
    "lorentzian_overlap_average",
    "phonon_zpl_fraction",
]

HBAR = 1.054571817e-34
K_B = 1.380649e-23
DEFAULT_PULSE_FWHM_S = 5e-12  # spec §5.2 泵浦脈寬 / pump pulse width
# c_re：L2 主方程式在 t_p/τ ≤ 0.1 的高斯 π 脈衝下 g2 / (t_p/τ) ≈ 0.40–0.44（見 test_qd_l2）
# c_re from the L2 master equation: g2 / (t_p/τ) ≈ 0.40–0.44 for Gaussian π pulses, t_p/τ ≤ 0.1
DEFAULT_REEXCITATION = 0.42
DEFAULT_CRYO_TEMPERATURE_K = 1.5  # 未指定 ε 時 / when no ε is given (spec §5.2 default)
# 交叉偏振激發：雷射偏振與激子偶極軸約成 45°（Somaschi 2016）/ laser at ~45° to the dipole axes
DEFAULT_DIPOLE_ANGLE = math.pi / 4.0


def phonon_zpl_fraction(alpha_s2: float, omega_c: float, temperature_k: float) -> float:
    """B²(T)：super-ohmic 譜密度的 Debye–Waller 因子 / Debye–Waller factor of a super-ohmic bath.

    ∫ J(ω)/ω² coth(ħω/2k_BT) dω = α ω_c² ∫ x e^{−x²} coth(x ħω_c / 2k_BT) dx（x = ω/ω_c）。
    """
    if alpha_s2 <= 0.0:
        return 1.0
    n = 4000
    x = (np.arange(n) + 0.5) * (6.0 / n)  # 中點法 / midpoint rule on (0, 6]
    f = x * np.exp(-x * x)
    if temperature_k > 0.0:
        b = HBAR * omega_c / (2.0 * K_B * temperature_k)
        f = f / np.tanh(b * x)
    integral = alpha_s2 * omega_c * omega_c * float(np.sum(f)) * (6.0 / n)
    return math.exp(-integral)


def lorentzian_overlap(gamma: float, delta_omega: float | np.ndarray) -> float | np.ndarray:
    """兩個指數衰減波包的重疊 |⟨ξ_a|ξ_b⟩|² = γ²/(γ² + Δω²) / overlap of two exponential wavepackets."""
    out: float | np.ndarray = gamma * gamma / (gamma * gamma + np.asarray(delta_omega) ** 2)
    return out


def lorentzian_overlap_average(gamma: float, std_delta_omega: float) -> float:
    """E[γ²/(γ² + Δω²)]，Δω ~ N(0, s²)：√(π/2) (γ/s) erfcx(γ/(√2 s)) / Gaussian average."""
    if std_delta_omega <= 0.0:
        return 1.0
    z = gamma / (math.sqrt(2.0) * std_delta_omega)
    return float(math.sqrt(math.pi / 2.0) * (gamma / std_delta_omega) * erfcx(z))


@lru_cache(maxsize=256)
def _l2(tau: float, dephasing: float, area: float, fwhm: float) -> QDMasterResult:
    return solve_pulsed_two_level(tau, dephasing, area, fwhm)


_CavityKey = tuple[float, float, float, float, float, float, float, float, float, float]


@lru_cache(maxsize=64)
def _cavity_peak(key: _CavityKey) -> float:
    """失諧腔濾波激發的工作點：第一個 Rabi 峰的驅動面積 / working point of the detuned scheme."""
    g, kappa, gamma, d_l, d_f, k_f, fwhm, eid, temp, deph = key
    return first_rabi_peak(
        lambda a: (
            solve_cavity_filtered_pulse(
                coupling_g=g,
                cavity_kappa=kappa,
                nonresonant_gamma=gamma,
                laser_detuning=d_l,
                filter_detuning=d_f,
                filter_kappa=k_f,
                pulse_area=a,
                pulse_fwhm_s=fwhm,
                eid_coefficient_s_per_k=eid,
                temperature_k=temp,
                pure_dephasing_rate=deph,
                correlations=False,
            ).emission_probability
        )
    )


_BiexcitonKey = tuple[float, float, float, float, float]


@lru_cache(maxsize=64)
def _biexciton_peak(key: _BiexcitonKey) -> float:
    """雙光子激發的工作點：X 光子數的第一個 Rabi 峰（面積大於 π，因為是二階躍遷）/ working point of
    two-photon excitation: the first Rabi maximum of the X-photon number (beyond π: second order)."""
    tau_x, tau_xx, e_b, fwhm, deph = key
    return first_rabi_peak(
        lambda a: (
            solve_two_photon_biexciton(
                exciton_lifetime_s=tau_x,
                biexciton_lifetime_s=tau_xx,
                binding_energy=e_b,
                pulse_area=a,
                pulse_fwhm_s=fwhm,
                pure_dephasing_rate=deph,
                n_fine=200,
                n_coarse=300,
            ).emission_probability
        ),
        0.5,
        8.0 * math.pi,
    )


@lru_cache(maxsize=256)
def _l2_biexciton(key: _BiexcitonKey, area: float) -> QDMasterResult:
    tau_x, tau_xx, e_b, fwhm, deph = key
    return solve_two_photon_biexciton(
        exciton_lifetime_s=tau_x,
        biexciton_lifetime_s=tau_xx,
        binding_energy=e_b,
        pulse_area=area,
        pulse_fwhm_s=fwhm,
        pure_dephasing_rate=deph,
    )


@lru_cache(maxsize=256)
def _l2_cavity(key: _CavityKey, area: float) -> QDMasterResult:
    g, kappa, gamma, d_l, d_f, k_f, fwhm, eid, temp, deph = key
    return solve_cavity_filtered_pulse(
        coupling_g=g,
        cavity_kappa=kappa,
        nonresonant_gamma=gamma,
        laser_detuning=d_l,
        filter_detuning=d_f,
        filter_kappa=k_f,
        pulse_area=area,
        pulse_fwhm_s=fwhm,
        eid_coefficient_s_per_k=eid,
        temperature_k=temp,
        pure_dephasing_rate=deph,
    )


@lru_cache(maxsize=256)
def _l2_cross(
    tau_drive: float, tau_detect: float, fss: float, angle: float, area: float, fwhm: float, deph: float
) -> QDMasterResult:
    return solve_cross_polarized_v(
        drive_lifetime_s=tau_drive,
        detect_lifetime_s=tau_detect,
        fine_structure_splitting=fss,
        dipole_angle=angle,
        pulse_area=area,
        pulse_fwhm_s=fwhm,
        pure_dephasing_rate=deph,
    )


@dataclass(frozen=True, slots=True)
class QDPhotonProperties:
    """量子點光子的物理性質 / physical properties of the emitted photons.

    Attributes:
        efficiency: η_total（光纖端單光子機率 / probability of a photon in the fiber）.
        excitation_probability: p_exc.
        g2: g2(0).
        indistinguishability: M，兩個一般光子的重疊（含聲子邊帶，不含 g2 的損失）/ overlap of two regular
            photons (including the phonon sideband, without the g2 loss).
        indistinguishability_zpl: M_ZPL.
        zpl_fraction: B²(T).
        gamma: γ（1/s）.
        pure_dephasing: γ*(T)（1/s）.
        spectral_diffusion_rate: γ_sd（1/s）.
        temperature_k: T = 0 K + ε.
        extra_photon_fraction: p_b，額外光子（再激發、雷射洩漏）佔發射光子的比例 / share of extra photons
            (re-excitation, laser leakage) among the emitted photons.
    """

    efficiency: float
    excitation_probability: float
    g2: float
    indistinguishability: float
    indistinguishability_zpl: float
    zpl_fraction: float
    gamma: float
    pure_dephasing: float
    spectral_diffusion_rate: float
    temperature_k: float
    extra_photon_fraction: float = 0.0


#: 各精度層級有模型的激發方案 / the excitation schemes each fidelity level models
_SCHEMES_BY_LEVEL: dict[str, tuple[str, ...]] = {
    "L1": ("resonant_pi_pulse", "two_photon"),
    "L2": ("resonant_pi_pulse", "two_photon", "cross_polarized_resonant", "cavity_filtered_detuned"),
}


class QuantumDotSource(PhysicalComponent):
    """量子點單光子源 / quantum-dot single-photon source."""

    type_name: ClassVar[str] = "qd_single_photon_source"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": (
            "source_inefficiency",
            "multiphoton_emission",
            "phonon_dephasing",
            "spectral_diffusion",
            "blinking",
        ),
        "L2": (
            "source_inefficiency",
            "multiphoton_emission",
            "phonon_dephasing",
            "spectral_diffusion",
            "blinking",
        ),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("完美單光子",), assumptions_en=("perfect single photon",)),
        "L1": ValidityDomain(
            ranges={"radiative_lifetime": (30e-12, 2e-9), "excitation.pulse_fwhm": (0.1e-12, 50e-12)},
            assumptions_zh=(
                "效率鏈相乘",
                "再激發造成的雙光子 p(2) ≈ g2 η²/2",
                "頻譜擴散以等效去相位速率表示",
                "弱聲子耦合（B² 接近 1）",
            ),
            assumptions_en=(
                "efficiency chain multiplies",
                "re-excitation two-photon term p(2) ≈ g2 η²/2",
                "spectral diffusion as an effective dephasing rate",
                "weak phonon coupling (B² near 1)",
            ),
            references=("Tomm2021", "Somaschi2016", "IlesSmith2017"),
        ),
        "L2": ValidityDomain(
            ranges={"radiative_lifetime": (30e-12, 2e-9), "excitation.pulse_fwhm": (0.1e-12, 50e-12)},
            assumptions_zh=(
                "高斯脈衝激發：共振二能階、交叉偏振 V 系統（精細結構分裂）或腔中二能階的失諧腔濾波脈衝",
                "Markov 純去相位；失諧方案另含激發誘導去相位 A T Ω²",
                "雙光子激發：基態–激子–雙激子三能階，偵測激子光子",
            ),
            assumptions_en=(
                "Gaussian-pulse excitation: resonant two-level system, cross-polarized V system (fine-structure"
                " splitting), or a detuned cavity-filtered pulse on a two-level system in a cavity",
                "Markovian pure dephasing; the detuned scheme adds excitation-induced dephasing A T Ω²",
                "two-photon excitation: the ground–exciton–biexciton ladder, detecting the exciton photon",
            ),
            references=("Kiraz2004", "Fischer2016", "Tomm2021", "Somaschi2016"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = (
        "source_efficiency",
        "source_g2",
        "source_dephasing",
        "spectral_mismatch",
        "photon_bandwidth",
    )

    # ------------------------------------------------------------------ helpers
    def temperature(self, params: ParamMap, env: EnvironmentSample) -> float:
        """T = 0 K + ε：runtime ≻ ``<id>.temperature`` ≻ ``cryo_temperature`` ≻ 預設 / default."""
        t = self._opt(params, "temperature")
        if t is not None:
            return t
        key = f"{self.id}.temperature"
        if env.has(key):
            return env.scalar(key, DEFAULT_CRYO_TEMPERATURE_K)
        return env.scalar("cryo_temperature", DEFAULT_CRYO_TEMPERATURE_K)

    def pure_dephasing(self, params: ParamMap, temperature_k: float) -> float:
        """γ*(T) = γ*_0 + a_ph T^q_ph."""
        g0 = self._opt(params, "pure_dephasing_rate_0K") or 0.0
        a = self._opt(params, "pure_dephasing_temperature_coefficient") or 0.0
        q = self._opt(params, "pure_dephasing_temperature_exponent")
        q = 1.0 if q is None else q
        return float(g0 + a * max(temperature_k, 0.0) ** q)

    def zpl_fraction(self, params: ParamMap, temperature_k: float) -> float:
        """B²(T)；``phonon.model = none`` 或缺參數時為 1 / 1 without a phonon model."""
        if self.settings.get("phonon.model", "super_ohmic") == "none":
            return 1.0
        alpha = self._opt(params, "phonon.alpha")
        wc = self._opt(params, "phonon.omega_c")
        if alpha is None or wc is None:
            return 1.0
        return phonon_zpl_fraction(alpha, wc, temperature_k)

    def spectral_diffusion_rate(self, params: ParamMap, gamma: float, delay_s: float | None) -> float:
        """γ_sd = σ_ω²(1 − ρ(Δt))/γ."""
        sd = self._opt(params, "spectral_diffusion_std") or 0.0
        if sd <= 0.0:
            return 0.0
        tau = self._opt(params, "spectral_diffusion_correlation_time")
        rho = 0.0 if tau is None or delay_s is None else math.exp(-abs(delay_s) / tau)
        sw = 2.0 * math.pi * sd
        return sw * sw * (1.0 - rho) / gamma

    def _area(self, params: ParamMap, env: EnvironmentSample) -> float | None:
        area = self._opt(params, "excitation.pulse_area")
        f = env.scalar(f"{self.id}.pump_power_factor", 1.0)
        if area is None:
            return None if f == 1.0 else math.pi * math.sqrt(max(f, 0.0))
        return area * math.sqrt(max(f, 0.0))

    def scheme(self) -> str:
        """激發方案（runtime ``excitation.scheme``）/ excitation scheme."""
        return self.settings.get("excitation.scheme", "resonant_pi_pulse")

    def _modelled_scheme(self) -> str:
        """目前精度層級有模型的激發方案；否則 PHYS-E002（不可默默當成共振激發）/ the excitation scheme when the
        fidelity level models it, otherwise PHYS-E002 (never silently computed as resonant excitation)."""
        scheme = self.scheme()
        known = _SCHEMES_BY_LEVEL[self.fidelity]
        if scheme in known:
            return scheme
        levels = [lv for lv, names in _SCHEMES_BY_LEVEL.items() if scheme in names]
        raise PhysicsError(
            "PHYS-E002",
            f"{self.id}：精度層級 {self.fidelity} 沒有激發方案 '{scheme}' 的模型（可用：{', '.join(known)}）",
            f"{self.id}: fidelity {self.fidelity} has no model for the excitation scheme '{scheme}' "
            f"(available: {', '.join(known)})",
            f"改用精度層級 {'、'.join(levels)}" if levels else "改用其他激發方案",
            f"use fidelity {', '.join(levels)}" if levels else "choose another excitation scheme",
        )

    def _l2_solve(
        self, params: ParamMap, env: EnvironmentSample, delay_s: float | None, t_p: float
    ) -> QDMasterResult:
        """依激發方案解 L2 主方程式 / solve the L2 master equation for the excitation scheme.

        * ``cross_polarized_resonant``：V 系統，``emission_probability`` = 偵測偏振的 p_X。
        * ``cavity_filtered_detuned``：腔中二能階；未給 ``excitation.pulse_area`` 時取第一個 Rabi 峰
          （論文的工作點），泵浦漂移 f 使面積乘 √f。
        * ``two_photon``：三能階 G–X–XX（雙激子，spec §7.10 L2）；未給面積時取 X 光子的第一個 Rabi 峰，
          泵浦漂移使面積乘 √f / the G–X–XX ladder; without an area, the first Rabi peak of the X photon.
        * 其他：共振二能階 / otherwise the resonant two-level system.
        """
        tau = self._get(params, "radiative_lifetime")
        temp = self.temperature(params, env)
        g_sd = self.spectral_diffusion_rate(params, 1.0 / tau, delay_s)
        deph = self.pure_dephasing(params, temp) + g_sd
        area = self._area(params, env)
        scheme = self._modelled_scheme()
        two_pi = 2.0 * math.pi
        if scheme == "cross_polarized_resonant":
            angle = self._opt(params, "dipole_angle")
            return _l2_cross(
                tau,
                self._get(params, "orthogonal_polarization_lifetime"),
                two_pi * self._get(params, "fine_structure_splitting"),
                DEFAULT_DIPOLE_ANGLE if angle is None else angle,
                math.pi if area is None else area,
                t_p,
                deph,
            )
        if scheme == "two_photon":
            bkey: _BiexcitonKey = (
                tau,
                self._get(params, "biexciton_lifetime"),
                two_pi * self._get(params, "biexciton_binding_energy"),
                t_p,
                deph,
            )
            if self._opt(params, "excitation.pulse_area") is None:
                f = env.scalar(f"{self.id}.pump_power_factor", 1.0)
                area = _biexciton_peak(bkey) * math.sqrt(max(f, 0.0))
            assert area is not None
            return _l2_biexciton(bkey, area)
        if scheme == "cavity_filtered_detuned":
            key: _CavityKey = (
                two_pi * self._get(params, "cavity.coupling_g"),
                two_pi * self._get(params, "cavity.linewidth"),
                two_pi * (self._opt(params, "cavity.nonresonant_linewidth") or 0.0),
                two_pi * self._get(params, "excitation.laser_detuning"),
                two_pi * self._get(params, "excitation.filter_detuning"),
                two_pi * self._get(params, "excitation.filter_linewidth"),
                t_p,
                self._opt(params, "eid_coefficient") or 0.0,
                temp,
                deph,
            )
            if self._opt(params, "excitation.pulse_area") is None:
                f = env.scalar(f"{self.id}.pump_power_factor", 1.0)
                area = _cavity_peak(key) * math.sqrt(max(f, 0.0))
            return _l2_cavity(key, area)
        return _l2(tau, deph, math.pi if area is None else area, t_p)

    def _cascade_lifetime(self, params: ParamMap) -> float | None:
        """雙光子激發時的雙激子壽命（其他方案為 None）/ biexciton lifetime under two-photon excitation."""
        if self.scheme() != "two_photon":
            return None
        return self._opt(params, "biexciton_lifetime")

    def effects_included(self) -> tuple[str, ...]:
        """依設定加入的效應：雙激子串聯的時間抖動、遠端量子點的調諧殘差 / effects added by the
        configuration: the cascade's timing jitter and the remote-dot tuning residual (spec §7.10)."""
        out = list(super().effects_included())
        if self.fidelity in ("L1", "L2"):
            try:
                params = self.parameters()
            except PhysicsError:  # 未綁定裝置：只有層級的效應 / unbound: the level's effects only
                return tuple(out)
            if self._cascade_lifetime(params) is not None and "timing_jitter" not in out:
                out.append("timing_jitter")
            if (self._opt(params, "stark_tuning_residual") or 0.0) > 0.0:
                out.append("remote_source_mismatch")
        return check_effects(out)

    def _chain(self, params: ParamMap) -> float:
        eta = 1.0
        for name in (
            "beta_factor",
            "cavity_outcoupling_efficiency",
            "fiber_coupling_efficiency",
            "filter_efficiency",
        ):
            v = self._opt(params, name)
            eta *= 1.0 if v is None else v
        return eta

    def properties(
        self, params: ParamMap, env: EnvironmentSample | None = None, delay_s: float | None = None
    ) -> QDPhotonProperties:
        """光子性質；``delay_s`` 為比較的兩光子時間差（頻譜擴散）/ photon properties.

        Args:
            params: 參數 / parameters.
            env: 環境樣本 / environment sample.
            delay_s: HOM 兩光子的發射時間差 / emission-time separation of the two photons.
        """
        env = env if env is not None else EnvironmentSample()
        if self.fidelity == "L0":
            return QDPhotonProperties(1.0, 1.0, 0.0, 1.0, 1.0, 1.0, math.inf, 0.0, 0.0, 0.0)
        temp = self.temperature(params, env)
        tau = self._get(params, "radiative_lifetime")
        gamma = 1.0 / tau
        g_star = self.pure_dephasing(params, temp)
        g_sd = self.spectral_diffusion_rate(params, gamma, delay_s)
        b2 = self.zpl_fraction(params, temp)
        area = self._area(params, env)
        t_p = self._opt(params, "excitation.pulse_fwhm") or DEFAULT_PULSE_FWHM_S
        leak = self._opt(params, "laser_leakage_fraction") or 0.0
        g2_qd = self.intrinsic_g2(params, env, delay_s=delay_s)
        if self.fidelity == "L2":
            res = self._l2_solve(params, env, delay_s, t_p)
            p_exc = min(res.emission_probability, 1.0)
            extra = 0.5 * g2_qd * res.emission_probability
            # M_tot 含額外光子的損失 (1 − p_b)²，除去後才是一般光子的 M / M_tot contains the loss (1 − p_b)²
            # by the extra photons; without it, M of the regular photons
            m_zpl = min(res.indistinguishability / (1.0 - extra) ** 2, 1.0) if extra < 1.0 else 0.0
        else:
            p_exc = 1.0 if area is None else math.sin(area / 2.0) ** 2
            m_zpl = gamma / (gamma + 2.0 * g_star + 2.0 * g_sd)
            tau_xx = self._cascade_lifetime(params)
            if tau_xx is not None:
                # 雙激子串聯的發射時間抖動：M × γ_XX/(γ_XX + γ_X)（Simon & Poizat 2005）/ cascade jitter
                m_zpl *= tau / (tau + tau_xx)
            extra = 0.5 * g2_qd * p_exc
        g2 = min(g2_qd + 2.0 * leak, 1.0)
        extra = min(extra + leak, 1.0)
        eta = p_exc * self._chain(params)
        filtered = self.settings.get("psb_filter", "false") == "true"
        if filtered:
            eta *= b2
            m = m_zpl
        else:
            m = b2 * b2 * m_zpl
        return QDPhotonProperties(eta, p_exc, g2, m, m_zpl, b2, gamma, g_star, g_sd, temp, extra)

    def intrinsic_g2(
        self,
        params: ParamMap,
        env: EnvironmentSample | None = None,
        *,
        pulse_fwhm_s: float | None = None,
        delay_s: float | None = None,
    ) -> float:
        """量子點本身的 g2(0)（不含雷射洩漏）/ the QD's own g2(0), without laser leakage.

        * L1：g2 = c_re · t_p / τ（再激發係數 c_re）/ re-excitation coefficient model.
        * L2：脈衝激發主方程式的 g2（依激發方案、脈寬 t_p、脈衝面積、去相位）/ the pulsed
          master-equation g2, which depends on the excitation scheme, pulse width, area and dephasing.

        Args:
            pulse_fwhm_s: 以此脈寬取代 ``excitation.pulse_fwhm``（供實驗注入反解）/ evaluate at this
                pulse width instead of ``excitation.pulse_fwhm`` (used to invert injections).
            delay_s: 頻譜擴散的兩光子時間差 / emission-time separation for spectral diffusion.
        """
        if self.fidelity == "L0":
            return 0.0
        self._modelled_scheme()
        env = env if env is not None else EnvironmentSample()
        tau = self._get(params, "radiative_lifetime")
        t_p = pulse_fwhm_s
        if t_p is None:
            t_p = self._opt(params, "excitation.pulse_fwhm") or DEFAULT_PULSE_FWHM_S
        if self.fidelity == "L2":
            return float(self._l2_solve(params, env, delay_s, t_p).g2)
        c_re = self._opt(params, "reexcitation_coefficient")
        c_re = DEFAULT_REEXCITATION if c_re is None else c_re
        return c_re * t_p / tau

    # ------------------------------------------------------------------ public API
    def efficiency(self, params: ParamMap, env: EnvironmentSample | None = None) -> float:
        """η_total（L0 = 1）/ total efficiency into the fiber."""
        return self.properties(params, env).efficiency

    def g2(self, params: ParamMap, env: EnvironmentSample | None = None) -> float:
        """g2(0)."""
        return self.properties(params, env).g2

    def indistinguishability(
        self, params: ParamMap, env: EnvironmentSample | None = None, delay_s: float | None = None
    ) -> float:
        """M：兩個一般光子的重疊，不含 g2 的損失 / overlap of two regular photons, without the g2 loss."""
        return self.properties(params, env, delay_s).indistinguishability

    def stark_shift(self, params: ParamMap) -> float:
        """Stark 頻移（Hz）：``stark_tuning``（頻率指令）+ k · ``stark_voltage`` / Stark shift in Hz."""
        shift = self._opt(params, "stark_tuning") or 0.0
        volts = self._opt(params, "stark_voltage")
        if volts:
            k = self._opt(params, "stark_tuning_coefficient")
            if k is None:
                raise PhysicsError(
                    "PHYS-E001",
                    f"{self.id} 有 stark_voltage 但沒有 stark_tuning_coefficient",
                    f"{self.id} has stark_voltage but no stark_tuning_coefficient",
                    "在 design 加上 stark_tuning_coefficient（Hz/V），或直接以 stark_tuning 給頻移",
                    "add stark_tuning_coefficient (Hz/V) in design, or give the shift directly as "
                    "stark_tuning",
                )
            shift += k * volts
        return shift

    def center_frequency(self, params: ParamMap, wavelength_m: float) -> float:
        """光子中心頻率 ν = c/λ + 校正偏移 + Stark 頻移（Hz）/ photon centre frequency.

        λ 含製程抽樣的偏差：不同量子點的中心頻率不同，必須以 Stark 調諧對齊（spec §7.10）。
        λ includes the sampled fabrication deviation: different dots differ and must be aligned with
        Stark tuning (spec §7.10).
        """
        return (
            C_LIGHT / wavelength_m
            + (self._opt(params, "center_frequency_offset") or 0.0)
            + self.stark_shift(params)
        )

    def hom_visibility(
        self, params: ParamMap, env: EnvironmentSample | None = None, delay_s: float | None = None
    ) -> float:
        """HOM 可見度 V = M (1 − p_b)² − g2；π 脈衝時 ≈ M − (1 + M) g2（Ollivier et al., PRL 126, 063602
        (2021)）/ HOM visibility; ≈ M − (1 + M) g2 for a π pulse.

        兩個一般光子的重疊 M 乘上兩邊都是一般光子的機率，扣掉同一發射的兩個光子造成的符合計數。
        The overlap M of two regular photons times the probability that both are regular, minus the
        coincidences from two photons of one emission.
        """
        p = self.properties(params, env, delay_s)
        return p.indistinguishability * (1.0 - p.extra_photon_fraction) ** 2 - p.g2

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> SourceEmission:
        lam = self._opt(params, "wavelength") or wavelength_m
        if self.fidelity == "L0":
            return SourceEmission(
                ("out",),
                {(1,): 1.0},
                {"out": ""},
                lam,
                0.0,
                self.id,
                self.fidelity,
                (),
                internal={"indistinguishability": 1.0},
            )
        # 有相關時間時，頻譜擴散是環境的 OU 過程 ``<id>.frequency_offset``（發射頻率隨它移動），不可再算進 M；
        # 同一個 shot 內的光子共用該值。沒有相關時間時沒有這個過程，M 含完整的擴散損失。
        # With a correlation time, spectral diffusion is the environment's OU process
        # ``<id>.frequency_offset`` (it moves the emission frequency) and must not enter M again; photons of
        # one shot share its value. Without one there is no such process and M carries the full loss.
        ou = self._opt(params, "spectral_diffusion_correlation_time") is not None
        p = self.properties(params, env, delay_s=0.0 if ou else None)
        if env.scalar(f"{self.id}.blink_state", 1.0) < 0.5:
            dist: dict[tuple[int, ...], float] = {(0,): 1.0}
        else:
            p2 = p.g2 * p.efficiency * p.efficiency / 2.0
            p1 = p.efficiency * (1.0 - p2)
            dist = {(0,): max(1.0 - p1 - p2, 0.0), (1,): p1, (2,): p2}
        internal = {
            "indistinguishability": p.indistinguishability,
            "extra_photon_fraction": p.extra_photon_fraction,
            "zpl_fraction": p.zpl_fraction,
            "linewidth_hz": (p.gamma + 2.0 * p.pure_dephasing) / (2.0 * math.pi),
            "frequency_offset_hz": env.scalar(f"{self.id}.frequency_offset", 0.0)
            + env.scalar(f"{self.id}.tuning_offset", 0.0),
            "center_frequency_hz": self.center_frequency(params, lam),
        }
        return SourceEmission(
            ("out",),
            dist,
            {"out": ""},
            lam,
            1.0 / p.gamma,
            self.id,
            self.fidelity,
            self.effects_included(),
            internal=internal,
        )

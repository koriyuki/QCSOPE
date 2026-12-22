"""離子阱元件的物理模型（spec §6.5 ``PhysicalComponent``，回傳 ``Hamiltonian``）。

Physics models of the trapped-ion components (spec §6.5, returning ``Hamiltonian`` actions).

不使用任何理想閘矩陣 / no ideal gate matrix is used.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray
from scipy.stats import poisson

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import Hamiltonian, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

__all__ = ["MODELS", "FluorescenceDetector", "IonTrap", "RamanLaser", "TrappedIon", "lamb_dicke"]

ComplexArray = NDArray[np.complex128]
TWO_PI = 2.0 * math.pi
HBAR = 1.054_571_817e-34
AMU = 1.660_539_066_60e-27
#: 物種 → 質量（amu）/ species → mass (amu)
MASS_AMU = {"171Yb+": 170.936_323, "40Ca+": 39.962_591}

_SIGMA_X = np.array([[0, 1], [1, 0]], dtype=np.complex128)
_SIGMA_Y = np.array([[0, -1j], [1j, 0]], dtype=np.complex128)
_SIGMA_Z = np.array([[1, 0], [0, -1]], dtype=np.complex128)


#: 適用假設的中文 / Chinese text of the validity assumptions
_ZH = {
    "closed two-level system": "封閉二能階系統",
    "Markovian dephasing": "馬可夫失相",
    "ground-state cooled": "冷卻到運動基態",
    "centre-of-mass mode only": "只保留質心模",
    "thermal state after cooling": "冷卻後的熱態",
    "Markovian heating": "馬可夫加熱",
    "heating rate scales as (T/T_ref)^β with the electrode temperature": "加熱率隨電極溫度以 (T/T_ref)^β 縮放",
    "Lamb-Dicke regime": "Lamb–Dicke 區域",
    "resolved sidebands": "可解析邊帶",
    "off-resonant carrier neglected": "忽略非共振載波",
    "differential AC Stark shift proportional to the Rabi frequency": "差分 AC Stark 位移與 Rabi 頻率成正比",
    "ideal state discrimination": "理想的態判別",
    "Poisson counts": "泊松計數",
    "no depumping": "無去泵浦",
    "single depumping channel to the dark state": "單一去泵浦通道（到暗態）",
}


def _dom(*en: str, ranges: Mapping[str, tuple[float, float]] | None = None) -> ValidityDomain:
    return ValidityDomain(
        ranges=dict(ranges or {}), assumptions_en=en, assumptions_zh=tuple(_ZH[e] for e in en)
    )


def lamb_dicke(
    wavelength_m: float, beam_angle_rad: float, mass_kg: float, mode_hz: float, n_ions: int
) -> float:
    """質心模的 Lamb–Dicke 參數 η = Δk √(ħ/(2 N m ω)) / centre-of-mass Lamb–Dicke parameter."""
    dk = 2.0 * (TWO_PI / wavelength_m) * math.sin(0.5 * beam_angle_rad)
    return dk * math.sqrt(HBAR / (2.0 * n_ions * mass_kg * TWO_PI * mode_hz))


class TrappedIon(PhysicalComponent):
    """離子 qubit：旋轉框架中的二能階（Pauli 算符是自旋算符，不是閘）/ the two-level ion qubit.

    H = 2π(Ω/2)(cos φ σ_x + sin φ σ_y)（控制 ``drive_x``、``drive_y``，Hz）；L1 加入 √(1/(2T2)) σ_z。
    """

    type_name: ClassVar[str] = "trapped_ion"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L0": (), "L1": ("trapped_ion:spin_dephasing",)}
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _dom("closed two-level system"),
        # 馬可夫失相：T2 遠大於閘時間（µs–ms）/ Markovian dephasing: T2 far above gate times
        "L1": _dom("Markovian dephasing", ranges={"t2": (1e-4, math.inf)}),
    }

    def mass_kg(self) -> float:
        return MASS_AMU[self.settings.get("species", "171Yb+")] * AMU

    def dephasing_rate(self, params: ParamMap) -> float:
        if self.fidelity == "L0":
            return 0.0
        t2 = self._get(params, "t2", math.inf)
        return 0.0 if math.isinf(t2) else 1.0 / t2

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del env, wavelength_m
        g = self.dephasing_rate(params)
        coll = (math.sqrt(0.5 * g) * _SIGMA_Z,) if g > 0 else ()
        return Hamiltonian(
            (2,),
            (self.id,),
            np.zeros((2, 2), dtype=np.complex128),
            {"drive_x": TWO_PI * 0.5 * _SIGMA_X, "drive_y": TWO_PI * 0.5 * _SIGMA_Y},
            coll,
            "rotating at the qubit frequency",
        )


class IonTrap(PhysicalComponent):
    """質心聲子模：H = 0（交互作用表象），L1 加熱 √ṅ a、√ṅ a†，初始熱態 n̄；L2 的 ṅ 隨電極溫度縮放：
    ṅ(T) = ṅ_ref (T/T_ref)^β（T 取環境樣本的元件溫度或晶片溫度，Brownnutt 2015）。

    Centre-of-mass phonon mode in the interaction picture; L1 adds heating and a thermal initial state;
    L2 scales the heating rate with the electrode temperature from the environment sample.
    """

    type_name: ClassVar[str] = "ion_trap"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    #: L2 的溫度縮放需要 β（沒有通用值，Brownnutt 2015 的量測散布在 1–4）；L0/L1 不需要，所以 design 層
    #: 選填 / L2's temperature scaling needs β (no universal value; measurements span 1–4); L0/L1 do not
    required_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L2": ("heating_temperature_exponent",)}
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("trapped_ion:motional_heating", "trapped_ion:thermal_motion"),
        "L2": (
            "trapped_ion:motional_heating",
            "trapped_ion:thermal_motion",
            "trapped_ion:temperature_scaled_heating",
        ),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _dom("ground-state cooled", "centre-of-mass mode only"),
        # 冷卻後 n̄ ≤ 1 使 η²(2n̄+1) ≪ 1（Lamb–Dicke）/ n̄ ≤ 1 after cooling keeps η²(2n̄+1) ≪ 1
        "L1": _dom(
            "thermal state after cooling",
            "Markovian heating",
            "centre-of-mass mode only",
            ranges={"mean_phonons": (0.0, 1.0)},
        ),
        # β 的文獻範圍 1–4、參考溫度 4–400 K / literature β 1–4, reference temperatures 4–400 K
        "L2": _dom(
            "thermal state after cooling",
            "Markovian heating",
            "heating rate scales as (T/T_ref)^β with the electrode temperature",
            "centre-of-mass mode only",
            ranges={
                "mean_phonons": (0.0, 1.0),
                "heating_temperature_exponent": (1.0, 4.0),
                "heating_reference_temperature": (4.0, 400.0),
            },
        ),
    }

    def cutoff(self, params: ParamMap) -> int:
        return round(self._get(params, "phonon_cutoff", 12.0))

    def mean_phonons(self, params: ParamMap) -> float:
        return 0.0 if self.fidelity == "L0" else self._get(params, "mean_phonons", 0.0)

    def heating_rate(self, params: ParamMap, env: EnvironmentSample | None = None) -> float:
        """ṅ（quanta/s）；L2 依環境溫度縮放 / heating rate, temperature-scaled at L2."""
        if self.fidelity == "L0":
            return 0.0
        rate = self._get(params, "heating_rate", 0.0)
        if self.fidelity == "L2" and env is not None and rate > 0:
            t_ref = self._get(params, "heating_reference_temperature", 300.0)
            beta = self._get(params, "heating_temperature_exponent")
            rate *= (self.temperature(params, env) / t_ref) ** beta
        return rate

    def thermal_state(self, params: ParamMap) -> NDArray[np.float64]:
        """截斷的熱分布 p(n) / truncated thermal distribution."""
        d = self.cutoff(params)
        nb = self.mean_phonons(params)
        if nb <= 0:
            out = np.zeros(d)
            out[0] = 1.0
            return out
        r = nb / (1.0 + nb)
        p = (1.0 - r) * r ** np.arange(d)
        return np.asarray(p / p.sum())

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del wavelength_m
        d = self.cutoff(params)
        a = np.diag(np.sqrt(np.arange(1, d, dtype=np.float64)), 1).astype(np.complex128)
        h = self.heating_rate(params, env)
        coll = (math.sqrt(h) * a, math.sqrt(h) * a.conj().T) if h > 0 else ()
        return Hamiltonian(
            (d,), (self.id,), np.zeros((d, d), dtype=np.complex128), {}, coll, "interaction picture"
        )


class RamanLaser(PhysicalComponent):
    """Raman 光束對：Rabi 頻率上限、Lamb–Dicke 參數與自發散射率；L2 加入差分 AC Stark 位移
    δ_AC = κ Ω（κ = ``light_shift_per_rabi``，Ozeri 2007），光束開啟時作用在被照射的離子上。

    Raman beam pair; L2 adds the differential AC Stark shift δ_AC = κ Ω on the illuminated ions while a
    beam is on.
    """

    type_name: ClassVar[str] = "raman_laser"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    #: L2 的差分 AC Stark 位移需要 κ = δ_AC/Ω（依雷射失諧而定，沒有通用值）/ L2's differential AC Stark
    #: shift needs κ = δ_AC/Ω (detuning-dependent, no universal value)
    required_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L2": ("light_shift_per_rabi",)}
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("trapped_ion:debye_waller", "trapped_ion:spontaneous_raman_scattering"),
        "L2": (
            "trapped_ion:debye_waller",
            "trapped_ion:spontaneous_raman_scattering",
            "trapped_ion:ac_stark_shift",
        ),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _dom("Lamb-Dicke regime", "resolved sidebands"),
        # 散射當微擾（每 Rabi 週期 ≤ 1e-3）/ scattering as a perturbation (≤ 1e-3 per Rabi cycle)
        "L1": _dom(
            "resolved sidebands",
            "off-resonant carrier neglected",
            ranges={"scattering_per_rabi_cycle": (0.0, 1e-3)},
        ),
        # AC Stark 線性於 Ω 只在 |κ| ≤ 0.1 / the AC Stark shift is linear in Ω only for |κ| ≤ 0.1
        "L2": _dom(
            "resolved sidebands",
            "off-resonant carrier neglected",
            "differential AC Stark shift proportional to the Rabi frequency",
            ranges={"scattering_per_rabi_cycle": (0.0, 1e-3), "light_shift_per_rabi": (-0.1, 0.1)},
        ),
    }

    def light_shift_ratio(self, params: ParamMap) -> float:
        """κ = δ_AC / Ω；L0/L1 為 0 / zero below L2."""
        return self._get(params, "light_shift_per_rabi") if self.fidelity == "L2" else 0.0

    def eta(self, params: ParamMap, mass_kg: float, mode_hz: float, n_ions: int) -> float:
        return lamb_dicke(
            self._get(params, "wavelength"),
            self._get(params, "beam_angle", math.pi),
            mass_kg,
            mode_hz,
            n_ions,
        )

    def scattering_rate(self, params: ParamMap, rabi_hz: float) -> float:
        """自發 Raman 散射率（1/s），與 Rabi 頻率成正比 / spontaneous scattering rate ∝ Rabi frequency."""
        if self.fidelity == "L0":
            return 0.0
        return self._get(params, "scattering_per_rabi_cycle", 0.0) * abs(rabi_hz)

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del params, env, wavelength_m
        return Hamiltonian((1,), (self.id,), np.zeros((1, 1), dtype=np.complex128))


class FluorescenceDetector(PhysicalComponent):
    """螢光偵測：泊松計數與閾值 / Poisson counts and a threshold."""

    type_name: ClassVar[str] = "fluorescence_detector"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("trapped_ion:detection_error",),
        "L2": ("trapped_ion:detection_error", "trapped_ion:depumping"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _dom("ideal state discrimination"),
        # 泊松計數需暗計數遠低於明態計數率 / Poisson counts with darks far below the bright rate
        "L1": _dom("Poisson counts", "no depumping", ranges={"dark_count_rate": (0.0, 1e4)}),
        # 單一去泵浦通道：去泵浦率遠低於散射率 / one depumping channel, far slower than scattering
        "L2": _dom(
            "Poisson counts",
            "single depumping channel to the dark state",
            ranges={"dark_count_rate": (0.0, 1e4), "depumping_rate": (0.0, 1e4)},
        ),
    }

    def assignment(self, params: ParamMap, scattering_rate: float) -> tuple[float, float]:
        """(P(讀 1 | 暗態 0), P(讀 0 | 明態 1)) / assignment errors.

        L2：明態在時刻 s ~ γ e^{−γ s} 被泵到暗態後只剩暗計數，計數為 Poisson(η_c R s + μ_d)，
        對 s 以 Gauss–Legendre 求積 / at L2 the bright ion is depumped at s ~ γ e^{−γs}, after which only
        dark counts accrue; the mixture over s is integrated by Gauss–Legendre quadrature.
        """
        if self.fidelity == "L0":
            return 0.0, 0.0
        t = self._get(params, "detection_time")
        mu_d = self._get(params, "dark_count_rate", 0.0) * t
        rate_b = self._get(params, "collection_efficiency") * scattering_rate
        k = round(self._get(params, "threshold", 1.0))
        e_dark = float(poisson.sf(k - 1, mu_d)) if mu_d > 0 else 0.0
        e_bright = float(poisson.cdf(k - 1, rate_b * t + mu_d))
        gamma = self._get(params, "depumping_rate", 0.0) if self.fidelity == "L2" else 0.0
        if gamma > 0:
            x, w = np.polynomial.legendre.leggauss(64)
            s = 0.5 * t * (x + 1.0)
            dens = gamma * np.exp(-gamma * s) * 0.5 * t
            early = float(np.sum(w * dens * poisson.cdf(k - 1, rate_b * s + mu_d)))
            e_bright = math.exp(-gamma * t) * e_bright + early
        return e_dark, e_bright

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del params, env, wavelength_m
        return Hamiltonian((1,), (self.id,), np.zeros((1, 1), dtype=np.complex128))


MODELS: dict[str, type[PhysicalComponent]] = {
    "trapped_ion": TrappedIon,
    "ion_trap": IonTrap,
    "raman_laser": RamanLaser,
    "fluorescence_detector": FluorescenceDetector,
}

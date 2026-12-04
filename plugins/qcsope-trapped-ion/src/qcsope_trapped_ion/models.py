"""離子阱元件的物理模型（spec §6.5 ``PhysicalComponent``，回傳 ``Hamiltonian``）。

Physics models of the trapped-ion components (spec §6.5, returning ``Hamiltonian`` actions).

不使用任何理想閘矩陣 / no ideal gate matrix is used.
"""

from __future__ import annotations

import math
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


def _dom(*en: str) -> ValidityDomain:
    return ValidityDomain(assumptions_en=en, assumptions_zh=en)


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
        "L1": _dom("Markovian dephasing"),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("spin_dephasing",)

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
    """質心聲子模：H = 0（交互作用表象），L1 加熱 √ṅ a、√ṅ a†，初始熱態 n̄。

    Centre-of-mass phonon mode in the interaction picture; L1 adds heating and a thermal initial state.
    """

    type_name: ClassVar[str] = "ion_trap"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("trapped_ion:motional_heating", "trapped_ion:thermal_motion"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _dom("ground-state cooled", "centre-of-mass mode only"),
        "L1": _dom("thermal state after cooling", "Markovian heating", "centre-of-mass mode only"),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("motional_heating",)

    def cutoff(self, params: ParamMap) -> int:
        return round(self._get(params, "phonon_cutoff", 12.0))

    def mean_phonons(self, params: ParamMap) -> float:
        return 0.0 if self.fidelity == "L0" else self._get(params, "mean_phonons", 0.0)

    def heating_rate(self, params: ParamMap) -> float:
        return 0.0 if self.fidelity == "L0" else self._get(params, "heating_rate", 0.0)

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
        del env, wavelength_m
        d = self.cutoff(params)
        a = np.diag(np.sqrt(np.arange(1, d, dtype=np.float64)), 1).astype(np.complex128)
        h = self.heating_rate(params)
        coll = (math.sqrt(h) * a, math.sqrt(h) * a.conj().T) if h > 0 else ()
        return Hamiltonian(
            (d,), (self.id,), np.zeros((d, d), dtype=np.complex128), {}, coll, "interaction picture"
        )


class RamanLaser(PhysicalComponent):
    """Raman 光束對：Rabi 頻率上限、Lamb–Dicke 參數與自發散射率 / Raman beam pair."""

    type_name: ClassVar[str] = "raman_laser"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("trapped_ion:debye_waller", "trapped_ion:spontaneous_raman_scattering"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _dom("Lamb-Dicke regime", "resolved sidebands"),
        "L1": _dom("resolved sidebands", "off-resonant carrier neglected"),
    }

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
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("trapped_ion:detection_error",),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _dom("ideal state discrimination"),
        "L1": _dom("Poisson counts", "no depumping"),
    }

    def assignment(self, params: ParamMap, scattering_rate: float) -> tuple[float, float]:
        """(P(讀 1 | 暗態 0), P(讀 0 | 明態 1)) / assignment errors."""
        if self.fidelity == "L0":
            return 0.0, 0.0
        t = self._get(params, "detection_time")
        mu_d = self._get(params, "dark_count_rate", 0.0) * t
        mu_b = self._get(params, "collection_efficiency") * scattering_rate * t + mu_d
        k = round(self._get(params, "threshold", 1.0))
        return float(poisson.sf(k - 1, mu_d)) if mu_d > 0 else 0.0, float(poisson.cdf(k - 1, mu_b))

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del params, env, wavelength_m
        return Hamiltonian((1,), (self.id,), np.zeros((1, 1), dtype=np.complex128))


MODELS: dict[str, type[PhysicalComponent]] = {
    "trapped_ion": TrappedIon,
    "ion_trap": IonTrap,
    "raman_laser": RamanLaser,
    "fluorescence_detector": FluorescenceDetector,
}

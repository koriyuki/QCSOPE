"""超導元件的物理模型（spec §6.5 ``PhysicalComponent``，回傳 ``Hamiltonian``）。

Physics models of the superconducting components (spec §6.5 ``PhysicalComponent``, returning
``Hamiltonian`` actions).

單位：控制量為頻率（Hz，循環），Hamiltonian 為角頻率（rad/s）/ controls in Hz (cycles), Hamiltonians
in rad/s. 不使用任何理想閘矩陣 / no ideal gate matrix is used.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray
from scipy.special import erfc

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import Hamiltonian, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

__all__ = ["MODELS", "ControlLine", "FluxLine", "ReadoutResonator", "Transmon", "TunableCoupler", "ladder"]

ComplexArray = NDArray[np.complex128]
TWO_PI = 2.0 * math.pi


def ladder(levels: int) -> ComplexArray:
    """截斷的降算符 a（|n−1⟩⟨n| 的係數 √n）/ truncated lowering operator."""
    return np.diag(np.sqrt(np.arange(1, levels, dtype=np.float64)), 1).astype(np.complex128)


class Transmon(PhysicalComponent):
    """Duffing 振子 transmon（自身閒置頻率的旋轉框架）/ Duffing-oscillator transmon (in its idle frame).

    Hamiltonian（rad/s）：H = 2π[(α/2) n(n−1) + δ(t) n + (Ω_I(t)/2)(a + a†) + (Ω_Q(t)/2) i(a† − a)]，
    控制 ``detuning`` = δ、``drive_i`` = Ω_I、``drive_q`` = Ω_Q（Hz）。
    L1 加入 Lindblad 算符 √(1/T1) a 與 √(2/Tφ) n，1/Tφ = 1/T2 − 1/(2T1)。
    """

    type_name: ClassVar[str] = "transmon"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": ("superconducting:leakage",),
        "L1": (
            "superconducting:leakage",
            "superconducting:energy_relaxation",
            "superconducting:pure_dephasing",
            "superconducting:flux_detuning",
        ),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(
            assumptions_en=("closed system", "RWA"), assumptions_zh=("封閉系統", "旋轉波近似")
        ),
        "L1": ValidityDomain(
            ranges={"temperature": (0.0, 0.1)},
            assumptions_en=("Markovian T1/Tφ", "RWA"),
            assumptions_zh=("馬可夫 T1/Tφ", "旋轉波近似"),
            neglected_effects=("thermal_crosstalk",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("energy_relaxation", "pure_dephasing")

    def levels(self, params: ParamMap) -> int:
        return round(self._get(params, "levels", 3.0))

    def anharmonicity_hz(self, params: ParamMap) -> float:
        return self._get(params, "anharmonicity")

    def frequency_hz(self, params: ParamMap, flux: float | None = None) -> float:
        """ω(Φ)/2π = (f_max − α)√|cos πΦ| + α / SQUID tuning."""
        f_max = self._get(params, "max_frequency")
        alpha = self.anharmonicity_hz(params)
        phi = self._get(params, "idle_flux", 0.0) if flux is None else flux
        return (f_max - alpha) * math.sqrt(abs(math.cos(math.pi * phi))) + alpha

    def flux_for_frequency(self, params: ParamMap, f_hz: float) -> float:
        """ω(Φ) 的反函數（0 ≤ Φ ≤ ½）/ inverse of the tuning curve on 0 ≤ Φ ≤ ½."""
        f_max = self._get(params, "max_frequency")
        alpha = self.anharmonicity_hz(params)
        x = (f_hz - alpha) / (f_max - alpha)
        if not 0.0 <= x <= 1.0:
            raise ValueError(f"{self.id}: {f_hz:.6g} Hz is outside the tuning range / 超出調頻範圍")
        return math.acos(x * x) / math.pi

    def rates(self, params: ParamMap) -> tuple[float, float]:
        """(Γ1, Γφ)（1/s）；L0 為 0 / relaxation and pure-dephasing rates (zero at L0)."""
        if self.fidelity == "L0":
            return 0.0, 0.0
        t1 = self._get(params, "t1", math.inf)
        t2 = self._get(params, "t2", math.inf)
        g1 = 0.0 if math.isinf(t1) else 1.0 / t1
        gphi = max((0.0 if math.isinf(t2) else 1.0 / t2) - 0.5 * g1, 0.0)
        return g1, gphi

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del env, wavelength_m
        d = self.levels(params)
        a = ladder(d)
        n = a.conj().T @ a
        alpha = self.anharmonicity_hz(params)
        h0 = TWO_PI * 0.5 * alpha * (n @ n - n)
        g1, gphi = self.rates(params)
        coll: list[ComplexArray] = []
        if g1 > 0:
            coll.append(math.sqrt(g1) * a)
        if gphi > 0:
            coll.append(math.sqrt(2.0 * gphi) * n)
        return Hamiltonian(
            (d,),
            (self.id,),
            np.asarray(h0, dtype=np.complex128),
            {
                "detuning": TWO_PI * n,
                "drive_i": TWO_PI * 0.5 * (a + a.conj().T),
                "drive_q": TWO_PI * 0.5j * (a.conj().T - a),
            },
            tuple(coll),
            f"rotating at the idle frequency {self.frequency_hz(params):.6g} Hz",
        )


class TunableCoupler(PhysicalComponent):
    """可調耦合器：H = 2π g(t)(a†b + ab†)，g = u · g_max + g_res（u ∈ [0, 1]）。

    Tunable coupler: H = 2π g(t)(a†b + ab†) with g = u · g_max + g_res. 在兩個 qubit 各自的閒置框架中，
    交換項帶相位 e^{±iΔt}（Δ = 閒置頻率差），由模擬器處理 / in the qubits' idle frames the exchange term
    carries e^{±iΔt}, handled by the simulator.
    """

    type_name: ClassVar[str] = "tunable_coupler"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": ("superconducting:leakage",),
        "L1": ("superconducting:leakage",),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(
            assumptions_en=("coupler adiabatically eliminated",), assumptions_zh=("耦合器絕熱消去",)
        ),
        "L1": ValidityDomain(
            assumptions_en=("coupler adiabatically eliminated",), assumptions_zh=("耦合器絕熱消去",)
        ),
    }

    def coupling_hz(self, params: ParamMap, u: float) -> float:
        g_res = self._get(params, "residual_coupling", 0.0)
        return float(u) * self._get(params, "max_coupling") + g_res

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del env, wavelength_m
        d = int(self.settings.get("levels", "3"))
        a = ladder(d)
        eye = np.eye(d, dtype=np.complex128)
        a1, a2 = np.kron(a, eye), np.kron(eye, a)
        x = np.asarray(a1.conj().T @ a2 + a1 @ a2.conj().T, dtype=np.complex128)
        g_res = self._get(params, "residual_coupling", 0.0)
        return Hamiltonian(
            (d, d),
            (self.settings.get("qubit_a", "a"), self.settings.get("qubit_b", "b")),
            np.asarray(TWO_PI * g_res * x, dtype=np.complex128),
            {"coupling": np.asarray(TWO_PI * self._get(params, "max_coupling") * x, dtype=np.complex128)},
            (),
            "lab-frame exchange (before the idle-frame transformation)",
        )


class ReadoutResonator(PhysicalComponent):
    """色散讀出：判別錯誤 ε = ½ erfc(SNR/(2√2))，SNR = 2√(2ηκ n̄ τ) |sin φ|，φ = arctan(2χ/κ)。

    Dispersive readout: assignment error from the IQ-blob separation; relaxation during the
    integration adds P(1→0) ≈ τ/(2T1). L0 是理想讀出 / L0 is ideal readout.
    """

    type_name: ClassVar[str] = "readout_resonator"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("superconducting:readout_assignment_error", "superconducting:readout_relaxation"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_en=("ideal readout",), assumptions_zh=("理想讀出",)),
        "L1": ValidityDomain(
            assumptions_en=("Gaussian IQ blobs", "photon number below critical"),
            assumptions_zh=("高斯 IQ 分布", "光子數低於臨界值"),
        ),
    }

    def snr(self, params: ParamMap) -> float:
        chi = self._get(params, "dispersive_shift")
        kappa = self._get(params, "linewidth")
        n_bar = self._get(params, "readout_photons", 10.0)
        tau = self._get(params, "integration_time", 1e-6)
        eta = self._get(params, "measurement_efficiency", 1.0)
        phi = math.atan(2.0 * chi / kappa)
        return 2.0 * math.sqrt(2.0 * eta * TWO_PI * kappa * n_bar * tau) * abs(math.sin(phi))

    def assignment(self, params: ParamMap, t1_s: float) -> tuple[float, float]:
        """(P(讀 1 | 0), P(讀 0 | 1)) / assignment errors."""
        if self.fidelity == "L0":
            return 0.0, 0.0
        eps = 0.5 * float(erfc(self.snr(params) / (2.0 * math.sqrt(2.0))))
        tau = self._get(params, "integration_time", 1e-6)
        relax = 0.0 if math.isinf(t1_s) else 0.5 * (1.0 - math.exp(-tau / t1_s))
        return eps, min(eps + relax * (1.0 - 2.0 * eps), 1.0)

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del env, wavelength_m
        d = int(self.settings.get("levels", "3"))
        n = np.diag(np.arange(d, dtype=np.float64)).astype(np.complex128)
        # 色散位移 χ σ_z ≈ χ(2n − 1)（在 qubit 空間的作用）/ dispersive shift acting on the qubit
        return Hamiltonian(
            (d,), (self.id,), TWO_PI * self._get(params, "dispersive_shift") * (2 * n - np.eye(d))
        )


class ControlLine(PhysicalComponent):
    """微波控制線（古典）：只提供 Rabi 頻率上限 / classical drive line with a Rabi-frequency limit."""

    type_name: ClassVar[str] = "control_line"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L0": (), "L1": ()}
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_en=("classical drive",), assumptions_zh=("古典驅動",)),
        "L1": ValidityDomain(assumptions_en=("classical drive",), assumptions_zh=("古典驅動",)),
    }

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del params, env, wavelength_m
        return Hamiltonian((1,), (self.id,), np.zeros((1, 1), dtype=np.complex128))


class FluxLine(PhysicalComponent):
    """磁通偏壓線（古典）：只提供磁通上限 / classical flux bias line with a flux limit."""

    type_name: ClassVar[str] = "flux_line"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L0": (), "L1": ()}
    validity_domains: ClassVar[dict[str, ValidityDomain]] = ControlLine.validity_domains

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del params, env, wavelength_m
        return Hamiltonian((1,), (self.id,), np.zeros((1, 1), dtype=np.complex128))


MODELS: dict[str, type[PhysicalComponent]] = {
    "transmon": Transmon,
    "tunable_coupler": TunableCoupler,
    "readout_resonator": ReadoutResonator,
    "control_line": ControlLine,
    "flux_line": FluxLine,
}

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

from qcsope.hardware.diagnostics import Diagnostic
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import Hamiltonian, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

__all__ = ["MODELS", "ControlLine", "FluxLine", "ReadoutResonator", "Transmon", "TunableCoupler", "ladder"]

ComplexArray = NDArray[np.complex128]
TWO_PI = 2.0 * math.pi
#: Planck 常數 h（J·s）與 Boltzmann 常數 k_B（J/K），SI 2019 定義值 / exact SI 2019 values
H_PLANCK = 6.626_070_15e-34
K_BOLTZMANN = 1.380_649e-23


def ladder(levels: int) -> ComplexArray:
    """截斷的降算符 a（|n−1⟩⟨n| 的係數 √n）/ truncated lowering operator."""
    return np.diag(np.sqrt(np.arange(1, levels, dtype=np.float64)), 1).astype(np.complex128)


class Transmon(PhysicalComponent):
    """Duffing 振子 transmon（自身閒置頻率的旋轉框架）/ Duffing-oscillator transmon (in its idle frame).

    Hamiltonian（rad/s）：H = 2π[(α/2) n(n−1) + δ(t) n + (Ω_I(t)/2)(a + a†) + (Ω_Q(t)/2) i(a† − a)]，
    控制 ``detuning`` = δ、``drive_i`` = Ω_I、``drive_q`` = Ω_Q（Hz）。
    L1 加入 Lindblad 算符 √(1/T1) a 與 √(2/Tφ) n，1/Tφ = 1/T2 − 1/(2T1)。
    L2 加入有限溫度熱浴：n_th = 1/(e^{hf/kT} − 1)，降／升算符 √(Γ1(1+n_th)) a、√(Γ1 n_th) a†，初始態為
    Boltzmann 分布；T 取 ``effective_temperature``（若有），否則環境樣本的元件／晶片溫度。
    L2 adds a finite-temperature bath (thermal up/down transitions and a Boltzmann initial state) at
    ``effective_temperature`` if given, else the component / chip temperature of the environment sample.
    """

    type_name: ClassVar[str] = "transmon"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": ("superconducting:leakage",),
        "L1": (
            "superconducting:leakage",
            "superconducting:energy_relaxation",
            "superconducting:pure_dephasing",
            "superconducting:flux_detuning",
        ),
        "L2": (
            "superconducting:leakage",
            "superconducting:energy_relaxation",
            "superconducting:pure_dephasing",
            "superconducting:flux_detuning",
            "superconducting:thermal_excitation",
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
        "L2": ValidityDomain(
            ranges={"temperature": (0.0, 0.3)},
            assumptions_en=("Markovian T1/Tφ", "RWA", "thermal bath in equilibrium at one temperature"),
            assumptions_zh=("馬可夫 T1/Tφ", "旋轉波近似", "單一溫度的平衡熱浴"),
            neglected_effects=("thermal_crosstalk",),
        ),
    }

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
        """(Γ1, Γφ)（1/s）；L0 為 0 / relaxation and pure-dephasing rates (zero at L0).

        T2 = ∞ 表示沒有純去相位（T2 = 2T1）；有限的 T2 > 2T1 不可能，由 :meth:`validity_warnings` 警告 /
        T2 = ∞ means no pure dephasing (T2 = 2T1); a finite T2 > 2T1 is impossible and
        :meth:`validity_warnings` reports it.
        """
        if self.fidelity == "L0":
            return 0.0, 0.0
        t1 = self._get(params, "t1", math.inf)
        t2 = self._get(params, "t2", math.inf)
        g1 = 0.0 if math.isinf(t1) else 1.0 / t1
        gphi = max((0.0 if math.isinf(t2) else 1.0 / t2) - 0.5 * g1, 0.0)
        return g1, gphi

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float | None
    ) -> list[Diagnostic]:
        """適用範圍之外再檢查 T2 ≤ 2T1（容許 1 % 的量測誤差）/ the validity domain plus T2 ≤ 2·T1 (1 %
        measurement slack)."""
        out = super().validity_warnings(params, env, wavelength_m)
        t1, t2 = self._get(params, "t1", math.inf), self._get(params, "t2", math.inf)
        if self.fidelity != "L0" and math.isfinite(t2) and t2 > 2.02 * t1:
            out.append(
                Diagnostic(
                    "QHDL-W004",
                    f"{self.id}.t2 = {t2:.6g} s 超過物理上限 2·T1 = {2 * t1:.6g} s，模型以 2·T1 計算",
                    f"{self.id}.t2 = {t2:.6g} s exceeds the physical limit 2·T1 = {2 * t1:.6g} s; the model "
                    "uses 2·T1",
                    f"{self.id}",
                    f"把 {self.id}.t2 改為 ≤ {2 * t1:.6g} s，或更正 t1；常見的原因是兩者的單位不同（us 與 "
                    "ms）",
                    f"lower {self.id}.t2 to ≤ {2 * t1:.6g} s or correct its t1; a common cause is "
                    "different units for the two (us and ms)",
                )
            )
        return out

    def bath_temperature(self, params: ParamMap, env: EnvironmentSample) -> float:
        """熱浴溫度（K）/ bath temperature."""
        t_eff = self._opt(params, "effective_temperature")
        return t_eff if t_eff is not None else self.temperature(params, env)

    def thermal_occupation(self, params: ParamMap, env: EnvironmentSample) -> float:
        """n_th = 1/(e^{hf/kT} − 1)；L0/L1 為 0 / zero below L2."""
        if self.fidelity != "L2":
            return 0.0
        temp = self.bath_temperature(params, env)
        if temp <= 0.0:
            return 0.0
        x = H_PLANCK * self.frequency_hz(params) / (K_BOLTZMANN * temp)
        return 0.0 if x > 700.0 else 1.0 / math.expm1(x)

    def thermal_populations(self, params: ParamMap, env: EnvironmentSample) -> tuple[float, ...]:
        """初始能階分布：L2 為 Boltzmann（E_n = n h f + h α n(n−1)/2），否則 |0⟩ / initial level populations."""
        d = self.levels(params)
        if self.fidelity != "L2":
            return (1.0,) + (0.0,) * (d - 1)
        temp = self.bath_temperature(params, env)
        if temp <= 0.0:
            return (1.0,) + (0.0,) * (d - 1)
        f, alpha = self.frequency_hz(params), self.anharmonicity_hz(params)
        e = np.array([H_PLANCK * (k * f + 0.5 * alpha * k * (k - 1)) for k in range(d)])
        w = np.exp(-(e - e[0]) / (K_BOLTZMANN * temp))
        return tuple(float(x) for x in w / w.sum())

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del wavelength_m
        d = self.levels(params)
        a = ladder(d)
        n = a.conj().T @ a
        alpha = self.anharmonicity_hz(params)
        h0 = TWO_PI * 0.5 * alpha * (n @ n - n)
        g1, gphi = self.rates(params)
        n_th = self.thermal_occupation(params, env)
        coll: list[ComplexArray] = []
        if g1 > 0:
            coll.append(math.sqrt(g1 * (1.0 + n_th)) * a)
            if n_th > 0:
                coll.append(math.sqrt(g1 * n_th) * a.conj().T)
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
            # 絕熱消去需 g ≪ 耦合器失諧（~1 GHz）：g ≤ 100 MHz / adiabatic elimination needs g much below
            # the coupler detuning (~1 GHz): g ≤ 100 MHz
            ranges={"max_coupling": (0.0, 1e8)},
            assumptions_en=("coupler adiabatically eliminated",),
            assumptions_zh=("耦合器絕熱消去",),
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
            # 臨界光子數 (Δ/2g)² 通常為數十 / the critical photon number (Δ/2g)² is typically tens
            ranges={"readout_photons": (0.0, 50.0)},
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
        # 旋轉波近似需 Ω ≲ 0.1 ω_q（ω_q ≈ 5 GHz）/ the RWA needs Ω ≲ 0.1 ω_q (ω_q ≈ 5 GHz)
        "L1": ValidityDomain(
            ranges={"max_rabi_frequency": (0.0, 5e8)},
            assumptions_en=("classical drive", "RWA"),
            assumptions_zh=("古典驅動", "旋轉波近似"),
        ),
    }

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> Hamiltonian:
        del params, env, wavelength_m
        return Hamiltonian((1,), (self.id,), np.zeros((1, 1), dtype=np.complex128))


class FluxLine(PhysicalComponent):
    """磁通偏壓線（古典）：只提供磁通上限 / classical flux bias line with a flux limit."""

    type_name: ClassVar[str] = "flux_line"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L0": (), "L1": ()}
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_en=("classical bias",), assumptions_zh=("古典偏壓",)),
        # f(Φ) ∝ √|cos πΦ| 在 Φ = Φ0/2 對稱：可調範圍是 [0, ½] 個磁通量子 / f(Φ) ∝ √|cos πΦ| is
        # symmetric about Φ0/2, so the tuning range is [0, ½] flux quanta
        "L1": ValidityDomain(
            ranges={"max_flux": (0.0, 0.5)},
            assumptions_en=("classical bias", "symmetric transmon tuning"),
            assumptions_zh=("古典偏壓", "對稱 transmon 調頻"),
        ),
    }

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

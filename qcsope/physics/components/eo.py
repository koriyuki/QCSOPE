"""電光元件（spec §7.6）/ electro-optic components (spec §7.6).

::

    Δφ(V) = π V / V_π + offset                     (Pockels, linear)
    EO switch = MZI with EO arms; ER from coupler imbalance: δθ = ½ atan(1/√ER)
    switching: φ(t) follows V(t) with a 10–90 % rise time t_r (error-function edge)

L2 切換邊緣（spec §7.6、SPEC-ENV-005）：驅動電壓由 ``voltage_previous`` 步進到 ``voltage``，光子在步階
（邊緣 50 % 點）之後 ``switch_elapsed`` 通過，看到的有效電壓為
``V_eff = V_prev + (V − V_prev) · F(switch_elapsed; t_r)``，F 為 :func:`edge_fraction`。未給
``switch_elapsed`` 時取 t_r，即 §5.4 feed-forward 鏈為 EO 預留的建立時間（F(t_r) ≈ 0.995）。沒有
``voltage_previous`` 時電壓是靜態的（F 不適用）。L0／L1 使用穩態電壓。
L2 edge: the drive steps from ``voltage_previous`` to ``voltage`` and the photon passes
``switch_elapsed`` after the step (the edge's 50 % point), seeing V_eff above. Without
``switch_elapsed`` the settling time budgeted by the §5.4 feed-forward chain (t_r) is used; without
``voltage_previous`` the voltage is static. L0 / L1 use the settled voltage.

V_π 與 offset 的校正值優先（calibration ≻ design）。
Calibrated V_π and offset take precedence.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np
from scipy.special import erf

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.components.mzi import mzi_matrix
from qcsope.physics.environment import EnvironmentSample

__all__ = ["EOPhaseModulator", "EOSwitch", "edge_fraction", "effective_voltage", "eo_phase"]

_ERF_10_90 = 2.0 * math.sqrt(2.0) * 0.9061938024368232  # 10–90 % 寬度（以 σ 計）/ 10–90 % width in σ


def edge_fraction(t_s: float, rise_time_s: float) -> float:
    """以 erf 描述的開關邊緣：t = 0 為 50 %，10→90 % 費時 rise_time / erf switching edge."""
    if rise_time_s <= 0.0:
        return 1.0 if t_s >= 0.0 else 0.0
    sigma = rise_time_s / _ERF_10_90
    return 0.5 * (1.0 + float(erf(t_s / (math.sqrt(2.0) * sigma))))


def effective_voltage(
    voltage: float, previous: float | None, elapsed_s: float | None, rise_time_s: float
) -> float:
    """光子看到的驅動電壓（erf 邊緣）/ the drive voltage the photon sees on an erf edge.

    ``previous`` 為 None 表示沒有切換（靜態電壓）；``elapsed_s`` 為 None 時取 ``rise_time_s``（§5.4 鏈
    預留的建立時間）/ ``previous`` None means no transition; ``elapsed_s`` None uses the budgeted
    settling time ``rise_time_s``.
    """
    if previous is None:
        return voltage
    t = rise_time_s if elapsed_s is None else elapsed_s
    return previous + (voltage - previous) * edge_fraction(t, rise_time_s)


def eo_phase(voltage: float, v_pi: float, offset: float = 0.0) -> float:
    """Δφ = π V / V_π + offset."""
    return math.pi * voltage / v_pi + offset


class EOPhaseModulator(PhysicalComponent):
    """Pockels 相位調變器 / Pockels phase modulator."""

    type_name: ClassVar[str] = "eo_phase_modulator"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("waveguide_loss",),
        "L2": ("waveguide_loss", "feedforward_latency"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("理想線性 Pockels",), assumptions_en=("ideal linear Pockels",)),
        "L1": ValidityDomain(
            # 文獻展示的調變頻寬範圍（WangC2018 為 100 GHz 級）/ the modulation bandwidths demonstrated in
            # the references (WangC2018 reaches the 100 GHz class)
            ranges={"bandwidth": (1e8, 2e11)},
            assumptions_zh=("線性 Pockels 響應", "頻寬內"),
            assumptions_en=("linear Pockels response", "within bandwidth"),
            references=("WangC2018",),
        ),
        "L2": ValidityDomain(
            # erf 邊緣是單極點驅動的近似：上升時間 ps 到 10 ns / the erf edge approximates a single-pole
            # driver: rise times from ps to 10 ns
            ranges={"bandwidth": (1e8, 2e11), "rise_time": (1e-12, 1e-8)},
            assumptions_zh=("線性 Pockels", "erf 開關邊緣"),
            assumptions_en=("linear Pockels", "erf switching edge"),
            neglected_effects=("temperature_drift",),
            references=("WangC2018",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def drive_voltage(self, params: ParamMap) -> float:
        """光子看到的電壓：L2 走 erf 邊緣，L0／L1 為穩態 / the voltage the photon sees."""
        v = self._opt(params, "voltage") or 0.0
        if self.fidelity != "L2":
            return v
        return effective_voltage(
            v,
            self._opt(params, "voltage_previous"),
            self._opt(params, "switch_elapsed"),
            self._opt(params, "rise_time") or 0.0,
        )

    def phase(self, params: ParamMap) -> float:
        """相位 / phase."""
        v = self.drive_voltage(params)
        off = 0.0 if self.fidelity == "L0" else (self._opt(params, "offset") or 0.0)
        return eo_phase(v, self._get(params, "v_pi"), off)

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        amp = 1.0 if self.fidelity == "L0" else 10.0 ** (-(self._opt(params, "insertion_loss") or 0.0) / 20.0)
        return self._transfer(
            np.array([[amp * np.exp(1j * self.phase(params))]]), ("in",), ("out",), wavelength_m
        )


class EOSwitch(PhysicalComponent):
    """電光 2×2 開關：V = 0 為 bar、V = V_π 為 cross / EO 2×2 switch: bar at V = 0, cross at V = V_π."""

    type_name: ClassVar[str] = "eo_switch"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("switch_loss", "switch_crosstalk"),
        "L2": ("switch_loss", "switch_crosstalk", "feedforward_latency"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("理想開關",), assumptions_en=("ideal switch",)),
        "L1": ValidityDomain(
            ranges={"extinction_ratio": (0.0, 80.0)},
            assumptions_zh=("消光比由耦合器失衡決定",),
            assumptions_en=("extinction set by coupler imbalance",),
            references=("WangC2018",),
        ),
        "L2": ValidityDomain(
            ranges={"extinction_ratio": (0.0, 80.0)},
            assumptions_zh=("erf 開關邊緣",),
            assumptions_en=("erf switching edge",),
            references=("WangC2018",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("switch_extinction",)

    def delta_theta(self, params: ParamMap) -> float:
        """由消光比反推耦合器誤差 δθ = ½ atan(1/√ER) / coupler error from the extinction ratio."""
        if self.fidelity == "L0" or "extinction_ratio" not in params:
            return 0.0
        er = 10.0 ** (params["extinction_ratio"].value_si / 10.0)
        return 0.5 * math.atan(1.0 / math.sqrt(er))

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        v_pi = self._opt(params, "v_pi") or 1.0
        v = params["voltage"].value_si if "voltage" in params else (self._opt(params, "state") or 0.0) * v_pi
        if self.fidelity == "L2":
            v = effective_voltage(
                v,
                self._opt(params, "voltage_previous"),
                self._opt(params, "switch_elapsed"),
                self._opt(params, "switching_time") or 0.0,
            )
        off = 0.0 if self.fidelity == "L0" else (self._opt(params, "offset") or 0.0)
        phi = math.pi + eo_phase(v, v_pi, off)  # V = 0 → φ = π → bar
        th = math.pi / 4.0 + self.delta_theta(params)
        amp = 1.0 if self.fidelity == "L0" else 10.0 ** (-(self._opt(params, "insertion_loss") or 0.0) / 20.0)
        s = mzi_matrix(th, th, phi, 0.0, amp)
        return self._transfer(s, ("in0", "in1"), ("out0", "out1"), wavelength_m)

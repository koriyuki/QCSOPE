"""電光元件（spec §7.6）/ electro-optic components (spec §7.6).

::

    Δφ(V) = π V / V_π + offset                     (Pockels, linear)
    EO switch = MZI with EO arms; ER from coupler imbalance: δθ = ½ atan(1/√ER)
    switching: φ(t) follows V(t) with a 10–90 % rise time t_r (error-function edge)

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

__all__ = ["EOPhaseModulator", "EOSwitch", "edge_fraction", "eo_phase"]

_ERF_10_90 = 2.0 * math.sqrt(2.0) * 0.9061938024368232  # 10–90 % 寬度（以 σ 計）/ 10–90 % width in σ


def edge_fraction(t_s: float, rise_time_s: float) -> float:
    """以 erf 描述的開關邊緣：t = 0 為 50 %，10→90 % 費時 rise_time / erf switching edge."""
    if rise_time_s <= 0.0:
        return 1.0 if t_s >= 0.0 else 0.0
    sigma = rise_time_s / _ERF_10_90
    return 0.5 * (1.0 + float(erf(t_s / (math.sqrt(2.0) * sigma))))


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
            assumptions_zh=("線性 Pockels 響應", "頻寬內"),
            assumptions_en=("linear Pockels response", "within bandwidth"),
            references=("WangC2018",),
        ),
        "L2": ValidityDomain(
            assumptions_zh=("線性 Pockels", "erf 開關邊緣"),
            assumptions_en=("linear Pockels", "erf switching edge"),
            neglected_effects=("temperature_drift",),
            references=("WangC2018",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("drive_stuck", "phase_drift")

    def phase(self, params: ParamMap) -> float:
        """相位 / phase."""
        v = self._opt(params, "voltage") or 0.0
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
    failure_modes_: ClassVar[tuple[str, ...]] = ("drive_stuck",)

    def delta_theta(self, params: ParamMap) -> float:
        """由消光比反推耦合器誤差 δθ = ½ atan(1/√ER) / coupler error from the extinction ratio."""
        if self.fidelity == "L0" or "extinction_ratio" not in params:
            return 0.0
        er = 10.0 ** (params["extinction_ratio"].value_si / 10.0)
        return 0.5 * math.atan(1.0 / math.sqrt(er))

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        v_pi = self._opt(params, "v_pi") or 1.0
        v = params["voltage"].value_si if "voltage" in params else (self._opt(params, "state") or 0.0) * v_pi
        off = 0.0 if self.fidelity == "L0" else (self._opt(params, "offset") or 0.0)
        phi = math.pi + eo_phase(v, v_pi, off)  # V = 0 → φ = π → bar
        th = math.pi / 4.0 + self.delta_theta(params)
        amp = 1.0 if self.fidelity == "L0" else 10.0 ** (-(self._opt(params, "insertion_loss") or 0.0) / 20.0)
        s = mzi_matrix(th, th, phi, 0.0, amp)
        return self._transfer(s, ("in0", "in1"), ("out0", "out1"), wavelength_m)

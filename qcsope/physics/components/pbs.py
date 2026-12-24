"""偏振分光器（spec §7.8）/ polarizing beam splitter (spec §7.8).

::

    J_T = diag(√T_p, √T_s'),  J_R = diag(√R_p', √R_s)
    T_p = η(1 − ε_p), R_p' = η ε_p, R_s = η(1 − ε_s), T_s' = η ε_s,  η = 10^{−IL/10}
    ER_t = T_p / T_s',  ER_r = R_s / R_p'  ⇒  ε_p = (1 − 1/ER_t)/(ER_r − 1/ER_t), ε_s = (1 − ε_p)/ER_t

H（p）透射、V（s）反射。每個輸入的透射與反射功率和為 η ≤ 1（能量守恆）。
H (p) is transmitted, V (s) reflected. Transmitted plus reflected power per input is η ≤ 1.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

__all__ = ["PolarizingBeamSplitter", "pbs_leakages"]


def pbs_leakages(er_t: float, er_r: float) -> tuple[float, float]:
    """由兩個消光比（線性）求 (ε_p, ε_s) / leakages from the two linear extinction ratios."""
    if math.isinf(er_t) and math.isinf(er_r):
        return 0.0, 0.0
    if er_t * er_r <= 1.0:  # 兩埠都是 0 dB：完全沒有偏振選擇 / 0 dB in both ports: no selectivity at all
        return 0.5, 0.5
    inv_t = 0.0 if math.isinf(er_t) else 1.0 / er_t
    eps_p = 0.0 if math.isinf(er_r) else (1.0 - inv_t) / (er_r - inv_t)
    eps_s = (1.0 - eps_p) * inv_t
    return eps_p, eps_s


class PolarizingBeamSplitter(PhysicalComponent):
    """PBS 模型 / PBS model."""

    type_name: ClassVar[str] = "polarizing_beam_splitter"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("switch_crosstalk", "waveguide_loss"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("理想 PBS",), assumptions_en=("ideal PBS",)),
        "L1": ValidityDomain(
            ranges={"extinction_ratio_t": (0.0, 80.0), "extinction_ratio_r": (0.0, 80.0)},
            assumptions_zh=("消光比與波長無關",),
            assumptions_en=("wavelength-independent extinction",),
            references=("BornWolf1999",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        if self.fidelity == "L0":
            eta, eps_p, eps_s = 1.0, 0.0, 0.0
        else:
            er_t, er_r = (
                math.inf if db is None else 10.0 ** (db / 10.0)  # 0 dB 是合法值 / 0 dB is a legal value
                for db in (self._opt(params, f"extinction_ratio_{port}") for port in "tr")
            )
            eps_p, eps_s = pbs_leakages(er_t, er_r)
            eta = 10.0 ** (-(self._opt(params, "insertion_loss") or 0.0) / 10.0)
        s = np.zeros((4, 2), dtype=complex)
        s[0, 0] = math.sqrt(eta * (1.0 - eps_p))  # in.H → out_t.H
        s[1, 1] = math.sqrt(eta * eps_s)  # in.V → out_t.V (leak)
        s[2, 0] = math.sqrt(eta * eps_p)  # in.H → out_r.H (leak)
        s[3, 1] = math.sqrt(eta * (1.0 - eps_s))  # in.V → out_r.V
        return self._transfer(s, ("in.H", "in.V"), ("out_t.H", "out_t.V", "out_r.H", "out_r.V"), wavelength_m)

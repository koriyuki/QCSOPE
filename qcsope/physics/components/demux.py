"""主動解多工器 L0/L1（spec §5.2）/ active demultiplexer, L0/L1.

一個脈衝的光子經 log₂(n) 級 EO 開關樹送到 ``route`` 指定的輸出埠；每級損耗 ``stage_loss``。
A pulse's photon passes ⌈log₂ n⌉ EO switch stages to the output port selected by ``route``; each
stage loses ``stage_loss``. 開關串擾已併入每級損耗 / switch crosstalk is folded into the stage loss.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

__all__ = ["ActiveDemux"]


class ActiveDemux(PhysicalComponent):
    """主動解多工器 / active demultiplexer."""

    type_name: ClassVar[str] = "active_demux"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L0": (), "L1": ("switch_loss",)}
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("無損路由",), assumptions_en=("lossless routing",)),
        "L1": ValidityDomain(
            # 串擾併入損耗只在每級損耗小時成立（WangH2017 的開關級 ≲ 1 dB）/ folding crosstalk into loss
            # holds only for small per-stage loss (≲ 1 dB per stage in WangH2017)
            ranges={"stage_loss": (0.0, 3.0)},
            assumptions_zh=("每級固定損耗", "串擾併入損耗"),
            assumptions_en=("fixed per-stage loss", "crosstalk folded into loss"),
            neglected_effects=("switch_crosstalk",),
            references=("WangH2017",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def n_stages(self, params: ParamMap) -> int:
        """開關級數 ⌈log₂ n⌉ / number of switch stages."""
        n = round(self._get(params, "n_outputs"))
        return max(1, math.ceil(math.log2(n))) if n > 1 else 0

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        n = round(self._get(params, "n_outputs"))
        route = round(self._opt(params, "route") or 0.0)
        if not (0 <= route < n):
            raise PhysicsError(
                "PHYS-E004",
                f"{self.id}: route {route} 超出 0..{n - 1}",
                f"{self.id}: route {route} not in 0..{n - 1}",
                f"輸出由 0 起編號；加大 n_outputs（目前 {n}）或改 route",
                f"outputs are numbered from 0; raise n_outputs (now {n}) or change the route",
            )
        il_db = (
            0.0 if self.fidelity == "L0" else (self._opt(params, "stage_loss") or 0.0) * self.n_stages(params)
        )
        s = np.zeros((n, 1), dtype=complex)
        s[route, 0] = 10.0 ** (-il_db / 20.0)
        # switching_time 是重新設定所需時間（排程限制），不是光學延遲 / switching_time is the
        # reconfiguration time (a scheduling constraint), not an optical delay
        return self._transfer(s, ("in",), tuple(f"out{i}" for i in range(n)), wavelength_m)

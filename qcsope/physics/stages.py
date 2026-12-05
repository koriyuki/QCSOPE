"""沒有光學埠、經由共享環境作用的元件（spec §6.5 規則 1–3）：低溫平台與馬達旋轉台。

Components with no optical port that act through the shared environment (spec §6.5 rules 1–3): the
cryostat stage and the motorized rotation stage. Both return an :class:`EnvironmentAction`::

    低溫平台 / cryostat stage (§7.13):   values = {cryo_temperature: ε}，無 spreads
    旋轉台 / rotation stage (§7.8):      對每個承載的波片 / for every carried plate <p>:
        values[<p>.angle_error]  = round(θ_cmd / res)·res − θ_cmd + offset
        spreads[<p>.angle_error] = repeatability_sigma
        （L0：理想定位，全部為 0 / L0: ideal positioning, all zero）

θ_cmd 是旋轉台 runtime ``position``（環境模型以波片的 ``fast_axis_angle`` 指令填入）。
θ_cmd is the stage's runtime ``position`` (the environment model fills it from the plate's
``fast_axis_angle`` command).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import EnvironmentAction, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

if TYPE_CHECKING:
    from qcsope.hardware.model import ComponentDecl

__all__ = ["CryostatStage", "RotationStage"]

DEG = math.pi / 180.0

_CRYO_DOMAIN = ValidityDomain(
    ranges={"epsilon": (0.01, 20.0)},
    assumptions_zh=("T = 0 K + ε；不模擬冷卻功率、熱負載與振動",),
    assumptions_en=("T = 0 K + ε; cooling power, heat load and vibration are not modelled",),
    references=("Tomm2021",),
)

_STAGE_DOMAINS = {
    "L0": ValidityDomain(
        assumptions_zh=("理想定位：實際角度 = 指令",),
        assumptions_en=("ideal positioning: actual angle = command",),
        neglected_effects=("stage_positioning_error",),
    ),
    "L1": ValidityDomain(
        ranges={"repeatability_sigma": (0.0, 1.0 * DEG)},
        assumptions_zh=("高斯重複性誤差；不含背隙",),
        assumptions_en=("Gaussian repeatability; no backlash",),
        references=("BornWolf1999",),
    ),
}


class CryostatStage(PhysicalComponent):
    """低溫平台：T_cryo = 0 K + ε（spec §7.13）/ cryostat stage."""

    type_name: ClassVar[str] = "cryostat_stage"
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L0": (), "L1": ()}
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {"L0": _CRYO_DOMAIN, "L1": _CRYO_DOMAIN}
    failure_modes_: ClassVar[tuple[str, ...]] = ()
    #: 讀取 T_cryo 的型別（spec §6.5 規則 2）/ types that read T_cryo
    READERS: ClassVar[tuple[str, ...]] = ("qd_single_photon_source", "snspd")

    @classmethod
    def find_carried(cls, components: Mapping[str, ComponentDecl], component_id: str) -> tuple[str, ...]:
        """低溫平台冷卻的元件：所有讀取 T_cryo 的元件 / the parts it cools: every T_cryo reader."""
        del component_id
        return tuple(sorted(c for c, d in components.items() if d.type in cls.READERS))

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> EnvironmentAction:
        del env, wavelength_m
        return EnvironmentAction(
            {"cryo_temperature": 0.0 + self._get(params, "epsilon")},
            {},
            self.carried,
            self.id,
            self.fidelity,
            self.effects_included(),
        )


class RotationStage(PhysicalComponent):
    """馬達旋轉台：量化殘差 + 校正偏移 + 重複性誤差（spec §7.8）/ motorized rotation stage."""

    type_name: ClassVar[str] = "rotation_stage"
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("stage_positioning_error",),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = _STAGE_DOMAINS
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> EnvironmentAction:
        del env, wavelength_m
        keys = tuple(f"{plate}.angle_error" for plate in self.carried)
        if self.fidelity == "L0":
            return EnvironmentAction(
                dict.fromkeys(keys, 0.0),
                dict.fromkeys(keys, 0.0),
                self.carried,
                self.id,
                self.fidelity,
                self.effects_included(),
            )
        target = self._opt(params, "position") or 0.0
        res = self._opt(params, "resolution") or 0.0
        residual = (round(target / res) * res - target) if res > 0.0 else 0.0
        mean = residual + (self._opt(params, "offset") or 0.0)
        sigma = self._opt(params, "repeatability_sigma") or 0.0
        return EnvironmentAction(
            dict.fromkeys(keys, mean),
            dict.fromkeys(keys, sigma),
            self.carried,
            self.id,
            self.fidelity,
            self.effects_included(),
        )

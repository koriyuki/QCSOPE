"""鎖模脈衝雷射（registry ``pulsed_laser``，spec §6.4、§6.5）/ mode-locked pulsed laser.

雷射在 QCSOPE 中是古典的激發與時脈來源：量子點的激發由其自身的激發參數描述（spec §7.10），所以雷射
對量子態沒有 ``ModeTransfer`` 或 ``SourceEmission``。它對模擬的作用是系統時脈，因此回傳
``ClassicalTiming``::

    clock_hz  = repetition_rate        （QHDL 未提供時為 NaN）
    latency_s = 0                       （雷射定義時間原點）
    jitter_s  = 0                       （振盪器時序抖動未建模；列於 neglected_effects）

``average_power`` 是實驗室的安全限制；``power_rms_fraction`` 只記錄，因為 QHDL 沒有它的時間尺度，量子點的泵浦功率
起伏由 ``environment.pump_drift``（std、correlation_time）描述。

The laser is a classical pump and clock source here: QD excitation is described by the QD's own
excitation parameters (spec §7.10), so the laser has no ``ModeTransfer`` or ``SourceEmission`` on the
quantum state. Its effect on the simulation is the system clock, so it returns ``ClassicalTiming``
(``clock_hz`` = ``repetition_rate``, NaN when the QHDL gives none; zero latency because the laser
defines the time origin; oscillator timing jitter is not modelled and is listed as neglected).
``average_power`` is a lab safety limit; ``power_rms_fraction`` is only recorded, because QHDL does not
give its time scale: ``environment.pump_drift`` (std, correlation_time) describes the pump-power
fluctuation the dots see.
"""

from __future__ import annotations

import math
from typing import ClassVar

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ClassicalTiming, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

__all__ = ["PulsedLaser"]

_DOMAIN = ValidityDomain(
    ranges={"repetition_rate": (1e6, 10e9)},
    assumptions_zh=(
        "轉換極限脈衝",
        "只提供時脈；激發由光源模型描述",
        "power_rms_fraction 只記錄；功率起伏由 environment.pump_drift 給定",
    ),
    assumptions_en=(
        "transform-limited pulses",
        "clock only; excitation is described by the source model",
        "power_rms_fraction is recorded only; environment.pump_drift gives the power fluctuation",
    ),
    neglected_effects=("timing_jitter",),
    references=("Keller2003",),
)


class PulsedLaser(PhysicalComponent):
    """鎖模脈衝雷射：系統時脈 / mode-locked pulsed laser: the system clock."""

    type_name: ClassVar[str] = "pulsed_laser"
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {"L0": (), "L1": ()}
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {"L0": _DOMAIN, "L1": _DOMAIN}
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> ClassicalTiming:
        del env, wavelength_m
        f_rep = self._opt(params, "repetition_rate")
        return ClassicalTiming(
            0.0,
            self.id,
            self.fidelity,
            self.effects_included(),
            clock_hz=math.nan if f_rep is None else f_rep,
        )

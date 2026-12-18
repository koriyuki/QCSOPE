"""P5 控制合成的輸出 ``ControlProgram``（spec §4.2、§10.1、§10.7）。

P5 control synthesis output ``ControlProgram`` (spec §4.2, §10.1, §10.7).

每個量測基元的目標設定（XY 平面角）以校正後的已知模型反解為元件控制量（:meth:`ModuleInstruments.controls`：
MZI 加熱功率以 L1 反解 + LM 精修，EO 電壓以 L1 解析反解 + LM 精修），殘差（模型預測與目標的距離）一併記錄；
P6 排程與 Physical IR 由它取得控制量。
Each measurement primitive's target setting (XY-plane angle) is inverted into component controls
with the calibrated known model; the residual (distance of the model prediction from the target) is
kept. P6 scheduling and the Physical IR take their controls from it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from qcsope.compiler.fusion import FusionNetwork
from qcsope.compiler.modules import ModuleInstruments

__all__ = ["ControlEntry", "ControlProgram", "synthesize_controls"]

#: 需要控制合成的量測模組 / measurement modules that need control synthesis
CONTROLLED = ("mx_static", "mx_eo")


@dataclass(frozen=True, slots=True)
class ControlEntry:
    """一個量測的控制量 / the controls of one measurement.

    Attributes:
        measurement: ``MeasurementSlot.id``.
        module: 模組種類 / module kind.
        copy: 時間多工的模組副本 / time-multiplexed module copy.
        angle: 目標 XY 平面角（rad，未經 feed-forward 調整）/ target XY angle before feed-forward.
        controls: (``元件.欄位``, 值)，SI 單位 / (``component.field``, value) in SI units.
        residual: 合成殘差 / synthesis residual.
    """

    measurement: int
    module: str
    copy: int
    angle: float
    controls: tuple[tuple[str, float], ...]
    residual: float

    def to_json(self) -> dict[str, Any]:
        return {
            "measurement": self.measurement,
            "module": self.module,
            "copy": self.copy,
            "angle": self.angle,
            "controls": dict(self.controls),
            "residual": self.residual,
        }


@dataclass(frozen=True, slots=True)
class ControlProgram:
    """P5 的輸出 / output of P5."""

    entries: tuple[ControlEntry, ...]

    @property
    def max_residual(self) -> float:
        return max((e.residual for e in self.entries), default=0.0)

    def for_measurement(self, mid: int) -> ControlEntry | None:
        for e in self.entries:
            if e.measurement == mid:
                return e
        return None

    def to_json(self) -> dict[str, Any]:
        return {"entries": [e.to_json() for e in self.entries], "max_residual": self.max_residual}


def synthesize_controls(
    net: FusionNetwork, mods: ModuleInstruments, copies: Mapping[int, int]
) -> ControlProgram:
    """P5：每個需要控制的量測 → 元件控制量 / P5: controls for every controlled measurement.

    Raises:
        CompileError: COMP-E050（合成未收斂）/ synthesis did not converge.
    """
    entries = []
    for ms in net.measurements:
        if ms.module not in CONTROLLED:
            continue
        copy = int(copies.get(ms.id, 0))
        ctrl = mods.controls(ms.module, ms.angle, copy)
        entries.append(
            ControlEntry(
                ms.id,
                ms.module,
                copy,
                float(ms.angle),
                tuple(sorted(ctrl.items())),
                mods.control_residual(ms.module, ms.angle, copy),
            )
        )
    return ControlProgram(tuple(entries))

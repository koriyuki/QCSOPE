"""裝置環境模型（spec §7.14、§7.16 的 CP3 子集）：由 QHDL ``environment`` 區塊產生環境樣本。

Device environment model (CP3 subset of spec §7.14, §7.16): environment samples from the QHDL
``environment`` block.

CP3 把環境視為「準靜態」：每一批 shot 共用一次抽樣（溫度殘差、旋轉台重複性誤差），批與批之間獨立。
隨時間相關的隨機過程（OU、1/f）於 CP8 加入。
CP3 treats the environment as quasi-static: each batch of shots shares one draw (temperature
residual, rotation-stage repeatability error), independent between batches. Time-correlated
processes (OU, 1/f) arrive in CP8.

產生的鍵 / keys produced:

* ``chip_temperature``：晶片溫度 N(設定值, residual_std)；桌上型（B1）取室溫 / chip temperature;
  tabletop (B1) uses the room temperature.
* ``air_temperature``、``air_pressure``、``co2_ppm``：自由空間 / free space.
* ``<波片>.angle_error``：``mount`` 旋轉台的量化 + 重複性誤差 / mount quantization + repeatability.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from qcsope.hardware import RealizedDevice, RuntimeState
from qcsope.physics.base import T_REF_K
from qcsope.physics.components.waveplate import RotationStage
from qcsope.physics.environment import EnvironmentSample
from qcsope.units import parse_quantity

__all__ = ["EnvironmentModel"]


def _q(node: Any, dim: str) -> float | None:
    if node is None:
        return None
    try:
        return parse_quantity(node, dim)
    except Exception:
        return None


@dataclass(frozen=True)
class EnvironmentModel:
    """準靜態環境模型 / quasi-static environment model.

    Attributes:
        means: 鍵 → 平均值 / key → mean.
        stds: 鍵 → 標準差（高斯）/ key → Gaussian standard deviation.
        stages: 波片 id → (旋轉台模型, runtime 角度路徑) / plate id → (stage, runtime angle path).
        aliases: 與另一個鍵相同的鍵（桌上型的晶片溫度 = 室溫）/ keys equal to another key.
    """

    means: Mapping[str, float]
    stds: Mapping[str, float] = field(default_factory=dict)
    stages: Mapping[str, tuple[RotationStage, str]] = field(default_factory=dict)
    aliases: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_device(cls, rd: RealizedDevice) -> EnvironmentModel:
        """由裝置建立 / build from a device."""
        env = rd.device.raw.get("environment") or {}
        means: dict[str, float] = {}
        stds: dict[str, float] = {}
        aliases: dict[str, str] = {}
        chip = env.get("chip_temperature")
        room = env.get("room_temperature")
        if isinstance(chip, Mapping):
            t = _q(chip, "temperature")
            if t is not None:
                means["chip_temperature"] = t
                sd = _q(chip.get("residual_std"), "temperature")
                if sd:
                    stds["chip_temperature"] = sd
        if isinstance(room, Mapping):
            t = _q(room, "temperature")
            if t is not None:
                means["air_temperature"] = t
                sd = _q(room.get("fluctuation_std"), "temperature")
                if sd:
                    stds["air_temperature"] = sd
                if "chip_temperature" not in means:  # 桌上型：元件在室溫 / tabletop: parts at room T
                    aliases["chip_temperature"] = "air_temperature"
        air = env.get("air")
        if isinstance(air, Mapping):
            p = _q(air.get("pressure"), "pressure")
            if p is not None:
                means["air_pressure"] = p
            if isinstance(air.get("co2_ppm"), int | float):
                means["co2_ppm"] = float(air["co2_ppm"])
        if "chip_temperature" not in aliases:
            means.setdefault("chip_temperature", T_REF_K)
        stages: dict[str, tuple[RotationStage, str]] = {}
        for cid, comp in rd.device.components.items():
            fv = comp.layer("design").get("mount")
            if fv is None or fv.text is None or fv.text not in rd.device.components:
                continue
            sigma = _param(rd, f"{fv.text}.repeatability_sigma")
            res = _param(rd, f"{fv.text}.resolution")
            stages[cid] = (RotationStage(sigma or 0.0, res or 0.0), f"{cid}.fast_axis_angle")
        return cls(means, stds, stages, aliases)

    def nominal(self) -> EnvironmentSample:
        """設定值（控制系統所知）/ set-points, as known to the control system."""
        vals = dict(self.means)
        for k, src in self.aliases.items():
            vals[k] = vals[src]
        return EnvironmentSample.of(vals)

    def sample(self, rng: np.random.Generator, runtime: RuntimeState | None = None) -> EnvironmentSample:
        """一次聯合抽樣 / one joint draw."""
        vals = dict(self.means)
        for k in sorted(self.stds):
            vals[k] = vals[k] + float(rng.normal(0.0, self.stds[k]))
        for k, src in self.aliases.items():
            vals[k] = vals[src]
        for plate in sorted(self.stages):
            stage, path = self.stages[plate]
            target = runtime.get(path) if runtime is not None and runtime.has(path) else 0.0
            vals[f"{plate}.angle_error"] = stage.sample_error(rng, target)
        seed_key = tuple(int(x) for x in np.atleast_1d(rng.integers(0, 2**31, 1)))
        return EnvironmentSample.of(vals, seed_key)


def _param(rd: RealizedDevice, path: str) -> float | None:
    try:
        return rd.resolve(path).value_si
    except Exception:
        return None

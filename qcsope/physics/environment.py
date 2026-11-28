"""環境樣本（spec §7.14、§7.16）。CP2 只提供 ``EnvironmentSample``；隨機過程於 CP8 加入。

Environment samples (spec §7.14, §7.16). CP2 provides ``EnvironmentSample`` only; the stochastic
processes arrive in CP8.

元件模型從樣本讀取的鍵 / keys read by component models:

* ``chip_temperature``（K）：晶片溫度（TEC 殘差在內）/ chip temperature incl. TEC residual.
* ``<元件>.temperature``（K）：個別元件溫度（覆蓋晶片溫度）/ per-component temperature.
* ``<元件>.<相移器>.crosstalk_delta_T``（K）：熱串擾造成的溫升（``ThermalNetwork``）/
  temperature rise from thermal crosstalk.
* ``<元件>.angle_error``（rad）：旋轉台重複性誤差 / rotation-stage repeatability error.
* ``<元件>.vibration_phase``（rad）：振動相位 / vibration phase.
* ``air_pressure``（Pa）、``air_temperature``（K）、``co2_ppm``：自由空間折射率 / free-space index.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

__all__ = ["NOMINAL_ENVIRONMENT", "EnvironmentSample"]


@dataclass(frozen=True, slots=True)
class EnvironmentSample:
    """一次聯合環境抽樣（spec §7.16）/ one joint environment draw (spec §7.16).

    Attributes:
        values: 過程名稱 → 時間網格上的值 / process name → values on the time grid.
        seed_key: 產生此樣本的亂數串流鍵 / spawn key of the stream that produced it.
    """

    values: Mapping[str, NDArray[np.float64]] = field(default_factory=dict)
    seed_key: tuple[int, ...] = ()

    @classmethod
    def of(cls, scalars: Mapping[str, float], seed_key: tuple[int, ...] = ()) -> EnvironmentSample:
        """由純量建立（單一時間點）/ build from scalars (a single time point)."""
        return cls({k: np.array([float(v)]) for k, v in scalars.items()}, seed_key)

    def scalar(self, name: str, default: float) -> float:
        """第一個時間點的值；不存在時回傳 default / value at the first time point, or default."""
        arr = self.values.get(name)
        if arr is None or arr.size == 0:
            return default
        return float(arr.flat[0])

    def has(self, name: str) -> bool:
        """是否含此鍵 / whether the key is present."""
        return name in self.values


NOMINAL_ENVIRONMENT = EnvironmentSample()

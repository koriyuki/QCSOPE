"""環境樣本與共享隨機過程（spec §7.13、§7.14、§7.16）。

Environment samples and shared stochastic processes (spec §7.13, §7.14, §7.16).

共享過程（P10：錯誤不得預設獨立）：一條軌跡同時作用在 ``affects`` 列出的所有元件上。
Shared processes (P10: errors are not independent by default): one trajectory acts on every
component listed in ``affects``.

* :class:`OUProcess`：Ornstein–Uhlenbeck（溫度漂移、泵浦功率漂移、頻譜擴散）·
  temperature drift, pump-power drift, spectral diffusion. 精確離散化 / exact discretization::

      x_{k+1} = μ + (x_k − μ) e^{−Δ/τ} + σ √(1 − e^{−2Δ/τ}) ξ_k,   Cov(Δt) = σ² e^{−|Δt|/τ}

* :class:`TelegraphProcess`：二態馬可夫鏈（量子點閃爍）/ two-state Markov chain (QD blinking)::

      π_on = k_on / (k_on + k_off),   Cov(Δt) = π_on π_off e^{−(k_on + k_off)|Δt|}

* :class:`CryostatStage`：T = 0 K + ε（spec §7.13）。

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

import fnmatch
import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

__all__ = [
    "NOMINAL_ENVIRONMENT",
    "CryostatStage",
    "EnvironmentProcess",
    "EnvironmentSample",
    "OUProcess",
    "TelegraphProcess",
    "telegraph_correlation",
]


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


@dataclass(frozen=True, slots=True)
class CryostatStage:
    """低溫平台：唯一參數 ε（spec §7.13）/ cryostat stage; the only parameter is ε."""

    epsilon_k: float

    @property
    def temperature_k(self) -> float:
        """T = 0 K + ε."""
        return 0.0 + self.epsilon_k


@dataclass(frozen=True, slots=True)
class EnvironmentProcess(ABC):
    """共享隨機過程（spec §7.16）/ shared stochastic process.

    Attributes:
        name: 環境鍵（例如 ``qd0.frequency_offset``）/ environment key it produces.
        affects: 受影響元件 id 的 glob / component-id globs it acts on.
    """

    name: str
    affects: tuple[str, ...] = ()

    @abstractmethod
    def sample_path(self, t_s: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
        """在遞增時間點上的一條共享軌跡 / one shared trajectory on increasing times."""

    def affects_component(self, component_id: str) -> bool:
        """此過程是否作用在元件上 / whether the process acts on the component."""
        return any(fnmatch.fnmatchcase(component_id, g) for g in self.affects)


@dataclass(frozen=True, slots=True)
class OUProcess(EnvironmentProcess):
    """Ornstein–Uhlenbeck 過程（平穩起點）/ OU process started from its stationary law."""

    mean: float = 0.0
    std: float = 0.0
    correlation_time_s: float = 1.0

    def correlation(self, dt_s: float) -> float:
        """解析相關係數 e^{−|Δt|/τ} / analytic correlation coefficient."""
        return math.exp(-abs(dt_s) / self.correlation_time_s)

    def sample_path(self, t_s: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
        t = np.asarray(t_s, dtype=float)
        out = np.empty(t.shape)
        if t.size == 0:
            return out
        xi = rng.standard_normal(t.size)
        x = self.std * xi[0]
        out[0] = x
        decay = np.exp(-np.diff(t) / self.correlation_time_s)
        kick = self.std * np.sqrt(np.maximum(1.0 - decay * decay, 0.0))
        for k in range(1, t.size):
            x = x * decay[k - 1] + kick[k - 1] * xi[k]
            out[k] = x
        return out + self.mean


def telegraph_correlation(rate_on: float, rate_off: float, dt_s: float) -> float:
    """二態過程的自共變 π_on π_off e^{−k|Δt|} / telegraph autocovariance."""
    k = rate_on + rate_off
    p_on = rate_on / k
    return p_on * (1.0 - p_on) * math.exp(-k * abs(dt_s))


@dataclass(frozen=True, slots=True)
class TelegraphProcess(EnvironmentProcess):
    """二態（1 = 亮、0 = 暗）馬可夫鏈 / two-state Markov chain (1 = on, 0 = off).

    Attributes:
        rate_on: 暗 → 亮速率（1/s）/ off → on rate.
        rate_off: 亮 → 暗速率（1/s）/ on → off rate.
    """

    rate_on: float = 1.0
    rate_off: float = 0.0

    @property
    def on_fraction(self) -> float:
        """平穩亮態機率 / stationary on probability."""
        k = self.rate_on + self.rate_off
        return 1.0 if k == 0 else self.rate_on / k

    def sample_path(self, t_s: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
        t = np.asarray(t_s, dtype=float)
        out = np.empty(t.shape)
        if t.size == 0:
            return out
        k = self.rate_on + self.rate_off
        p_on = self.on_fraction
        u = rng.random(t.size)
        state = 1.0 if u[0] < p_on else 0.0
        out[0] = state
        decay = np.exp(-k * np.diff(t))
        for j in range(1, t.size):
            # P(on at t+Δ | state)：精確轉移 / exact transition probability
            p = p_on + (1.0 - p_on) * decay[j - 1] if state else p_on * (1.0 - decay[j - 1])
            state = 1.0 if u[j] < p else 0.0
            out[j] = state
        return out

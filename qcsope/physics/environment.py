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

* :class:`OneOverFProcess`：頻帶內 1/f PSD 的振動（spec §7.14），以對數均分轉角頻率的 OU 疊加
  （等權 Lorentzian 之和在頻帶內 ∝ 1/f）/ 1/f-PSD vibration in a band, as a sum of OU components with
  log-spaced corner frequencies (equal-weight Lorentzians sum to ∝ 1/f inside the band)::

      x(t) = Σ_i x_i(t),  x_i ~ OU(0, σ²/M, τ_i = 1/(2π f_i)),  Cov(Δt) = (σ²/M) Σ_i e^{−|Δt|/τ_i}

* 低溫平台 T = 0 K + ε 由 :class:`qcsope.physics.stages.CryostatStage` 的 ``EnvironmentAction`` 提供（spec §6.5、§7.13）/ the cryostat temperature comes from the cryostat-stage model.

每個過程都可逐步推進（``initial`` / ``advance``），供「每條軌跡一個樣本」的串流使用（§7.16 規則 3）。
Every process can be stepped (``initial`` / ``advance``) for per-trajectory streams (§7.16 rule 3).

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
    "EnvironmentProcess",
    "EnvironmentSample",
    "OUProcess",
    "OneOverFProcess",
    "StaticGaussianProcess",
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

    def key(self) -> tuple[tuple[str, float], ...]:
        """各過程第一個時間點的值，排序後可當快取 key / the first value of every process, sorted, for use as
        a cache key."""
        return tuple(sorted((k, float(np.ravel(v)[0])) for k, v in self.values.items() if np.size(v)))


NOMINAL_ENVIRONMENT = EnvironmentSample()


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

    @abstractmethod
    def initial(self, rng: np.random.Generator) -> NDArray[np.float64]:
        """平穩分布的初始狀態 / a state drawn from the stationary law."""

    @abstractmethod
    def advance(
        self, state: NDArray[np.float64], dt_s: float, rng: np.random.Generator
    ) -> NDArray[np.float64]:
        """精確推進 Δt / exact step by Δt."""

    def value(self, state: NDArray[np.float64]) -> float:
        """狀態對應的過程值 / the process value of a state."""
        return float(state[0])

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

    def initial(self, rng: np.random.Generator) -> NDArray[np.float64]:
        return np.array([self.mean + self.std * float(rng.standard_normal())])

    def advance(
        self, state: NDArray[np.float64], dt_s: float, rng: np.random.Generator
    ) -> NDArray[np.float64]:
        d = math.exp(-max(dt_s, 0.0) / self.correlation_time_s)
        kick = self.std * math.sqrt(max(1.0 - d * d, 0.0))
        return np.array([self.mean + (float(state[0]) - self.mean) * d + kick * float(rng.standard_normal())])


@dataclass(frozen=True, slots=True)
class OneOverFProcess(EnvironmentProcess):
    """頻帶 [f_min, f_max] 內 PSD ∝ 1/f、rms = ``rms`` 的過程（OU 疊加）/ 1/f-PSD process in a band.

    Attributes:
        rms: 總 rms（例如振動光程位移，m）/ total rms (e.g. vibration path displacement, m).
        f_min, f_max: 頻帶（Hz）/ band (Hz).
        n_components: OU 分量數；0 = 每十倍頻 2 個（至少 3）/ number of OU components; 0 = two per decade.
    """

    rms: float = 0.0
    f_min: float = 1.0
    f_max: float = 1e3
    n_components: int = 0

    def corner_frequencies(self) -> NDArray[np.float64]:
        """對數均分的轉角頻率 / log-spaced corner frequencies."""
        n = self.n_components or max(3, math.ceil(2.0 * math.log10(self.f_max / self.f_min)) + 1)
        return np.geomspace(self.f_min, self.f_max, n)

    def _taus_sigma(self) -> tuple[NDArray[np.float64], float]:
        f = self.corner_frequencies()
        return 1.0 / (2.0 * math.pi * f), self.rms / math.sqrt(f.size)

    def correlation(self, dt_s: float) -> float:
        """解析自相關係數 (1/M) Σ e^{−|Δt|/τ_i} / analytic autocorrelation coefficient."""
        taus, _ = self._taus_sigma()
        return float(np.mean(np.exp(-abs(dt_s) / taus)))

    def psd(self, f_hz: NDArray[np.float64]) -> NDArray[np.float64]:
        """單邊 PSD Σ 4 σ_i² τ_i / (1 + (2π f τ_i)²) / one-sided power spectral density."""
        taus, sig = self._taus_sigma()
        f = np.asarray(f_hz, dtype=float)[..., None]
        return np.asarray(np.sum(4.0 * sig * sig * taus / (1.0 + (2.0 * math.pi * f * taus) ** 2), axis=-1))

    def sample_path(self, t_s: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
        t = np.asarray(t_s, dtype=float)
        out = np.empty(t.shape)
        if t.size == 0:
            return out
        state = self.initial(rng)
        out[0] = self.value(state)
        for k in range(1, t.size):
            state = self.advance(state, float(t[k] - t[k - 1]), rng)
            out[k] = self.value(state)
        return out

    def initial(self, rng: np.random.Generator) -> NDArray[np.float64]:
        taus, sig = self._taus_sigma()
        return np.asarray(sig * rng.standard_normal(taus.size), dtype=float)

    def advance(
        self, state: NDArray[np.float64], dt_s: float, rng: np.random.Generator
    ) -> NDArray[np.float64]:
        taus, sig = self._taus_sigma()
        d = np.exp(-max(dt_s, 0.0) / taus)
        return np.asarray(
            state * d + sig * np.sqrt(np.maximum(1.0 - d * d, 0.0)) * rng.standard_normal(taus.size)
        )

    def value(self, state: NDArray[np.float64]) -> float:
        return float(np.sum(state))


def telegraph_correlation(rate_on: float, rate_off: float, dt_s: float) -> float:
    """二態過程的自共變 π_on π_off e^{−k|Δt|} / telegraph autocovariance."""
    k = rate_on + rate_off
    p_on = rate_on / k
    return p_on * (1.0 - p_on) * math.exp(-k * abs(dt_s))


@dataclass(frozen=True, slots=True)
class StaticGaussianProcess(EnvironmentProcess):
    """準靜態高斯偏移：每條軌跡抽一次，之後不變（例如 Stark 調諧後的殘差，spec §7.10）。
    Quasi-static Gaussian offset: drawn once per trajectory and then constant (e.g. the residual after
    Stark tuning, spec §7.10)."""

    mean: float = 0.0
    std: float = 0.0

    def sample_path(self, t_s: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
        t = np.asarray(t_s, dtype=float)
        return np.full(t.shape, self.mean + self.std * float(rng.standard_normal()) if t.size else 0.0)

    def initial(self, rng: np.random.Generator) -> NDArray[np.float64]:
        return np.array([self.mean + self.std * float(rng.standard_normal())])

    def advance(
        self, state: NDArray[np.float64], dt_s: float, rng: np.random.Generator
    ) -> NDArray[np.float64]:
        del dt_s, rng
        return np.array(state, dtype=float)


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

    def initial(self, rng: np.random.Generator) -> NDArray[np.float64]:
        return np.array([1.0 if rng.random() < self.on_fraction else 0.0])

    def advance(
        self, state: NDArray[np.float64], dt_s: float, rng: np.random.Generator
    ) -> NDArray[np.float64]:
        p_on = self.on_fraction
        d = math.exp(-(self.rate_on + self.rate_off) * max(dt_s, 0.0))
        p = p_on + (1.0 - p_on) * d if state[0] else p_on * (1.0 - d)
        return np.array([1.0 if rng.random() < p else 0.0])

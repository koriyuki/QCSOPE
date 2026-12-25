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

* :class:`TabulatedPSDProcess`：``psd_model: table`` 的振動，任意 PSD 的諧波疊加 / vibration with a tabulated
  PSD, a sum of harmonics.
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
import itertools
import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from qcsope.hardware.environment import psd_integral

__all__ = [
    "NOMINAL_ENVIRONMENT",
    "EnvironmentProcess",
    "EnvironmentSample",
    "OUProcess",
    "OneOverFProcess",
    "StaticGaussianProcess",
    "TabulatedPSDProcess",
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


@dataclass(frozen=True, slots=True)
class TabulatedPSDProcess(EnvironmentProcess):
    """單邊 PSD 由表給定的平穩高斯過程 / a stationary Gaussian process with a tabulated one-sided PSD.

    兩點間以冪次律（雙對數直線）內插，表的頻率範圍外為 0。過程是諧波的和 x(t) = Σ_i A_i cos(2π f_i t) +
    B_i sin(2π f_i t)：頻帶切成窄區間，每條軌跡在各區間依 PSD 抽一個 f_i，A_i、B_i 為變異數等於該區間積分的
    高斯數，所以系綜自相關恰為 ∫ S(f) cos(2π f Δt) df，任意 Δt 都能精確推進。
    Between points the PSD is a power law (a straight line on log–log axes); outside the table it is 0. The
    process is a sum of harmonics: the band is cut into narrow bins, each trajectory draws one f_i per bin from
    the PSD, and A_i, B_i are Gaussian with the bin's integral as variance. The ensemble autocorrelation is
    exactly ∫ S(f) cos(2π f Δt) df, and any Δt can be stepped exactly.

    Attributes:
        points: (頻率 Hz, PSD) 的點，頻率嚴格遞增 / (frequency in Hz, PSD) points, increasing in frequency.
        bins_per_decade: 每十倍頻的區間數（每段至少 4 個）/ bins per decade (at least four per segment).
    """

    points: tuple[tuple[float, float], ...] = ((1.0, 1.0), (2.0, 1.0))
    bins_per_decade: int = 16

    @property
    def rms(self) -> float:
        """總 rms = √∫S df / total rms."""
        return math.sqrt(sum(psd_integral(self.points)))

    def psd(self, f_hz: NDArray[np.float64]) -> NDArray[np.float64]:
        """內插的單邊 PSD / the interpolated one-sided PSD."""
        f = np.asarray(f_hz, dtype=float)
        lf, ls = np.log(np.asarray(self.points, dtype=float)).T
        inside = (f >= self.points[0][0]) & (f <= self.points[-1][0])
        return np.where(inside, np.exp(np.interp(np.log(np.where(inside, f, 1.0)), lf, ls)), 0.0)

    def _bins(self) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """(邊界 [n + 1], 區間 PSD 冪次 + 1 [n], 區間變異數 [n]) / (edges, PSD exponent + 1, variances)."""
        edges = [self.points[0][0]]
        power: list[float] = []
        for (f1, s1), (f2, s2) in itertools.pairwise(self.points):
            n = max(4, math.ceil(self.bins_per_decade * math.log10(f2 / f1)))
            edges.extend(float(x) for x in np.geomspace(f1, f2, n + 1)[1:])
            power.extend([math.log(s2 / s1) / math.log(f2 / f1) + 1.0] * n)
        s = self.psd(np.clip(np.array(edges), self.points[0][0], self.points[-1][0]))
        var = psd_integral(list(zip(edges, s.tolist(), strict=True)))
        return np.array(edges), np.array(power), np.array(var)

    def sample_path(self, t_s: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
        t = np.asarray(t_s, dtype=float)
        if t.size == 0:
            return np.empty(t.shape)
        a, b, f = np.split(self.initial(rng), 3)
        phase = 2.0 * math.pi * np.outer(t - t[0], f)
        return np.asarray(np.cos(phase) @ a + np.sin(phase) @ b)

    def initial(self, rng: np.random.Generator) -> NDArray[np.float64]:
        edges, power, var = self._bins()
        u = rng.random(var.size)
        # 區間內機率密度 ∝ f^(p) 的反函數；q = p + 1 → 0 時為對數均勻 / the inverse distribution of f^p in a
        # bin; log-uniform as q = p + 1 → 0
        lr = np.log(edges[1:] / edges[:-1])
        q = power * lr
        small = np.abs(q) < 1e-9
        x = np.where(small, u * lr, np.log1p(u * np.expm1(q)) / np.where(small, 1.0, power))
        amp = np.sqrt(var)
        return np.concatenate(
            [amp * rng.standard_normal(var.size), amp * rng.standard_normal(var.size), edges[:-1] * np.exp(x)]
        )

    def advance(
        self, state: NDArray[np.float64], dt_s: float, rng: np.random.Generator
    ) -> NDArray[np.float64]:
        del rng  # 諧波的推進是確定的 / harmonics advance deterministically
        a, b, f = np.split(np.asarray(state, dtype=float), 3)
        c, s = np.cos(2.0 * math.pi * f * dt_s), np.sin(2.0 * math.pi * f * dt_s)
        return np.concatenate([a * c + b * s, b * c - a * s, f])

    def value(self, state: NDArray[np.float64]) -> float:
        return float(np.sum(state[: state.size // 3]))


def telegraph_correlation(rate_on: float, rate_off: float, dt_s: float) -> float:
    """二態過程的自共變 π_on π_off e^{−k|Δt|}；兩個速率都是 0 時狀態不變，為 0 / telegraph autocovariance;
    0 when both rates are 0, because the state never changes."""
    k = rate_on + rate_off
    if k == 0.0:
        return 0.0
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

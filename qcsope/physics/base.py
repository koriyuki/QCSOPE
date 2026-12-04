"""元件模型的共同介面（spec §6.5）與 ``ModeTransfer``。

Common component-model interface (spec §6.5) and ``ModeTransfer``.

每個元件模型：
Every component model:

* 以 ``derive_dynamics(params, env, wavelength_m)`` 由已解析的參數（spec §6.3）推導作用，
  不呼叫任何理想閘矩陣（spec P1）。
  derives its action from resolved parameters (spec §6.3) via ``derive_dynamics``, never calling an
  ideal gate matrix (spec P1).
* 在每個精度層級都有 ``ValidityDomain`` 與 ``effects_included()``（spec §7.17、AC-02.8）。
  has a ``ValidityDomain`` and ``effects_included()`` for every fidelity level.
* 不自行抽亂數：隨機性只經由 ``EnvironmentSample`` 或 ``realize(seed)`` 進入（Mojo 準備度）。
  draws no randomness itself: randomness enters only via ``EnvironmentSample`` or ``realize(seed)``.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError
from qcsope.hardware import Diagnostic, ResolvedParam
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.environment import EnvironmentSample
from qcsope.provenance.vocabulary import check_effects

__all__ = [
    "T_REF_K",
    "ClassicalTiming",
    "ComponentAction",
    "DetectorResponse",
    "Hamiltonian",
    "ModeTransfer",
    "ParamMap",
    "PhysicalComponent",
    "SourceEmission",
]

ParamMap = Mapping[str, ResolvedParam]
T_REF_K = 293.15  # 預設晶片溫度 / default chip temperature
C_LIGHT = 299_792_458.0


@dataclass(frozen=True, slots=True)
class ModeTransfer:
    """線性光學作用（spec §6.5）/ linear-optical action (spec §6.5).

    Attributes:
        matrix: m_out × m_in 複數模式轉換矩陣，σ_max ≤ 1 / complex mode-transfer matrix.
        modes_in / modes_out: 模式標籤，例如 ``"in0"``、``"in.H"`` / mode labels.
        wavelength_m: 求值的波長 / wavelength the action was evaluated at.
        group_delay_s: 每個輸出模式的群延遲 / group delay per output mode.
        component_id: 元件 id。
        fidelity: 精度層級 / fidelity level.
        effects: 本次計算納入的物理效應（受控詞彙）/ physical effects included (controlled vocabulary).
    """

    matrix: NDArray[np.complex128]
    modes_in: tuple[str, ...]
    modes_out: tuple[str, ...]
    wavelength_m: float
    group_delay_s: tuple[float, ...]
    component_id: str
    fidelity: str
    effects: tuple[str, ...]

    def __post_init__(self) -> None:
        shape = (len(self.modes_out), len(self.modes_in))
        if self.matrix.shape != shape:
            raise PhysicsError(
                "PHYS-E004",
                f"矩陣形狀 {self.matrix.shape} 與模式數 {shape} 不符",
                f"matrix shape {self.matrix.shape} does not match mode counts {shape}",
            )


@dataclass(frozen=True, slots=True)
class SourceEmission:
    """光源每個脈衝的光子數分布（spec §7.10、§7.11）/ per-pulse photon-number distribution of a source.

    Attributes:
        modes_out: 輸出埠，例如 ``("out",)``、``("signal", "idler")`` / output ports.
        distribution: 各輸出埠光子數 → 機率（總和 = 1 − truncated_weight）/ occupation → probability.
        polarization: 每個輸出埠的偏振標籤（"H"、"V" 或 ""）/ polarization label per output port.
        wavelength_m: 中心波長 / centre wavelength.
        emission_delay_s: 相對於觸發的平均發射延遲 / mean emission delay after the trigger.
        truncated_weight: 截斷的光子數機率 / probability lost to photon-number truncation.
        internal: 光子內部態的摘要（不可區分性、線寬、頻率偏移、純度…），供多光子引擎（CP5）使用 /
            summary of the photons' internal state (indistinguishability, linewidth, offset, purity…)
            for the multi-photon engine (CP5).
    """

    modes_out: tuple[str, ...]
    distribution: Mapping[tuple[int, ...], float]
    polarization: Mapping[str, str]
    wavelength_m: float
    emission_delay_s: float
    component_id: str
    fidelity: str
    effects: tuple[str, ...]
    truncated_weight: float = 0.0
    internal: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        total = sum(self.distribution.values())
        if (
            any(p < -1e-15 for p in self.distribution.values())
            or abs(total + self.truncated_weight - 1.0) > 1e-9
        ):
            raise PhysicsError(
                "PHYS-E004",
                f"光子數分布不合法（總和 {total:.12g} + 截斷 {self.truncated_weight:.3g} ≠ 1）",
                f"invalid photon-number distribution (sum {total:.12g} + truncated {self.truncated_weight:.3g} != 1)",
            )
        for occ in self.distribution:
            if len(occ) != len(self.modes_out):
                raise PhysicsError(
                    "PHYS-E004", "光子數向量長度與輸出埠不符", "occupation length != output ports"
                )

    def mean_photon_number(self, mode: int = 0) -> float:
        """⟨n⟩ of one output port."""
        return float(sum(p * occ[mode] for occ, p in self.distribution.items()))


@dataclass(frozen=True, slots=True)
class DetectorResponse:
    """單光子探測器的 POVM 與時間響應（spec §7.12）/ detector POVM and timing response.

    Π_off(n) = (1 − p_d)(1 − η)^n，p_d = R_dc · t_window；PNR：
    Π_k = Σ_n C(n,k) η^k (1−η)^{n−k} |n⟩⟨n|（與暗計數摺積 / convolved with dark counts）。

    記憶（``memory``）/ memory after a click at t0:
    ``"recovery"``（SNSPD）η(t) = η0 (1 − e^{−(t−t0)/τ_reset})；
    ``"non_paralyzable"``（SPAD）t − t0 < t_dead 時 η = 0；
    ``"paralyzable"``：dead time 內被吸收的光子重新開始 dead time / absorbed photons restart it；
    ``"none"``：無記憶 / no memory.
    """

    efficiency: float
    dark_count_rate_hz: float
    jitter_sigma_s: float
    component_id: str
    fidelity: str
    effects: tuple[str, ...]
    pnr: bool = False
    pnr_levels: int = 1
    memory: str = "none"
    recovery_time_s: float = 0.0
    afterpulse_probability: float = 0.0
    afterpulse_time_s: float = 0.0
    jitter_tail_weight: float = 0.0
    jitter_tail_time_s: float = 0.0

    def recovery(self, dt_s: float | NDArray[np.float64]) -> NDArray[np.float64]:
        """上次點擊後 Δt 時的相對效率 η(Δt)/η0 / relative efficiency Δt after a click."""
        dt = np.asarray(dt_s, dtype=float)
        if self.memory == "recovery" and self.recovery_time_s > 0:
            return np.asarray(-np.expm1(-np.maximum(dt, 0.0) / self.recovery_time_s))
        if self.memory in ("non_paralyzable", "paralyzable"):
            return np.asarray((dt >= self.recovery_time_s).astype(float))
        return np.ones_like(dt)

    def sample_jitter(self, rng: np.random.Generator, size: int | tuple[int, ...]) -> NDArray[np.float64]:
        """Δ ~ N(0, σ²) ⊕ 指數尾（權重 w、時間常數 τ_tail）/ Gaussian core plus exponential tail."""
        out: NDArray[np.float64] = rng.normal(0.0, 1.0, size) * self.jitter_sigma_s
        if self.jitter_tail_weight > 0 and self.jitter_tail_time_s > 0:
            tail = rng.random(size) < self.jitter_tail_weight
            out = out + tail * rng.exponential(self.jitter_tail_time_s, size)
        return out

    def pnr_povm(self, n_max: int, window_s: float) -> NDArray[np.float64]:
        """PNR POVM 對角元素 Π[k, n]，k = 0..levels（最後一級為 ≥ levels）/ PNR POVM diagonals.

        暗計數：每個視窗至多一次泊松暗計數，使讀數 +1 / at most one dark count adds one.
        """
        from math import comb

        levels = max(self.pnr_levels, 1)
        eta = self.efficiency
        p_d = self.dark_probability(window_s)
        pk = np.zeros((levels + 1, n_max + 1))
        for n in range(n_max + 1):
            for k in range(n + 1):
                pk[min(k, levels), n] += comb(n, k) * eta**k * (1.0 - eta) ** (n - k)
        out = (1.0 - p_d) * pk
        out[1:] += p_d * pk[:-1]
        out[levels] += p_d * pk[levels]
        return out

    def dark_probability(self, window_s: float) -> float:
        """p_d = 1 − exp(−R_dc t)（小 t 時 ≈ R_dc t）/ dark-count probability per window."""
        return float(-np.expm1(-self.dark_count_rate_hz * max(window_s, 0.0)))

    def click_probability(self, n_photons: int, window_s: float) -> float:
        """P(click | n) = 1 − (1 − p_d)(1 − η)^n."""
        return 1.0 - (1.0 - self.dark_probability(window_s)) * (1.0 - self.efficiency) ** n_photons

    def povm_diagonal(self, n_max: int, window_s: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """(Π_off, Π_on) 在 Fock 基底 0..n_max 的對角元素 / Fock-diagonal POVM elements."""
        n = np.arange(n_max + 1, dtype=np.float64)
        off: NDArray[np.float64] = (1.0 - self.dark_probability(window_s)) * (1.0 - self.efficiency) ** n
        on: NDArray[np.float64] = 1.0 - off
        return off, on


@dataclass(frozen=True, slots=True)
class Hamiltonian:
    """物質系統的 H(t) 與 Lindblad 算符（spec §6.5；量子點、transmon、離子）。

    Hamiltonian H(t) and Lindblad operators of a matter system (spec §6.5).

    H(t) = h0 + Σ_k u_k(t) · controls[k]，u_k 是控制訊號（實數，SI；由 Physical IR 的指令給出）。
    H(t) = h0 + Σ_k u_k(t) controls[k], where u_k are real control signals given by the Physical IR.
    單位為角頻率（rad/s，ħ = 1）/ in angular frequency (rad/s, ħ = 1).

    Attributes:
        dims: 子系統維度 / subsystem dimensions.
        labels: 子系統名稱 / subsystem labels.
        h0: 靜態部分 / static part.
        controls: 控制名稱 → 算符（Hermitian）/ control name → Hermitian operator.
        collapse: Lindblad 跳躍算符（已含 √γ）/ Lindblad jump operators (with √γ included).
        frame: 文字描述的旋轉框架 / the rotating frame, described in words.
    """

    dims: tuple[int, ...]
    labels: tuple[str, ...]
    h0: NDArray[np.complex128]
    controls: Mapping[str, NDArray[np.complex128]] = field(default_factory=dict)
    collapse: tuple[NDArray[np.complex128], ...] = ()
    frame: str = ""

    @property
    def dim(self) -> int:
        return int(np.prod(self.dims)) if self.dims else 1

    def at(self, values: Mapping[str, float]) -> NDArray[np.complex128]:
        """給定控制值的 H / H for given control values."""
        out = np.array(self.h0, dtype=np.complex128, copy=True)
        for k, v in values.items():
            if v != 0.0:
                out += float(v) * self.controls[k]
        return out

    def hermiticity_error(self) -> float:
        """max ‖H − H†‖（h0 與每個控制算符）/ largest anti-Hermitian part."""
        mats = [self.h0, *self.controls.values()]
        return max(float(np.max(np.abs(m - m.conj().T))) if m.size else 0.0 for m in mats)


@dataclass(frozen=True, slots=True)
class ClassicalTiming:
    """古典電子學的延遲與吞吐量（spec §6.5、§7.15）/ latency and throughput of classical electronics.

    Attributes:
        latency_s: 此級的固定延遲 / fixed latency of this stage.
        component_id, fidelity, effects: 來源元件 / source component.
        jitter_s: 延遲抖動 rms / latency jitter.
        resolution_s: 時間解析度（時間標記器）/ time resolution (tagger).
        clock_hz: 時脈（FPGA、解碼器）/ clock (FPGA, decoder).
        dac_s: DAC 與驅動延遲（FPGA）/ DAC and driver latency (FPGA).
        algorithm: 解碼演算法（解碼器）/ decoder algorithm.
        cycles: 解碼週期係數 (c0, c1, c2)，NaN = 未提供 / decoder cycle coefficients.
    """

    latency_s: float
    component_id: str
    fidelity: str
    effects: tuple[str, ...]
    jitter_s: float = 0.0
    resolution_s: float = 0.0
    clock_hz: float = math.nan
    dac_s: float = 0.0
    algorithm: str = ""
    cycles: tuple[float, float, float] = (math.nan, math.nan, math.nan)


ComponentAction = ModeTransfer | SourceEmission | DetectorResponse | Hamiltonian | ClassicalTiming


class PhysicalComponent(ABC):
    """所有元件模型的基底類別 / base class of all component models.

    Args:
        component_id: QHDL 元件 id。
        fidelity: 精度層級 / fidelity level.
        settings: 非數值設定（材料名稱等），例如 ``{"core": "Si3N4"}`` / non-numeric settings.
    """

    type_name: ClassVar[str] = ""
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1")
    validity_domains: ClassVar[Mapping[str, ValidityDomain]] = {}
    effects_by_level: ClassVar[Mapping[str, tuple[str, ...]]] = {}
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def __init__(
        self, component_id: str, fidelity: str = "L1", settings: Mapping[str, str] | None = None
    ) -> None:
        if fidelity not in self.fidelity_levels:
            raise PhysicsError(
                "PHYS-E002",
                f"{self.type_name} 模型不支援精度層級 {fidelity}（支援 {list(self.fidelity_levels)}）",
                f"{self.type_name} model does not support fidelity {fidelity} (supports {list(self.fidelity_levels)})",
            )
        self.id = component_id
        self.fidelity = fidelity
        self.settings: Mapping[str, str] = dict(settings or {})

    # -- spec §6.5 interface -------------------------------------------------------------------
    @abstractmethod
    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> ComponentAction:
        """由已解析參數推導元件作用 / derive the component action from resolved parameters."""

    def effects_included(self) -> tuple[str, ...]:
        """此精度層級納入的物理效應（spec §9.5）/ physical effects modelled at this fidelity."""
        return check_effects(self.effects_by_level.get(self.fidelity, ()))

    def validity(self) -> ValidityDomain:
        """此精度層級的模型適用範圍（spec §7.17）/ validity domain at this fidelity."""
        return self.validity_domains.get(self.fidelity, ValidityDomain())

    def failure_modes(self) -> tuple[str, ...]:
        """故障注入效應名稱（spec §18）/ fault-injection effect names."""
        return self.failure_modes_

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> list[Diagnostic]:
        """參數超出適用範圍時回傳 QHDL-W004 / QHDL-W004 diagnostics for out-of-domain values.

        ``ranges`` 的鍵可為參數名、``"wavelength"`` 或 ``"temperature"``。
        ``ranges`` keys may be parameter names, ``"wavelength"`` or ``"temperature"``.
        """
        out: list[Diagnostic] = []
        for key, (lo, hi) in sorted(self.validity().ranges.items()):
            if key == "wavelength":
                value: float | None = wavelength_m
            elif key == "temperature":
                value = self.temperature(params, env)
            else:
                value = params[key].value_si if key in params else None
            if value is not None and not (lo <= value <= hi):
                out.append(
                    Diagnostic(
                        "QHDL-W004",
                        f"{self.id}.{key} = {value:.6g} 超出 {self.type_name} {self.fidelity} 模型適用範圍 [{lo:.6g}, {hi:.6g}]",
                        f"{self.id}.{key} = {value:.6g} is outside the {self.type_name} {self.fidelity} model domain [{lo:.6g}, {hi:.6g}]",
                        f"{self.id}",
                    )
                )
        return out

    # -- helpers -------------------------------------------------------------------------------
    def temperature(self, params: ParamMap, env: EnvironmentSample) -> float:
        """元件溫度：環境樣本 ≻ runtime 參數 ≻ 晶片溫度 ≻ 293.15 K。
        Component temperature: environment sample ≻ runtime param ≻ chip temperature ≻ 293.15 K."""
        key = f"{self.id}.temperature"
        if env.has(key):
            return env.scalar(key, T_REF_K)
        if "temperature" in params:
            return params["temperature"].value_si
        return env.scalar("chip_temperature", T_REF_K)

    def _get(self, params: ParamMap, name: str, default: float | None = None) -> float:
        if name in params:
            return params[name].value_si
        if default is None:
            raise PhysicsError(
                "PHYS-E001",
                f"{self.type_name} '{self.id}' 的 {self.fidelity} 模型需要參數 '{name}'",
                f"the {self.fidelity} {self.type_name} model of '{self.id}' needs parameter '{name}'",
                "在 QHDL 的 design / calibration 中提供，或改用較低精度層級",
                "provide it in the QHDL design / calibration, or use a lower fidelity level",
            )
        return default

    def _opt(self, params: ParamMap, name: str) -> float | None:
        return params[name].value_si if name in params else None

    def _setting(self, name: str, default: str | None = None) -> str:
        val = self.settings.get(name, default)
        if val is None:
            raise PhysicsError(
                "PHYS-E001",
                f"{self.type_name} '{self.id}' 需要設定 '{name}'（例如材料）",
                f"{self.type_name} '{self.id}' needs setting '{name}' (e.g. a material)",
            )
        return val

    def _transfer(
        self,
        matrix: NDArray[np.complex128],
        modes_in: tuple[str, ...],
        modes_out: tuple[str, ...],
        wavelength_m: float,
        delay_s: float | tuple[float, ...] = 0.0,
    ) -> ModeTransfer:
        delays = delay_s if isinstance(delay_s, tuple) else (float(delay_s),) * len(modes_out)
        return ModeTransfer(
            np.asarray(matrix, dtype=complex),
            modes_in,
            modes_out,
            wavelength_m,
            delays,
            self.id,
            self.fidelity,
            self.effects_included(),
        )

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
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError, QHDLError, choices
from qcsope.hardware import Diagnostic, ResolvedParam
from qcsope.hardware.registry import ValidityDomain, get_spec
from qcsope.physics.environment import EnvironmentSample
from qcsope.provenance.vocabulary import check_effects
from qcsope.units import unit_example

if TYPE_CHECKING:
    from qcsope.hardware.model import ComponentDecl
    from qcsope.hardware.registry import ComponentSpec, FieldSpec

__all__ = [
    "T_REF_K",
    "CalibrationData",
    "CalibrationRecord",
    "ClassicalTiming",
    "ComponentAction",
    "DetectorPOVM",
    "EnvironmentAction",
    "Geometry",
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
        group_delay_dispersion_s2: 每個輸出模式的群延遲色散 GDD = dτ_g/dω（s²；空 = 未提供，視為 0）。
            與 ``group_delay_s`` 一起給出對內部頻率自由度的作用 φ(ω) 的二階展開（:meth:`spectral_phase`，
            spec §6.5、§7.2）/ group-delay dispersion per output mode (empty = not given, taken as 0);
            with ``group_delay_s`` it gives the second-order expansion of the action φ(ω) on the
            internal frequency degree of freedom.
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
    group_delay_dispersion_s2: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        shape = (len(self.modes_out), len(self.modes_in))
        if self.matrix.shape != shape:
            raise PhysicsError(
                "PHYS-E004",
                f"矩陣形狀 {self.matrix.shape} 與模式數 {shape} 不符",
                f"matrix shape {self.matrix.shape} does not match mode counts {shape}",
                "矩陣的列對應 modes_out、欄對應 modes_in；形狀相反時轉置它",
                "rows belong to modes_out and columns to modes_in; transpose the matrix if they are swapped",
            )
        if self.group_delay_dispersion_s2 and len(self.group_delay_dispersion_s2) != shape[0]:
            raise PhysicsError(
                "PHYS-E004",
                "group_delay_dispersion_s2 的長度須等於輸出模式數",
                "group_delay_dispersion_s2 needs one entry per output mode",
                f"目前有 {len(self.group_delay_dispersion_s2)} 項、{shape[0]} 個輸出模式；沒有色散時給空的 "
                "tuple",
                f"it has {len(self.group_delay_dispersion_s2)} entries for {shape[0]} output modes; pass "
                "an empty tuple when there is no dispersion",
            )

    def spectral_phase(self, dnu_hz: NDArray[np.float64]) -> NDArray[np.complex128]:
        """對內部頻率自由度的作用 e^{i[φ(ω) − φ(ω₀)]}（每個輸出模式，二階展開）/ the action on the internal
        frequency degree of freedom, per output mode, to second order.

        φ(ω₀ + Δω) − φ(ω₀) ≈ τ_g Δω + ½ GDD Δω²（spec §7.2：τ_g = n_g L / c，GDD 來自 GVD）。
        Returns complex128[m_out, K] for the offsets ``dnu_hz`` (Δω = 2π Δν).
        """
        dw = 2.0 * np.pi * np.asarray(dnu_hz, dtype=float)
        tau = np.asarray(self.group_delay_s, dtype=float)
        gdd = (
            np.asarray(self.group_delay_dispersion_s2, dtype=float)
            if self.group_delay_dispersion_s2
            else np.zeros(len(self.modes_out))
        )
        out: NDArray[np.complex128] = np.exp(1j * (np.outer(tau, dw) + 0.5 * np.outer(gdd, dw * dw)))
        return out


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
            ``extra_photon_fraction``（量子點）：發射的光子中屬於額外光子（再激發、雷射洩漏）的比例；
            額外光子與所有光子可區分 / (quantum dots) the share of extra photons (re-excitation, laser
            leakage) among the emitted ones; an extra photon is distinguishable from every photon.
            ``frequency_offset_hz``：光子中心頻率的偏移；``frequency_offset_hz.<埠>`` 為個別輸出埠的值
            （SPDC 的閒置光子與信號反向，ω_s + ω_i = ω_p）/ shift of the photons' centre frequency;
            ``frequency_offset_hz.<port>`` overrides it for one output port (an SPDC idler moves opposite
            to the signal).
            ``pair_exchange_overlap``（SPDC L2）：一對光子交換兩個頻率的重疊 E = ∬ f*(ω₁, ω₂) f(ω₂, ω₁)，
            在 [−1, 1]；50:50 分束器後兩側各一個光子的機率為 (1 − E)/2 / the overlap of a pair with its two
            frequencies exchanged, in [−1, 1]: behind a 50:50 splitter P(1,1) = (1 − E)/2.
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
                "把分布除以總和，或把截掉的機率寫進 truncated_weight；機率不得為負",
                "divide the distribution by its sum, or put the cut-off probability in truncated_weight; "
                "no probability may be negative",
            )
        for occ in self.distribution:
            if len(occ) != len(self.modes_out):
                raise PhysicsError(
                    "PHYS-E004",
                    "光子數向量長度與輸出埠不符",
                    "occupation length != output ports",
                    f"向量 {occ} 要有 {len(self.modes_out)} 項，每個輸出模式一項",
                    f"the vector {occ} needs {len(self.modes_out)} entries, one per output mode",
                )

    def mean_photon_number(self, mode: int = 0) -> float:
        """⟨n⟩ of one output port."""
        return float(sum(p * occ[mode] for occ, p in self.distribution.items()))

    @property
    def indistinguishability(self) -> float:
        """M：一般光子（不是再激發或洩漏光子）的不可區分性，在 [0, 1] / M of a regular photon.

        量子點為單光子重疊 M（不含 g2 的損失，spec §7.10）；SPDC 為頻譜純度。The single-photon overlap M
        for a quantum dot (without the g2 loss), the spectral purity for SPDC.
        """
        m = float(self.internal.get("indistinguishability", self.internal.get("purity", 1.0)))
        return max(min(m, 1.0), 0.0)

    def frequency_offset_hz(self, mode: int = 0) -> float:
        """輸出埠 ``mode`` 的光子中心頻率偏移（Hz）/ centre-frequency offset of the photons in one output port."""
        common = self.internal.get("frequency_offset_hz", 0.0)
        return float(self.internal.get(f"frequency_offset_hz.{self.modes_out[mode]}", common))

    @property
    def separate_extra_photons(self) -> bool:
        """同一發射的第二個光子是否與其他光子可區分（量子點：再激發、雷射洩漏）/ whether the second photon
        of one emission is distinguishable from every photon (a quantum dot's re-excitation or leakage)."""
        return "extra_photon_fraction" in self.internal

    def lone_photon_purity(self) -> float:
        """只有一個光子的發射中，該光子處於光源波包的機率 √M (1 − q) / the probability that the photon of
        a one-photon emission is in the source's wavepacket.

        q 是該光子其實是額外光子（一般光子已在光源的收集鏈中損失）的機率。每個有光的脈衝（機率 L = P(n ≥ 1)）
        平均送出 L 個一般光子與 r L 個額外光子（r 為 ``extra_photon_fraction``），其中 P₂ 對同時到達，所以
        q = (r L − P₂) / (L + r L − 2 P₂)；沒有損失也沒有洩漏時 q = 0。
        q is the probability that this photon is the extra one, the regular photon having been lost in the
        source's collection chain. The pulses with light (probability L = P(n ≥ 1)) deliver L regular photons
        and r L extra ones on average (r is ``extra_photon_fraction``), P₂ of them in pairs, so
        q = (r L − P₂) / (L + r L − 2 P₂); q = 0 without loss or leakage.
        """
        x = math.sqrt(self.indistinguishability)
        if not self.separate_extra_photons:
            return x
        r = float(self.internal["extra_photon_fraction"])
        lit = sum(p for occ, p in self.distribution.items() if sum(occ) >= 1)
        paired = sum(p * (sum(occ) - 1) for occ, p in self.distribution.items() if sum(occ) >= 2)
        lone = lit * (1.0 + r) - 2.0 * paired
        if lone <= 0.0:
            return x
        return x * (1.0 - max(min((r * lit - paired) / lone, 1.0), 0.0))


@dataclass(frozen=True, slots=True)
class DetectorPOVM:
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
        """p_d = 1 − exp(−R_dc t)（小 t 時 ≈ R_dc t）/ dark-count probability per window.

        Raises:
            ValueError: 視窗不是 ≥ 0 的有限秒數 / the window is not a finite time ≥ 0.
        """
        if not 0.0 <= window_s < math.inf:
            raise ValueError(
                f"偵測視窗必須是 ≥ 0 的有限秒數：{window_s!r} / the window must be a finite time ≥ 0"
            )
        return float(-np.expm1(-self.dark_count_rate_hz * window_s))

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


@dataclass(frozen=True, slots=True)
class EnvironmentAction:
    """對共享環境的作用（spec §6.5 規則 1–3）：低溫平台、馬達旋轉台。
    Action on the shared environment (spec §6.5 rules 1–3): cryostat stage, motorized rotation stage.

    元件不抽亂數；環境模型在每次抽樣時把 N(0, spreads[k]²) 加到 ``values[k]``。
    The component draws no randomness; the environment model adds N(0, spreads[k]²) to ``values[k]``
    at every draw.

    Attributes:
        values: 環境鍵 → 確定值（SI）/ environment key → deterministic value (SI).
        spreads: 環境鍵 → 每次抽樣的零均值高斯誤差 1σ（SI）/ 1-sigma of the per-draw Gaussian error.
        targets: 受影響的元件 id / ids of the affected components.
        component_id, fidelity, effects: 來源元件 / source component.
    """

    values: Mapping[str, float]
    spreads: Mapping[str, float]
    targets: tuple[str, ...]
    component_id: str
    fidelity: str
    effects: tuple[str, ...]

    def __post_init__(self) -> None:
        bad = {k: v for k, v in self.spreads.items() if not (math.isfinite(v) and v >= 0.0)}
        if bad or not set(self.spreads) <= set(self.values):
            raise PhysicsError(
                "PHYS-E004",
                f"{self.component_id} 的環境誤差 σ 必須非負、有限且有對應的值：{bad or sorted(self.spreads)}",
                f"environment spreads of {self.component_id} must be finite, non-negative and keyed like "
                f"values: {bad or sorted(self.spreads)}",
                "spreads 的每個鍵都要在 values 中；只有誤差而沒有確定值時，在 values 給 0",
                "every key of spreads must be in values; give 0 in values for a pure error",
            )


ComponentAction = (
    ModeTransfer | SourceEmission | DetectorPOVM | Hamiltonian | ClassicalTiming | EnvironmentAction
)

#: 視為幾何的量綱 / dimensions treated as geometry
_GEOMETRY_DIMENSIONS = frozenset({"length", "angle"})
#: 量綱為長度或角度、但描述的不是元件形狀的參數（波長、耦合衰減長度、旋轉台精度）
#: length/angle-dimensioned parameters that do not describe the component's shape
_NON_GEOMETRIC = frozenset({"decay_length", "resolution", "repeatability_sigma"})
_NUMERIC_KINDS = frozenset({"quantity", "dimensionless", "distribution", "int"})
#: 優先序高於 calibration 的來源層（spec §6.3、§18）/ layers that take precedence over calibration
_ABOVE_CALIBRATION = frozenset({"runtime", "experiment"})
#: 直接給定有效值、優先於物理模型的來源層（spec §6.3 優先序 runtime ≻ experiment ≻ calibration；
#: SPEC-QHDL-005）/ layers giving the effective value directly, above the physics model.
MEASURED_LAYERS = frozenset({"calibration", "experiment", "runtime"})


def overrides_model(p: ResolvedParam) -> bool:
    """此參數是否來自優先於物理模型的層（calibration、experiment、runtime）/ whether a resolved
    parameter comes from a layer that takes precedence over the physics model."""
    return p.source_layer in MEASURED_LAYERS


@dataclass(frozen=True, slots=True)
class Geometry:
    """元件幾何（spec §6.5 ``get_geometry``）/ component geometry.

    Attributes:
        component_id: 元件 id。
        dimensions: 長度與角度類 design 參數的有效值（SI：m、rad）/ effective length- and angle-
            dimensioned design parameters (SI).
        ports: 埠名稱（依註冊表順序）/ port names in registry order.
    """

    component_id: str
    dimensions: Mapping[str, float]
    ports: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CalibrationData:
    """一組校正量測（spec §6.5 ``calibrate``）/ one set of calibration measurements.

    Attributes:
        values: calibration 欄位名 → 量測值（SI）/ calibration field → measured value (SI).
        uncertainties: 同鍵的 1σ 不確定度（SI，選填）/ 1-sigma uncertainties (SI, optional).
        source: 資料來源（檔案、程序名稱）/ data source (file, routine name).
    """

    values: Mapping[str, float]
    uncertainties: Mapping[str, float] = field(default_factory=dict)
    source: str = ""


@dataclass(frozen=True, slots=True)
class CalibrationRecord:
    """``calibrate`` 的結果：寫入的 calibration 參數與被取代的舊值。
    Result of ``calibrate``: the calibration parameters written and the values they replaced.

    Attributes:
        component_id: 元件 id。
        values: 參數名 → 新的有效值（``source_layer == "calibration"``）/ new effective values.
        previous: 參數名 → 校正前的有效值（無則 None）/ effective values before calibration.
        source: 同 :attr:`CalibrationData.source`。
    """

    component_id: str
    values: Mapping[str, ResolvedParam]
    previous: Mapping[str, ResolvedParam | None]
    source: str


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
    #: 精度層級 → 該層模型必需、但 design 層選填（低層級不需要）的參數；建立模型時檢查，缺少即
    #: PHYS-E001，而不是在模擬中途才失敗 / fidelity level → parameters that level's model needs but
    #: that are optional in the design layer (lower levels do without them); checked when the model is
    #: built, so a missing one fails with PHYS-E001 up front rather than mid-simulation.
    required_by_level: ClassVar[Mapping[str, tuple[str, ...]]] = {}

    def __init__(
        self, component_id: str, fidelity: str = "L1", settings: Mapping[str, str] | None = None
    ) -> None:
        if fidelity not in self.fidelity_levels:
            raise PhysicsError(
                "PHYS-E002",
                f"{self.type_name} 模型不支援精度層級 {fidelity}（支援 {list(self.fidelity_levels)}）",
                f"{self.type_name} model does not support fidelity {fidelity} (supports {list(self.fidelity_levels)})",
                f"把 '{component_id}' 的 fidelity 改成 {' 或 '.join(self.fidelity_levels)}",
                f"set the fidelity of '{component_id}' to {' or '.join(self.fidelity_levels)}",
            )
        self.id = component_id
        self.fidelity = fidelity
        self.settings: Mapping[str, str] = dict(settings or {})
        self._param_loader: Callable[[], Mapping[str, ResolvedParam]] | None = None
        self._params: dict[str, ResolvedParam] | None = None
        self._templates: Mapping[str, str] = {}
        #: 以 design ``mount`` 掛在此元件上的元件（例如旋轉台上的波片）/ components mounted on this one
        self.carried: tuple[str, ...] = ()

    @classmethod
    def find_carried(cls, components: Mapping[str, ComponentDecl], component_id: str) -> tuple[str, ...]:
        """以 design ``mount`` 掛在 ``component_id`` 上的元件 / components whose design ``mount`` names it."""
        out = []
        for cid, decl in components.items():
            fv = decl.layer("design").get("mount")
            if fv is not None and fv.text == component_id:
                out.append(cid)
        return tuple(sorted(out))

    # -- parameter binding ---------------------------------------------------------------------
    def bind(
        self,
        loader: Callable[[], Mapping[str, ResolvedParam]],
        templates: Mapping[str, str] | None = None,
    ) -> PhysicalComponent:
        """綁定此元件的有效參數來源（§6.3 解析結果），第一次讀取時才求值。
        Bind the source of this component's effective parameters (§6.3), evaluated on first use.

        ``templates`` 把參數前綴（例如 ``"cross_section."``）對應到該 template 的型別，供
        :meth:`get_geometry` 找到 template 參數的欄位規格。
        ``templates`` maps parameter prefixes (e.g. ``"cross_section."``) to template types so that
        :meth:`get_geometry` can find the field spec of template parameters.

        ``build_component`` 以 ``component_params(rd, id)`` 綁定；之後
        :meth:`set_control_parameters` 與 :meth:`calibrate` 修改的是這份綁定的參數。
        ``build_component`` binds ``component_params(rd, id)``; :meth:`set_control_parameters` and
        :meth:`calibrate` then update this bound map.
        """
        self._param_loader = loader
        self._params = None
        self._templates = dict(templates or {})
        return self

    def parameters(self) -> ParamMap:
        """綁定的有效參數（含 set_control / calibrate 的更新），可直接傳給 ``derive_dynamics``。
        The bound effective parameters (incl. set_control / calibrate updates), ready for
        ``derive_dynamics``.

        Raises:
            PhysicsError: PHYS-E001，元件未綁定裝置參數 / the component is not bound to a device.
        """
        if self._params is None:
            if self._param_loader is None:
                raise PhysicsError(
                    "PHYS-E001",
                    f"{self.type_name} '{self.id}' 未綁定裝置參數；請用 build_component(rd, id) 建立",
                    f"{self.type_name} '{self.id}' has no bound device parameters; "
                    "build it with build_component(rd, id)",
                    f"改用 build_component(realized_device, '{self.id}')，或把參數直接傳給 derive_dynamics",
                    f"use build_component(realized_device, '{self.id}'), or pass the parameters to "
                    "derive_dynamics yourself",
                )
            self._params = dict(self._param_loader())
        return dict(self._params)

    # -- spec §6.5 interface -------------------------------------------------------------------
    @property
    def spec(self) -> ComponentSpec:
        """此型別的註冊表規格（spec §6.4）/ the registry spec of this type."""
        sp = get_spec(self.type_name)
        if sp is None:
            raise QHDLError(
                "QHDL-E001",
                f"型別 '{self.type_name}' 不在註冊表中",
                f"type '{self.type_name}' is not in the registry",
                "以 register_spec() 登錄此型別的 ComponentSpec，或安裝提供它的 plugin 套件",
                "register a ComponentSpec for this type with register_spec(), or install the plug-in "
                "package that provides it",
            )
        return sp

    def _numeric_params(self, fields: Mapping[str, FieldSpec]) -> dict[str, FieldSpec]:
        return {f.param or name: f for name, f in fields.items() if f.kind in _NUMERIC_KINDS}

    def _design_field(self, key: str) -> FieldSpec | None:
        """參數 ``key`` 的 design 欄位規格（穿透 template）/ design field spec of ``key`` (via templates)."""
        prefix = max((p for p in self._templates if key.startswith(p)), key=len, default="")
        sp = get_spec(self._templates[prefix]) if prefix else self.spec
        if sp is None:
            return None
        return self._numeric_params(sp.design_fields).get(key[len(prefix) :])

    def get_geometry(self) -> Geometry:
        """長度與角度類、描述元件形狀的 design 參數（SI，含 template）與埠名稱。
        Length- and angle-dimensioned design parameters that describe the component's shape (SI,
        templates included) and the port names.

        波長類參數（名稱含 ``wavelength``）與 :data:`_NON_GEOMETRIC` 雖有長度或角度量綱，但不是幾何。
        Wavelengths (names containing ``wavelength``) and :data:`_NON_GEOMETRIC` have a length or angle
        dimension but are not geometry.
        """
        dims: dict[str, float] = {}
        for key, rp in sorted(self.parameters().items()):
            leaf = key.rsplit(".", 1)[-1]
            fs = self._design_field(key)
            if (
                fs is not None
                and fs.dimension in _GEOMETRY_DIMENSIONS
                and "wavelength" not in leaf
                and leaf not in _NON_GEOMETRIC
            ):
                dims[key] = rp.value_si
        return Geometry(self.id, dims, tuple(port.name for port in self.spec.ports))

    def get_material_parameters(self) -> Mapping[str, float]:
        """幾何與控制量以外的全部數值參數（SI）：材料、效率、損耗、校正值等。
        Every numeric parameter that is neither geometry nor a control (SI): material constants,
        efficiencies, losses, calibrated values."""
        sp = self.spec
        excluded = set(self.get_geometry().dimensions) | set(self._numeric_params(sp.runtime_fields))
        return {p: r.value_si for p, r in sorted(self.parameters().items()) if p not in excluded}

    def get_control_parameters(self) -> Mapping[str, float]:
        """runtime 層的控制量目前的有效值（SI）/ current effective values of runtime controls (SI)."""
        controls = self._numeric_params(self.spec.runtime_fields)
        return {p: r.value_si for p, r in sorted(self.parameters().items()) if p in controls}

    def _checked(
        self, layer: str, fields: Mapping[str, FieldSpec], name: str, value: float, code: str
    ) -> str:
        by_param = self._numeric_params(fields)
        fs = fields.get(name) or by_param.get(name)
        if fs is None or fs.kind not in _NUMERIC_KINDS:
            raise QHDLError(
                code,
                f"{self.id}.{name} 不是 {self.type_name} 的 {layer} 數值欄位（可用：{sorted(by_param)}）",
                f"{self.id}.{name} is not a numeric {layer} field of {self.type_name} "
                f"(allowed: {sorted(by_param)})",
                f"使用列出的名稱之一；最接近的是 {choices(by_param, name, 3)}",
                f"use one of the listed names; the closest are {choices(by_param, name, 3)}",
            )
        v = float(value)
        if not math.isfinite(v) or (fs.physical is not None and not fs.physical[0] <= v <= fs.physical[1]):
            raise QHDLError(
                "QHDL-E006",
                f"{self.id}.{name} = {v:.6g} 不是物理值（允許 {fs.physical}）",
                f"{self.id}.{name} = {v:.6g} is not a physical value (allowed {fs.physical})",
                f"值要用 SI 單位（{unit_example(fs.dimension)}）；例如 20 mW 寫 0.02",
                f"give the value in SI units ({unit_example(fs.dimension)}); 20 mW, say, is 0.02",
            )
        return fs.param or name

    def set_control_parameters(self, values: Mapping[str, float]) -> None:
        """寫入 runtime 控制量（SI）；全部檢查通過才寫入。
        Write runtime controls (SI); nothing is written unless every value passes.

        Raises:
            QHDLError: QHDL-E013，不是此型別的 runtime 欄位 / not a runtime field of this type;
                QHDL-E006，非有限或超出物理範圍 / non-finite or outside the physical range.
        """
        fields = self.spec.runtime_fields
        checked = {self._checked("runtime", fields, n, v, "QHDL-E013"): float(v) for n, v in values.items()}
        params = dict(self.parameters())
        for p, v in checked.items():
            params[p] = ResolvedParam(f"{self.id}.{p}", v, None, "runtime", "set_control_parameters")
        self._params = dict(params)

    def calibrate(self, measurements: CalibrationData) -> CalibrationRecord:
        """把量測值寫成 calibration 層參數（優先序 runtime ≻ calibration，spec §6.3）。
        Write measurements as calibration-layer parameters (precedence runtime ≻ calibration, §6.3).

        已有 runtime（或實驗注入）值的參數仍以該值為有效值；記錄中的 ``values`` 是 calibration 層的新值。
        A parameter with a runtime (or injected experiment) value keeps that value effective;
        ``values`` holds the new calibration-layer values.

        Raises:
            QHDLError: QHDL-E012，不是此型別的 calibration 欄位 / not a calibration field;
                QHDL-E006，非有限或超出物理範圍 / non-finite or outside the physical range.
        """
        fields = self.spec.calibration_fields
        checked = {
            n: (self._checked("calibration", fields, n, v, "QHDL-E012"), float(v))
            for n, v in measurements.values.items()
        }
        for n, u in measurements.uncertainties.items():
            if n not in checked or not (math.isfinite(u) and u >= 0.0):
                raise QHDLError(
                    "QHDL-E006",
                    f"{self.id}.{n} 的不確定度 {u!r} 無效或沒有對應的量測值",
                    f"uncertainty {u!r} of {self.id}.{n} is invalid or has no matching value",
                    f"給有限的非負 1σ（SI），鍵與 values 相同：{choices(checked)}",
                    f"give a finite, non-negative 1σ in SI under a key of values: {choices(checked)}",
                )
        params = dict(self.parameters())
        new: dict[str, ResolvedParam] = {}
        previous: dict[str, ResolvedParam | None] = {}
        for n, (p, v) in checked.items():
            unc = measurements.uncertainties.get(n)
            rec = ResolvedParam(f"{self.id}.{p}", v, unc, "calibration", measurements.source)
            previous[p] = params.get(p)
            new[p] = rec
            if params.get(p) is None or params[p].source_layer not in _ABOVE_CALIBRATION:
                params[p] = rec
        self._params = dict(params)
        return CalibrationRecord(self.id, new, previous, measurements.source)

    @abstractmethod
    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> ComponentAction:
        """由已解析參數推導元件作用 / derive the component action from resolved parameters."""

    def effects_included(self) -> tuple[str, ...]:
        """此精度層級納入的物理效應（spec §9.5）/ physical effects modelled at this fidelity."""
        return check_effects(self.effects_by_level.get(self.fidelity, ()))

    def effects_excluded(self) -> tuple[str, ...]:
        """此精度層級「沒有」納入的物理效應（spec §9.5 的 "Physical effects NOT included"）：適用範圍
        宣告的忽略效應，加上此元件最高精度層級有、此層級沒有的效應。
        Effects this fidelity does NOT model (the "Physical effects NOT included" of spec §9.5): the
        validity domain's neglected effects plus those the component's top fidelity level models and
        this level does not."""
        have = set(self.effects_by_level.get(self.fidelity, ()))
        top = self.effects_by_level.get(self.fidelity_levels[-1], ()) if self.fidelity_levels else ()
        out = [e for e in self.validity().neglected_effects if e not in have]
        out.extend(e for e in top if e not in have and e not in out)
        return check_effects(tuple(out))

    def validity(self) -> ValidityDomain:
        """此精度層級的模型適用範圍（spec §7.17）/ validity domain at this fidelity."""
        return self.validity_domains.get(self.fidelity, ValidityDomain())

    def failure_modes(self) -> tuple[str, ...]:
        """故障注入效應名稱（spec §18）/ fault-injection effect names."""
        return self.failure_modes_

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float | None
    ) -> list[Diagnostic]:
        """參數超出適用範圍時回傳 QHDL-W004 / QHDL-W004 diagnostics for out-of-domain values.

        ``ranges`` 的鍵可為參數名、``"wavelength"`` 或 ``"temperature"``；``wavelength_m`` 為 None（非光學
        架構）時不檢查波長。
        ``ranges`` keys may be parameter names, ``"wavelength"`` or ``"temperature"``; the wavelength is
        not checked when ``wavelength_m`` is None (non-optical architectures).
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
                        f"結果是模型的外插；把 {key} 移到範圍內，或只把受它影響的結果當成估計",
                        f"the results extrapolate the model: move {key} into the domain, or treat what "
                        "depends on it as an estimate",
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
                f"在 QHDL 的 design: 加上 {name}",
                f"add {name} under design: in the QHDL file",
            )
        return val

    def _transfer(
        self,
        matrix: NDArray[np.complex128],
        modes_in: tuple[str, ...],
        modes_out: tuple[str, ...],
        wavelength_m: float,
        delay_s: float | tuple[float, ...] = 0.0,
        gdd_s2: float | tuple[float, ...] = 0.0,
    ) -> ModeTransfer:
        delays = delay_s if isinstance(delay_s, tuple) else (float(delay_s),) * len(modes_out)
        gdd = gdd_s2 if isinstance(gdd_s2, tuple) else (float(gdd_s2),) * len(modes_out)
        return ModeTransfer(
            np.asarray(matrix, dtype=complex),
            modes_in,
            modes_out,
            wavelength_m,
            delays,
            self.id,
            self.fidelity,
            self.effects_included(),
            gdd,
        )

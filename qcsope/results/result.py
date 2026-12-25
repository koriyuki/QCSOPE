"""Result 物件與統計估計（spec §13.3）/ the Result object and statistical estimates (spec §13.3).

統計誤差：比例使用 Wilson 95 % 信賴區間；fidelity / TVD 以固定 seed 的多項式 bootstrap。
Statistical error: Wilson 95 % intervals for proportions; fixed-seed multinomial bootstrap for
fidelity / TVD.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypeAlias

import numpy as np

from qcsope.hardware import Device, RealizedDevice
from qcsope.jsontypes import JSONObject, as_float, as_object
from qcsope.provenance.trace import ProvenanceSummary, ProvenanceTrace, summarize_traces
from qcsope.results.decode import SHOT_CLASSES, DecodedShots
from qcsope.results.events import EventBatch
from qcsope.results.resources import LogicalResourceReport
from qcsope.rng import make_generator

if TYPE_CHECKING:
    from qcsope.compiler.compile import CompiledProgram
    from qcsope.compiler.dialects import ArchitectureProgram
    from qcsope.compiler.fusion import HardwareResourceReport
    from qcsope.compiler.linear_optics import PostselectedProgram
    from qcsope.compiler.logical_route import LogicalProgram
    from qcsope.compiler.mbqc import MBQCProgram
    from qcsope.compiler.pir import PhysicalIR
    from qcsope.frontend.circuit import QuantumCircuit
    from qcsope.frontend.ir import LogicalIR

    #: 後端可執行的程式 / what a backend can run
    RunnableProgram: TypeAlias = (
        CompiledProgram
        | PostselectedProgram
        | MBQCProgram
        | ArchitectureProgram
        | LogicalProgram
        | PhysicalIR
        | QuantumCircuit
        | LogicalIR
    )


class OriginBackend(Protocol):
    """結果所需的後端介面（spec §19.1 ``QuantumBackend.run``）；results 在 backends 之下，只能以協定表示。
    The backend surface a result needs (spec §19.1 ``QuantumBackend.run``); results sit below the
    backends, so it is a protocol."""

    def run(self, program: Any, shots: int, seed: int | None = None) -> object: ...

    @property
    def device(self) -> Device: ...

    @property
    def realized(self) -> RealizedDevice | None: ...


class BudgetContributions(Protocol):
    """noise budget 的介面（``qcsope.analysis.NoiseBudget``；results 不能匯入 analysis）/ the noise-budget
    interface (results may not import analysis)."""

    @property
    def contributions(self) -> Mapping[str, Estimate]: ...


class Rerun(Protocol):
    """在另一個裝置實例（seed）上重跑同一程式 / re-run the program on another device instance."""

    def __call__(self, seed: int, /) -> Result: ...


class SavableInstrument(Protocol):
    """可寫成 bundle ``channels/`` 的萃取 instrument / an extracted instrument the bundle can save."""

    def save_npz(self, path: str | Path) -> Path: ...


__all__ = [
    "B1_LABEL_EN",
    "B1_LABEL_ZH",
    "Estimate",
    "ModelUncertainty",
    "Result",
    "RunOrigin",
    "TimingReport",
    "classical_fidelity",
    "platform_label_for",
    "register_analysis",
    "total_variation",
    "wilson_interval",
]

B1_LABEL_ZH = "驗證平台，非目標架構"
B1_LABEL_EN = "validation bench, not the target architecture"


def platform_label_for(device_platform: str | None) -> str | None:
    """裝置平台的結果標示：B1 為驗證平台（spec §5.3.1），其他平台 None。
    The label results on a device platform carry: B1 is the validation bench (spec §5.3.1)."""
    return f"{B1_LABEL_ZH} / {B1_LABEL_EN}" if device_platform == "B1" else None


_Z95 = 1.959963984540054
_BOOTSTRAP = 400

#: 上層（``qcsope.analysis``）登錄的分析函式。results 位在後端之下，不能匯入分析層；分析層在匯入時
#: 以 :func:`register_analysis` 登錄，``import qcsope`` 會載入它。
#: Analysis functions registered by the upper layer. ``qcsope.results`` sits below the backends and
#: must not import the analysis layer; that layer registers itself on import (``import qcsope``
#: loads it).
_ANALYSIS: dict[str, Callable[..., Any]] = {}
_ANALYSIS_NAMES = ("tomography", "noise_budget")


def register_analysis(name: str, fn: Callable[..., Any]) -> None:
    """登錄 ``Result.tomography``／``Result.noise_budget`` 的實作 / register an analysis implementation.

    Args:
        name: ``"tomography"``（fn(backend, circuit, kind, shots, seed)）或 ``"noise_budget"``
            （fn(backend, circuit, metric, method, shots, groups, seed, metric_name)）。
    """
    if name not in _ANALYSIS_NAMES:
        raise ValueError(f"unknown analysis {name!r}; expected one of {_ANALYSIS_NAMES}")
    _ANALYSIS[name] = fn


@dataclass(frozen=True, slots=True)
class RunOrigin:
    """產生結果的後端與邏輯電路（供需要重跑的分析使用）/ backend and logical circuit behind a result.

    Attributes:
        backend: 執行的後端 / the backend that ran it.
        circuit: 邏輯電路（``QuantumCircuit`` 或 ``LogicalIR``）；直接執行 PIR 時為 None / the logical
            circuit; None when a bare PIR was run.
        shots / seed: 原本的執行參數 / the original run arguments.
        program: 實際執行的程式（已編譯程式、PIR …）；None = 由 ``circuit`` 編譯 / the program that
            was actually run (compiled program, PIR, …); None = compiled from ``circuit``.
        noise_backend: 重跑 noise budget 用的模擬後端（實驗室結果用其數位分身）；None = ``backend`` /
            the simulated backend for noise budgets (the digital twin for lab results).
    """

    backend: OriginBackend
    circuit: QuantumCircuit | LogicalIR | None
    shots: int
    seed: int | None
    program: RunnableProgram | None = None
    noise_backend: OriginBackend | None = None


@dataclass(frozen=True, slots=True)
class TimingReport:
    """時間報告（spec §13.3）/ timing report.

    Attributes:
        wall_time_s: 模擬花費的實際時間 / wall-clock time of the simulation.
        simulated_machine_time_s: 被模擬機器執行全部 shot 的時間 / machine time of all shots.
        feed_forward_latency_s: 最長 feed-forward 鏈的延遲；沒有 feed-forward 時為 None / longest
            feed-forward chain, None without feed-forward.
        feed_forward_latencies_s: 每條 feed-forward 規則的延遲 / latency per feed-forward rule.
    """

    wall_time_s: float
    simulated_machine_time_s: float
    feed_forward_latency_s: float | None = None
    feed_forward_latencies_s: Mapping[str, float] = field(default_factory=dict)


def wilson_interval(k: int, n: int, z: float = _Z95) -> tuple[float, float]:
    """Wilson 分數區間 / Wilson score interval."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


@dataclass(frozen=True, slots=True)
class Estimate:
    """點估計與 95 % 區間 / point estimate with a 95 % interval.

    Attributes:
        value: 點估計 / point estimate.
        low / high: 95 % 區間 / 95 % interval.
        std_error: 標準誤 / standard error.
        n: 樣本數 / sample size.
        method: ``"wilson"``、``"bootstrap"`` 或 ``"exact"``。
    """

    value: float
    low: float
    high: float
    std_error: float
    n: int
    method: str = "wilson"

    def __float__(self) -> float:
        return self.value

    def contains(self, x: float, n_sigma: float = 0.0) -> bool:
        """x 是否在區間內（可外擴 n_sigma 個標準誤）/ whether x lies in the interval (± n_sigma s.e.)."""
        return self.low - n_sigma * self.std_error <= x <= self.high + n_sigma * self.std_error

    def to_json(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "low": self.low,
            "high": self.high,
            "std_error": self.std_error,
            "n": self.n,
            "method": self.method,
        }

    @staticmethod
    def proportion(k: int, n: int) -> Estimate:
        """比例的 Wilson 估計 / Wilson estimate of a proportion."""
        p = k / n if n else 0.0
        lo, hi = wilson_interval(k, n)
        se = math.sqrt(p * (1 - p) / n) if n else 1.0
        return Estimate(p, lo, hi, se, n, "wilson")


def _normalize(ref: Mapping[str, float]) -> dict[str, float]:
    tot = float(sum(ref.values()))
    if tot <= 0:
        raise ValueError("reference distribution has zero mass / 參考分布總和為 0")
    return {k: float(v) / tot for k, v in ref.items()}


def classical_fidelity(p: Mapping[str, float], q: Mapping[str, float]) -> float:
    """(Σ √(p q))²（Bhattacharyya）."""
    keys = set(p) | set(q)
    return float(sum(math.sqrt(max(p.get(k, 0.0), 0.0) * max(q.get(k, 0.0), 0.0)) for k in keys)) ** 2


def total_variation(p: Mapping[str, float], q: Mapping[str, float]) -> float:
    """½ Σ |p − q|."""
    keys = set(p) | set(q)
    return 0.5 * float(sum(abs(p.get(k, 0.0) - q.get(k, 0.0)) for k in keys))


@dataclass(frozen=True, slots=True)
class ModelUncertainty:
    """模型不確定度區間（spec §7.17 規則 3），與統計誤差分開 / model-uncertainty band, kept apart from
    the statistical error.

    以參數不確定度（製程分布）抽樣 ``n_ensemble`` 個裝置實例重跑同一程式：``band`` 為實例間的
    2.5–97.5 % 分位數，``model_std`` 為實例間標準差，``statistical_std`` 為單次執行的平均統計誤差。
    The same program re-run on ``n_ensemble`` device instances sampled from the parameter
    uncertainties (fabrication distributions and the ± of calibrated and measured values): ``band`` holds the 2.5–97.5 % quantiles across
    instances, ``model_std`` their spread, ``statistical_std`` the mean per-run statistical error.
    """

    metric: str
    nominal: float
    values: tuple[float, ...]
    band: tuple[float, float]
    model_std: float
    statistical_std: float
    n_ensemble: int
    term: str = "effective model"

    def to_json(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "nominal": self.nominal,
            "values": list(self.values),
            "band": list(self.band),
            "model_std": self.model_std,
            "statistical_std": self.statistical_std,
            "n_ensemble": self.n_ensemble,
            "term": self.term,
        }

    def show(self) -> str:
        return (
            f"{self.metric} = {self.nominal:.4g}  (統計 statistical ± {self.statistical_std:.2g}; "
            f"模型 model band [{self.band[0]:.4g}, {self.band[1]:.4g}], σ_model = {self.model_std:.2g}, "
            f"n = {self.n_ensemble}; {self.term})"
        )


@dataclass(frozen=True, slots=True)
class Result:
    """一次執行的結果 / the result of one run.

    Attributes:
        decoded: 每個 shot 的分類與位元 / per-shot classes and bits.
        manifest: run manifest（spec §21.1）。
        events: 原始事件（可為 None）/ raw events.
        physical_ir_json: 執行的 PIR（JSON 物件）/ the executed PIR.
    """

    decoded: DecodedShots
    manifest: JSONObject
    events: EventBatch | None = None
    physical_ir_json: JSONObject | None = None
    exact: Mapping[str, float] | None = field(default=None)
    #: 重要性抽樣的權重：位元串 → (Σw, Σw²)；None 表示每個 shot 權重相同 / importance weights per
    #: key (Σw, Σw²); None means unit weights.
    weights: Mapping[str, tuple[float, float]] | None = field(default=None)
    #: 在另一個裝置實例（seed）上重跑同一程式的函式（後端提供）/ re-runs the program on another
    #: device instance (set by the backend).
    rerun: Rerun | None = field(default=None, repr=False, compare=False)
    #: 每個邏輯操作的 provenance trace（T0、T1、T3、實驗室與 plugin，spec §9.5）/ per-op provenance traces.
    op_traces: tuple[ProvenanceTrace, ...] = field(default=(), repr=False, compare=False)
    #: 產生此結果的後端與電路（後端提供；``tomography``、``noise_budget`` 需要）/ backend and circuit
    #: behind this result (set by the backend; needed by ``tomography`` and ``noise_budget``).
    origin: RunOrigin | None = field(default=None, repr=False, compare=False)
    #: trace 引用的萃取 instrument（雜湊 → instrument，帶 ``save_npz``），寫入 bundle 的 ``channels/``
    #: / extracted instruments cited by the traces (hash → instrument with ``save_npz``), written to
    #: the bundle's ``channels/``.
    instruments: Mapping[str, SavableInstrument] = field(default_factory=dict, repr=False, compare=False)
    #: 讀自哪個 run bundle（``Result.load``）；``save`` 由它複製裝置、電路等這個物件沒有的文件 / the run
    #: bundle it was loaded from; ``save`` copies the device, circuit and other documents this object does
    #: not hold.
    source: Path | None = field(default=None, repr=False, compare=False)

    # -- reports (spec §13.3) --------------------------------------------------------------------
    @property
    def timing(self) -> TimingReport:
        """時間報告：實際時間、模擬機器時間與 feed-forward 延遲 / wall, machine and FF times."""
        m = self.manifest
        ff = m.get("feed_forward_latency_s")
        return TimingReport(
            as_float(m.get("wall_time_s")),
            as_float(m.get("simulated_machine_time_s")),
            None if ff is None else as_float(ff),
            {str(k): as_float(v) for k, v in as_object(m.get("feed_forward_latencies_s")).items()},
        )

    @property
    def resources(self) -> HardwareResourceReport | LogicalResourceReport:
        """硬體資源（spec §10.5）。編譯器回報的資源寫在 manifest；沒有時（T0 單 qubit 路徑）由執行的
        PIR 計算觸發的光源、偵測視窗的探測器與設定的開關。T3（``abstraction_level = "logical"``）的
        結果回傳 ``LogicalErrorModel.logical_resources`` 的 :class:`~qcsope.logical.LogicalResourceReport`
        （光子、fusion、資源態、機器時間、T 數…）；§15 ``total_resources`` 的同時硬體清單在 manifest 的
        ``hardware_resources``。
        Hardware resources. The compiler's report is in the manifest; otherwise (the T0
        single-qubit route) they are counted from the executed PIR's triggered sources, windowed
        detectors and set switches. T3 results (``abstraction_level = "logical"``) return §15's
        ``total_resources`` report (photons, fusions, resource states, machine time, T count…) rather
        than forcing it into physical module counts, which zeroed it.

        Raises:
            LookupError: 既沒有資源報告也沒有 PIR / neither a resource report nor a PIR.
        """
        # 延遲匯入：compiler 經 engines 間接匯入 results.events，模組層級匯入會形成循環 /
        # deferred: the compiler reaches results.events through the engines, a module-level import
        # would be circular
        from qcsope.compiler.fusion import HardwareResourceReport

        flat = self.manifest.get("resources")
        if flat is not None and _is_logical(self.manifest):
            return LogicalResourceReport.from_json(as_object(flat))
        if flat is None:
            if self.physical_ir_json is None:
                raise LookupError("this result has no resource report / 此結果沒有資源報告")
            return HardwareResourceReport(**_resource_fields(_pir_resources(self.physical_ir_json)))
        return HardwareResourceReport(**_resource_fields(as_object(flat)))

    def tomography(self, kind: str = "state", shots: int | None = -1, seed: int | None = None) -> Any:
        """以 MLE（Hradil）重建單 qubit 態或過程（spec §13.3）：在同一後端以量測基底重跑電路。
        MLE (Hradil) single-qubit state or process tomography by re-running the circuit in the
        tomography bases on the same backend.

        Args:
            kind: ``"state"`` 或 ``"process"``。
            shots: 每個設定的 shot 數；預設沿用此結果的 shot 數，None = 精確機率 / shots per setting;
                defaults to this result's shots, None for exact probabilities.
            seed: 預設沿用此結果的 seed / defaults to this result's seed.

        Returns:
            ``StateTomographyResult`` 或 ``ProcessTomographyResult``。

        Raises:
            ValueError: ``kind`` 不合法，或此結果不是由後端執行電路產生 / bad ``kind`` or no origin.
        """
        if kind not in ("state", "process"):
            raise ValueError(f"kind must be 'state' or 'process', got {kind!r}")
        origin = self._origin("tomography")
        if origin.circuit is None:
            raise ValueError(
                "tomography 需要邏輯電路；此結果由裸 PIR 執行 / tomography needs the logical circuit; "
                "this result came from a bare PIR"
            )
        n = origin.shots if shots == -1 else shots
        return _ANALYSIS["tomography"](origin.backend, origin.circuit, kind, n, _seed(seed, origin))

    def noise_budget(
        self,
        method: str = "ablation",
        metric: Callable[[Result], float] | None = None,
        metric_name: str = "metric",
        shots: int | None = -1,
        groups: Any = None,
        seed: int | None = None,
    ) -> Any:
        """noise budget（spec §17）：在同一後端以理想化的效應組重跑 / re-run with idealized groups.

        Args:
            method: ``"ablation"``、``"inclusion"`` 或 ``"sensitivity"``。
            metric: ``Result`` → 數值（spec §17）；預設為此結果最常見位元串佔全部 shot 的機率 /
                ``Result`` → value; defaults to the probability of this result's top key over all shots.
            shots: 預設沿用此結果的 shot 數；None = 精確機率 / defaults to this result's shots.

        Returns:
            ``NoiseBudget``。
        """
        origin = self._origin("noise_budget")
        if metric is None:
            probs = self.probabilities()
            top = max(probs, key=lambda k: probs[k]) if probs else ""
            metric_name = metric_name if metric_name != "metric" else f"P({top})"

            def metric(r: Result) -> float:
                return float(r.probabilities(include_rejected=True).get(top, 0.0))

        n = origin.shots if shots == -1 else shots
        backend = origin.noise_backend if origin.noise_backend is not None else origin.backend
        if origin.noise_backend is not None and metric_name and "twin" not in metric_name:
            metric_name = f"{metric_name} [digital twin]"
        runnable = origin.program if origin.program is not None else origin.circuit
        return _ANALYSIS["noise_budget"](
            backend, runnable, metric, method, n, groups, _seed(seed, origin), metric_name
        )

    def _origin(self, name: str) -> RunOrigin:
        if self.origin is None:
            raise ValueError(
                f"{name} 需要由後端執行電路得到的結果 / {name} needs a result produced by a backend from a circuit"
            )
        if name not in _ANALYSIS:
            raise ValueError(f"{name} is not registered; import qcsope.analysis / 請匯入 qcsope.analysis")
        return self.origin

    # -- provenance (spec §9.5) ------------------------------------------------------------------
    def trace(self, op_index: int, budget: BudgetContributions | None = None) -> ProvenanceTrace:
        """第 ``op_index`` 個邏輯操作的 trace / the trace of logical op ``op_index``.

        Args:
            budget: 此結果的 ``noise_budget()``；給定時 trace 帶各效應群組的誤差占比（spec §9.5 的
                "Error contribution"）/ this result's ``noise_budget()``; when given, the trace carries
                each effect group's share of the error (the "Error contribution" line of §9.5).
        Raises:
            LookupError: 此結果沒有該操作的 trace / no trace for that op.
        """
        for t in self.op_traces:
            if t.logical_op_index == op_index:
                if budget is None:
                    return t
                vals = {k: float(e.value) for k, e in budget.contributions.items()}
                total = sum(v for v in vals.values() if v > 0)
                shares = {k: (v / total if total > 0 else 0.0) for k, v in vals.items()}
                return dataclasses.replace(t, error_contributions=shares)
        raise LookupError(f"no provenance trace for op {op_index} / 沒有操作 {op_index} 的 trace")

    def trace_summary(self) -> ProvenanceSummary:
        """所有 trace 的元件、效應與各層丟棄的資訊 / components, effects and discarded info per tier."""
        return summarize_traces(self.op_traces)

    # -- counts ----------------------------------------------------------------------------------
    @staticmethod
    def from_probabilities(probs: Mapping[str, float], manifest: Mapping[str, Any] | None = None) -> Result:
        """只有精確機率的結果（沒有 shot；例如 noise budget 的 ``shots=None``）。``probs`` 的鍵為
        位元串與被拒絕的分類（``aborted_herald``、``erased``、``invalid``），總和為 1。
        A result holding exact probabilities only (no shots; e.g. the noise budget with
        ``shots=None``). Keys are bitstrings plus the rejected classes; they sum to 1."""
        empty = DecodedShots(np.zeros(0, dtype=np.int8), np.zeros((0, 0), dtype=np.int8))
        return Result(
            empty, {**(manifest or {}), "exact_only": True}, exact={k: float(v) for k, v in probs.items()}
        )

    @property
    def exact_only(self) -> bool:
        """只有精確機率、沒有 shot / exact probabilities only, no shots."""
        return self.exact is not None and self.n_shots == 0

    @property
    def counts(self) -> dict[str, int]:
        """只含 accepted shot：位元串 → 次數 / accepted shots only."""
        return self.decoded.counts()

    @property
    def shot_classes(self) -> dict[str, int]:
        """accepted / aborted_herald / erased / invalid。"""
        return self.decoded.class_counts()

    @property
    def n_shots(self) -> int:
        return int(self.decoded.shot_class.size)

    @property
    def accepted_fraction(self) -> float:
        if self.exact_only:
            return math.fsum(v for k, v in (self.exact or {}).items() if k not in SHOT_CLASSES)
        if self.weights is not None and "accepted_fraction" in self.manifest:
            return as_float(self.manifest["accepted_fraction"])
        return self.shot_classes["accepted"] / self.n_shots if self.n_shots else 0.0

    @property
    def platform_label(self) -> str | None:
        """B1 結果的標示（任何層級；manifest 沒寫時由 ``device_platform`` 推得）/ label attached to B1
        results at every tier (derived from ``device_platform`` when the manifest has none)."""
        lab = self.manifest.get("platform_label")
        if lab:
            return str(lab)
        plat = self.manifest.get("device_platform")
        return platform_label_for(str(plat) if plat else None)

    def probabilities(self, include_rejected: bool = False) -> dict[str, float]:
        """機率估計；``include_rejected`` 時分母為全部 shot 並列出被拒絕的分類。
        Probabilities; with ``include_rejected`` the denominator is all shots and rejected classes
        are listed."""
        if self.exact_only:
            ex = self.exact or {}
            if include_rejected:
                return dict(ex)
            kept = {k: v for k, v in ex.items() if k not in SHOT_CLASSES}
            norm = math.fsum(kept.values())
            return {k: v / norm for k, v in sorted(kept.items())} if norm > 0 else {}
        counts = self.counts
        if include_rejected and self.weights is not None:
            # 重要性抽樣（EDR DEF-PHYS-010.4）：P(key, accepted) = 接受率 × 加權條件機率；被拒絕的
            # 總機率 1 − 接受率。條件化抽樣只產生被接受的路徑，拒絕無法再細分，全部記為
            # aborted_herald / importance sampling: P(key, accepted) = accepted fraction × weighted
            # conditional probability; the rejected mass 1 − accepted fraction cannot be split
            # further under conditioned sampling and is reported as aborted_herald.
            acc = self.accepted_fraction
            tot = sum(w for w, _ in self.weights.values())
            out = {k: acc * w / tot for k, (w, _) in sorted(self.weights.items())} if tot > 0 else {}
            out["aborted_herald"] = max(0.0, 1.0 - acc)
            return out
        if include_rejected:
            n = self.n_shots
            out = {k: v / n for k, v in counts.items()}
            for name, v in self.shot_classes.items():
                if name != "accepted":
                    out[name] = v / n
            return out
        if self.weights is not None:
            tot = sum(w for w, _ in self.weights.values())
            return {k: w / tot for k, (w, _) in sorted(self.weights.items())} if tot > 0 else {}
        n_acc = sum(counts.values())
        return {k: v / n_acc for k, v in counts.items()} if n_acc else {}

    def success_probability(self, predicate: Callable[[str], bool]) -> Estimate:
        """accepted shot 中滿足條件的比例（Wilson 95 %；加權時以比例估計量的 delta 方法；只有精確機率時沒有
        統計誤差）/ fraction of accepted shots satisfying predicate (Wilson 95 %; delta method for weighted
        results; no statistical error for exact ones)."""
        if self.exact_only:
            probs = self.probabilities()
            if not probs:  # 沒有任何結果被接受 / nothing is accepted
                return Estimate(0.0, 0.0, 1.0, 1.0, 0, "exact")
            return _exact(math.fsum(v for k, v in probs.items() if predicate(k)))
        if self.weights is not None:
            tot = sum(w for w, _ in self.weights.values())
            if tot <= 0:
                return Estimate(0.0, 0.0, 1.0, 1.0, 0, "weighted")
            p = sum(w for k, (w, _) in self.weights.items() if predicate(k)) / tot
            var = sum(((1.0 if predicate(k) else 0.0) - p) ** 2 * w2 for k, (_, w2) in self.weights.items())
            se = math.sqrt(max(var, 0.0)) / tot
            n_eff = int(tot * tot / max(sum(w2 for _, w2 in self.weights.values()), 1e-300))
            return Estimate(p, max(0.0, p - _Z95 * se), min(1.0, p + _Z95 * se), se, n_eff, "weighted")
        counts = self.counts
        n = sum(counts.values())
        k = sum(v for b, v in counts.items() if predicate(b))
        return Estimate.proportion(k, n)

    def class_fraction(self, name: str) -> Estimate:
        """某分類佔全部 shot 的比例 / fraction of all shots in a class."""
        if name not in SHOT_CLASSES:
            raise ValueError(f"unknown shot class {name!r}")
        if self.exact_only:
            return _exact(self.accepted_fraction if name == "accepted" else (self.exact or {}).get(name, 0.0))
        return Estimate.proportion(self.shot_classes[name], self.n_shots)

    def _bootstrap(self, stat: Callable[[Mapping[str, float]], float]) -> Estimate:
        if self.exact_only and (exact := self.probabilities()):
            return _exact(float(stat(exact)))
        counts = self.counts
        if self.weights is not None:
            probs = self.probabilities()
            n_eff = sum(w for w, _ in self.weights.values()) ** 2 / max(
                sum(w2 for _, w2 in self.weights.values()), 1e-300
            )
            counts = {k: max(1, round(v * n_eff)) for k, v in probs.items()}
        keys = sorted(counts)
        n = sum(counts.values())
        if n == 0:
            return Estimate(float("nan"), float("nan"), float("nan"), float("nan"), 0, "bootstrap")
        p = np.array([counts[k] / n for k in keys])
        value = stat(dict(zip(keys, p, strict=True)))
        rng = make_generator(0)  # 固定 seed：同一結果得同一區間 / fixed seed
        samples = rng.multinomial(n, p, size=_BOOTSTRAP) / n
        vals = np.array([stat(dict(zip(keys, row, strict=True))) for row in samples])
        lo, hi = np.quantile(vals, [0.025, 0.975])
        return Estimate(float(value), float(lo), float(hi), float(vals.std(ddof=1)), n, "bootstrap")

    # -- model uncertainty (spec §7.17) ---------------------------------------------------------------
    def model_uncertainty(
        self,
        n_ensemble: int = 32,
        metric: Callable[[Result], float] | None = None,
        metric_name: str = "metric",
        seed: int = 1000,
    ) -> ModelUncertainty:
        """模型不確定度區間：在 ``n_ensemble`` 個由參數不確定度抽樣的裝置實例上重跑（spec §7.17）。
        Model-uncertainty band from re-runs on ``n_ensemble`` device instances sampled from the
        parameter uncertainties (spec §7.17).

        Args:
            metric: Result → 數值；預設為最常見位元串的機率 / Result → value; defaults to the
                probability of the most frequent key.
        Raises:
            ValueError: 此結果不是由可重跑的後端產生，或 ``n_ensemble`` < 1 / the result has no re-run
                hook, or ``n_ensemble`` < 1.
        """
        if int(n_ensemble) < 1:
            raise ValueError(f"n_ensemble 必須 ≥ 1 / n_ensemble must be ≥ 1 (got {n_ensemble!r})")
        if self.rerun is None:
            raise ValueError(
                "此 Result 沒有重跑函式（只有後端產生的結果可估計模型不確定度）/ this Result has no re-run hook"
            )
        if metric is None:
            probs = self.probabilities()
            top = max(probs, key=lambda k: probs[k]) if probs else ""
            metric_name = metric_name if metric_name != "metric" else f"P({top})"

            def metric(r: Result) -> float:
                return r.probabilities().get(top, 0.0)

        nominal = float(metric(self))
        vals: list[float] = []
        stats: list[float] = []
        for k in range(int(n_ensemble)):
            r = self.rerun(seed + k)
            vals.append(float(metric(r)))
            stats.append(r._stat_error(metric))
        arr = np.array(vals)
        lo, hi = (float(x) for x in np.quantile(arr, [0.025, 0.975]))
        return ModelUncertainty(
            metric_name,
            nominal,
            tuple(vals),
            (lo, hi),
            float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
            float(np.mean(stats)) if stats else 0.0,
            int(n_ensemble),
        )

    def _stat_error(self, metric: Callable[[Result], float]) -> float:
        """以 bootstrap 估計指標的統計誤差（精確結果為 0）/ bootstrap statistical error of a metric (0 for
        an exact result)."""
        if self.exact_only:
            return 0.0
        probs = self.probabilities()
        keys = sorted(probs)
        if not keys:
            return 0.0
        n = (
            max(
                1,
                int(
                    sum(w for w, _ in self.weights.values()) ** 2
                    / max(sum(w2 for _, w2 in self.weights.values()), 1e-300)
                ),
            )
            if self.weights is not None
            else max(1, sum(self.counts.values()))
        )
        p = np.array([probs[k] for k in keys])
        rng = make_generator(0)
        out = []
        for row in rng.multinomial(n, p / p.sum(), size=100) / n:
            fake = Result(
                self.decoded,
                self.manifest,
                weights={k: (float(v), float(v) ** 2) for k, v in zip(keys, row, strict=True)},
            )
            out.append(metric(fake))
        return float(np.std(out, ddof=1))

    def fidelity_to(self, reference: Mapping[str, float]) -> Estimate:
        """古典（Bhattacharyya）fidelity，只用 accepted shot / classical fidelity on accepted shots."""
        ref = _normalize(reference)
        return self._bootstrap(lambda p: classical_fidelity(p, ref))

    def tvd_to(self, reference: Mapping[str, float]) -> Estimate:
        """總變異距離 / total variation distance."""
        ref = _normalize(reference)
        return self._bootstrap(lambda p: total_variation(p, ref))

    # -- persistence -----------------------------------------------------------------------------
    def save(
        self,
        path: str | Path,
        *,
        circuit: Any = None,
        device: Any = None,
        realized: Any = None,
        manifest_extra: Mapping[str, Any] | None = None,
        results_extra: Mapping[str, Any] | None = None,
    ) -> Path:
        """存成 spec §21.1 的 run bundle 目錄（見 :mod:`qcsope.results.bundle`）。
        Save as a §21.1 run-bundle directory (see :mod:`qcsope.results.bundle`)."""
        from qcsope.results.bundle import save_result

        return save_result(
            self,
            path,
            circuit=circuit,
            device=device,
            realized=realized,
            manifest_extra=manifest_extra,
            results_extra=results_extra,
        )

    @staticmethod
    def load(path: str | Path) -> Result:
        """讀取 run bundle（舊版配置自動遷移）/ load a run bundle (legacy layout migrated)."""
        from qcsope.results.bundle import load_result

        return load_result(path)


def _exact(value: float) -> Estimate:
    """沒有統計誤差的估計 / an estimate without statistical error."""
    return Estimate(value, value, value, 0.0, 0, "exact")


def _seed(seed: int | None, origin: RunOrigin) -> int:
    if seed is not None:
        return int(seed)
    return int(origin.seed) if origin.seed is not None else 0


def _pir_resources(pir: Mapping[str, Any]) -> dict[str, Any]:
    """由 PIR 指令計算：觸發的光源、偵測視窗的探測器與設定的開關（各取不同元件數）。
    Count distinct triggered sources, windowed detectors and set switches in the PIR."""
    by_op: dict[str, set[str]] = {}
    for ins in pir.get("instructions", []):
        by_op.setdefault(str(ins.get("op")), set()).add(str(ins.get("target")))
    return {
        "sources": len(by_op.get("trigger_source", set())),
        "detectors": len(by_op.get("detect_window", set())),
        "switches": len(by_op.get("set_switch", set())),
    }


def _is_logical(manifest: Mapping[str, Any]) -> bool:
    return manifest.get("resources_kind") == "logical" or manifest.get("abstraction_level") == "logical"


def _resource_fields(flat: Mapping[str, Any]) -> dict[str, Any]:
    """編譯器的扁平資源字典（``generators.<kind>``、``fusion.<kind>``…）→ ``HardwareResourceReport``
    的欄位；每時槽峰值 ``peak.*`` 是排程細節，不在報告中。
    The compiler's flat resource mapping → ``HardwareResourceReport`` fields; per-slot peaks
    ``peak.*`` are schedule details outside the report."""

    def sub(prefix: str) -> dict[str, int]:
        return {k[len(prefix) :]: int(v) for k, v in flat.items() if k.startswith(prefix)}

    return {
        "sources": int(flat.get("sources", 0)),
        "generators": sub("generators."),
        "switches": int(flat.get("switches", 0)),
        "detectors": int(flat.get("detectors", 0)),
        "fusion_modules": sub("fusion."),
        "measurement_modules": sub("measurement."),
        "delay_lines": int(flat.get("delay_lines", 0)),
        "delay_length_m": float(flat.get("delay_length_m", 0.0)),
        "ancilla_photons": int(flat.get("ancilla_photons", 0)),
    }

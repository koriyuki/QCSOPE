"""Result 物件與統計估計（spec §13.3）/ the Result object and statistical estimates (spec §13.3).

統計誤差：比例使用 Wilson 95 % 信賴區間；fidelity / TVD 以固定 seed 的多項式 bootstrap。
Statistical error: Wilson 95 % intervals for proportions; fixed-seed multinomial bootstrap for
fidelity / TVD.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.provenance.trace import ProvenanceTrace
from qcsope.results.decode import SHOT_CLASSES, DecodedShots
from qcsope.results.events import EventBatch

__all__ = [
    "B1_LABEL_EN",
    "B1_LABEL_ZH",
    "Estimate",
    "ModelUncertainty",
    "Result",
    "classical_fidelity",
    "total_variation",
    "wilson_interval",
]

B1_LABEL_ZH = "驗證平台，非目標架構"
B1_LABEL_EN = "validation bench, not the target architecture"
_Z95 = 1.959963984540054
_BOOTSTRAP = 400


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
    uncertainties (fabrication distributions): ``band`` holds the 2.5–97.5 % quantiles across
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


@dataclass(slots=True)  # mojo: mutable-state — 結果的延遲解碼快取 / lazily decoded result caches
class Result:
    """一次執行的結果 / the result of one run.

    Attributes:
        decoded: 每個 shot 的分類與位元 / per-shot classes and bits.
        manifest: run manifest（spec §21.1）。
        events: 原始事件（可為 None）/ raw events.
        physical_ir_json: 執行的 PIR（JSON 物件）/ the executed PIR.
    """

    decoded: DecodedShots
    manifest: dict[str, Any]
    events: EventBatch | None = None
    physical_ir_json: dict[str, Any] | None = None
    exact: dict[str, float] | None = field(default=None)
    #: 重要性抽樣的權重：位元串 → (Σw, Σw²)；None 表示每個 shot 權重相同 / importance weights per
    #: key (Σw, Σw²); None means unit weights.
    weights: dict[str, tuple[float, float]] | None = field(default=None)
    #: 在另一個裝置實例（seed）上重跑同一程式的函式（後端提供）/ re-runs the program on another
    #: device instance (set by the backend).
    rerun: Callable[[int], Result] | None = field(default=None, repr=False, compare=False)
    #: 每個邏輯操作的 provenance trace（T0、T1、T3、實驗室與 plugin，spec §9.5）/ per-op provenance traces.
    op_traces: tuple[ProvenanceTrace, ...] = field(default=(), repr=False, compare=False)

    # -- provenance (spec §9.5) ------------------------------------------------------------------
    def trace(self, op_index: int) -> ProvenanceTrace:
        """第 ``op_index`` 個邏輯操作的 trace / the trace of logical op ``op_index``.

        Raises:
            LookupError: 此結果沒有該操作的 trace / no trace for that op.
        """
        for t in self.op_traces:
            if t.logical_op_index == op_index:
                return t
        raise LookupError(f"no provenance trace for op {op_index} / 沒有操作 {op_index} 的 trace")

    def trace_summary(self) -> dict[str, Any]:
        """所有 trace 的元件、效應與各層丟棄的資訊 / components, effects and discarded info per tier."""
        comps: set[str] = set()
        effects: set[str] = set()
        discarded: dict[str, set[str]] = {}
        for t in self.op_traces:
            comps.update(t.components)
            effects.update(t.effects_included)
            for a in t.approximations:
                discarded.setdefault(f"{a.from_tier}→{a.to_tier}", set()).update(a.discarded)
        return {
            "components": sorted(comps),
            "effects_included": sorted(effects),
            "discarded": {k: sorted(v) for k, v in discarded.items()},
        }

    # -- counts ----------------------------------------------------------------------------------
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
        if self.weights is not None and "accepted_fraction" in self.manifest:
            return float(self.manifest["accepted_fraction"])
        return self.shot_classes["accepted"] / self.n_shots if self.n_shots else 0.0

    @property
    def platform_label(self) -> str | None:
        """B1 結果的標示 / label attached to B1 results."""
        lab = self.manifest.get("platform_label")
        return str(lab) if lab else None

    def probabilities(self, include_rejected: bool = False) -> dict[str, float]:
        """機率估計；``include_rejected`` 時分母為全部 shot 並列出被拒絕的分類。
        Probabilities; with ``include_rejected`` the denominator is all shots and rejected classes
        are listed."""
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
        """accepted shot 中滿足條件的比例（Wilson 95 %；加權時以比例估計量的 delta 方法）/ fraction of
        accepted shots satisfying predicate (Wilson 95 %; delta method for weighted results)."""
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
        return Estimate.proportion(self.shot_classes[name], self.n_shots)

    def _bootstrap(self, stat: Callable[[Mapping[str, float]], float]) -> Estimate:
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
        rng = np.random.default_rng(0)  # 固定 seed：同一結果得同一區間 / fixed seed
        samples = rng.multinomial(n, p, size=_BOOTSTRAP) / n
        vals = np.array([stat(dict(zip(keys, row, strict=True))) for row in samples])
        lo, hi = np.quantile(vals, [0.025, 0.975])
        return Estimate(float(value), float(lo), float(hi), float(vals.std(ddof=1)), n, "bootstrap")

    # -- model uncertainty (spec §7.17) ---------------------------------------------------------------
    def model_uncertainty(
        self,
        n_ensemble: int = 8,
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
            ValueError: 此結果不是由可重跑的後端產生 / the result has no re-run hook.
        """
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
        """以 bootstrap 估計指標的統計誤差 / bootstrap statistical error of a metric."""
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
        rng = np.random.default_rng(0)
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
    def save(self, path: str | Path) -> Path:
        """存成 run bundle 目錄 / save as a run-bundle directory."""
        d = Path(path)
        d.mkdir(parents=True, exist_ok=True)
        (d / "manifest.json").write_text(
            json.dumps(self.manifest, indent=1, sort_keys=True, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        summary = {
            "counts": self.counts,
            "shot_classes": self.shot_classes,
            "accepted_fraction": self.accepted_fraction,
            "exact": self.exact,
        }
        (d / "result.json").write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
        np.savez_compressed(d / "decoded.npz", shot_class=self.decoded.shot_class, bits=self.decoded.bits)
        if self.events is not None:
            self.events.save(d / "events.npz")
        if self.physical_ir_json is not None:
            (d / "physical_ir.json").write_text(
                json.dumps(self.physical_ir_json, indent=1, sort_keys=True), encoding="utf-8"
            )
        if self.op_traces:
            with (d / "provenance.jsonl").open("w", encoding="utf-8") as fh:
                for t in self.op_traces:
                    fh.write(json.dumps(t.to_json(), ensure_ascii=False, default=str) + "\n")
        return d

    @staticmethod
    def load(path: str | Path) -> Result:
        """讀取 run bundle / load a run bundle."""
        d = Path(path)
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        summary = json.loads((d / "result.json").read_text(encoding="utf-8"))
        with np.load(d / "decoded.npz", allow_pickle=False) as z:
            decoded = DecodedShots(z["shot_class"].astype(np.int8), z["bits"].astype(np.int8))
        events = EventBatch.load(d / "events.npz") if (d / "events.npz").exists() else None
        pir = (
            json.loads((d / "physical_ir.json").read_text(encoding="utf-8"))
            if (d / "physical_ir.json").exists()
            else None
        )
        prov = d / "provenance.jsonl"
        traces = (
            tuple(
                ProvenanceTrace.from_json(json.loads(line))
                for line in prov.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
            if prov.exists()
            else ()
        )
        return Result(decoded, manifest, events, pir, summary.get("exact"), op_traces=traces)

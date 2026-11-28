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

from qcsope.results.decode import SHOT_CLASSES, DecodedShots
from qcsope.results.events import EventBatch

__all__ = [
    "B1_LABEL_EN",
    "B1_LABEL_ZH",
    "Estimate",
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


@dataclass(frozen=True)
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


@dataclass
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
        if include_rejected:
            n = self.n_shots
            out = {k: v / n for k, v in counts.items()}
            for name, v in self.shot_classes.items():
                if name != "accepted":
                    out[name] = v / n
            return out
        n_acc = sum(counts.values())
        return {k: v / n_acc for k, v in counts.items()} if n_acc else {}

    def success_probability(self, predicate: Callable[[str], bool]) -> Estimate:
        """accepted shot 中滿足條件的比例（Wilson 95 %）/ fraction of accepted shots satisfying predicate."""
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
        return Result(decoded, manifest, events, pir, summary.get("exact"))

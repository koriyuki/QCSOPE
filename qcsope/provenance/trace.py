"""Physical provenance trace（spec §9.5）：由邏輯操作追溯到元件、效應、參數來源層與近似步驟。

Physical provenance trace (spec §9.5): from a logical operation back to components, effects,
parameter source layers and approximation steps.

``ApproximationStep.discarded`` 與效應清單只能使用 §27.H 的受控詞彙（:mod:`vocabulary`）；
``discarded`` 不得為空——真的沒有丟棄時寫 ``none`` 並附理由。
``discarded`` and the effect lists use the §27.H controlled vocabulary only; ``discarded`` is never
empty — write ``none`` with a justification when nothing is lost.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from qcsope.hardware import ResolvedParam
from qcsope.provenance.vocabulary import check_discarded, check_effects

__all__ = ["TIER_ORDER", "ApproximationStep", "ProvenanceSummary", "ProvenanceTrace", "summarize_traces"]

TIER_ORDER = ("physics", "T0", "T1", "T2", "T3")


@dataclass(frozen=True, slots=True)
class ApproximationStep:
    """一次層級轉換 / one tier step.

    Attributes:
        from_tier, to_tier: 例如 "T0" → "T1" / e.g. "T0" → "T1".
        method: "instrument_extraction"、"pauli_twirl"、"interpolation"…
        discarded: 丟棄的資訊（§27.H）/ discarded information (§27.H).
        error_bound: 誤差上界（例如截斷權重、twirl 不保真度）/ error bound, if known.
        justification: ``discarded == ("none",)`` 時的理由 / reason when nothing is discarded.
    """

    from_tier: str
    to_tier: str
    method: str
    discarded: tuple[str, ...]
    error_bound: float | None = None
    justification: str = ""

    def __post_init__(self) -> None:
        if not self.discarded:
            raise ValueError("discarded must not be empty (use 'none') / discarded 不得為空")
        check_discarded(self.discarded)
        if self.discarded == ("none",) and not self.justification:
            raise ValueError("'none' needs a justification / 'none' 需要理由")

    def to_json(self) -> dict[str, Any]:
        return {
            "from_tier": self.from_tier,
            "to_tier": self.to_tier,
            "method": self.method,
            "discarded": list(self.discarded),
            "error_bound": self.error_bound,
            "justification": self.justification,
        }

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> ApproximationStep:
        """:meth:`to_json` 的反函數 / inverse of :meth:`to_json`."""
        bound = d.get("error_bound")
        return cls(
            str(d["from_tier"]),
            str(d["to_tier"]),
            str(d["method"]),
            tuple(str(x) for x in d["discarded"]),
            None if bound is None else float(bound),
            str(d.get("justification", "")),
        )


@dataclass(frozen=True, slots=True)
class ProvenanceTrace:
    """一個邏輯操作的物理來源 / physical provenance of one logical operation.

    除 spec §9.5 的欄位外 / beyond the §9.5 fields:

    * ``feedforward``：此操作的 feed-forward 規則與延遲（§7.15）；沒有 feed-forward 時為空 / the
      op's feed-forward rules and latency; empty when there is none.
    * ``error_contributions``：noise budget（§17）各效應群組對誤差的占比；``Result.trace(i, budget)``
      填入 / the noise-budget share of each effect group, filled by ``Result.trace(i, budget)``.
    """

    logical_op_index: int | None
    logical_op: str
    components: tuple[str, ...]
    compiled_path_id: str
    params: tuple[ResolvedParam, ...]
    effects_included: tuple[str, ...]
    effects_excluded: tuple[str, ...]
    instrument_hashes: tuple[str, ...]
    approximations: tuple[ApproximationStep, ...]
    independence_assumptions: tuple[str, ...]
    twin_level: str
    fidelity_levels: Mapping[str, str] = field(default_factory=dict)
    feedforward: tuple[str, ...] = ()
    error_contributions: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        check_effects(self.effects_included)
        check_effects(self.effects_excluded)
        for a, b in zip(self.approximations, self.approximations[1:], strict=False):
            if a.to_tier != b.from_tier:
                raise ValueError(
                    f"approximation chain not contiguous: {a.to_tier} → {b.from_tier} / 近似鏈不連續"
                )

    @property
    def tier(self) -> str:
        """此 trace 所屬的最高層級（近似鏈的終點）/ the tier this trace ends at."""
        return self.approximations[-1].to_tier if self.approximations else "physics"

    def tiers(self) -> tuple[str, ...]:
        """近似鏈經過的層級 / tiers along the approximation chain."""
        if not self.approximations:
            return ()
        return (self.approximations[0].from_tier, *(a.to_tier for a in self.approximations))

    def to_json(self) -> dict[str, Any]:
        return {
            "logical_op_index": self.logical_op_index,
            "logical_op": self.logical_op,
            "components": list(self.components),
            "compiled_path_id": self.compiled_path_id,
            "params": [
                {
                    "path": p.path,
                    "value_si": p.value_si,
                    "uncertainty_si": p.uncertainty_si,
                    "source_layer": p.source_layer,
                    "source_ref": p.source_ref,
                }
                for p in self.params
            ],
            "effects_included": list(self.effects_included),
            "effects_excluded": list(self.effects_excluded),
            "instrument_hashes": list(self.instrument_hashes),
            "approximations": [a.to_json() for a in self.approximations],
            "independence_assumptions": list(self.independence_assumptions),
            "twin_level": self.twin_level,
            "fidelity_levels": dict(self.fidelity_levels),
            "feedforward": list(self.feedforward),
            "error_contributions": dict(self.error_contributions),
        }

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> ProvenanceTrace:
        """:meth:`to_json` 的反函數（``Result.load`` 讀回 ``provenance.jsonl`` 用）/ inverse of
        :meth:`to_json`, used by ``Result.load`` to read ``provenance.jsonl``."""
        idx = d.get("logical_op_index")
        return cls(
            None if idx is None else int(idx),
            str(d["logical_op"]),
            tuple(str(c) for c in d["components"]),
            str(d["compiled_path_id"]),
            tuple(
                ResolvedParam(
                    str(p["path"]),
                    math.nan if p["value_si"] is None else float(p["value_si"]),  # null = NaN（嚴格 JSON）
                    None if p.get("uncertainty_si") is None else float(p["uncertainty_si"]),
                    p["source_layer"],
                    str(p.get("source_ref", "")),
                )
                for p in d["params"]
            ),
            tuple(str(e) for e in d["effects_included"]),
            tuple(str(e) for e in d["effects_excluded"]),
            tuple(str(h) for h in d["instrument_hashes"]),
            tuple(ApproximationStep.from_json(a) for a in d["approximations"]),
            tuple(str(a) for a in d["independence_assumptions"]),
            str(d["twin_level"]),
            {str(k): str(v) for k, v in d.get("fidelity_levels", {}).items()},
            tuple(str(f) for f in d.get("feedforward", ())),
            {str(k): float(v) for k, v in d.get("error_contributions", {}).items()},
        )

    def render(self, lang: Literal["zh", "en", "both"] = "both") -> str:
        """人類可讀的 trace（spec §9.5 範例格式）/ human-readable trace."""

        def h(zh: str, en: str) -> str:
            return {"zh": zh, "en": en, "both": f"{zh} · {en}"}[lang]

        layers: dict[str, int] = {}
        for p in self.params:
            layers[p.source_layer] = layers.get(p.source_layer, 0) + 1
        lines = [
            f"{h('邏輯操作', 'Logical op')}: {self.logical_op}"
            + (f"  #{self.logical_op_index}" if self.logical_op_index is not None else "")
            + f"    tier: {self.tier}    twin_level: {self.twin_level}",
            f"{h('物理實作', 'Physical implementation')} ({self.compiled_path_id}):",
            "    " + " · ".join(f"{c} [{self.fidelity_levels.get(c, '?')}]" for c in self.components),
            "    feed-forward: " + ("; ".join(self.feedforward) or h("無", "none")),
            f"{h('納入的物理效應', 'Physical effects included')}:",
            "    " + (" · ".join(self.effects_included) or "—"),
            f"{h('未納入', 'Physical effects NOT included')}:",
            "    " + (" · ".join(self.effects_excluded) or "—"),
            f"{h('參數來源層', 'Parameter source layers')}: "
            + ", ".join(f"{k} {v}" for k, v in sorted(layers.items())),
            f"{h('萃取的 instrument', 'Extracted instruments')}: " + ", ".join(self.instrument_hashes),
            f"{h('近似鏈', 'Approximation chain')}:",
        ]
        for a in self.approximations:
            bound = (
                f"  ({h('誤差上界', 'error bound')} {a.error_bound:.3g})" if a.error_bound is not None else ""
            )
            lines.append(
                f"    {a.from_tier} → {a.to_tier}  [{a.method}]  {h('丟棄', 'discarded')}: "
                + ", ".join(a.discarded)
                + bound
            )
        lines.append(
            f"{h('獨立性假設', 'Independence assumptions')}: "
            + (", ".join(self.independence_assumptions) or "none")
        )
        head = f"{h('誤差貢獻', 'Error contribution')} ({h('敏感度', 'sensitivity')}, §17): "
        if self.error_contributions:
            ranked = sorted(self.error_contributions.items(), key=lambda kv: -abs(kv[1]))
            lines.append(head + ", ".join(f"{k} {100.0 * v:.0f} %" for k, v in ranked))
        else:
            lines.append(
                head
                + h("未計算（Result.trace(i, budget=Result.noise_budget())）", "not computed")
                + ("" if lang == "zh" else " (Result.trace(i, budget=Result.noise_budget()))")
            )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ProvenanceSummary:
    """一個結果所有 trace 的摘要（``Result.trace_summary()``，spec §19）：元件、效應與各層丟棄的資訊。
    Summary of a result's traces (``Result.trace_summary()``): components, effects and the information
    discarded at each tier step.

    Attributes:
        n_traces: trace 數 / number of traces.
        tiers: 經過的層級（依 :data:`TIER_ORDER`）/ tiers visited, in tier order.
        components / instrument_hashes: 聯集 / unions.
        effects_included / effects_excluded: 聯集；任何 trace 納入的效應不列為排除 / unions; an effect
            included by any trace is not listed as excluded.
        discarded: ``"T0→T1"`` → 該步丟棄的資訊 / tier step → discarded information.
        independence_assumptions / twin_levels: 聯集 / unions.
    """

    n_traces: int
    tiers: tuple[str, ...]
    components: tuple[str, ...]
    effects_included: tuple[str, ...]
    effects_excluded: tuple[str, ...]
    discarded: Mapping[str, tuple[str, ...]]
    instrument_hashes: tuple[str, ...]
    independence_assumptions: tuple[str, ...]
    twin_levels: tuple[str, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "n_traces": self.n_traces,
            "tiers": list(self.tiers),
            "components": list(self.components),
            "effects_included": list(self.effects_included),
            "effects_excluded": list(self.effects_excluded),
            "discarded": {k: list(v) for k, v in self.discarded.items()},
            "instrument_hashes": list(self.instrument_hashes),
            "independence_assumptions": list(self.independence_assumptions),
            "twin_levels": list(self.twin_levels),
        }

    def render(self, lang: Literal["zh", "en", "both"] = "both") -> str:
        """人類可讀的摘要 / human-readable summary."""

        def h(zh: str, en: str) -> str:
            return {"zh": zh, "en": en, "both": f"{zh} · {en}"}[lang]

        lines = [
            f"{h('操作數', 'Operations')}: {self.n_traces}    tiers: {' → '.join(self.tiers) or '—'}"
            f"    twin_level: {', '.join(self.twin_levels) or '—'}",
            f"{h('元件', 'Components')} ({len(self.components)}): " + (", ".join(self.components) or "—"),
            f"{h('納入的物理效應', 'Physical effects included')}: "
            + (" · ".join(self.effects_included) or "—"),
            f"{h('未納入', 'Physical effects NOT included')}: " + (" · ".join(self.effects_excluded) or "—"),
            f"{h('萃取的 instrument', 'Extracted instruments')}: {len(self.instrument_hashes)}",
            f"{h('各層丟棄的資訊', 'Discarded per tier step')}:",
        ]
        lines.extend(f"    {k}: {', '.join(v)}" for k, v in self.discarded.items())
        lines.append(
            f"{h('獨立性假設', 'Independence assumptions')}: "
            + (", ".join(self.independence_assumptions) or "none")
        )
        return "\n".join(lines)


def summarize_traces(traces: Iterable[ProvenanceTrace]) -> ProvenanceSummary:
    """所有 trace 的元件、效應與各層丟棄的資訊 / components, effects and discarded info per tier."""

    def add(acc: list[str], items: Iterable[str]) -> None:
        acc.extend(x for x in items if x not in acc)

    ts = list(traces)
    comps: list[str] = []
    inc: list[str] = []
    exc: list[str] = []
    hashes: list[str] = []
    ind: list[str] = []
    twins: list[str] = []
    discarded: dict[str, list[str]] = {}
    tiers: set[str] = set()
    for t in ts:
        add(comps, t.components)
        add(inc, t.effects_included)
        add(exc, t.effects_excluded)
        add(hashes, t.instrument_hashes)
        add(ind, t.independence_assumptions)
        add(twins, (t.twin_level,))
        tiers.update(t.tiers())
        for a in t.approximations:
            add(discarded.setdefault(f"{a.from_tier}→{a.to_tier}", []), a.discarded)
    return ProvenanceSummary(
        len(ts),
        tuple(x for x in TIER_ORDER if x in tiers),
        tuple(comps),
        tuple(inc),
        tuple(e for e in exc if e not in inc),
        {k: tuple(v) for k, v in discarded.items()},
        tuple(hashes),
        tuple(ind),
        tuple(twins),
    )

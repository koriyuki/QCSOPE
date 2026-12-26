"""架構中立的路徑搜尋介面（spec §10.6）：成本向量、候選路徑、路徑產生器與硬限制。

Architecture-neutral path-search interfaces (spec §10.6): the cost vector, candidate paths, the
path-generator ABC and the hard constraints. The photonic FBQC search (:mod:`qcsope.compiler.plan`)
and the plug-in architectures (superconducting, trapped ion; spec §5.5) both build on these, so no
photonic concept (fusion, dual rail) appears here (AC-15.4).
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from qcsope.channels.primitives import PrimitiveRef
from qcsope.errors import CompileError

__all__ = [
    "ZERO_COST",
    "ArchitectureChoice",
    "CandidatePath",
    "CostVector",
    "OpPath",
    "PathGenerator",
    "combine_costs",
    "constraint_violations",
    "objective_score",
    "select_path",
]


def _log1m(x: float) -> float:
    return -math.inf if x >= 1.0 else math.log1p(-x)


@dataclass(frozen=True, slots=True)
class CostVector:
    """成本向量（spec §10.6）/ cost vector.

    ``total_failure = 1 − (1 − failure_prob)(1 − photon_loss)(1 − infidelity)``。
    """

    infidelity: float
    photon_loss: float
    failure_prob: float
    total_failure: float
    latency_s: float
    duration_s: float
    resources: Mapping[str, int]
    uses_ancilla: bool
    uncertainty: Mapping[str, float]
    #: ln P(accepted)（避免 1 − failure 在極小成功率下的相消誤差）/ ln P(accepted), kept in log form so
    #: tiny program-level success probabilities survive (1 − failure_prob would round to 0).
    log_success: float = 0.0

    @staticmethod
    def of(
        infidelity: float,
        photon_loss: float,
        failure_prob: float,
        latency_s: float,
        duration_s: float,
        resources: Mapping[str, int],
        uses_ancilla: bool,
        uncertainty: Mapping[str, float] | None = None,
        log_success: float | None = None,
    ) -> CostVector:
        infidelity, photon_loss, failure_prob = (
            min(max(float(x), 0.0), 1.0) for x in (infidelity, photon_loss, failure_prob)
        )
        tf = 1.0 - (1.0 - failure_prob) * (1.0 - photon_loss) * (1.0 - infidelity)
        if log_success is None:
            log_success = _log1m(failure_prob) + _log1m(photon_loss)
        return CostVector(
            infidelity, photon_loss, failure_prob, tf, latency_s, duration_s, dict(resources), uses_ancilla,
            dict(uncertainty or {}), float(log_success),
        )  # fmt: skip

    @property
    def success_probability(self) -> float:
        """被接受的機率 (1 − failure)(1 − loss) / probability that the shot is accepted."""
        return math.exp(self.log_success)

    @property
    def fidelity(self) -> float:
        return 1.0 - self.infidelity

    def resource_total(self) -> int:
        return int(self.resources.get("sources", 0) + self.resources.get("detectors", 0))

    def as_dict(self) -> dict[str, Any]:
        return {
            "infidelity": self.infidelity,
            "photon_loss": self.photon_loss,
            "failure_prob": self.failure_prob,
            "total_failure": self.total_failure,
            "latency_s": self.latency_s,
            "duration_s": self.duration_s,
            "resources": dict(self.resources),
            "uses_ancilla": self.uses_ancilla,
            "uncertainty": dict(self.uncertainty),
            "success_probability": self.success_probability,
        }


#: ``max_resources`` 可用的資源名稱（程式成本 ``resources`` 的 key）/ resource names ``max_resources`` accepts
#: (the keys of a program cost's ``resources``)
RESOURCE_KEYS = frozenset(
    {"sources", "detectors", "switches", "delay_length_m", "delay_lines", "ancilla_photons", "photons",
     "mzis", "phase_shifters", "cz_cells_used", "fusions", "feedforward",
     "drag_pulses", "cz_gates", "raman_pulses", "ms_gates"}
)  # fmt: skip
#: 依模組種類區分的資源：``generators.ghz3``、``peak.fusion.II``… / per-kind resources
RESOURCE_PREFIXES = ("generators.", "fusion.", "measurement.", "peak.")
#: 目標函數可加權的純量 / scalars an objective can weigh
COST_SCALARS = ("infidelity", "photon_loss", "failure_prob", "total_failure", "latency_s", "duration_s",
                "log_success")  # fmt: skip


def is_resource_key(key: str) -> bool:
    """是否為已知的資源名稱 / whether ``key`` names a known resource."""
    return key in RESOURCE_KEYS or key.startswith(RESOURCE_PREFIXES)


ZERO_COST = CostVector.of(0.0, 0.0, 0.0, 0.0, 0.0, {}, False)


def combine_costs(costs: Iterable[CostVector]) -> CostVector:
    """全程式合併：成功率相乘、延遲取最大、資源相加 / whole-program aggregation."""
    s_f = s_l = s_i = 1.0
    lat = dur = 0.0
    res: dict[str, int] = {}
    anc = False
    unc: dict[str, float] = {}
    log_s = 0.0
    for c in costs:
        log_s += c.log_success
        s_f *= 1.0 - c.failure_prob
        s_l *= 1.0 - c.photon_loss
        s_i *= 1.0 - c.infidelity
        lat = max(lat, c.latency_s)
        dur = max(dur, c.duration_s)
        for k, v in c.resources.items():
            res[k] = res.get(k, 0) + int(v)
        anc = anc or c.uses_ancilla
        for k, u in c.uncertainty.items():
            unc[k] = math.hypot(unc.get(k, 0.0), u)
    return CostVector.of(1.0 - s_i, 1.0 - s_l, 1.0 - s_f, lat, dur, res, anc, unc, log_s)


class ArchitectureChoice(ABC):  # noqa: B024 - 只做名義型別 / a nominal type only
    """路徑的架構專屬離散選擇的共同基底（光量子 ``PathChoice``、超導脈衝校正…；spec §10.6、§23.5 規則 2）。
    Common base of a path's architecture-specific discrete choices (photonic ``PathChoice``,
    superconducting pulse calibrations…), so :class:`CandidatePath` has an explicit field type."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class CandidatePath:
    """候選物理路徑（spec §10.6）/ candidate physical path.

    Attributes:
        primitives: 路徑用到的基元（光量子：``PrimitiveRef``；其他架構：原生操作的描述）/ the
            primitives of the path (photonic: ``PrimitiveRef``; other architectures: native ops).
        choice: 架構專屬的離散選擇（光量子：``PathChoice``；超導：哪個 qubit 調磁通…）/
            architecture-specific discrete choices.
    """

    id: str
    logical_op_index: int
    primitives: tuple[PrimitiveRef | str, ...]
    components: tuple[str, ...]
    feedforward: tuple[str, ...]
    cost: CostVector
    choice: ArchitectureChoice | None = None


@dataclass(frozen=True, slots=True)
class OpPath:
    """實作一個邏輯操作的已選路徑（§9.5 的元件歸屬）/ the chosen path that implements one logical op (the
    component attribution of §9.5).

    Attributes:
        path_id: 選中的候選路徑（以 ``+`` 相連）/ the chosen candidate paths, joined by ``+``.
        components: 這些路徑動用的裝置元件 / the device components those paths use.
    """

    path_id: str
    components: tuple[str, ...]


class PathGenerator(ABC):
    """架構相關的候選路徑產生器（spec §10.6；光子、超導、離子）/ architecture-specific candidate generator.

    ``op`` 是該架構的原生邏輯操作，``ctx`` 是該架構的編譯上下文 / ``op`` is the architecture's native
    logical operation and ``ctx`` its compile context.
    """

    @abstractmethod
    def candidates(self, op: Any, ctx: Any) -> Iterable[CandidatePath]: ...


def constraint_violations(c: CostVector, opts: Any) -> list[str]:
    """``CompileOptions`` 的架構中立硬限制（spec §10.6 步驟 1）/ the architecture-neutral hard constraints.

    ``opts`` 為 ``None`` 時沒有限制 / no constraints when ``opts`` is None.
    """
    if opts is None:
        return []
    out = []
    max_loss = opts.max_photon_loss
    if max_loss is not None and c.photon_loss > max_loss:
        out.append(f"max_photon_loss: {c.photon_loss:.3g} > {max_loss:.3g}")
    max_lat = opts.max_latency
    if max_lat is not None and c.latency_s > max_lat:
        out.append(f"max_latency: {c.latency_s * 1e9:.1f} ns > {max_lat * 1e9:.1f} ns")
    min_fid = opts.min_fidelity
    if min_fid is not None and c.fidelity < min_fid:
        out.append(f"min_fidelity: {c.fidelity:.4g} < {min_fid:.4g}")
    if not opts.allow_ancilla and c.uses_ancilla:
        out.append("allow_ancilla=False: path uses ancilla resources")
    return out


def program_violations(c: CostVector, opts: Any) -> list[str]:
    """整個程式的硬限制（spec §10.6）：:func:`constraint_violations` 加上每個 shot 的最低成功率與
    ``max_resources``；用於整條路線是單一候選的情況與排程後的最終成本。
    The hard constraints of a whole program: :func:`constraint_violations` plus the per-shot success and
    ``max_resources``; for routes that are one candidate as a whole and for the final, scheduled cost."""
    if opts is None:
        return []
    out = constraint_violations(c, opts)
    target = opts.min_success_probability
    if target is not None and c.success_probability < target * (1 - 1e-9):
        out.append(f"min_success_probability: {c.success_probability:.4g} < {target:.4g}")
    return out + resource_violations(c.resources, opts)


def resource_violations(resources: Mapping[str, int], opts: Any) -> list[str]:
    """超過 ``max_resources`` 的項目 / the entries exceeding ``max_resources``."""
    limits = dict((opts.max_resources if opts is not None else None) or {})
    return [
        f"max_resources: {k} = {resources.get(k, 0)} > {lim}"
        for k, lim in limits.items()
        if resources.get(k, 0) > lim
    ]


def select_path(
    candidates: Sequence[CandidatePath], opts: Any
) -> tuple[CandidatePath, tuple[tuple[CandidatePath, str], ...]]:
    """在一個操作的候選中選出目標最好的可行路徑 / pick the best feasible candidate of one op.

    目標取 ``opts.optimization_objective``（預設 ``minimize_total_failure``）。
    The objective is ``opts.optimization_objective`` (default ``minimize_total_failure``).

    Returns:
        (選中的路徑, 被拒絕的 (路徑, 理由)) / (chosen path, rejected (path, reason) pairs).

    Raises:
        CompileError: COMP-E060，沒有可行路徑；訊息列出每條候選違反的限制 / no feasible path.
    """
    objective = "minimize_total_failure" if opts is None else str(opts.optimization_objective)
    weights = None if opts is None else opts.weights
    feasible: list[CandidatePath] = []
    rejected: list[tuple[CandidatePath, str]] = []
    for c in candidates:
        why = constraint_violations(c.cost, opts) + resource_violations(c.cost.resources, opts)
        if why:
            rejected.append((c, "; ".join(why)))
        else:
            feasible.append(c)
    if not feasible:
        detail = "; ".join(f"{p.id}: {r}" for p, r in rejected) or "no candidates"
        raise CompileError(
            "COMP-E060",
            f"沒有滿足限制的物理路徑（{detail}）",
            f"no physical path satisfies the constraints ({detail})",
            "放寬括號中列出的限制（CompileOptions 的 max_photon_loss、max_latency、min_fidelity），或使用較"
            "大的裝置",
            "relax the constraints named in the parentheses (max_photon_loss, max_latency, min_fidelity "
            "of CompileOptions), or use a larger device",
        )
    ranked = sorted(feasible, key=lambda c: objective_score(c.cost, objective, weights))
    rejected += [(c, f"not optimal for {objective}") for c in ranked[1:]]
    return ranked[0], tuple(rejected)


def objective_score(c: CostVector, objective: str, weights: Mapping[str, float] | None = None) -> float:
    """``optimization_objective`` 的純量（越小越好）/ the scalar of ``optimization_objective`` (lower wins)."""
    return _score(c, objective, weights)


def _score(c: CostVector, objective: str, weights: Mapping[str, float] | None) -> float:
    if objective == "maximize_fidelity":
        return c.infidelity
    if objective == "minimize_resources":
        return float(c.resource_total()) + c.total_failure
    if objective == "minimize_latency":
        return c.latency_s + 1e-12 * c.total_failure
    if objective == "weighted":
        w = dict(weights or {"total_failure": 1.0})
        # 明確的欄位表（不用動態 getattr，spec §23.5 規則 3）/ explicit field table, no dynamic getattr
        scalars = {
            "infidelity": c.infidelity,
            "photon_loss": c.photon_loss,
            "failure_prob": c.failure_prob,
            "total_failure": c.total_failure,
            "latency_s": c.latency_s,
            "duration_s": c.duration_s,
            "log_success": c.log_success,
        }
        return sum(float(scalars[k] if k in scalars else c.resources.get(k, 0)) * v for k, v in w.items())
    return c.total_failure

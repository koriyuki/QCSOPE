"""P4.5：物理路徑搜尋與成本模型（spec §10.6）/ P4.5: physical path search and cost model.

對每個邏輯操作列舉能實現它的完整物理操作序列（fusion 種類、量測模組、feed-forward 電子路徑），
以由 T0 萃取的 instrument 計算 :class:`CostVector`，再以束搜尋在整個程式上最佳化目標並滿足硬限制。
For every logical op, enumerate the full physical operation sequences that realize it (fusion kind,
measurement module, feed-forward electronics route), compute a :class:`CostVector` from
T0-extracted instruments, and optimize the objective over the whole program by beam search under
hard constraints.

候選路徑（光子 FBQC 裝置）/ candidate paths (photonic FBQC device):

* fusion：``II``（type-II，成功 1/2）或 ``II_boosted``（Ewert–van Loock，需要 ancilla 光子）。
* 需要 feed-forward 的量測：``mx_eo`` + ``fpga``、``mx_eo`` + ``host``（較長的電子鏈）、
  ``mx_static`` + 熱光（慢速，COMP-E021，永遠被拒絕）。
  Feed-forward measurements: EO + FPGA, EO + host (longer chain), thermo-optic (slow, COMP-E021,
  always rejected).
* 不需 feed-forward 的 XY 量測：``mx_static``（熱光，低損耗）或 ``mx_eo``。
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import product
from typing import TYPE_CHECKING, Any, Literal

from qcsope.channels.primitives import (
    P1_PRIMITIVES,
    fusion_quality,
    preparation_quality,
    xy_measurement_quality,
)
from qcsope.compiler.analytic_cost import AnalyticCostModel, AnalyticQuality
from qcsope.compiler.fusion import DETECTORS, FUSION_PRIMITIVE, GENERATOR_PRIMITIVE, PHOTONS, FusionKind
from qcsope.compiler.modules import FBQCInventory, ModuleInstruments
from qcsope.compiler.paths import (
    ZERO_COST,
    ArchitectureChoice,
    CandidatePath,
    CostVector,
    PathGenerator,
    _score,
    combine_costs,
    constraint_violations,
    objective_score,
    resource_violations,
)
from qcsope.compiler.pattern import MeasurementPattern, needs_feedforward
from qcsope.errors import CompileError
from qcsope.hardware import RealizedDevice

if TYPE_CHECKING:
    from qcsope.compiler.compile import CompileOptions

__all__ = [
    "ZERO_COST",
    "CandidatePath",
    "CostModel",
    "CostVector",
    "FBQCPathGenerator",
    "InstrumentCostModel",
    "OpParts",
    "PathGenerator",
    "PathSearchContext",
    "PathSelector",
    "PhysicalPlan",
    "assembly_success",
    "combine_costs",
    "objective_score",
    "op_parts",
]

Objective = Literal[
    "minimize_total_failure", "maximize_fidelity", "minimize_resources", "minimize_latency", "weighted"
]
_BEAM = {0: 1, 1: 4, 2: 16, 3: 64}


def assembly_success(q: float, retries: int) -> float:
    """R 次獨立嘗試至少一次成功：1 − (1 − q)^R / at least one success in R independent attempts."""
    if q >= 1.0:
        return 1.0
    if q <= 0.0:
        return 0.0
    return float(-math.expm1(retries * math.log1p(-q)))


def slot_of(device: Any) -> float:
    """時槽長度 1 / f_rep / the slot length."""
    return 1.0 / float(device.device.f_rep_hz or 80e6)


def _output_module(node: Any) -> str:
    """輸出節點的量測模組：Z → ``mz``，X（MX）→ ``mx_static`` / measurement module of an output."""
    return "mx_static" if node.plane == "X" else "mz"


def _pieces_by_node(rs: Sequence[tuple[int, str]]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for v, kind in rs:
        out.setdefault(v, []).append(kind)
    return out


# ------------------------------------------------------------------------------------- context
@dataclass(frozen=True, slots=True)
class OpParts:
    """一個邏輯操作在圖樣中的組成 / the pattern pieces one logical op owns.

    Attributes:
        nodes: 由此操作量測的 XY 節點 / XY nodes measured by this op.
        outputs: 由此操作 Z 量測的輸出節點 / output nodes Z-measured by this op.
        rs: 資源態 (節點, 種類) / resource states (node, kind).
        merges: 片段合併 fusion 數 / number of merge fusions.
        edges: 圖的邊 / graph edges.
        excess: 多餘葉的 X 量測數 / excess-leaf X measurements.
    """

    index: int
    name: str
    nodes: tuple[int, ...]
    outputs: tuple[int, ...]
    rs: tuple[tuple[int, str], ...]
    merges: int
    edges: tuple[tuple[int, int], ...]
    excess: int

    @property
    def n_fusions(self) -> int:
        return self.merges + len(self.edges)

    @property
    def empty(self) -> bool:
        return not (self.nodes or self.outputs or self.rs or self.edges)


def op_parts(p: MeasurementPattern, owner: Mapping[tuple[int, int], int]) -> list[OpParts]:
    """把圖樣節點、資源態與 fusion 歸屬到邏輯操作（-1 = 初始化）/ attribute pattern pieces to ops."""
    assert p.native is not None
    lir = p.native.logical_ir
    mz_op = {op.qubits[0]: op.source for op in p.native.ops if op.kind in ("MZ", "MX")}
    out_owner = {p.outputs[w]: mz_op[w] for w in mz_op}
    s_count = {v: 0 for v in p.nodes}
    for _e, s in owner.items():
        s_count[s] += 1

    def owner_op(v: int) -> int:
        return out_owner.get(v, p.nodes[v].source)

    idx = sorted({-1, *range(len(lir.ops))})
    parts = []
    for i in idx:
        vs = [v for v in sorted(p.nodes) if owner_op(v) == i]
        nodes = tuple(v for v in vs if not p.nodes[v].is_output)
        outs = tuple(v for v in vs if p.nodes[v].is_output and p.nodes[v].plane in ("Z", "X"))
        rs: list[tuple[int, str]] = []
        merges = excess = 0
        for v in vs:
            d = p.degree(v)
            k = max(1, d - 1)
            rs.extend((v, "ghz3h" if j < s_count[v] else "ghz3") for j in range(k))
            merges += k - 1
            excess += k + 1 - d if d < 2 else 0
        edges = tuple(e for e in sorted(p.edges) if p.edge_source.get(e, -1) == i)
        name = lir.ops[i].name if i >= 0 else "init"
        parts.append(OpParts(i, name, nodes, outs, tuple(rs), merges, edges, excess))
    return parts


@dataclass(frozen=True, slots=True)
class PathSearchContext:
    """P4.5 路徑搜尋的輸入（spec §10.6）；改變多工度時以 ``replace`` 建立新的。
    Inputs of the P4.5 path search (spec §10.6); a new one is made with ``replace`` when M changes."""

    device: RealizedDevice
    options: CompileOptions
    pattern: MeasurementPattern
    mods: ModuleInstruments
    inv: FBQCInventory
    multiplexing: int = 1


# ------------------------------------------------------------------------------------- paths
@dataclass(frozen=True, slots=True)
class PathChoice(ArchitectureChoice):
    """一條路徑的離散選擇 / the discrete choices of one path."""

    fusion: FusionKind = "II"
    ff_module: str = "mx_eo"
    ff_route: str = "fpga"
    static_module: str = "mx_static"


def photonic_choice(path: CandidatePath) -> PathChoice:
    """光量子路徑的 :class:`PathChoice` / the :class:`PathChoice` of a photonic path.

    Raises:
        TypeError: 路徑不是光量子路徑 / not a photonic path.
    """
    ch = path.choice
    if not isinstance(ch, PathChoice):
        raise TypeError(f"path {path.id} carries no photonic PathChoice / 不是光量子路徑")
    return ch


class CostModel(ABC):
    """光子路徑的成本模型（spec §10.6）/ cost model of photonic paths."""

    @abstractmethod
    def evaluate(self, path: CandidatePath, op: OpParts, ctx: PathSearchContext) -> CostVector: ...

    def combine(self, costs: Sequence[CostVector]) -> CostVector:
        return combine_costs(costs)


class InstrumentCostModel(CostModel):
    """以 T0 萃取的 instrument（或 L1 解析式，``cost_model_tier="analytic"``）計算成本。
    Costs from T0-extracted instruments (or L1 analytic formulas with ``cost_model_tier="analytic"``).
    """

    def __init__(self, tier: str = "T0_extracted") -> None:
        self.tier = tier
        self._q: dict[Any, Any] = {}
        self._analytic: AnalyticCostModel | None = None
        #: 解析層正在評估的不確定度來源（None = 名義值）/ uncertainty source being evaluated (None: nominal)
        self._shift: str | None = None

    def analytic(self, ctx: PathSearchContext) -> AnalyticCostModel:
        """L1 解析模型（``cost_model_tier="analytic"``）/ the L1 analytic model."""
        if self._analytic is None:
            mods = ctx.mods
            self._analytic = AnalyticCostModel(
                mods.rd,
                mods.inv,
                mods.wavelength_m,
                lambda kind, angle: mods.controls(kind, angle, 0),
                lambda kind: mods._ports(kind, mods.module_prefix(kind, 0)),
            )
        return self._analytic

    def _shifted(self, q: AnalyticQuality, base: tuple[float, ...] | None = None) -> tuple[float, ...]:
        """名義值（``base``，預設為解析值）加上正在評估之來源的 +1σ 變化（§7.17 規則 3 的線性傳遞）。
        The nominal values (``base``, default the analytic ones) plus the +1σ change of the source being
        evaluated: linear propagation through the analytic sensitivities (§7.17 rule 3)."""
        vals = q.values if base is None else base
        if self._shift is None or self._shift not in q.deltas:
            return vals
        return tuple(min(1.0, max(0.0, v + d)) for v, d in zip(vals, q.deltas[self._shift], strict=True))

    def _prep(self, ctx: PathSearchContext, kind: str) -> tuple[float, float, float]:
        if self.tier == "analytic":
            return self._shifted(self.analytic(ctx).preparation(kind))  # type: ignore[return-value]
        key = ("prep", kind)
        if key not in self._q:
            self._q[key] = preparation_quality(ctx.mods.preparation(kind))
        if self._shift is not None:
            return self._shifted(self.analytic(ctx).preparation(kind), self._q[key])  # type: ignore[return-value]
        return self._q[key]  # type: ignore[no-any-return]

    def _fusion(self, ctx: PathSearchContext, kind: str) -> tuple[float, float, float]:
        if self.tier == "analytic":
            return self._shifted(self.analytic(ctx).fusion(kind))  # type: ignore[return-value]
        key = ("fusion", kind)
        if key not in self._q:
            self._q[key] = fusion_quality(ctx.mods.fusion(kind))
        if self._shift is not None:
            return self._shifted(self.analytic(ctx).fusion(kind), self._q[key])  # type: ignore[return-value]
        return self._q[key]  # type: ignore[no-any-return]

    def _meas(self, ctx: PathSearchContext, kind: str, angle: float) -> tuple[float, float]:
        if self.tier == "analytic":
            return self._shifted(self.analytic(ctx).measurement(kind, angle))  # type: ignore[return-value]
        key = ("meas", kind, round(angle % (2 * math.pi), 9))
        if key not in self._q:
            if kind == "mz":
                ins = ctx.mods.measurement("mz", 0.0)
                p = ins.probabilities_by_input.get("0", {})
                self._q[key] = (1.0 - p.get("0", 0.0) - p.get("1", 0.0), p.get("1", 0.0))
            else:
                self._q[key] = xy_measurement_quality(ctx.mods.measurement(kind, angle), angle)
        if self._shift is not None:
            return self._shifted(self.analytic(ctx).measurement(kind, angle), self._q[key])  # type: ignore[return-value]
        return self._q[key]  # type: ignore[no-any-return]

    def retry_buffer(self, ctx: PathSearchContext, retries: int) -> float:
        """最多 retries − 1 個時槽的緩衝透射（最壞情況，排程固定）/ buffer transmission for up to
        retries − 1 slots (worst case: the schedule is fixed)."""
        if retries <= 1:
            return 1.0
        return float(ctx.mods.buffer_transmission((retries - 1) * slot_of(ctx.device)))

    def assembly_q(self, ctx: PathSearchContext, kinds: Sequence[str], fusion: str) -> float:
        """一次組裝嘗試的成功機率：預告 × 合併成功 × 被合併光子通過開關。被合併光子的遺失在 fusion
        時被預告，所以在重試之內 / success probability of one assembly attempt: heralds × merge
        successes × switch transmission of the merged photons (their loss is heralded at the fusion,
        so it is retried)."""
        m = max(1, int(ctx.multiplexing))
        k = len(kinds)
        stages = math.ceil(math.log2(m)) if m > 1 else 0
        eta_sw = ctx.mods.switch_transmission() if stages else 1.0
        p_s = self._fusion(ctx, fusion)[0]
        herald = math.prod(1.0 - (1.0 - self._prep(ctx, kind)[0]) ** m for kind in kinds)
        return float(herald * p_s ** (k - 1) * eta_sw ** (2 * (k - 1) * stages))

    def node_retries(self, ctx: PathSearchContext, node: int, kinds: Sequence[str], fusion: str) -> int:
        """節點組裝的重試次數：在 1..M 中使 成功率 × 緩衝透射^(存活光子) 最大 / retries of a node assembly:
        the R in 1..M maximizing success × buffer transmission^(surviving photons)."""
        del node
        k = len(kinds)
        m = max(1, int(ctx.multiplexing))
        if k < 2 or m < 2:
            return 1
        key = ("retries", tuple(sorted(kinds)), fusion, m)
        if key in self._q:
            return int(self._q[key])
        q = self.assembly_q(ctx, kinds, fusion)
        best, best_val = 1, -1.0
        for r in range(1, m + 1):
            buffer = self.retry_buffer(ctx, r) ** (k + 2)
            if buffer <= best_val:
                break  # 緩衝透射只減不增，之後不可能更好 / the buffer only gets worse: no later r wins
            val = assembly_success(q, r) * buffer
            if val > best_val * (1 + 1e-12):
                best, best_val = r, val
        self._q[key] = best
        return best

    def delay_for(self, ctx: PathSearchContext, latency: float) -> tuple[float, float]:
        """所需延遲 → (延遲線長度 m, 透射) / needed delay → (line length, transmission)."""
        for d in ctx.inv.delay_lines:
            if d.delay_s + 1e-15 >= latency:
                return d.length_m, ctx.mods.delay_transmission(d.component)
        return math.inf, 0.0

    def evaluate(
        self,
        path: CandidatePath,
        op: OpParts,
        ctx: PathSearchContext,
        delay_transmission: Mapping[int, float] | None = None,
        uncertainty: bool = True,
    ) -> CostVector:
        """路徑的成本 / a path's cost.

        Args:
            delay_transmission: 排程後的實際值：節點 → 其光子經過的所有延遲線（feed-forward、等待 fusion
                夥伴、重試緩衝）的總透射；None 時用估計值（一個 feed-forward 跳躍與最壞的重試緩衝）/ the
                scheduled values: node → total transmission of every delay line its photons pass
                (feed-forward, waiting for a fusion partner, retry buffer); None estimates them (one
                feed-forward hop and the worst-case retry buffer).
            uncertainty: False 只算名義值（M 搜尋用，快很多）/ False gives the nominal values only (for the
                search over M, much cheaper).
        """
        cost = self._evaluate(path, op, ctx, delay_transmission)
        if not uncertainty:
            return cost
        # 每個不確定度來源 +1σ 重算，變化的平方和開根（§7.17）。解析層直接平移 L1 式子；T0 萃取層把同一
        # 來源的解析變化加在萃取值上（以敏感度線性傳遞，§7.17 規則 3）/ re-evaluate at +1σ of every
        # uncertainty source and take the root-sum-square of the changes. The analytic tier shifts its L1
        # formulas; the T0-extracted tier adds the same source's analytic change to the extracted values
        # (linear propagation through sensitivities, §7.17 rule 3)
        sources = self._uncertainty_sources(ctx, path, op)
        keys = ("infidelity", "photon_loss", "failure_prob", "total_failure")
        nominal = (cost.infidelity, cost.photon_loss, cost.failure_prob, cost.total_failure)
        acc = [0.0] * len(keys)
        try:
            for src in sorted(sources):
                self._shift = src
                c = self._evaluate(path, op, ctx, delay_transmission)
                shifted = (c.infidelity, c.photon_loss, c.failure_prob, c.total_failure)
                for i in range(len(keys)):
                    acc[i] += (shifted[i] - nominal[i]) ** 2
        finally:
            self._shift = None
        unc = {k: math.sqrt(v) for k, v in zip(keys, acc, strict=True)}
        return replace(cost, uncertainty=unc)

    def _uncertainty_sources(self, ctx: PathSearchContext, path: CandidatePath, op: OpParts) -> set[str]:
        a = self.analytic(ctx)
        ch = photonic_choice(path)
        qs = [a.fusion(ch.fusion)]
        qs += [a.preparation(kind) for _v, kind in op.rs]
        for v in op.nodes:
            node = ctx.pattern.nodes[v]
            mod = ch.ff_module if needs_feedforward(node) else ch.static_module
            qs.append(a.measurement(mod, node.angle))
        for v in op.outputs:
            qs.append(a.measurement(_output_module(ctx.pattern.nodes[v]), 0.0))
        if op.excess:
            qs.append(a.measurement("mx_static", 0.0))
        return {s for q in qs for s in q.deltas}

    def _evaluate(
        self,
        path: CandidatePath,
        op: OpParts,
        ctx: PathSearchContext,
        delay_transmission: Mapping[int, float] | None = None,
    ) -> CostVector:
        ch = photonic_choice(path)
        m = max(1, int(ctx.multiplexing))
        stages = math.ceil(math.log2(m)) if m > 1 else 0
        eta_sw = ctx.mods.switch_transmission() if stages else 1.0
        s_fail = s_loss = s_fid = 1.0
        p_s, _p_e, f_ok = self._fusion(ctx, ch.fusion)
        for v, kinds in _pieces_by_node(op.rs).items():
            for kind in kinds:
                _p_h, f, fid = self._prep(ctx, kind)
                s_loss *= 1.0 - f
                s_fid *= fid
            # 節點組裝（片段 + 合併）以重試多工（§10.5）；被合併光子的開關損耗在重試之內，其餘 k + 2 個
            # 存活光子的開關與緩衝損耗在外 / node assembly retried by multiplexing; the merged photons'
            # switch loss is inside the retry, the k + 2 surviving photons' switch and buffer loss outside
            k = len(kinds)
            r = self.node_retries(ctx, v, kinds, ch.fusion)
            s_fail *= assembly_success(self.assembly_q(ctx, kinds, ch.fusion), r)
            buffer = (
                delay_transmission.get(v, 1.0)
                if delay_transmission is not None
                else self.retry_buffer(ctx, r) ** (k + 2)
            )
            s_loss *= eta_sw ** (stages * (k + 2)) * buffer
        s_fail *= p_s ** len(op.edges)
        s_fid *= f_ok**op.n_fusions
        pe_x, _ = self._meas(ctx, "mx_static", 0.0)
        s_loss *= (1.0 - pe_x) ** op.excess
        latency = 0.0
        delay_m = 0.0
        no_line = False
        for v in op.nodes:
            node = ctx.pattern.nodes[v]
            ff = needs_feedforward(node)
            mod = ch.ff_module if ff else ch.static_module
            p_er, err = self._meas(ctx, mod, node.angle)
            s_loss *= 1.0 - p_er
            s_fid *= 1.0 - err
            if ff:
                actuator = "thermo" if mod == "mx_static" else "eo"
                lat = ctx.mods.ff_latency(ch.ff_route, actuator)
                latency = max(latency, lat)
                if delay_transmission is None:
                    length, eta = self.delay_for(ctx, lat)
                    no_line = no_line or not math.isfinite(length)
                    delay_m += length if math.isfinite(length) else 0.0
                    s_loss *= eta
        for v in op.outputs:
            p_er, err = self._meas(ctx, _output_module(ctx.pattern.nodes[v]), 0.0)
            s_loss *= 1.0 - p_er
            s_fid *= 1.0 - err
        boosted = ch.fusion == "II_boosted" and op.n_fusions > 0
        fprim = FUSION_PRIMITIVE[ch.fusion]
        gens = {f"generators.{k}": 0 for k in ("ghz3", "ghz3h")}
        for _v, kind in op.rs:
            gens[f"generators.{kind}"] += m
        n_meas = len(op.nodes) + len(op.outputs) + op.excess
        res = {
            "sources": 6 * m * len(op.rs) + PHOTONS[fprim] * op.n_fusions,
            "detectors": 6 * m * len(op.rs) + DETECTORS[fprim] * op.n_fusions + 2 * n_meas,
            "switches": len(op.rs) * (m - 1),
            "delay_length_m": math.ceil(delay_m),
            "ancilla_photons": PHOTONS[fprim] * op.n_fusions,
            f"fusion.{ch.fusion}": op.n_fusions,
            **{k: v for k, v in gens.items() if v},
        }
        if no_line:
            res["delay_infeasible"] = 1
        for v in op.nodes:
            mod = ch.ff_module if needs_feedforward(ctx.pattern.nodes[v]) else ch.static_module
            res[f"measurement.{mod}"] = res.get(f"measurement.{mod}", 0) + 1
        if op.excess:
            res["measurement.mx_static"] = res.get("measurement.mx_static", 0) + op.excess
        for v in op.outputs:
            key = f"measurement.{_output_module(ctx.pattern.nodes[v])}"
            res[key] = res.get(key, 0) + 1
        slot = 1.0 / float(ctx.device.device.f_rep_hz or 80e6)
        duration = (math.ceil(latency / slot) + 1) * slot if latency > 0 else slot
        log_s = math.log(s_fail) + math.log(s_loss) if s_fail > 0 and s_loss > 0 else -math.inf
        # 不確定度由 evaluate() 填入（§7.17）/ the uncertainty is filled in by evaluate() (§7.17)
        return CostVector.of(
            1.0 - s_fid, 1.0 - s_loss, 1.0 - s_fail, latency, duration, res, boosted, {}, log_s,
        )  # fmt: skip


class FBQCPathGenerator(PathGenerator):
    """光子 FBQC 裝置的候選路徑 / candidate paths on a photonic FBQC device."""

    def __init__(self, cost_model: CostModel, uncertainty: bool = True) -> None:
        self.cost_model = cost_model
        self.uncertainty = uncertainty

    def candidates(self, op: OpParts, ctx: PathSearchContext) -> Iterable[CandidatePath]:
        inv = ctx.inv
        fusions: list[FusionKind] = ["II"]
        if "II_boosted" in inv.fusion and op.n_fusions:
            fusions.append("II_boosted")
        # "auto" 以外的值依真假判斷：0、1、np.bool_ 也與 True／False 相等（D-08）/ any value but "auto" counts by
        # its truth: 0, 1 and np.bool_ also equal True / False (D-08)
        boost = ctx.options.fusion_boosting
        if not isinstance(boost, str):
            fusions = ["II_boosted"] if boost and "II_boosted" in fusions else ["II"]
        has_ff = any(needs_feedforward(ctx.pattern.nodes[v]) for v in op.nodes)
        has_static = any(not needs_feedforward(ctx.pattern.nodes[v]) for v in op.nodes)
        ff_opts: list[tuple[str, str]] = [("mx_eo", "fpga")]
        if has_ff:
            ff_opts = []
            if "mx_eo" in inv.measurement:
                ff_opts += [("mx_eo", r) for r in ("fpga", "host") if r in inv.feedforward]
            if "mx_static" in inv.measurement:
                ff_opts.append(("mx_static", "fpga"))
        st_opts = [m for m in ("mx_static", "mx_eo") if m in inv.measurement] if has_static else ["mx_static"]
        for fk, (fm, fr), sm in product(fusions, ff_opts, st_opts):
            ch = PathChoice(fk, fm, fr, sm)
            parts = [f"fusion_{fk}"] if op.n_fusions else []
            if has_ff:
                parts.append(f"ff_{fm}_{'thermo' if fm == 'mx_static' else fr}")
            if has_static:
                parts.append(f"meas_{sm}")
            pid = "+".join(parts) or "passive"
            prims = tuple(
                P1_PRIMITIVES[p]
                for p in sorted(
                    {GENERATOR_PRIMITIVE[k] for _v, k in op.rs}
                    | ({FUSION_PRIMITIVE[fk]} if op.n_fusions else set())
                )
            )
            comps = tuple(sorted({c for pr in prims for c in pr.components}))
            ff = tuple(f"{fm}:{'thermo' if fm == 'mx_static' else fr}" for _ in range(1) if has_ff)
            path = CandidatePath(pid, op.index, prims, comps, ff, ZERO_COST, ch)
            assert isinstance(self.cost_model, InstrumentCostModel)
            cost = self.cost_model.evaluate(path, op, ctx, uncertainty=self.uncertainty)
            yield replace(path, cost=cost)


# ------------------------------------------------------------------------------------- plan
@dataclass(frozen=True, slots=True)
class PhysicalPlan:
    """P4.5 的結果 / result of P4.5.

    Attributes:
        chosen: 每個邏輯操作選中的路徑（空操作無路徑）/ chosen path per logical op.
        rejected: (路徑, 理由) / (path, reason).
        alternatives: 每個操作所有可行的候選 / all feasible candidates per op.
    """

    chosen: tuple[CandidatePath, ...]
    rejected: tuple[tuple[CandidatePath, str], ...]
    program_cost: CostVector
    pareto_front: tuple[CostVector, ...]
    alternatives: Mapping[int, tuple[CandidatePath, ...]] = field(default_factory=dict)
    objective: str = "minimize_total_failure"

    def path_for(self, op_index: int) -> CandidatePath | None:
        return next((c for c in self.chosen if c.logical_op_index == op_index), None)

    def explain(self, op_index: int) -> str:
        """說明為何選擇該路徑 / why the chosen path won over the others."""
        ch = self.path_for(op_index)
        lines = []
        if ch is None:
            return (
                f"op {op_index}: 無物理實作（已在 P2 化簡中吸收）/ no physical realization (absorbed by P2)"
            )
        c = ch.cost
        lines.append(
            f"op {op_index}: chosen {ch.id} — total_failure={c.total_failure:.4g}, "
            f"loss={c.photon_loss:.3g}, fail={c.failure_prob:.3g}, infid={c.infidelity:.3g}, "
            f"latency={c.latency_s * 1e9:.1f} ns, ancilla={c.uses_ancilla}"
        )
        for alt in self.alternatives.get(op_index, ()):
            if alt.id == ch.id:
                continue
            d = alt.cost.total_failure - c.total_failure
            lines.append(f"  feasible {alt.id}: total_failure={alt.cost.total_failure:.4g} (Δ={d:+.3g})")
        for path, why in self.rejected:
            if path.logical_op_index == op_index:
                lines.append(f"  rejected {path.id}: {why}")
        return "\n".join(lines)

    def to_json(self) -> dict[str, Any]:
        return {
            "objective": self.objective,
            "chosen": [
                {"op": c.logical_op_index, "path": c.id, "cost": c.cost.as_dict()} for c in self.chosen
            ],
            "rejected": [{"op": p.logical_op_index, "path": p.id, "reason": r} for p, r in self.rejected],
            "program_cost": self.program_cost.as_dict(),
            "pareto_front": [c.as_dict() for c in self.pareto_front],
        }


def route_plan(
    route: str,
    cost: CostVector,
    objective: str = "minimize_total_failure",
    others: Sequence[tuple[str, CostVector]] = (),
    rejected: Sequence[tuple[str, str]] = (),
) -> PhysicalPlan:
    """整條路線（例如單 qubit 直接路徑）作為一個候選的 :class:`PhysicalPlan`；``others`` 是 P4.5 比較過的
    其他可行路線，``rejected`` 是不可行路線與理由（spec §10.6）。
    A :class:`PhysicalPlan` whose candidates are whole routes (e.g. the single-qubit direct path);
    ``others`` are the other feasible routes P4.5 compared and ``rejected`` the infeasible ones with
    their reasons (spec §10.6)."""
    chosen = CandidatePath(f"route:{route}", 0, (), (), (), cost)
    alts = (chosen, *(CandidatePath(f"route:{n}", 0, (), (), (), c) for n, c in others))
    return PhysicalPlan(
        chosen=(chosen,),
        rejected=tuple((CandidatePath(f"route:{n}", 0, (), (), (), ZERO_COST), why) for n, why in rejected),
        program_cost=cost,
        pareto_front=pareto_costs([a.cost for a in alts]),
        alternatives={0: alts},
        objective=objective,
    )


def _violations(c: CostVector, path: CandidatePath, opts: Any) -> list[str]:
    out = []
    if photonic_choice(path).ff_module == "mx_static" and path.feedforward:
        out.append("COMP-E021: feed-forward via a slow thermo-optic actuator")
    out += constraint_violations(c, opts)
    if c.resources.get("delay_infeasible"):
        out.append("COMP-E041: no delay line long enough for the feed-forward chain")
    return out


def pareto_costs(costs: Sequence[CostVector]) -> tuple[CostVector, ...]:
    def key(c: CostVector) -> tuple[float, float, float]:
        return (c.total_failure, c.latency_s, float(c.resource_total()))

    out: list[CostVector] = []
    for c in costs:
        kc = key(c)
        dominated = any(all(a <= b for a, b in zip(key(o), kc, strict=True)) and key(o) != kc for o in costs)
        if not dominated and all(key(o) != kc for o in out):
            out.append(c)
    return tuple(sorted(out, key=key))


class PathSelector:
    """束搜尋的受限最佳化（spec §10.6）/ constrained optimization by beam search."""

    def __init__(
        self, inventory: Mapping[str, Mapping[str, int]] | None = None, multiplexing: int = 1
    ) -> None:
        self.inventory = inventory or {}
        #: 目前的多工度 M（一個資源態位置同時用 M 個產生器）/ the current M (one resource-state site uses
        #: M generators at once)
        self.multiplexing = max(1, int(multiplexing))

    def _missing(self, res: Mapping[str, int]) -> str | None:
        """裝置連一個時槽的最低需求都沒有的模組：任何時槽內至少要用一個模組，產生器則是一個位置的 M 個。
        模組在時槽間重複使用，所以總量超過裝置數量不是理由；實際的每時槽用量由 P6 檢查。
        A module kind the device cannot offer even once: any use needs at least one module in some slot,
        and generators the M of one site. Modules are reused from slot to slot, so a total above the
        device's count is no reason to refuse; P6 checks the real use per slot."""
        for k, v in res.items():
            group, _, kind = k.partition(".")
            if v > 0 and kind and group in self.inventory:
                have = self.inventory[group].get(kind, 0)
                need = self.multiplexing if group == "generators" else 1
                if need > have:
                    return (
                        f"COMP-E030: device resources: {k} needs at least {need} per slot, device has {have}"
                    )
        return None

    def _crowded(self, res: Mapping[str, int]) -> bool:
        """操作的模組總量超過裝置數量（可能要跨多個時槽）/ the op's module total exceeds the device's
        count, so it may have to spread over several slots."""
        for k, v in res.items():
            group, _, kind = k.partition(".")
            if kind and group in self.inventory and v > self.inventory[group].get(kind, 0):
                return True
        return False

    def select(
        self,
        candidates_per_op: Sequence[Sequence[CandidatePath]],
        options: Any,
        check_success: bool = True,
    ) -> PhysicalPlan:
        """選擇路徑 / select paths.

        Raises:
            CompileError: COMP-E021（只剩熱光 feed-forward）、COMP-E030（裝置資源不足）、COMP-E041（截止時間）、
                COMP-E060（使用者限制下無可行解 / infeasible under user constraints）。
        """
        rejected: list[tuple[CandidatePath, str]] = []
        feasible: list[list[CandidatePath]] = []
        for cands in candidates_per_op:
            ok = []
            for c in cands:
                why = _violations(c.cost, c, options) + resource_violations(c.cost.resources, options)
                if (r := self._missing(c.cost.resources)) is not None:
                    why.append(r)
                if why:
                    rejected.append((c, "; ".join(why)))
                else:
                    ok.append(c)
            if cands and not ok:
                reasons = [r for p, r in rejected if p.logical_op_index == cands[0].logical_op_index]
                self._device_limit(cands[0].logical_op_index, reasons)
                self._infeasible(cands, reasons)
            roomy = [c for c in ok if not self._crowded(c.cost.resources)]
            if roomy and len(roomy) < len(ok):
                keep = {c.id for c in roomy}
                # 有不必跨時槽的路徑時優先 / prefer paths whose modules exist all at once, when there are any
                rejected += [
                    (c, "device resources: needs more modules than the device has at once")
                    for c in ok
                    if c.id not in keep
                ]
                ok = roomy
            feasible.append(
                sorted(ok, key=lambda c: _score(c.cost, options.optimization_objective, options.weights))
            )
        width = _BEAM.get(int(options.optimization_level), 4)
        # 目標成功率是硬限制，目標函數只在達得到它的計畫之間排序：剪掉「其餘操作都取最高成功率也達不到」的部分
        # 計畫 / the target success is a hard limit and the objective only ranks plans that reach it: drop
        # partial plans that miss it even with the most successful paths for the ops still to come
        target = options.min_success_probability if check_success else None
        need = -math.inf if target is None else math.log(target) - 1e-9
        rest = [0.0]
        for ok in reversed(feasible):
            rest.append(rest[-1] + max((c.cost.log_success for c in ok), default=0.0))
        rest.reverse()
        if target is not None and rest[0] < need:
            raise CompileError(
                "COMP-E060",
                f"預估 shot 成功率最高為 {math.exp(rest[0]):.4g} < min_success_probability {target:.4g}",
                f"predicted shot success is at most {math.exp(rest[0]):.4g} < min_success_probability {target:.4g}",
                "提高多工度、放寬限制或改用 multiplexing='auto'",
                "raise the multiplexing, relax the constraints or use multiplexing='auto'",
            )
        # max_resources 也是硬限制：剪掉「其餘操作都取最省的路徑也超過」的部分計畫，否則束中可能只剩最後才超過上限的
        # 計畫（V-05）/ max_resources is a hard limit too: drop partial plans that exceed it even with the
        # leanest paths for the ops still to come, or the beam may hold only plans that exceed it at the end
        limited = tuple((options.max_resources if options is not None else None) or {})
        lean: list[dict[str, int]] = [dict.fromkeys(limited, 0)]
        for ok in reversed(feasible):
            lean.append({
                r: n + min((c.cost.resources.get(r, 0) for c in ok), default=0) for r, n in lean[-1].items()
            })  # fmt: skip
        lean.reverse()
        beam: list[tuple[tuple[CandidatePath, ...], CostVector]] = [((), ZERO_COST)]
        for k, ok in enumerate(feasible):
            if not ok:
                continue
            nxt = []
            for chosen, cost in beam:
                for c in ok:
                    tot = combine_costs((cost, c.cost))
                    if tot.log_success + rest[k + 1] >= need and not resource_violations(
                        {r: tot.resources.get(r, 0) + n for r, n in lean[k + 1].items()}, options
                    ):
                        nxt.append(((*chosen, c), tot))
            if not nxt:
                raise CompileError(
                    "COMP-E060",
                    "共享資源（模組、延遲線）不足以容納所有操作的路徑",
                    "shared resources (modules, delay lines) cannot hold the paths of every op",
                    "降低多工度或 min_success_probability，或使用模組與延遲線較多的裝置",
                    "lower the multiplexing or min_success_probability, or use a device with more modules "
                    "and delay lines",
                )
            nxt.sort(key=lambda t: _score(t[1], options.optimization_objective, options.weights))
            beam = nxt[:width] if width > 1 else nxt[:1]
        chosen, cost = beam[0]
        front = pareto_costs([b[1] for b in beam])
        alts = {ok[0].logical_op_index: tuple(ok) for ok in feasible if ok}
        return PhysicalPlan(chosen, tuple(rejected), cost, front, alts, options.optimization_objective)

    @staticmethod
    def _device_limit(op_index: int, reasons: Sequence[str]) -> None:
        """每條候選都被裝置本身擋下時，拋出對應的具體錯誤碼 / when every candidate is blocked by the
        device itself (not by a user constraint), raise the specific code.

        Raises:
            CompileError: 全部只能熱光 feed-forward → COMP-E021；熱光以外的候選全都卡在截止時間 →
                COMP-E041；其餘為裝置資源不足 → COMP-E030 / all thermo-optic only → E021; every other
                candidate misses the deadline → E041; else device resources → E030.
        """
        codes = [{v.split(":", 1)[0] for v in r.split("; ") if v.startswith("COMP-E")} for r in reasons]
        if not reasons or not all(codes):
            return
        if all("COMP-E021" in c for c in codes):
            raise CompileError(
                "COMP-E021",
                f"操作 {op_index} 只能以熱光（慢速）致動器做 feed-forward",
                f"op {op_index} can only do feed-forward with a slow thermo-optic actuator",
                "裝置需要電光（mx_eo）量測模組",
                "the device needs electro-optic (mx_eo) measurement modules",
            )
        detail = "; ".join(sorted({v for r in reasons for v in r.split("; ") if v.startswith("COMP-E")}))
        if all("COMP-E041" in c for c in codes if "COMP-E021" not in c):
            raise CompileError(
                "COMP-E041",
                f"操作 {op_index} 的 feed-forward 截止時間無法滿足（{detail}）",
                f"the feed-forward deadline of op {op_index} cannot be met ({detail})",
                "使用較快的 feed-forward 路徑（FPGA）或較長的延遲線",
                "use a faster feed-forward route (FPGA) or longer delay lines",
            )
        raise CompileError(
            "COMP-E030",
            f"操作 {op_index} 的裝置資源不足（{detail}）",
            f"insufficient device resources for op {op_index} ({detail})",
            "降低多工度或使用資源較多的裝置",
            "lower the multiplexing or use a device with more resources",
        )

    @staticmethod
    def _infeasible(cands: Sequence[CandidatePath], reasons: Sequence[str]) -> None:
        nearest = min(cands, key=lambda c: c.cost.total_failure)
        why = next(r for p, r in zip(cands, reasons, strict=False) if p is nearest) if reasons else ""
        raise CompileError(
            "COMP-E060",
            f"操作 {nearest.logical_op_index} 在成本模型限制下沒有可行路徑；最接近的是 {nearest.id}（{why}）",
            f"op {nearest.logical_op_index} has no feasible path under the cost-model constraints; nearest is "
            f"{nearest.id} ({why})",
            "放寬 max_photon_loss / max_latency / min_fidelity，或允許 ancilla",
            "relax max_photon_loss / max_latency / min_fidelity, or allow ancillas",
        )

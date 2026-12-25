"""MBQC/FBQC 編譯管線（spec §10.1，CP8）/ the MBQC/FBQC compile pipeline (spec §10.1, CP8).

P1 frontend → P2 :func:`~qcsope.compiler.native.decompose` → P3
:func:`~qcsope.compiler.pattern.build_pattern`（gflow 檢查）→ P4.5 路徑搜尋與多工求解 → P4
:func:`~qcsope.compiler.fusion.build_fusion_network`（資源檢查 COMP-E030）→ P5 控制合成（模組
instrument 內）→ P6 :func:`~qcsope.compiler.schedule.schedule_network` → Physical IR。

所有中間表示都保留在 :class:`MBQCProgram` 中供檢視 / every intermediate representation is kept.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from qcsope.compiler.compile import COMPILER_VERSION, CompileOptions
from qcsope.compiler.control import ControlProgram, synthesize_controls
from qcsope.compiler.fusion import (
    FusionNetwork,
    MeasurementSlot,
    build_fusion_network,
    orient_edges,
)
from qcsope.compiler.modules import FBQCInventory, ModuleInstruments
from qcsope.compiler.native import NativeLogicalIR, decompose
from qcsope.compiler.paths import constraint_violations, resource_violations
from qcsope.compiler.pattern import MeasurementPattern, build_pattern, needs_feedforward, pattern_has_gflow
from qcsope.compiler.pir import (
    ASSEMBLY_HERALD,
    Instruction,
    LogicalBit,
    PhysicalIR,
    StaticSetting,
    split_slot,
)
from qcsope.compiler.plan import (
    CandidatePath,
    CostVector,
    FBQCPathGenerator,
    InstrumentCostModel,
    OpParts,
    PathSearchContext,
    PathSelector,
    PhysicalPlan,
    combine_costs,
    op_parts,
    photonic_choice,
)
from qcsope.compiler.schedule import Schedule, assembly_retries, schedule_network
from qcsope.errors import CompileError
from qcsope.frontend import LogicalIR, QuantumCircuit, prepare_circuit
from qcsope.hardware import RealizedDevice
from qcsope.provenance.trace import ProvenanceTrace

__all__ = ["MBQCProgram", "compile_mbqc", "solve_multiplexing"]


@dataclass(frozen=True, slots=True)
class MBQCProgram:
    """MBQC/FBQC 編譯結果 / an MBQC/FBQC compilation."""

    logical_ir: LogicalIR
    native: NativeLogicalIR
    pattern: MeasurementPattern
    plan: PhysicalPlan
    network: FusionNetwork
    schedule: Schedule
    physical_ir: PhysicalIR
    options: CompileOptions
    multiplexing: int
    diagnostics: tuple[str, ...] = field(default_factory=tuple)
    #: 編譯時使用的控制系統模型（:meth:`trace` 用）/ the control model the program was compiled
    #: against (used by :meth:`trace`).
    model: RealizedDevice | None = field(default=None, repr=False, compare=False)
    #: P5 的控制合成結果（spec §10.7）/ P5 control synthesis (spec §10.7).
    control_program: ControlProgram | None = None

    def trace(self, op_index: int) -> ProvenanceTrace:
        """第 ``op_index`` 個邏輯操作的 provenance trace（spec §9.5；參數取自編譯模型）。
        Provenance trace of logical op ``op_index`` (parameters from the compile model).

        Raises:
            LookupError: 沒有該操作或程式沒有編譯模型 / no such op, or no compile model.
        """
        from qcsope.compiler.provenance import program_trace

        if self.model is None:
            raise LookupError("program has no compile model / 程式沒有編譯模型")
        return program_trace(self, self.model, op_index)

    @property
    def predicted_shot_success(self) -> float:
        return self.network.predicted_shot_success

    @property
    def cost(self) -> Any:
        return self.plan.program_cost

    def summary(self) -> dict[str, Any]:
        return {
            "circuit": self.logical_ir.name,
            "native_ops": len(self.native.ops),
            "pattern_nodes": len(self.pattern.nodes),
            "pattern_edges": len(self.pattern.edges),
            "multiplexing": self.multiplexing,
            "latency_s": self.schedule.latency_s,
            "delay_lines": dict(self.schedule.lines_used),
            **self.network.summary(),
            "program_cost": self.plan.program_cost.as_dict(),
            "control_max_residual": self.control_program.max_residual if self.control_program else None,
        }


@dataclass(frozen=True, slots=True)
class _Solution:
    """某個多工度 M 的 P4–P6 結果 / the P4–P6 result at one multiplexing M.

    Attributes:
        plan: 以排程的實際延遲重算成本後的計畫 / the plan with its costs at the scheduled delays.
        problems: 排程後違反的硬限制（空 = 可接受）/ hard constraints the scheduled program violates (empty:
            acceptable).
        only_success: 唯一違反的是目標成功率 / the target success is the only violation.
    """

    plan: PhysicalPlan
    network: FusionNetwork
    schedule: Schedule
    problems: tuple[str, ...]
    only_success: bool

    @property
    def success(self) -> float:
        return self.plan.program_cost.success_probability

    def error(self) -> CompileError:
        why = "; ".join(self.problems)
        return CompileError(
            "COMP-E060",
            f"排程後不滿足限制（{why}）",
            f"after scheduling the program violates the constraints ({why})",
            "放寬限制、改變多工度或改用 multiplexing='auto'",
            "relax the constraints, change the multiplexing or use multiplexing='auto'",
        )


#: 一個 M 最多重選幾次計畫 / how often the plan of one M is selected anew
_MAX_REPLANS = 6


def _with_transmission(c: CandidatePath, factor: float) -> CandidatePath:
    """光子透射乘上 ``factor`` 的候選 / the candidate with its photon transmission scaled by ``factor``."""
    if factor == 1.0:
        return c
    k = c.cost
    return replace(c, cost=CostVector.of(
        k.infidelity, 1.0 - (1.0 - k.photon_loss) * factor, k.failure_prob, k.latency_s, k.duration_s,
        k.resources, k.uses_ancilla, k.uncertainty, k.log_success + math.log(factor),
    ))  # fmt: skip


def _relaxed(c: CandidatePath, least: CandidatePath) -> CandidatePath:
    """成功率取 ``c``、資源與光子損耗取兩者中較少的（:meth:`_Planner.solve` 的寬鬆問題）/ the success of ``c``
    with the fewer resources and the lower photon loss of the two (the relaxation of :meth:`_Planner.solve`)."""
    loss = min(c.cost.photon_loss, least.cost.photon_loss)
    return replace(c, cost=replace(c.cost, photon_loss=loss, resources=least.cost.resources))


class _Planner:
    """在給定的多工度 M 下選路徑、建網路並排程（P4.5、P4、P6）/ select the paths, build the network and
    schedule it (P4.5, P4, P6) at a given multiplexing M."""

    def __init__(
        self,
        ctx: PathSearchContext,
        parts: list[OpParts],
        model: InstrumentCostModel,
        target: float | None,
    ) -> None:
        opts = ctx.options
        self.ctx, self.parts, self.model = ctx, parts, model
        self.opts = replace(opts, min_success_probability=target)
        #: 只求最高成功率 / the highest success only
        self.most = replace(
            opts,
            min_success_probability=None,
            optimization_objective="weighted",
            weights={"log_success": -1.0},
        )
        self.slot_s = 1.0 / float(ctx.device.device.f_rep_hz or 80e6)
        self.by_op = {op.index: op for op in parts}
        self.node_op: dict[int, int] = {}
        for op in parts:
            for v in (*op.nodes, *op.outputs):
                self.node_op[v] = op.index
            for v, _k in op.rs:
                self.node_op.setdefault(v, op.index)
        self.pieces: dict[int, list[str]] = {}
        for op in parts:
            for v, kind in op.rs:
                self.pieces.setdefault(v, []).append(kind)
        self._byproducts: Mapping[int, tuple[int, tuple[str, ...]]] | None = None

    def solve(self, m: int, *, uncertainty: bool = True, least: int | None = None) -> _Solution:
        """M 下的最佳計畫。先以估計的延遲損耗選路徑並排程，再檢查所有硬限制；不滿足時把每個操作的實際延遲
        透射帶回估計、重新選擇，直到滿足或選不出新的計畫（此時回傳最接近的，``problems`` 非空）。
        The best plan at M. Paths are selected with estimated delay losses and scheduled, then every hard
        constraint is checked; if one fails, the scheduled delay transmission of each op goes back into
        the estimates and the paths are selected anew, until the constraints hold or no new plan comes
        out (the nearest one is returned, with ``problems``).

        Args:
            least: 給定時求解 ``least`` … ``m``（同一個開關級數）的寬鬆問題，不是可執行的程式：預告機率取 ``m``
                的，模組需求取 ``least`` 的，重試時槽取兩者中較少的（重試次數隨 M 先升後降），路徑取成功率最高的。
                其中任何 M 都不會比它好，所以它達不到目標時這些 M 也都達不到 / when given, solve the
                relaxation of ``least`` … ``m`` (one number of switch stages), which is no program to run:
                heralds as at ``m``, modules as at ``least``, the retry slots of whichever needs fewer (the
                retries first rise with M, then fall) and the most successful paths. No M among them does
                better, so when it misses the target they all do.

        Raises:
            CompileError: 沒有任何計畫可選或可排程 / no plan can be selected or scheduled.
        """
        ctx = replace(self.ctx, multiplexing=m)
        opts, low = self.opts, ctx
        if least is not None:
            low = replace(self.ctx, multiplexing=least)
            opts = replace(self.most, min_success_probability=opts.min_success_probability)
        gen = FBQCPathGenerator(self.model, uncertainty)
        cands = [list(gen.candidates(op, ctx)) for op in self.parts if not op.empty]
        if low is not ctx:
            fewest = [list(gen.candidates(op, low)) for op in self.parts if not op.empty]
            cands = [
                [_relaxed(c, d) for c, d in zip(cs, ds, strict=True)]
                for cs, ds in zip(cands, fewest, strict=True)
            ]
        raw = {(c.logical_op_index, c.id): c.cost for cs in cands for c in cs}
        selector = PathSelector(ctx.inv.counts(), low.multiplexing)
        factor: dict[int, float] = {}
        tried: set[tuple[str, ...]] = set()
        best: _Solution | None = None
        for _ in range(_MAX_REPLANS):
            seen = [[_with_transmission(c, factor.get(c.logical_op_index, 1.0)) for c in cs] for cs in cands]
            try:
                try:
                    plan = selector.select(seen, opts)
                except CompileError:
                    # 估計值達不到目標：排程的延遲可能較短，試成功率最高的計畫；其他原因在此再次拋出 / the
                    # estimate misses the target: the scheduled delays may be shorter, so try the most
                    # successful plan; any other reason is raised again here
                    plan = selector.select(seen, self.most, check_success=False)
                key = tuple(p.id for p in plan.chosen)
                if key in tried:
                    break
                tried.add(key)
                sol = self._schedule(
                    replace(plan, objective=self.opts.optimization_objective), ctx, low, uncertainty
                )
            except CompileError:
                if best is None:
                    raise
                break
            if not sol.problems:
                return sol
            if best is None or (sol.only_success, sol.success) > (best.only_success, best.success):
                best = sol
            for p in sol.plan.chosen:
                before = raw[(p.logical_op_index, p.id)].log_success
                if math.isfinite(before) and math.isfinite(p.cost.log_success):
                    factor[p.logical_op_index] = math.exp(p.cost.log_success - before)
        assert best is not None
        return best

    def _schedule(
        self, plan: PhysicalPlan, ctx: PathSearchContext, low: PathSearchContext, uncertainty: bool
    ) -> _Solution:
        """P4 與 P6，並以排程的實際延遲重算成本；``low`` 只在寬鬆問題中與 ``ctx`` 不同（見 :meth:`solve`）/ P4
        and P6, with the costs at the scheduled delays; ``low`` differs from ``ctx`` in a relaxation only
        (see :meth:`solve`)."""
        pattern, node_op, model = ctx.pattern, self.node_op, self.model
        choice = {p.logical_op_index: photonic_choice(p) for p in plan.chosen}
        # -- P4 ----------------------------------------------------------------------------------
        fusion_kind = {
            e: choice[pattern.edge_source.get(e, -1)].fusion
            for e in pattern.edges
            if pattern.edge_source.get(e, -1) in choice
        }
        node_module: dict[int, Any] = {}
        for v, n in pattern.nodes.items():
            ch = choice.get(node_op.get(v, -1))
            if ch is not None and not n.is_output:
                node_module[v] = ch.ff_module if needs_feedforward(n) else ch.static_module
        merge = {v: choice[node_op[v]].fusion for v in pattern.nodes if node_op.get(v) in choice}
        # 節點組裝的重試次數（與成本模型相同的選擇，§10.5）/ node-assembly retries (the cost model's choice)
        retries = {
            v: min(model.node_retries(c, v, kinds, merge.get(v, "II")) for c in (ctx, low))
            for v, kinds in self.pieces.items()
            if len(kinds) > 1
        }
        net = build_fusion_network(
            pattern, multiplexing=low.multiplexing, fusion_kind=fusion_kind, merge_kind="II",
            node_module=node_module, node_merge_kind=merge, retries=retries, byproducts=self._byproducts,
        )  # fmt: skip
        self._byproducts = net.byproducts
        # -- P6 ----------------------------------------------------------------------------------
        # 模組在時槽間重複使用：資源檢查在排程後依每個時槽的同時使用數進行（COMP-E030）/ modules are reused
        # from slot to slot: resources are checked per slot after scheduling (COMP-E030)
        route_of = {
            ms.id: choice[node_op[ms.node]].ff_route
            for ms in net.measurements
            if ms.feedforward and ms.node is not None and node_op.get(ms.node) in choice
        }
        sched = schedule_network(net, ctx.inv, ctx.mods, route_of, self.slot_s)
        # -- 以排程的實際延遲重算成本 / recompute costs with the scheduled delays ----------------------
        delays = _node_delays(net, sched, ctx.mods)
        final = tuple(
            replace(p, cost=model.evaluate(p, self.by_op[p.logical_op_index], ctx, delays, uncertainty))
            for p in plan.chosen
        )
        if low is not ctx:
            final = tuple(
                _relaxed(
                    p, replace(p, cost=model.evaluate(p, self.by_op[p.logical_op_index], low, delays, False))
                )
                for p in final
            )
        cost = combine_costs(c.cost for c in final)
        res = {
            **cost.resources,
            "delay_length_m": math.ceil(sched.delay_length_m),
            "delay_lines": sched.n_delay_lines,
            # 每個時槽的同時使用峰值（實際需要的硬體數）/ per-slot peaks (the hardware actually needed)
            **{f"peak.{k}": v for k, v in sched.peak_modules.items()},
        }
        cost = replace(
            cost, latency_s=max(cost.latency_s, sched.latency_s), duration_s=sched.duration_s, resources=res
        )
        # 延遲損耗、延遲線與每時槽峰值排程後才知道，所以對最終成本檢查所有硬限制 / delay losses, delay lines and
        # per-slot peaks are known only now, so every hard constraint is checked on the final costs
        opts = self.opts
        problems = [
            f"op {p.logical_op_index}: {why}" for p in final for why in constraint_violations(p.cost, opts)
        ]
        if opts.max_latency is not None and sched.latency_s > opts.max_latency:
            problems.append(
                f"max_latency: feed-forward chain {sched.latency_s * 1e9:.1f} ns > {opts.max_latency * 1e9:.1f} ns"
            )
        problems += resource_violations(cost.resources, opts)
        target = opts.min_success_probability
        missed = target is not None and cost.success_probability < target * (1 - 1e-9)
        only_success = missed and not problems
        if missed:
            problems.append(f"min_success_probability: {cost.success_probability:.4g} < {target:.4g}")
        return _Solution(
            replace(plan, chosen=final, program_cost=cost),
            net.with_prediction(cost.success_probability),
            sched,
            tuple(problems),
            only_success,
        )


def _node_delays(net: FusionNetwork, sched: Schedule, mods: ModuleInstruments) -> dict[int, float]:
    """節點 → 其光子經過的所有延遲線（feed-forward、等待 fusion 夥伴、重試緩衝）的總透射 / node → total
    transmission of every delay line its photons pass (feed-forward, waiting for a fusion partner, retry
    buffer)."""
    node_of = {q: r.node for r in net.resource_states for q in r.qubits}
    tries = assembly_retries(net)
    pieces = Counter(r.node for r in net.resource_states)
    out = dict.fromkeys(node_of.values(), 1.0)
    for i, t in sched.delay_transmission.items():
        out[node_of[net.measurements[i].qubit]] *= t
    for q, t in sched.wait_transmission.items():
        out[node_of[q]] *= t
    for v, line in sched.buffer_line.items():
        # k 個片段經 k − 1 次合併剩下 k + 2 個光子 / k pieces keep k + 2 photons after k − 1 merges
        out[v] *= mods.buffer_transmission((tries[v] - 1) * sched.slot_s, line) ** (pieces[v] + 2)
    return out


def solve_multiplexing(planner: _Planner) -> int:
    """最小的 M，使該 M 下排程後的預估 shot 成功率 ≥ 目標（spec §10.5）/ the smallest M whose *scheduled*
    shot success reaches the target (spec §10.5).

    每個 M 都重新選路徑並排程：最佳路徑與延遲損耗都隨 M 改變（例如 M 夠大時 boosted fusion 才划算）。在同一個
    開關級數（2^{k−1} < M ≤ 2^k）內，只要硬體不必排隊，成功率隨 M 不減：預告機率上升、重試的組裝更容易成功，而光子
    的可用時間（因此 feed-forward 與等待的延遲）不隨重試次數改變。所以逐級檢查該級最大的 M，達到目標後在該級內二分。
    硬體不足或使用者限制資源、光子損耗時沒有這種單調性，可行的 M 甚至可以只在一級的中間（V-01）：M 越大同時需要的模組
    越多，M 越小重試占用的時槽越多。這時改以寬鬆問題（:meth:`_Planner.solve` 的 ``least``）判斷一段 M 是否可能達到目標，可能時才分成兩半。
    Paths are selected and scheduled anew at every M, because the best paths and the delay losses change
    with it (boosted fusion only pays off once M is large, say). Within one number of switch stages
    (2^{k−1} < M ≤ 2^k), and as long as nothing queues for hardware, the success never falls with M: the
    herald probability rises, the retried assemblies succeed more often, and when the photons are available
    (hence every feed-forward and waiting delay) does not depend on the retries. So test the largest M of
    each stage count and, once one reaches the target, bisect within it.
    With too little hardware, or user limits on resources or photon loss, nothing is monotonic, and the
    feasible M may even lie strictly inside a stage count (V-01): a larger M needs more modules at once, a
    smaller one retries for more slots. A range of M is then judged by its relaxation (``least`` of
    :meth:`_Planner.solve`) and halved only if that reaches the target.

    Raises:
        CompileError: COMP-E030，裝置的產生器不足以達到目標 / not enough generators; 找不到任何可行的 M
            時為 M = 1 的錯誤，被使用者限制擋下時為 COMP-E060 / the error at M = 1 when no feasible M turns up,
            COMP-E060 when a user constraint stops the search.
    """
    inv = planner.ctx.inv
    target = planner.opts.min_success_probability
    assert target is not None
    kinds = {kind for op in planner.parts for _v, kind in op.rs}
    # 一個位置同時用 M 個產生器，所以 M 不能超過裝置數量；更緊的每時槽限制由 P6 檢查 / one site uses M
    # generators at once, so M cannot exceed the device's count; P6 checks the tighter per-slot limit
    m_max = max(1, min((inv.generators[k][1] for k in kinds if k in inv.generators), default=1))
    errors: dict[int, CompileError] = {}
    seen: dict[int, float] = {}
    #: 使用者限制的量隨 M 變化時，可能只在某些 M 排除較好的路徑 / user limits on quantities that vary with M may rule
    #: the better paths out at some M only
    limited = bool(planner.opts.max_resources) or planner.opts.max_photon_loss is not None
    #: 成功率不是較小 M 之上限的那些 M / the M whose success is no upper bound for the smaller M
    uncertain: set[int] = set()
    #: 寬鬆問題的最高成功率 / the highest success of a relaxation
    bound = -1.0

    def reached(m: int) -> bool:
        if m not in seen:
            try:
                sol = planner.solve(m, uncertainty=False)
                if sol.problems and not sol.only_success:
                    raise sol.error()
                seen[m] = sol.success
                if sol.schedule.crowded or limited:
                    uncertain.add(m)
            except CompileError as e:
                errors[m], seen[m] = e, -1.0
        return seen[m] >= target * (1 - 1e-9)

    def possible(lo: int, hi: int) -> bool:
        """(lo, hi]（同一個開關級數）中是否可能有 M 達到目標 / whether some M in (lo, hi], all of one stage
        count, may reach the target."""
        nonlocal bound
        if reached(hi) or hi - lo == 1:
            return reached(hi)
        if hi not in errors and hi not in uncertain:
            return False
        try:
            sol = planner.solve(hi, uncertainty=False, least=lo + 1)
        except CompileError:
            return False
        if sol.only_success:
            bound = max(bound, sol.success)
        return not sol.problems

    def search(lo: int, hi: int) -> int | None:
        """(lo, hi] 中達到目標的最小 M / the smallest M in (lo, hi] that reaches the target."""
        if not possible(lo, hi):
            return None
        if hi - lo == 1:
            return hi
        mid = (lo + hi) // 2
        return search(lo, mid) or search(mid, hi)

    lo = 0
    while lo < m_max:
        hi = min(max(2 * lo, 1), m_max)
        found = search(lo, hi)
        if found is not None:
            return found
        lo = hi
    best = max(seen, key=lambda m: (seen[m], -m))
    if max(seen[best], bound) < 0.0:
        raise errors[1]
    user = next((e for _m, e in sorted(errors.items()) if e.code == "COMP-E060"), None)
    if user is not None:
        raise user
    zh, en = (
        f"最佳 M = {best}，預估成功率 {seen[best]:.3g}",
        f"best M = {best}, predicted success {seen[best]:.3g}",
    )
    if bound > seen[best] * (1 + 1e-9):  # 沒有逐一嘗試每個 M / not every M was tried
        zh, en = f"任何 M 的預估成功率都不超過 {bound:.3g}", f"no M is predicted to exceed {bound:.3g}"
        if seen[best] >= 0.0:
            zh += f"；試過的最佳 M = {best}：{seen[best]:.3g}"
            en += f"; best M tried = {best}: {seen[best]:.3g}"
    raise CompileError(
        "COMP-E030",
        f"多工度無法達到目標成功率 {target:.3g}：裝置最多允許 M = {m_max}（{zh}）",
        f"multiplexing cannot reach the target success {target:.3g}: the device allows at most M = {m_max} "
        f"({en})",
        "降低 min_success_probability、使用 boosted fusion，或增加產生器",
        "lower min_success_probability, use boosted fusion, or add generators",
    )


def _assign_copies(net: FusionNetwork) -> dict[int, int]:
    """時間多工的模組副本：同種模組依量測 id 輪流指派 / round-robin module copies per kind."""
    counter: dict[tuple[str, bool], int] = {}
    out = {}
    for m in net.measurements:
        k = (m.module, m.role == "excess")
        out[m.id] = counter.get(k, 0)
        counter[k] = out[m.id] + 1
    return out


def compile_mbqc(
    circuit: QuantumCircuit | LogicalIR,
    device: RealizedDevice,
    options: CompileOptions | None = None,
) -> MBQCProgram:
    """以 FBQC 路線編譯 / compile via the FBQC route.

    Raises:
        CompileError: COMP-E001、E020、E021、E030、E040、E041、E050、E060。
    """
    opts = options or CompileOptions()
    ir = prepare_circuit(circuit)
    known = device.known()
    native, pattern = _native_pattern(ir, opts)
    if not pattern_has_gflow(pattern):  # pragma: no cover — P3 只產生有 flow 的圖樣 / P3 always has flow
        raise CompileError(
            "COMP-E020",
            "圖樣沒有 gflow",
            "the pattern has no gflow",
            "改用 qcsope 由電路產生的圖樣；自訂圖樣要讓每個量測都有修正集合（generalized flow）",
            "use the pattern qcsope makes from the circuit; in a pattern of your own every measurement "
            "needs a correction set (generalized flow)",
        )
    mods = ModuleInstruments(known)
    inv: FBQCInventory = mods.inv
    owner = orient_edges(pattern)
    parts = op_parts(pattern, owner)
    auto = opts.multiplexing == "auto"
    target = opts.min_success_probability
    if auto and target is None:
        target = 0.5  # spec §10.5
    m = 1 if auto else int(opts.multiplexing)
    ctx = PathSearchContext(known, opts, pattern, mods, inv, m)
    planner = _Planner(ctx, parts, InstrumentCostModel(opts.cost_model_tier), target)
    if auto:
        m = solve_multiplexing(planner)
    sol = planner.solve(m)
    if sol.problems:
        raise sol.error()
    plan, net, sched = sol.plan, sol.network, sol.schedule
    cost = plan.program_cost
    # -- P5 --------------------------------------------------------------------------------------
    copies = _assign_copies(net)
    control = synthesize_controls(net, mods, copies)
    pir = _pir(
        known, ir, net, sched, mods, copies, m, cost.success_probability, control, opts.detection_window_s
    )
    return MBQCProgram(
        ir,
        native,
        pattern,
        plan,
        net,
        sched,
        pir,
        opts,
        m,
        ("route: fbqc (MBQC pattern on fusion-based modules)",),
        device,
        control,
    )


def _native_pattern(ir: LogicalIR, opts: CompileOptions) -> tuple[NativeLogicalIR, MeasurementPattern]:
    """P2–P3，並選擇節點度上限 / P2–P3 with the node-degree cap.

    ``"auto"``：從 4 往下試，直到（預設 kind 的）fusion 網路串流寬度 ≤ ``max_stream_width``；寬度只
    取決於圖樣的結構，與 fusion kind 及 M 無關。都不行時用最小的上限，留給模擬器回報 SIM-E003。
    ``"auto"`` tries 4, 3, 2, 1 until the stream width of the (default-kind) fusion network fits; the
    width depends only on the pattern's structure, not on fusion kinds or M. If none fits the smallest
    cap is used and the simulator reports SIM-E003.
    """
    cap = opts.max_node_degree
    if cap != "auto":
        native = decompose(ir, max_node_degree=cap)
        return native, build_pattern(native)
    for c in (4, 3, 2, 1):
        native = decompose(ir, max_node_degree=c)
        pattern = build_pattern(native)
        if c == 1 or build_fusion_network(pattern).stream_width <= opts.max_stream_width:
            return native, pattern
    raise AssertionError("unreachable")  # pragma: no cover


def _copy_detectors(prefix: str, copy: int, n_prototypes: int, excess: bool) -> list[str]:
    """量測的探測器通道（時間標記器的通道名稱）：原型副本用裝置 id；時間多工的副本加 ``@copy``，多餘光子
    的量測（副本另外編號）加 ``@xcopy``，使每個量測的通道與時間唯一。
    A measurement's detector channels (the time tagger's channel names): prototype copies use the
    device ids; time-multiplexed replicas get ``@copy`` and excess-photon measurements (numbered
    separately) ``@xcopy``, so every measurement's channel and time are unique."""
    replica = f"@{copy}" if copy >= max(n_prototypes, 1) else ""
    tag = f"@x{copy}" if excess else replica
    return [f"{prefix}_d0{tag}", f"{prefix}_d1{tag}"]


def _pir(
    known: RealizedDevice,
    ir: LogicalIR,
    net: FusionNetwork,
    sched: Schedule,
    mods: ModuleInstruments,
    copies: Mapping[int, int],
    m: int,
    success: float,
    control: ControlProgram,
    window_s: float,
) -> PhysicalIR:
    """最小的 FBQC Physical IR：模組原型的靜態設定、觸發、偵測視窗、EO 設定與 feed-forward 規則。
    Minimal FBQC Physical IR: prototype static settings, triggers, windows, EO settings and FF rules.
    時間多工的模組副本以原型 id 表示，個別量測角度記錄於 metadata / time-multiplexed copies are
    referred to by prototype id; per-measurement angles are in the metadata."""
    slot = sched.slot_s
    settings: dict[tuple[str, str], float] = {}
    # 每個有資源態產生的時槽都觸發光源；組裝重試的片段最多再晚 R − 1 個時槽 / the sources fire in every slot
    # in which a resource state is generated; pieces of a retried assembly up to R − 1 slots later
    tries = assembly_retries(net)
    fired = {
        round(sched.birth_s.get(r.id, 0.0) / slot) + j
        for r in net.resource_states
        for j in range(tries.get(r.node, 1))
    }
    instr: list[Instruction] = [
        Instruction(k, 0.0, "trigger_source", s) for k in sorted(fired) for s in mods.photon_sources()
    ]
    meas_meta = []
    rule_of = {r.measurement: r for r in sched.ff_rules}

    entry_of = {e.measurement: e for e in control.entries}

    def add_mzi(ms: MeasurementSlot) -> str:
        prefix = mods.module_prefix(ms.module, copies[ms.id])
        entry = entry_of.get(ms.id)
        if entry is not None:
            # P5 的控制量：MZI 固定在 X 基底（靜態設定）；逐次量測的相位在 metadata / P5 controls: the
            # MZI is fixed to the X basis (static); per-measurement phases are in the metadata
            for k, v in entry.controls:
                c, f = k.split(".", 1)
                if c.endswith("_mzi"):
                    settings[(c, f)] = v
        return prefix

    for ms in net.measurements:
        prefix = add_mzi(ms)
        t = sched.time_s.get(ms.id, 0.0)
        k, offset = split_slot(t, slot)
        for d in (f"{prefix}_d0", f"{prefix}_d1"):
            instr.append(Instruction(k, offset, "detect_window", d, None, None, window_s))
        r = rule_of.get(ms.id)
        if r is not None:
            k, offset = split_slot(max(t - 1e-9, 0.0), slot)
            instr.append(
                Instruction(k, offset, "set_eo_phase", f"{prefix}_pm", None, "rad", None, f"ff.{r.id}")
            )
        meas_meta.append(
            {"id": ms.id, "signal": ms.signal, "module": ms.module, "copy": copies[ms.id], "angle": ms.angle,
             "basis": ms.basis, "delay_line": sched.delay_line.get(ms.id),
             # 內部位元（其 clbit 之後被改寫）不是輸出，只供 feed-forward 的古典項引用 / an internal bit
             # (its clbit is overwritten later) is no output; only feed-forward classical terms read it
             **({"clbit": ms.clbit} if ms.clbit is None or ms.clbit < ir.n_clbits
                else {"clbit": None, "internal_bit": ms.clbit}),
             "x_signals": list(ms.x_signals), "z_signals": list(ms.z_signals), "z_const": ms.z_const,
             "detectors": _copy_detectors(
                prefix, copies[ms.id], mods.n_prototypes(ms.module), ms.role == "excess"
             ),
             "t_s": t, "window_s": window_s}
        )  # fmt: skip
    lbits = []
    for ms in net.measurements:
        if ms.role == "output" and ms.clbit is not None and ms.clbit < ir.n_clbits:
            prefix = mods.module_prefix(ms.module, copies[ms.id])
            # 邏輯位元 = 原始位元 ⊕ X frame（spec §11、§13.2）/ logical bit = raw ⊕ X frame
            frame = (("x", tuple(ms.x_signals)), ("z", tuple(ms.z_signals)))
            lbits.append(LogicalBit(ms.clbit, "dual_rail", (f"{prefix}_d0", f"{prefix}_d1"), frame))
    raw_dev = known.device.raw.get("device") or {}
    return PhysicalIR(
        device_hash=known.device.hash(),
        clock_source=str((known.device.raw.get("timing") or {}).get("clock_source", "pump_laser")),
        slot_s=slot,
        static_settings=tuple(StaticSetting(c, f, v, "W") for (c, f), v in sorted(settings.items())),
        instructions=tuple(instr),
        logical_bits=tuple(sorted(lbits, key=lambda b: b.clbit)),
        heralds=(ASSEMBLY_HERALD,),
        metadata={
            "compiler_version": COMPILER_VERSION,
            "route": "fbqc",
            "encoding": "dual_rail",
            "platform": str(raw_dev.get("platform", "")),
            "circuit": ir.name,
            "multiplexing": m,
            "resource_states": len(net.resource_states),
            "fusions": len(net.fusions),
            "predicted_shot_success": success,
            "measurements": json.dumps(meas_meta, sort_keys=True),
        },
        feedforward=tuple(r.to_json() for r in sched.ff_rules),
    )

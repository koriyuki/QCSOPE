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
from collections.abc import Callable, Mapping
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
from qcsope.compiler.paths import resource_violations
from qcsope.compiler.pattern import MeasurementPattern, build_pattern, needs_feedforward, pattern_has_gflow
from qcsope.compiler.pir import ASSEMBLY_HERALD, Instruction, LogicalBit, PhysicalIR, StaticSetting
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
from qcsope.compiler.schedule import Schedule, schedule_network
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


def _candidates(
    parts: list[OpParts], ctx: PathSearchContext, gen: FBQCPathGenerator
) -> list[list[CandidatePath]]:
    return [list(gen.candidates(op, ctx)) for op in parts if not op.empty]


def _select(
    parts: list[OpParts],
    ctx: PathSearchContext,
    model: InstrumentCostModel,
    m: int,
    opts: CompileOptions,
    *,
    check_success: bool,
    uncertainty: bool = True,
) -> PhysicalPlan:
    """在多工度 M 下選路徑 / select the paths at multiplexing M."""
    at_m = replace(ctx, multiplexing=m)
    selector = PathSelector(ctx.inv.counts(), m)
    gen = FBQCPathGenerator(model, uncertainty)
    return selector.select(_candidates(parts, at_m, gen), opts, check_success=check_success)


def solve_multiplexing(
    parts: list[OpParts], ctx: PathSearchContext, model: InstrumentCostModel, target: float
) -> int:
    """最小的 M，使該 M 下最佳路徑的預估 shot 成功率 ≥ target / the smallest M whose best paths reach target.

    每個 M 都重新選路徑：最佳路徑隨 M 改變（例如 M 夠大時 boosted fusion 才划算）。成功率在同一個開關
    級數（2^{k−1} < M ≤ 2^k）內隨 M 不減，只在多一級開關時可能下降，所以逐級檢查該級最大的 M，達到目標
    後在該級內二分。
    The paths are selected anew at every M, because the best ones change with it (boosted fusion only pays
    off once M is large, say). Within one number of switch stages (2^{k−1} < M ≤ 2^k) the success never
    falls with M; only an extra stage can lower it. So test the largest M of each stage count and, once
    one reaches the target, bisect within it.

    Raises:
        CompileError: COMP-E030，裝置的產生器不足以達到目標 / not enough generators; 任何 M 都沒有可行路徑
            時為 M = 1 的錯誤，被使用者限制擋下時為 COMP-E060 / the error at M = 1 when no M is feasible,
            COMP-E060 when a user constraint stops the search.
    """
    kinds = {kind for op in parts for _v, kind in op.rs}
    # 一個位置同時用 M 個產生器，所以 M 不能超過裝置數量；更緊的每時槽限制由 P6 檢查 / one site uses M
    # generators at once, so M cannot exceed the device's count; P6 checks the tighter per-slot limit
    m_max = max(1, min((ctx.inv.generators[k][1] for k in kinds if k in ctx.inv.generators), default=1))
    errors: dict[int, CompileError] = {}
    seen: dict[int, float] = {}

    def success(m: int) -> float:
        """不可行時為 −1 / −1 when infeasible."""
        if m not in seen:
            try:
                plan = _select(parts, ctx, model, m, ctx.options, check_success=False, uncertainty=False)
                seen[m] = plan.program_cost.success_probability
            except CompileError as e:
                errors[m] = e
                seen[m] = -1.0
        return seen[m]

    def smallest(lo: int, hi: int, ok: Callable[[int], bool]) -> int:
        """ok(hi) 為真時，(lo, hi] 中最小的 M / the smallest M in (lo, hi] given ok(hi)."""
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if ok(mid):
                hi = mid
            else:
                lo = mid
        return hi

    lo = 0
    while lo < m_max:
        hi = min(max(2 * lo, 1), m_max)
        if success(hi) < 0.0 and success(lo + 1) >= 0.0:
            # 資源限制隨 M 變緊：取這一級中仍可行的最大 M / resource limits tighten with M: take the largest
            # feasible M of this stage count
            hi = smallest(lo + 1, hi, lambda m: success(m) < 0.0) - 1
        if success(hi) >= target:
            return smallest(lo, hi, lambda m: success(m) >= target)
        lo = min(max(2 * lo, 1), m_max)
    best = max(seen, key=lambda m: (seen[m], -m))
    if seen[best] < 0.0:
        raise errors[1]
    user = next((e for _m, e in sorted(errors.items()) if e.code == "COMP-E060"), None)
    if user is not None:
        raise user
    raise CompileError(
        "COMP-E030",
        f"多工度無法達到目標成功率 {target:.3g}：裝置最多允許 M = {m_max}（最佳 M = {best}，"
        f"預估成功率 {seen[best]:.3g}）",
        f"multiplexing cannot reach the target success {target:.3g}: the device allows at most M = {m_max} "
        f"(best M = {best}, predicted success {seen[best]:.3g})",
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
        raise CompileError("COMP-E020", "圖樣沒有 gflow", "the pattern has no gflow")
    mods = ModuleInstruments(known)
    inv: FBQCInventory = mods.inv
    owner = orient_edges(pattern)
    parts = op_parts(pattern, owner)
    auto = opts.multiplexing == "auto"
    m0 = 1 if auto else int(opts.multiplexing)
    ctx = PathSearchContext(known, opts, pattern, mods, inv, m0)
    model = InstrumentCostModel(opts.cost_model_tier)
    m = m0
    if auto:
        target = opts.min_success_probability if opts.min_success_probability is not None else 0.5
        m = solve_multiplexing(parts, ctx, model, target)
        ctx = replace(ctx, multiplexing=m)
    plan = _select(parts, ctx, model, m, opts, check_success=True)
    # -- P4 --------------------------------------------------------------------------------------
    choice = {p.logical_op_index: photonic_choice(p) for p in plan.chosen}
    by_op = {op.index: op for op in parts}
    node_op: dict[int, int] = {}
    for op in parts:
        for v in (*op.nodes, *op.outputs):
            node_op[v] = op.index
        for v, _k in op.rs:
            node_op.setdefault(v, op.index)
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
    pieces: dict[int, list[str]] = {}
    for op in parts:
        for v, kind in op.rs:
            pieces.setdefault(v, []).append(kind)
    retries = {
        v: model.node_retries(ctx, v, kinds, merge.get(v, "II"))
        for v, kinds in pieces.items()
        if len(kinds) > 1
    }
    net = build_fusion_network(
        pattern, multiplexing=m, fusion_kind=fusion_kind, merge_kind="II", node_module=node_module,
        node_merge_kind=merge, retries=retries,
    )  # fmt: skip
    # -- P5 --------------------------------------------------------------------------------------
    copies = _assign_copies(net)
    control = synthesize_controls(net, mods, copies)
    # 模組在時槽間重複使用：資源檢查在排程後依每個時槽的同時使用數進行（P6，COMP-E030）/ modules are
    # reused from slot to slot: resources are checked per slot after scheduling (P6, COMP-E030)
    # -- P6 --------------------------------------------------------------------------------------
    route_of = {
        ms.id: choice[node_op[ms.node]].ff_route
        for ms in net.measurements
        if ms.feedforward and ms.node is not None and node_op.get(ms.node) in choice
    }
    slot = 1.0 / float(known.device.f_rep_hz or 80e6)
    sched = schedule_network(net, inv, mods, route_of, slot)
    if opts.max_latency is not None and sched.latency_s > opts.max_latency:
        raise CompileError(
            "COMP-E060",
            f"feed-forward 鏈 {sched.latency_s * 1e9:.1f} ns 超過 max_latency {opts.max_latency * 1e9:.1f} ns",
            f"the feed-forward chain {sched.latency_s * 1e9:.1f} ns exceeds max_latency {opts.max_latency * 1e9:.1f} ns",
        )
    # -- 以排程的實際延遲重算成本 / recompute costs with the scheduled delays --------------------------
    node_delay = {
        net.measurements[i].node: t
        for i, t in sched.delay_transmission.items()
        if net.measurements[i].node is not None
    }
    final = tuple(
        replace(p, cost=model.evaluate(p, by_op[p.logical_op_index], ctx, node_delay))  # type: ignore[arg-type]
        for p in plan.chosen
    )
    cost = combine_costs(c.cost for c in final)
    wait = math.prod(sched.wait_transmission.values())
    if wait < 1.0:
        # fusion 前等待的延遲線損耗（程式層級）/ program-level loss of fusion photons waiting in delay lines
        cost = CostVector.of(
            cost.infidelity, 1.0 - (1.0 - cost.photon_loss) * wait, cost.failure_prob, cost.latency_s,
            cost.duration_s, cost.resources, cost.uses_ancilla, cost.uncertainty,
            cost.log_success + math.log(wait) if wait > 0 else -math.inf,
        )  # fmt: skip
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
    plan = replace(plan, chosen=final, program_cost=cost)
    net = net.with_prediction(cost.success_probability)
    if (
        opts.min_success_probability is not None
        and cost.success_probability < opts.min_success_probability * (1 - 1e-9)
    ):
        raise CompileError(
            "COMP-E060",
            f"排程後的預估成功率 {cost.success_probability:.4g} < {opts.min_success_probability:.4g}",
            f"after scheduling the predicted success {cost.success_probability:.4g} < "
            f"{opts.min_success_probability:.4g}",
        )
    # 延遲線與每時槽峰值排程後才知道，所以最終成本再檢查一次 / delay lines and per-slot peaks are known only
    # after scheduling, so the final cost is checked once more
    over = resource_violations(cost.resources, opts)
    if over:
        raise CompileError(
            "COMP-E060",
            f"排程後不滿足限制（{'; '.join(over)}）",
            f"the scheduled program violates the constraints ({'; '.join(over)})",
            "放寬 max_resources，或降低多工度",
            "relax max_resources or lower the multiplexing",
        )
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
    tries = {f.nodes[0]: f.retries for f in net.fusions if f.purpose == "merge"}
    fired = {
        round(sched.birth_s.get(r.id, 0.0) / slot) + j
        for r in net.resource_states
        for j in range(max(1, tries.get(r.node, 1)))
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
        k = int(t // slot)
        for d in (f"{prefix}_d0", f"{prefix}_d1"):
            instr.append(Instruction(k, t - k * slot, "detect_window", d, None, None, window_s))
        r = rule_of.get(ms.id)
        if r is not None:
            t_set = max(t - 1e-9, 0.0)
            k = int(t_set // slot)
            instr.append(
                Instruction(
                    k, t_set - k * slot, "set_eo_phase", f"{prefix}_pm", None, "rad", None, f"ff.{r.id}"
                )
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

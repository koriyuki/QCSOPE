"""頂層 ``compile()``（spec §10.1）：依 ``CompileOptions`` 與裝置選擇路線，回傳保留所有中間 IR 的程式。

Top-level ``compile()`` (spec §10.1): picks the route from ``CompileOptions`` and the device and returns
a program that keeps every intermediate IR for inspection.

路線 / routes:

* 單 qubit 電路（``route="auto"``）：P4.5 比較直接路徑與 MBQC 路徑（:func:`select_single_qubit_route`）；
  ``route="direct"``／``"mbqc"`` 強制其一。Single-qubit circuits: P4.5 compares the direct and MBQC
  paths; ``route="direct"`` or ``"mbqc"`` forces one.
* ``options.qec`` 有設定：邏輯程式（:func:`~qcsope.compiler.logical_route.compile_logical`，T3 執行）。
  With ``options.qec``: a logical program run at T3.
* 多 qubit 電路：``entangling_route="fbqc"`` → FBQC（:func:`compile_mbqc`；裝置沒有 fbqc 區塊但有
  ``gate_model`` 時同 ``VirtualBackend`` 走 postselected CZ）；``"postselected_cz"`` →
  :func:`compile_postselected`；``"auto"`` → 裝置上可行的路線都編譯，以整個程式的 CostVector（已知模型）
  和 ``optimization_objective`` 選擇（相同時取成功率高者，再取 FBQC）。
  Multi-qubit circuits: FBQC, post-selected CZ, or ``"auto"``: every route the device offers is
  compiled and the ``optimization_objective`` picks one by the whole program's CostVector (known
  model); on ties the higher success wins, then FBQC.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from typing import Any

from qcsope.compiler.compile import CompiledProgram, CompileOptions, compile_circuit
from qcsope.compiler.dialects import (
    ArchitectureProgram,
    DialectPIR,
    compile_architecture,
)
from qcsope.compiler.linear_optics import PostselectedProgram, compile_postselected
from qcsope.compiler.logical_route import LogicalProgram, compile_logical
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.compiler.pir import PhysicalIR
from qcsope.compiler.plan import ZERO_COST, CostVector, objective_score, pareto_costs, route_plan
from qcsope.errors import CompileError
from qcsope.frontend import LogicalIR, QuantumCircuit, prepare_circuit
from qcsope.hardware import RealizedDevice

__all__ = [
    "AnyProgram",
    "compile",
    "predicted_success",
    "program_logical_ir",
    "program_options",
    "program_physical_ir",
    "route_cost",
    "select_single_qubit_route",
]

AnyProgram = CompiledProgram | MBQCProgram | PostselectedProgram | LogicalProgram | ArchitectureProgram

#: 多 qubit 閘 / multi-qubit gates
_MULTI = frozenset({"cx", "cz", "ccx", "ccz", "swap", "cswap"})


def _is_multi(ir: LogicalIR) -> bool:
    return ir.n_qubits > 1 or any(op.name in _MULTI for op in ir.ops)


def program_options(prog: object) -> CompileOptions | None:
    """程式編譯時用的選項（沒有時 None）/ the options a program was compiled with (None if unknown)."""
    if isinstance(prog, CompiledProgram | PostselectedProgram | MBQCProgram | LogicalProgram):
        return prog.options
    return None


def program_logical_ir(prog: object) -> LogicalIR | None:
    """程式的邏輯 IR（裸 PIR 沒有）/ a program's logical IR (None for a bare PIR)."""
    if isinstance(prog, CompiledProgram | PostselectedProgram | MBQCProgram | ArchitectureProgram):
        return prog.logical_ir
    return None


def program_physical_ir(prog: object) -> PhysicalIR | DialectPIR | None:
    """程式的 Physical IR（T3 邏輯程式沒有）/ a program's Physical IR (None for logical programs)."""
    if isinstance(prog, CompiledProgram | PostselectedProgram | MBQCProgram | ArchitectureProgram):
        return prog.physical_ir
    return None


def predicted_success(prog: AnyProgram) -> float:
    """已知模型預測的 shot 成功率 / shot success predicted by the known model.

    FBQC：排程後的成功率；直接路線與 postselected CZ：CostVector 的成功率（光源、光路、探測器、預告與
    CZ 的符合都計入）；沒有 CostVector 的程式為 1。
    FBQC: the scheduled success; direct and post-selected CZ: the CostVector's success (sources, optics,
    detectors, heralds and the CZs' coincidence all count); 1 for programs without a CostVector.
    """
    if isinstance(prog, MBQCProgram):
        return float(prog.predicted_shot_success)
    cost = route_cost(prog)
    return 1.0 if cost is None else float(cost.success_probability)


def route_cost(prog: AnyProgram) -> CostVector | None:
    """路線的 CostVector：直接路徑（P6 由已知模型算出）或 FBQC 的程式成本 / a route's CostVector (direct,
    post-selected or FBQC)."""
    if isinstance(prog, MBQCProgram):
        return prog.cost  # type: ignore[no-any-return]
    if isinstance(prog, CompiledProgram | PostselectedProgram):
        return prog.cost
    return None


def select_single_qubit_route(
    circuit: QuantumCircuit | LogicalIR, device: RealizedDevice, options: CompileOptions | None = None
) -> AnyProgram:
    """P4.5 單 qubit 路徑搜尋（spec §10.6 的路徑 A 與 B）：靜態 MZI／波片直接路徑、MBQC J-gadget 路徑
    （裝置有 fbqc 區塊時）與閘模型晶片（有 gate_model 區塊時）都編譯，以 ``optimization_objective`` 選擇；比較結果寫入程式的 diagnostics。
    P4.5 for single-qubit circuits (paths A and B of spec §10.6): the static MZI/waveplate direct path
    the MBQC J-gadget path (when the device has an fbqc block) and the gate-model chip (when it has a
    gate_model block) are all compiled and the
    ``optimization_objective`` picks one; the comparison goes into the program's diagnostics.

    ``device`` 是編譯用的模型（呼叫者已取 known）/ ``device`` is the compile model.

    Raises:
        CompileError: 沒有可行路徑時，列出每條路徑的錯誤 / the error of every path when none works.
    """
    opts = options or CompileOptions()
    ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
    builds: list[tuple[str, Any]] = [("direct", compile_circuit)]
    if isinstance(device.device.raw.get("fbqc"), Mapping):
        builds.append(("mbqc", compile_mbqc))
    if isinstance(device.device.raw.get("gate_model"), Mapping):
        builds.append(("postselected_cz", compile_postselected))
    done: list[tuple[str, AnyProgram, float]] = []
    errors: list[tuple[str, CompileError]] = []
    for name, build in builds:
        try:
            prog = build(ir, device, opts)
        except CompileError as e:
            errors.append((name, e))
            continue
        cost = route_cost(prog)
        score = objective_score(cost, opts.optimization_objective, opts.weights) if cost else math.inf
        done.append((name, prog, score))
    if not done:
        raise _no_route(errors)
    name, best, score = min(done, key=lambda t: t[2])
    if len(builds) == 1:
        return best
    parts = [f"{n}: {opts.optimization_objective}={s:.4g}" for n, _p, s in done]
    parts += [f"{n}: infeasible ({e.code})" for n, e in errors]
    note = f"P4.5 single-qubit route search: {'; '.join(parts)} -> {name}"
    # 比較結果也寫進 plan（pareto_front／explain）/ the comparison also goes into the plan
    others = [(n, c) for n, p, _s in done if n != name and (c := route_cost(p)) is not None]
    rejected = [(n, f"{e.code}: {e.message_en}") for n, e in errors]
    rejected += [
        (n, f"{opts.optimization_objective} {s:.4g} > {score:.4g} of route {name}")
        for n, _p, s in done
        if n != name
    ]
    cost = route_cost(best)
    if isinstance(best, CompiledProgram) and cost is not None:
        plan = route_plan(name, cost, opts.optimization_objective, others, rejected)
        return dataclasses.replace(best, diagnostics=(*best.diagnostics, note), plan=plan)
    if isinstance(best, MBQCProgram):
        extra = route_plan(name, cost or ZERO_COST, others=(), rejected=rejected).rejected
        plan = dataclasses.replace(
            best.plan,
            rejected=(*best.plan.rejected, *extra),
            pareto_front=pareto_costs([*best.plan.pareto_front, *(c for _n, c in others)]),
        )
        return dataclasses.replace(best, diagnostics=(*best.diagnostics, note), plan=plan)
    return dataclasses.replace(best, diagnostics=(*best.diagnostics, note))


def _no_route(errors: list[tuple[str, CompileError]]) -> CompileError:
    """每條路線都失敗：主要錯誤是結構上能做這個電路的路線的錯誤（不是 COMP-E020「無此路徑」或
    COMP-E041「需要 feed-forward」），其他路線的錯誤列在訊息中。
    Every route failed: lead with the error of a route that could do the circuit in principle (not
    COMP-E020 "no such path" or COMP-E041 "needs feed-forward") and list the others' in the message."""
    main = next(((n, e) for n, e in errors if e.code not in ("COMP-E020", "COMP-E041")), errors[0])
    rest = [(n, e) for n, e in errors if e is not main[1]]
    if not rest:
        return main[1]
    name, e = main
    zh = "；".join(f"{n}：{o.code} {o.message_zh}" for n, o in rest)
    en = "; ".join(f"{n}: {o.code} {o.message_en}" for n, o in rest)
    return CompileError(
        e.code,
        f"{name} 路線：{e.message_zh}（其他路線：{zh}）",
        f"{name} route: {e.message_en} (other routes: {en})",
        e.hint_zh,
        e.hint_en,
    )


def compile(
    circuit: QuantumCircuit | LogicalIR,
    device: RealizedDevice,
    options: CompileOptions | None = None,
) -> AnyProgram:
    """編譯電路（只用 ``device`` 的已知模型）/ compile a circuit with the device's known model.

    Raises:
        CompileError: COMP-E020（沒有可行路線）及各路線（含非光量子架構的 plug-in）的錯誤 / no
            feasible route, and each route's own errors (plug-in architectures included).
    """
    opts = options or CompileOptions()
    raw_dev = device.device.raw.get("device") or {}
    arch = str(raw_dev.get("architecture", "photonic"))
    if arch != "photonic":
        # 其他架構由其 plug-in 的路徑產生器編譯（spec §10.6、§6.5）/ other architectures are compiled
        # by their plug-in path generator
        return compile_architecture(circuit, device.known(), options)
    known = device.known()
    ir = prepare_circuit(circuit)
    if opts.qec is not None:
        return compile_logical(ir, known, opts)
    has_fbqc = isinstance(known.device.raw.get("fbqc"), Mapping)
    has_gate_model = isinstance(known.device.raw.get("gate_model"), Mapping)
    if opts.entangling_route == "postselected_cz":
        return compile_postselected(ir, known, opts)
    if opts.route == "auto" and not _is_multi(ir):
        return select_single_qubit_route(ir, known, opts)
    if opts.route == "direct":
        return compile_circuit(ir, known, opts)
    if opts.route == "mbqc":
        return compile_mbqc(ir, known, opts)
    if opts.entangling_route == "fbqc":
        # 與 VirtualBackend.compile 一致：沒有 fbqc 區塊但有 gate_model 的晶片走 postselected CZ /
        # as VirtualBackend.compile: chips with a gate_model block and no fbqc block use post-selected CZ
        if not has_fbqc and has_gate_model:
            return compile_postselected(ir, known, opts)
        if not has_fbqc and not any(op.name in _MULTI for op in ir.ops):
            # 沒有 fusion 網路、電路也沒有多 qubit 閘：由直接路徑回報 qubit 數不足（COMP-E030）/ no
            # fusion network and no multi-qubit gates: the direct path reports too few qubits
            return compile_circuit(ir, known, opts)
        return compile_mbqc(ir, known, opts)
    # entangling_route == "auto"：比較裝置上可行的路線 / compare the routes the device offers
    candidates: list[AnyProgram] = []
    errors: list[CompileError] = []
    for available, build in (
        (has_fbqc, compile_mbqc),
        (has_gate_model, compile_postselected),
    ):
        if not available:
            continue
        try:
            candidates.append(build(ir, known, opts))
        except CompileError as e:
            errors.append(e)
    if not candidates:
        if errors:
            raise errors[0]
        if not any(op.name in _MULTI for op in ir.ops):
            # 只有直接路徑：由它回報 qubit 數不足（COMP-E030）/ only the direct path: it reports too
            # few qubits
            return compile_circuit(ir, known, opts)
        raise CompileError(
            "COMP-E020",
            "裝置既沒有 fbqc 也沒有 gate_model 區塊，多 qubit 電路沒有可行路線",
            "the device has neither an fbqc nor a gate_model block, so multi-qubit circuits have no route",
            "使用有 fbqc 區塊的裝置（例如 p2_fbqc_small.qhdl.yaml）或有 gate_model 區塊的裝置（例如 "
            "p1_postselected_cz.qhdl.yaml）",
            "use a device with an fbqc block (e.g. p2_fbqc_small.qhdl.yaml) or a gate_model block (e.g. "
            "p1_postselected_cz.qhdl.yaml)",
        )

    def rank(prog: AnyProgram) -> tuple[float, float, bool]:
        cost = route_cost(prog)
        if cost is None:
            return math.inf, math.inf, True
        score = objective_score(cost, opts.optimization_objective, opts.weights)
        return score, -cost.log_success, not isinstance(prog, MBQCProgram)

    return min(candidates, key=rank)

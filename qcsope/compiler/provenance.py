"""編譯後程式的 Physical Provenance Trace（spec P9、§9.5；SPEC-PROV-003）。

Physical provenance traces of compiled programs (spec P9, §9.5): for every logical op, the device
components that implement it, their effective parameters and state layers, the physical effects their
models include, the instruments extracted for it (T1) and the approximation chain from the physics
models up to the tier that ran it.

元件歸屬 / component attribution:

* 單一 qubit 路線（:class:`CompiledProgram`）：整個電路先合成成一個旋轉，所以每個操作都由同一條
  光源 → 旋轉器 → 探測器路徑實作（``compiled_path_id = "fused_rotation"``）/ the whole circuit is fused
  into one rotation, so every op uses the same source → rotator → detector path.
* postselected CZ 路線（:class:`PostselectedProgram`）：重播 :func:`lower_gate_model` 的分段規則：第
  s 段的旋轉 → 第 s 個旋轉層的格（最後一段 → 最後一層）、第 k 個 CZ → 第 k 個 CZ 層、量測 → 該 qubit 的探測器；光源一律包含 /
  replays the segmentation of :func:`lower_gate_model`.
* MBQC 路線（:class:`MBQCProgram`）：P4.5 為該操作選中的路徑（基元元件、fusion 種類、量測模組），加上
  該路徑資源態與 fusion 的 instrument / the path P4.5 chose for the op plus the instruments of its
  resource states and fusion.
* plugin 架構（:class:`ArchitectureProgram`）：路徑產生器記錄的 ``op_paths``；沒有記錄的 plugin，每個操作
  列出 PIR 提到的所有元件（``compiled_path_id = "whole_program"``）/ the ``op_paths`` the path generator
  recorded; for a plug-in that records none, every op lists all components its PIR names.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from qcsope.channels.extraction import Instrument
from qcsope.channels.primitives import PreparationInstrument
from qcsope.compiler.compile import CompiledProgram
from qcsope.compiler.dialects import ArchitectureProgram
from qcsope.compiler.fusion import FUSION_PRIMITIVE, GENERATOR_PRIMITIVE, MeasurementSlot, orient_edges
from qcsope.compiler.linear_optics import PostselectedProgram, gate_model_layout
from qcsope.compiler.mbqc import MBQCProgram, _assign_copies
from qcsope.compiler.modules import ModuleInstruments
from qcsope.compiler.native import expand_macros
from qcsope.compiler.paths import OpPath
from qcsope.compiler.plan import op_parts, photonic_choice
from qcsope.errors import PhysicsError
from qcsope.hardware import RealizedDevice, ResolvedParam
from qcsope.physics.electronics import device_feedforward
from qcsope.physics.models import build_component, component_params, excluded_effects
from qcsope.provenance.trace import ApproximationStep, ProvenanceTrace

__all__ = [
    "IID_PRIMITIVE_ENV",
    "PHYSICS_TO_T0",
    "STATIC_PLUGIN_ENV",
    "lattice_trace",
    "op_traces",
    "program_trace",
]

#: T1 ``independence_assumption=True``：每個基元各自抽平穩環境（§7.16 規則 5）/ per-primitive draws.
IID_PRIMITIVE_ENV = (
    "environment drawn independently per primitive from its stationary distribution "
    "(independence_assumption=True, §7.16 rule 5)"
)
#: plugin 架構以名義（靜態）環境求解，共享環境過程未抽樣（§7.16 規則 5）/ plug-ins use the nominal
#: environment; shared processes are not sampled.
STATIC_PLUGIN_ENV = (
    "plug-in architecture solved at the nominal (static) environment; shared environment processes "
    "are not sampled (§7.16 rule 5)"
)

#: 物理模型 → T0：模式轉換／主方程式模型不解空間場分布與元件內部溫度場（§9.5 範例第一步）/ the
#: physics → T0 step: mode-transfer and master-equation models solve no spatial field profile or
#: internal thermal field.
PHYSICS_TO_T0 = ApproximationStep(
    "physics", "T0", "component_models", ("spatial_field_profile", "internal_thermal_field")
)

_GENERATOR_KIND = {v: k for k, v in GENERATOR_PRIMITIVE.items()}
_FUSION_KIND = {v: k for k, v in FUSION_PRIMITIVE.items()}

Program = CompiledProgram | PostselectedProgram | MBQCProgram | ArchitectureProgram


def _union(items: Iterable[Sequence[Any]]) -> tuple[Any, ...]:
    out: list[Any] = []
    for seq in items:
        out.extend(x for x in seq if x not in out)
    return tuple(out)


def _component_parts(
    rd: RealizedDevice, comps: Sequence[str]
) -> tuple[list[ResolvedParam], list[str], dict[str, str]]:
    """元件的有效參數、模型效應與精度層級（沒有物理模型的元件只列精度）/ parameters, effects and
    fidelity levels of the components."""
    params: list[ResolvedParam] = []
    effects: list[str] = []
    fid: dict[str, str] = {}
    for cid in comps:
        if cid not in rd.device.components:
            continue
        fid[cid] = rd.device.components[cid].fidelity
        try:
            model = build_component(rd, cid)
        except PhysicsError:  # 沒有物理模型（例如低溫台）/ no physics model (e.g. a cryostat stage)
            continue
        effects.extend(e for e in model.effects_included() if e not in effects)
        params.extend(component_params(rd, cid).values())
    return params, effects, fid


def _merge_steps(groups: Sequence[Sequence[ApproximationStep]]) -> tuple[ApproximationStep, ...]:
    """把多個 instrument 的近似鏈依 (from, to, method) 合併；丟棄資訊取聯集、誤差上界取最大。
    Merge the approximation chains of several instruments by (from, to, method)."""
    order: list[tuple[str, str, str]] = []
    acc: dict[tuple[str, str, str], list[ApproximationStep]] = {}
    for steps in groups:
        for s in steps:
            key = (s.from_tier, s.to_tier, s.method)
            if key not in acc:
                order.append(key)
                acc[key] = []
            acc[key].append(s)
    out = []
    for key in order:
        ss = acc[key]
        bounds = [s.error_bound for s in ss if s.error_bound is not None]
        out.append(
            ApproximationStep(
                *key,
                _union(s.discarded for s in ss),
                max(bounds) if bounds else None,
                "; ".join(dict.fromkeys(s.justification for s in ss if s.justification)),
            )
        )
    return tuple(out)


def _trace(
    rd: RealizedDevice,
    index: int | None,
    name: str,
    comps: Sequence[str],
    path_id: str,
    instruments: Sequence[Instrument | PreparationInstrument] = (),
    independence: tuple[str, ...] = (),
    sink: dict[str, Instrument | PreparationInstrument] | None = None,
    feedforward: tuple[str, ...] = (),
) -> ProvenanceTrace:
    comps = tuple(dict.fromkeys(comps))
    params, effects, fid = _component_parts(rd, comps)
    hashes: list[str] = []
    steps: list[Sequence[ApproximationStep]] = []
    modelled = list(comps)
    for ins in instruments:
        t = ins.trace()
        modelled.extend(c for c in t.components if c not in modelled)
        hashes.extend(h for h in t.instrument_hashes if h not in hashes)
        if sink is not None:
            for h in t.instrument_hashes:
                sink.setdefault(h, ins)
        effects.extend(e for e in t.effects_included if e not in effects)
        seen = {p.path for p in params}
        params.extend(p for p in t.params if p.path not in seen)
        fid.update(dict(t.fidelity_levels))
        steps.append(t.approximations)
    chain = (PHYSICS_TO_T0, *_merge_steps(steps)) if comps else ()
    return ProvenanceTrace(
        index,
        name,
        comps,
        path_id,
        tuple(params),
        tuple(effects),
        excluded_effects(rd, modelled, effects),
        tuple(hashes),
        chain,
        independence,
        rd.twin_level,
        fid,
        feedforward,
    )


# ------------------------------------------------------------------------------- per route
def _single_qubit(prog: CompiledProgram, rd: RealizedDevice, ind: tuple[str, ...]) -> list[ProvenanceTrace]:
    lay = prog.layout
    comps = (lay.source, *([lay.demux] if lay.demux else []), *lay.rotator, *lay.detectors, *lay.heralds)
    return [
        _trace(rd, i, op.name, comps, "fused_rotation", independence=ind)
        for i, op in enumerate(prog.logical_ir.ops)
    ]


def _gate_model(prog: PostselectedProgram, rd: RealizedDevice, ind: tuple[str, ...]) -> list[ProvenanceTrace]:
    lay = gate_model_layout(rd)
    rot = [cells for k, cells in lay.layers if k == "rotation"]
    cz = [cells[0] for k, cells in lay.layers if k == "cz"]
    seg = 0
    out = []
    for i, lop in enumerate(prog.logical_ir.ops):
        comps: list[str] = []
        for op in expand_macros(lop):
            if op.name == "barrier":
                continue
            for q in op.qubits:
                comps.append(lay.sources[q])
                comps.extend(lay.heralds[q : q + 1] if len(lay.heralds) == lay.n_qubits else ())
            if op.name == "cz":
                cell = cz[seg] if seg < len(cz) else {}
                comps.extend(str(v) for k, v in cell.items() if k not in ("control", "target"))
                seg += 1
            elif op.name == "measure":
                comps.extend(lay.detectors[op.qubits[0]])
            else:
                # 最後一段旋轉在最後一個旋轉層；其間未用的層是恆等 / the last rotation segment sits in the
                # last rotation layer; the unused layers before it are identities
                cell = rot[seg if seg < prog.n_cz else -1][op.qubits[0]]
                comps.extend(str(v) for v in cell.values())
        out.append(_trace(rd, i, lop.name, comps, f"postselected_cz:segment{seg}", independence=ind))
    return out


def _mbqc(
    prog: MBQCProgram,
    rd: RealizedDevice,
    mods: ModuleInstruments | None,
    independence: tuple[str, ...],
    sink: dict[str, Instrument | PreparationInstrument] | None = None,
) -> list[ProvenanceTrace]:
    mi = mods if mods is not None else ModuleInstruments(rd, known=rd.known())
    copies = _assign_copies(prog.network)
    node_op = {v: part.index for part in op_parts(prog.pattern, orient_edges(prog.pattern))
               for v in (*part.nodes, *part.outputs, *(v for v, _k in part.rs))}  # fmt: skip
    measured: dict[int, list[MeasurementSlot]] = {}
    parts_of: dict[str, list[str]] = {}
    for ms in prog.network.measurements:
        if ms.node is not None:
            measured.setdefault(node_op.get(ms.node, -1), []).append(ms)
    out = []
    for i, op in enumerate(prog.logical_ir.ops):
        path = prog.plan.path_for(i)
        if path is None:  # P2 化簡吸收，無物理實作 / absorbed by P2, no physical realization
            out.append(_trace(rd, i, op.name, (), "absorbed_p2", independence=independence))
            continue
        instruments: list[Instrument | PreparationInstrument] = []
        for prim in path.primitives:
            if isinstance(prim, str):
                continue
            if prim.name in _GENERATOR_KIND:
                instruments.append(mi.preparation(_GENERATOR_KIND[prim.name]))
            elif prim.name in _FUSION_KIND:
                instruments.append(mi.fusion(_FUSION_KIND[prim.name]))
        ch = photonic_choice(path)
        comps = [*path.components]
        for ms in measured.get(i, ()):
            prefix = mi.module_prefix(ms.module, copies[ms.id])
            if prefix not in parts_of:
                parts_of[prefix] = [c for c in rd.device.components if c.startswith(f"{prefix}_")]
            comps.extend(parts_of[prefix])
        # 只有真的用到 feed-forward 的路徑才有電子鏈 / only paths that feed forward use the chain
        ff = _feedforward_line(rd, ch.ff_module, ch.ff_route) if path.feedforward else ()
        out.append(_trace(rd, i, op.name, comps, path.id, instruments, independence, sink, ff))
    return out


def _feedforward_line(rd: RealizedDevice, module: str, route: str) -> tuple[str, ...]:
    """MBQC 路徑的 feed-forward 描述（§7.15 延遲鏈，讀自 QHDL）/ the feed-forward of an MBQC path."""
    ff = device_feedforward(rd, route)
    total = ff.readout_s + ff.tagger_s + ff.controller_s + ff.dac_s + ff.eo_s
    return (
        f"{module} via {ff.route or route}: readout → tagger → controller → DAC → EO, "
        f"latency {total * 1e9:.1f} ns",
    )


def _plugin(prog: ArchitectureProgram, rd: RealizedDevice, ind: tuple[str, ...]) -> list[ProvenanceTrace]:
    paths = prog.op_paths
    if not paths:
        used = tuple(sorted({s for s in _strings(prog.physical_ir.doc) if s in rd.device.components}))
        paths = (OpPath("whole_program", used),) * len(prog.logical_ir.ops)
    return [
        _trace(rd, i, op.name, p.components, f"plugin:{prog.architecture}:{p.path_id}", independence=ind)
        for i, (op, p) in enumerate(zip(prog.logical_ir.ops, paths, strict=True))
    ]


def _strings(doc: Any) -> Iterable[str]:
    """方言 PIR 文件中的所有字串值（目標、雷射、偵測器、共振腔…）/ every string value in a dialect PIR
    document (targets, lasers, detectors, resonators, …)."""
    if isinstance(doc, str):
        yield doc
    elif isinstance(doc, Mapping):
        for v in doc.values():
            yield from _strings(v)
    elif isinstance(doc, list | tuple):
        for v in doc:
            yield from _strings(v)


def op_traces(
    program: Program,
    rd: RealizedDevice,
    *,
    mods: ModuleInstruments | None = None,
    independence_assumptions: tuple[str, ...] = (),
    instruments: dict[str, Instrument | PreparationInstrument] | None = None,
) -> tuple[ProvenanceTrace, ...]:
    """程式中每個邏輯操作的 trace，參數取自 ``rd``（被模擬的實體或控制系統的模型）。
    One trace per logical op, with parameters taken from ``rd`` (the simulated instance or the model).

    Args:
        mods: MBQC 路線的 instrument 提供者（重用執行時的快取）/ MBQC instrument provider (reuses the
            run's cache).
        independence_assumptions: 執行宣告的獨立性假設（§7.16 規則 5）/ declared assumptions.
        instruments: 若給定，填入 trace 引用的 instrument（雜湊 → instrument），供 run bundle 的
            ``channels/``（spec §21.1）/ if given, filled with the instruments the traces cite (hash →
            instrument) for the run bundle's ``channels/``.
    """
    ind = independence_assumptions
    if isinstance(program, CompiledProgram):
        return tuple(_single_qubit(program, rd, ind))
    if isinstance(program, PostselectedProgram):
        return tuple(_gate_model(program, rd, ind))
    if isinstance(program, MBQCProgram):
        return tuple(_mbqc(program, rd, mods, ind, instruments))
    return tuple(_plugin(program, rd, ind))


def program_trace(program: Program, rd: RealizedDevice, op_index: int) -> ProvenanceTrace:
    """``program.trace(op_index)`` 的實作 / implementation of ``program.trace(op_index)``.

    Raises:
        LookupError: 程式沒有第 ``op_index`` 個操作 / no such op.
    """
    for t in op_traces(program, rd):
        if t.logical_op_index == op_index:
            return t
    raise LookupError(f"no logical op {op_index} / 沒有第 {op_index} 個邏輯操作")


def lattice_trace(
    rd: RealizedDevice,
    name: str,
    path_id: str,
    instruments: Sequence[Instrument | PreparationInstrument],
    lattice_steps: Sequence[ApproximationStep],
    independence: tuple[str, ...] = (),
) -> ProvenanceTrace:
    """T2 晶格模擬（記憶實驗、邏輯區塊）的完整 trace：instrument 的元件、參數、效應與雜湊，近似鏈
    physics → T0 → T1 再接晶格模型的步驟（spec §9.5 規則 3）。
    The full trace of a T2 lattice simulation (memory experiment, logical block): the instruments'
    components, parameters, effects and hashes, with the chain physics → T0 → T1 followed by the
    lattice model's steps (spec §9.5 rule 3)."""
    comps: list[str] = []
    for ins in instruments:
        comps.extend(c for c in ins.trace().components if c not in comps)
    t = _trace(rd, None, name, comps, path_id, instruments, independence)
    return replace(t, approximations=(*t.approximations, *lattice_steps))

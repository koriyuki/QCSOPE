"""有 QEC 的執行：T3 邏輯引擎（spec §8.5、§15、§16.2；CP12）/ runs with QEC on the T3 logical engine.

``VirtualBackend(tier="T3", qec=QECOptions(d=3))`` 由模擬的裝置推導 :class:`LogicalErrorModel`
（FBQC 記憶實驗，T0 → T1 → T2），再以 T3 執行降階到 Clifford + T 的邏輯電路。結果的 manifest 記錄
``abstraction_level = "logical"``、邏輯錯誤模型、資源估計與（高於閾值時的）QEC-W001。
``VirtualBackend(tier="T3", qec=QECOptions(d=3))`` derives the :class:`LogicalErrorModel` from the
simulated device (FBQC memory experiments, T0 → T1 → T2) and runs the circuit lowered to Clifford + T
on T3. The manifest records ``abstraction_level = "logical"``, the model, resources and QEC-W001.

T3 引擎（spec §8.5：唯一允許「理想閘 + 錯誤通道」的層）經由 :mod:`qcsope.engines.t3.entry` 取得，
後端不靜態匯入理想閘。The T3 engine (spec §8.5: the only tier allowed "ideal gate + error channel") is
obtained through :mod:`qcsope.engines.t3.entry`; the backend never statically imports ideal gates.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

import numpy as np

from qcsope.compiler import QECOptions
from qcsope.compiler.clifford_t import CliffordTProgram
from qcsope.compiler.logical_route import LogicalProgram, register_logical_tracer
from qcsope.compiler.modules import ModuleInstruments
from qcsope.engines.t3.entry import t3_engine
from qcsope.frontend import LogicalIR, QuantumCircuit, prepare_circuit
from qcsope.hardware import RealizedDevice
from qcsope.logical import LogicalErrorModel, build_logical_error_model, lower_ir, op_cost
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.literature import literature_manifest_fields
from qcsope.physics.models import source_wavelength, validity_manifest_fields
from qcsope.provenance.manifest import run_manifest
from qcsope.provenance.trace import ProvenanceTrace
from qcsope.provenance.version import qcsope_version
from qcsope.results import DecodedShots, Result, platform_label_for
from qcsope.rng import make_generator

__all__ = ["logical_model_for", "logical_program_trace", "lowered", "run_t3"]

#: 一個原始操作含多個降階操作時，合併 trace 的通道順序 / channel order when merging an op's traces.
_PRIORITY = ("cnot", "t", "rz_synth", "measure", "h", "s")


def logical_model_for(
    rd: RealizedDevice,
    qec: QECOptions,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    environment: EnvironmentSample | None = None,
    *,
    known: RealizedDevice | None = None,
) -> LogicalErrorModel:
    """依 :class:`QECOptions` 由裝置推導邏輯錯誤模型 / derive the logical model per the options.

    ``overrides``（元件 → 參數 → SI 值，``ExecutionSettings.overrides``）在萃取模組 instrument 時套用，
    noise budget 的理想化因此一路傳到邏輯錯誤率 / ``overrides`` apply when the module instruments
    are extracted, so noise-budget idealizations reach the logical error rates.
    ``environment``（``ExecutionSettings.environment``）：在這個固定環境下推導，沒有環境漂移 /
    ``environment`` derives the model in that fixed environment, without environment drift.
    ``known``：控制系統的模型（預設 ``rd.known()``）/ the control system's model (default ``rd.known()``).
    """
    control = known if known is not None else rd.known()
    mods = ModuleInstruments(rd, known=control, overrides=overrides, environment=environment)
    return build_logical_error_model(
        rd,
        qec.d,
        qec.decoder,
        qec.shots,
        resource=qec.resource,
        distillation=qec.distillation,
        fusion_kind=qec.fusion_kind,
        seed=qec.seed,
        run_dir=qec.run_dir,
        synthesis_epsilon=qec.synthesis_epsilon,
        mods=mods,
    )


def lowered(ir: LogicalIR, clifford_t: CliffordTProgram | None = None) -> tuple[LogicalIR, tuple[int, ...]]:
    """T3 執行的 Clifford+T 電路與每個操作的原始 op 索引。有 P2 的 Solovay–Kitaev 結果時用它（T 數與
    ``LogicalProgram.summary()`` 一致），否則以 §8.5 的解析降階 / the Clifford+T circuit T3 runs and,
    per op, the source op index: P2's Solovay–Kitaev output when there is one (so the T count matches
    ``LogicalProgram.summary()``), else §8.5's analytic lowering."""
    if clifford_t is None:
        return lower_ir(ir)
    low, sub = lower_ir(clifford_t.ir)
    origin = clifford_t.origin
    if len(origin) != len(clifford_t.ir.ops):
        raise ValueError("CliffordTProgram has no origin map / 缺少原始 op 對應")
    return low, tuple(origin[j] for j in sub)


#: (``simulation_hash``, QEC 選項) → 邏輯錯誤模型（trace 用）/ logical models for traces
_TRACE_MODELS: dict[tuple[Any, ...], LogicalErrorModel] = {}


def logical_program_trace(program: LogicalProgram, op_index: int) -> ProvenanceTrace:
    """:meth:`LogicalProgram.trace` 的實作：以編譯模型推導邏輯錯誤模型（快取），trace 一路展開到 T0。
    Implements :meth:`LogicalProgram.trace`: the logical model is derived from the compile model
    (cached) and the trace expands down to T0.

    Raises:
        LookupError: 沒有該操作或程式沒有編譯模型 / no such op, or no compile model.
    """
    rd = program.model
    if rd is None:
        raise LookupError("program has no compile model / 程式沒有編譯模型")
    if not 0 <= int(op_index) < len(program.ir.ops):
        raise LookupError(f"no logical op {op_index} / 沒有第 {op_index} 個邏輯操作")
    key = (rd.simulation_hash(), program.qec)
    model = _TRACE_MODELS.get(key)
    if model is None:
        model = _TRACE_MODELS[key] = logical_model_for(rd, program.qec)
    low, origin = lowered(program.ir, program.clifford_t)
    for tr in _op_traces(model, program.ir, low, origin):
        if tr.logical_op_index == int(op_index):
            return tr
    raise LookupError(
        f"logical op {op_index} ({program.ir.ops[int(op_index)].name}) has no error channel / 該操作沒有錯誤通道"
    )


register_logical_tracer(logical_program_trace)


def _op_traces(
    model: LogicalErrorModel, ir: LogicalIR, low: LogicalIR, origin: tuple[int, ...]
) -> tuple[ProvenanceTrace, ...]:
    if not model.traces:
        return ()
    keys: dict[int, set[str]] = {}
    for op, i in zip(low.ops, origin, strict=True):
        keys.setdefault(i, set()).add(op_cost(op, model.synthesis_epsilon).key)
    out = []
    for i, op in enumerate(ir.ops):
        ks = keys.get(i, set())
        chosen = [("t" if k == "rz_synth" else k) for k in _PRIORITY if k in ks]
        chosen = list(dict.fromkeys(chosen))
        if not chosen:
            continue
        out.append(model.op_trace(chosen, i, op.name))
    return tuple(out)


def run_t3(
    rd: RealizedDevice,
    model: LogicalErrorModel,
    circuit: QuantumCircuit | LogicalIR,
    shots: int,
    seed: int,
    qec: QECOptions,
    platform: str = "",
    clifford_t: CliffordTProgram | None = None,
    settings: Mapping[str, Any] | None = None,
) -> Result:
    """在 T3 上執行並組成 :class:`Result` / run on T3 and build the Result.

    ``clifford_t``：``LogicalProgram`` 的 P2 結果；有給時執行它（Solovay–Kitaev 序列本身，T 數與合成
    誤差都來自它）/ a ``LogicalProgram``'s P2 output; when given it is what runs (the Solovay–Kitaev
    sequences themselves, so T count and synthesis error come from it).
    """
    t0 = time.perf_counter()
    ir = prepare_circuit(circuit)
    low, origin = lowered(ir, clifford_t)
    run = t3_engine(make_generator(int(seed), (12,))).run(low, int(shots), model.noise(low))
    decoded = DecodedShots(np.zeros(int(shots), dtype=np.int8), run.bits)
    res = model.logical_resources(low)
    hw = model.total_resources(low)
    run_rd = rd.with_run_overrides((settings or {}).get("overrides"))
    manifest: dict[str, Any] = {
        **rd.manifest_fields(),
        "qcsope_version": qcsope_version(),
        "tier": "T3",
        "abstraction_level": "logical",
        "source": "simulation",
        "device_platform": platform,
        "platform_label": platform_label_for(platform),
        "seed": int(seed),
        "shots": int(shots),
        "circuit": ir.name,
        "compiled_with_known_answer": bool(ir.metadata.get("compiled_with_known_answer", False)),
        "qec": asdict(qec),
        "logical_error_model": model.to_json(),
        "derived_from": list(model.derived_from),
        "threshold_verdict": model.verdict,
        **literature_manifest_fields(rd.device, list(model.warnings())),
        # 邏輯錯誤模型萃取時的裝置參數與波長（spec §7.17）/ the parameters and wavelength the
        # logical error model was extracted at
        **validity_manifest_fields(run_rd, source_wavelength(run_rd)),
        "resources": res.to_json(),
        "resources_kind": "logical",
        "hardware_resources": hw.as_dict(),
        "synthesis": (
            {
                "method": "solovay_kitaev",
                "epsilon": clifford_t.epsilon,
                "synthesis_error": clifford_t.synthesis_error,
                "n_synthesized": clifford_t.n_synthesized,
                "t_count": clifford_t.t_count,
            }
            if clifford_t is not None
            else {"method": "analytic_count", "epsilon": model.synthesis_epsilon}
        ),
        **({"execution_settings": dict(settings)} if settings else {}),
        "lowered_ops": len(low.ops),
        "mean_logical_error_events": float(run.error_events.mean()) if shots else 0.0,
        "logical_ir_sha256": hashlib.sha256(ir.dumps().encode("utf-8")).hexdigest(),
        "accepted_fraction": 1.0,
        "wall_time_s": time.perf_counter() - t0,
        "simulated_machine_time_s": int(shots) * res.machine_time_s,
    }
    return Result(decoded, run_manifest(manifest), None, None, op_traces=_op_traces(model, ir, low, origin))

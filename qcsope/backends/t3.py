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
from dataclasses import asdict
from typing import Any

import numpy as np

from qcsope.compiler import QECOptions
from qcsope.engines.t3.entry import t3_engine
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import RealizedDevice
from qcsope.logical import LogicalErrorModel, build_logical_error_model, lower_ir, op_cost
from qcsope.physics.literature import literature_manifest_fields
from qcsope.provenance.manifest import run_manifest
from qcsope.provenance.trace import ProvenanceTrace
from qcsope.provenance.version import qcsope_version
from qcsope.results import DecodedShots, Result
from qcsope.rng import make_generator

__all__ = ["logical_model_for", "run_t3"]

#: 一個原始操作含多個降階操作時，合併 trace 的通道順序 / channel order when merging an op's traces.
_PRIORITY = ("cnot", "t", "rz_synth", "measure", "h", "s")


def logical_model_for(rd: RealizedDevice, qec: QECOptions) -> LogicalErrorModel:
    """依 :class:`QECOptions` 由裝置推導邏輯錯誤模型 / derive the logical model per the options."""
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
    )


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
) -> Result:
    """在 T3 上執行並組成 :class:`Result` / run on T3 and build the Result."""
    t0 = time.perf_counter()
    ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
    low, origin = lower_ir(ir)
    run = t3_engine(make_generator(int(seed), (12,))).run(low, int(shots), model.noise(low))
    decoded = DecodedShots(np.zeros(int(shots), dtype=np.int8), run.bits)
    res = model.total_resources(low)
    manifest: dict[str, Any] = {
        **rd.manifest_fields(),
        "qcsope_version": qcsope_version(),
        "tier": "T3",
        "abstraction_level": "logical",
        "source": "simulation",
        "device_platform": platform,
        "seed": int(seed),
        "shots": int(shots),
        "circuit": ir.name,
        "compiled_with_known_answer": bool(ir.metadata.get("compiled_with_known_answer", False)),
        "qec": asdict(qec),
        "logical_error_model": model.to_json(),
        "derived_from": list(model.derived_from),
        "threshold_verdict": model.verdict,
        **literature_manifest_fields(rd.device, list(model.warnings())),
        "resources": res.to_json(),
        "lowered_ops": len(low.ops),
        "mean_logical_error_events": float(run.error_events.mean()) if shots else 0.0,
        "logical_ir_sha256": hashlib.sha256(ir.dumps().encode("utf-8")).hexdigest(),
        "accepted_fraction": 1.0,
        "wall_time_s": time.perf_counter() - t0,
        "simulated_machine_time_s": int(shots) * res.machine_time_s,
    }
    return Result(decoded, run_manifest(manifest), None, None, op_traces=_op_traces(model, ir, low, origin))

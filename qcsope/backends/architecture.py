"""plugin 架構（超導、離子阱…）的編譯、精確結果與執行（spec §5.5、§12.1；CP15）。

Compile, exact outcomes and runs for plug-in architectures (superconducting, trapped ion, …;
spec §5.5, §12.1; CP15).

:class:`~qcsope.backends.virtual.VirtualBackend` 遇到 ``device.architecture`` 不是 ``photonic`` 的裝置時
委派到這裡：路徑產生器（``qcsope.path_generators``）只用控制系統的已知模型編譯，PIR 以該架構的方言
schema 驗證，結果萃取器（``qcsope.channel_extractors``）以完整實體的物理模型求出位元串機率，這裡只負責
抽樣與 manifest。
VirtualBackend delegates here for devices whose architecture is not ``photonic``: the path generator
compiles with the control system's known model only, the PIR is validated against the dialect
schema, the channel extractor computes bitstring probabilities from the full instance's physics, and
this module only samples and writes the manifest.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import numpy as np

from qcsope.channels.extractors import ProgramOutcome, channel_extractor
from qcsope.compiler.dialects import ArchitectureProgram, path_generator, pir_dialect
from qcsope.compiler.provenance import STATIC_PLUGIN_ENV, op_traces
from qcsope.errors import BackendError, SimulationError
from qcsope.frontend import LogicalIR, QuantumCircuit, lower_conditions
from qcsope.hardware import RealizedDevice
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.literature import literature_manifest_fields
from qcsope.physics.models import validity_manifest_fields
from qcsope.provenance.manifest import run_manifest
from qcsope.provenance.version import qcsope_version
from qcsope.results import Result
from qcsope.results.decode import DecodedShots
from qcsope.rng import make_generator

__all__ = ["architecture_of", "compile_architecture", "exact_architecture", "outcome", "run_architecture"]

#: 萃取器結果機率總和的容許誤差 / tolerance on the extractor's probability sum
_SUM_TOL = 1e-6


def architecture_of(rd: RealizedDevice) -> str:
    """QHDL ``device.architecture`` / the device architecture."""
    return str((rd.device.raw.get("device") or {}).get("architecture", "photonic"))


def compile_architecture(
    circuit: QuantumCircuit | LogicalIR, known: RealizedDevice, options: Any = None
) -> ArchitectureProgram:
    """以架構的路徑產生器編譯並驗證 PIR / compile with the architecture's path generator, validate the PIR."""
    ir = lower_conditions(circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit)
    arch = architecture_of(known)
    prog = path_generator(arch)(ir, known, options)
    if not isinstance(prog, ArchitectureProgram):
        raise BackendError(
            "BACK-E003",
            f"{arch} 的路徑產生器沒有回傳 ArchitectureProgram",
            f"the {arch} path generator did not return an ArchitectureProgram",
        )
    pir_dialect(prog.physical_ir.dialect).validate(prog.physical_ir.doc)
    return prog if prog.model is not None else replace(prog, model=known)


def outcome(
    program: ArchitectureProgram, rd: RealizedDevice, env: EnvironmentSample | None = None
) -> ProgramOutcome:
    """以完整實體的物理模型求出精確結果 / exact outcome from the full instance's physics.

    Raises:
        SimulationError: SIM-E011，機率總和不為 1 / probabilities do not sum to one.
    """
    env = env if env is not None else EnvironmentModel.from_device(rd).nominal()
    out = channel_extractor(program.architecture)(program, rd, env)
    total = sum(out.probabilities.values())
    if (
        not math.isclose(total, 1.0, abs_tol=_SUM_TOL)
        or min(out.probabilities.values(), default=0.0) < -_SUM_TOL
    ):
        raise SimulationError(
            "SIM-E011",
            f"{program.architecture} 萃取器的機率總和為 {total:.9f}（應為 1）",
            f"the {program.architecture} extractor's probabilities sum to {total:.9f} (expected 1)",
        )
    return out


def exact_architecture(program: ArchitectureProgram, rd: RealizedDevice) -> dict[str, float]:
    """位元串 → 機率 / bitstring → probability."""
    return {k: max(float(v), 0.0) for k, v in sorted(outcome(program, rd).probabilities.items())}


def run_architecture(
    program: ArchitectureProgram,
    rd: RealizedDevice,
    shots: int,
    seed: int,
    extra_manifest: Mapping[str, Any] | None = None,
    env: EnvironmentSample | None = None,
) -> Result:
    """抽樣 shots 個結果 / sample ``shots`` outcomes (``env``: fixed environment, default nominal).

    Raises:
        BackendError: BACK-E003，shots 不合法 / invalid shots.
    """
    if not isinstance(shots, int | np.integer) or shots <= 0:
        raise BackendError(
            "BACK-E003",
            f"shots 必須為正整數（得到 {shots!r}）",
            f"shots must be a positive integer (got {shots!r})",
        )
    t0 = time.perf_counter()
    out = outcome(program, rd, env)
    keys = sorted(out.probabilities)
    p = np.array([max(float(out.probabilities[k]), 0.0) for k in keys])
    p /= p.sum()
    rng = make_generator(int(seed))
    idx = rng.choice(len(keys), size=int(shots), p=p)
    n_clbits = program.logical_ir.n_clbits
    bits = np.zeros((int(shots), n_clbits), dtype=np.int8)
    for j, k in enumerate(keys):
        row = np.array([int(c) for c in k], dtype=np.int8) if k else np.zeros(0, dtype=np.int8)
        bits[idx == j, : len(row)] = row
    decoded = DecodedShots(np.zeros(int(shots), dtype=np.int8), bits)
    pir = program.physical_ir
    manifest: dict[str, Any] = {
        **rd.manifest_fields(),
        "qcsope_version": qcsope_version(),
        "architecture": program.architecture,
        "pir_dialect": pir.dialect,
        "tier": "T0",
        "abstraction_level": "physical",
        "independence_assumptions": [STATIC_PLUGIN_ENV],
        **literature_manifest_fields(rd.device),
        # 非光學架構：不檢查波長 / non-optical architecture: no wavelength check
        **validity_manifest_fields(rd, None),
        "seed": int(seed),
        "shots": int(shots),
        "circuit": program.logical_ir.name,
        "effects": list(out.effects),
        "populations": dict(out.populations),
        "details": dict(out.details),
        "compile_diagnostics": list(program.diagnostics),
        "compile_metadata": dict(program.metadata),
        "pir_sha256": pir.sha256(),
        "wall_time_s": time.perf_counter() - t0,
        "simulated_machine_time_s": float(out.details.get("duration_s", 0.0)) * int(shots),
        **dict(extra_manifest or {}),
    }
    return Result(
        decoded,
        run_manifest(manifest),
        None,
        pir.to_json(),
        exact=dict(zip(keys, (float(x) for x in p), strict=True)),
        op_traces=op_traces(program, rd, independence_assumptions=(STATIC_PLUGIN_ENV,)),
    )

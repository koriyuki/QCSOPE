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
import warnings
from collections.abc import Mapping
from typing import Any

import numpy as np

from qcsope.channels.extractors import ProgramOutcome, channel_extractor
from qcsope.compiler.dialects import (
    ArchitectureProgram,
    architecture_of,
    compile_architecture,
)
from qcsope.compiler.provenance import STATIC_PLUGIN_ENV, op_traces
from qcsope.engines.t0.network import override_problems
from qcsope.errors import BackendError, SimulationError, choices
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

__all__ = [
    "architecture_of",
    "check_overrides",
    "compile_architecture",
    "exact_architecture",
    "outcome",
    "run_architecture",
]

#: 萃取器結果機率總和的容許誤差 / tolerance on the extractor's probability sum
_SUM_TOL = 1e-6


def check_overrides(rd: RealizedDevice, overrides: Mapping[str, Mapping[str, float]] | None) -> None:
    """單次執行覆寫的元件與參數須存在，拼錯時報錯而不是沒有作用（spec §3 P8、§5.5）；值須在物理範圍內 /
    per-run overrides must name components on the device and parameters they have; a misspelt one is an
    error, not a no-op, and the values must be physical.

    Raises:
        BackendError: BACK-E003，未知的元件或參數，或非物理值 / unknown component or parameter, or an
            unphysical value.
    """
    if bad := override_problems(rd, overrides):
        raise BackendError(
            "BACK-E003",
            f"overrides 指向不存在的元件或參數，或含非物理值：{'; '.join(bad)}",
            f"overrides name unknown components or parameters, or give unphysical values: {'; '.join(bad)}",
            f"寫成 overrides={{'元件 id': {{'參數': SI 值}}}}；此裝置的元件："
            f"{choices(rd.device.components, next(iter(overrides or ()), ''))}",
            f"write overrides={{'component id': {{'parameter': SI value}}}}; components of this device: "
            f"{choices(rd.device.components, next(iter(overrides or ()), ''))}",
        )


def outcome(
    program: ArchitectureProgram,
    rd: RealizedDevice,
    env: EnvironmentSample | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> ProgramOutcome:
    """以完整實體的物理模型求出精確結果 / exact outcome from the full instance's physics.

    ``overrides`` 經萃取器 ``simulate(program, rd, env, overrides)`` 交給 plugin（spec §5.5）/ handed to
    the plug-in through the extractor.

    Raises:
        BackendError: BACK-E003，覆寫指向未知元件或參數 / overrides name an unknown component or parameter.
        SimulationError: SIM-E011，機率總和不為 1 / probabilities do not sum to one.
    """
    check_overrides(rd, overrides)
    # 覆寫也在實體裡：直接讀裝置的外掛程式同樣看得到 / the overrides are in the instance as well, so plug-in code
    # that reads the device directly sees them too
    rd = rd.with_run_overrides(overrides)
    env = env if env is not None else EnvironmentModel.from_device(rd).nominal()
    out = channel_extractor(program.architecture)(program, rd, env, dict(overrides or {}))
    total = sum(out.probabilities.values())
    if (
        not math.isclose(total, 1.0, abs_tol=_SUM_TOL)
        or min(out.probabilities.values(), default=0.0) < -_SUM_TOL
    ):
        raise SimulationError(
            "SIM-E011",
            f"{program.architecture} 萃取器的機率總和為 {total:.9f}（應為 1）",
            f"the {program.architecture} extractor's probabilities sum to {total:.9f} (expected 1)",
            f"修正 '{program.architecture}' plugin 的 qcsope.channel_extractors：每個結果的機率 ≥ 0 且加總為"
            f" 1（容許 {_SUM_TOL:g}）；漏能或損失也要算進某個結果",
            f"fix the qcsope.channel_extractors entry of the '{program.architecture}' plug-in: every "
            f"outcome needs a probability ≥ 0 and the sum must be 1 (within {_SUM_TOL:g}); count leakage "
            "and loss in some outcome too",
        )
    return out


def _issue(out: ProgramOutcome) -> None:
    """把萃取器的警告發成 RuntimeWarning / issue the extractor's warnings as RuntimeWarnings."""
    for text in out.warnings:
        warnings.warn(text, RuntimeWarning, stacklevel=3)


def exact_architecture(
    program: ArchitectureProgram,
    rd: RealizedDevice,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    env: EnvironmentSample | None = None,
) -> dict[str, float]:
    """位元串 → 機率 / bitstring → probability."""
    out = outcome(program, rd, env, overrides)
    _issue(out)
    return {k: max(float(v), 0.0) for k, v in sorted(out.probabilities.items())}


def run_architecture(
    program: ArchitectureProgram,
    rd: RealizedDevice,
    shots: int,
    seed: int,
    extra_manifest: Mapping[str, Any] | None = None,
    env: EnvironmentSample | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    *,
    quiet: bool = False,
) -> Result:
    """抽樣 shots 個結果 / sample ``shots`` outcomes (``env``: fixed environment, default nominal).

    萃取器的警告寫入 manifest，並發成 RuntimeWarning（``quiet`` 時只寫入 manifest）/ the extractor's
    warnings go into the manifest and are issued as RuntimeWarnings (``quiet``: manifest only).

    Raises:
        BackendError: BACK-E003，shots 不合法 / invalid shots.
    """
    if not isinstance(shots, int | np.integer) or shots <= 0:
        raise BackendError(
            "BACK-E003",
            f"shots 必須為正整數（得到 {shots!r}）",
            f"shots must be a positive integer (got {shots!r})",
            "給 shots=1000 之類的整數；浮點數先以 int() 轉換",
            "give an integer such as shots=1000; convert a float with int()",
        )
    t0 = time.perf_counter()
    out = outcome(program, rd, env, overrides)
    if not quiet:
        _issue(out)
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
        **literature_manifest_fields(rd.device, out.warnings),
        # 非光學架構：不檢查波長 / non-optical architecture: no wavelength check
        **validity_manifest_fields(rd.with_run_overrides(overrides), None),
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
        op_traces=op_traces(
            program, rd.with_run_overrides(overrides), independence_assumptions=(STATIC_PLUGIN_ENV,)
        ),
    )

"""超導結果萃取器（spec §5.5 ``qcsope.channel_extractors``）：Lindblad 主方程式 + 色散讀出。

Superconducting channel extractor: the Lindblad master equation along the PIR timeline, then the
dispersive-readout assignment model. 物理實體（含 fabrication 抽樣）來自完整的 ``RealizedDevice``，
不是編譯器的已知模型 / the physics uses the full instance, not the compiler's known model.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np

from qcsope.channels.extractors import ProgramOutcome
from qcsope.compiler.dialects import ArchitectureProgram
from qcsope.hardware import RealizedDevice
from qcsope.physics.environment import EnvironmentSample
from qcsope_superconducting.physics import Pulse, build_system, evolve

__all__ = ["simulate"]


def simulate(program: ArchitectureProgram, rd: RealizedDevice, env: EnvironmentSample) -> ProgramOutcome:
    """``qcsope.channel_extractors`` entry point."""
    del env
    system = build_system(rd)
    doc = program.physical_ir.doc
    pulses = [
        Pulse(float(i["t_s"]), float(i["duration_s"]), i) for i in doc["instructions"] if i["op"] != "measure"
    ]
    meas = [i for i in doc["instructions"] if i["op"] == "measure"]
    t_end = max((p.end for p in pulses), default=0.0)
    t_meas = min((float(m["t_s"]) for m in meas), default=t_end)
    open_system = any(q.gamma1 > 0 or q.gamma_phi > 0 for q in system.qubits)
    rho = np.zeros((system.dim, system.dim), dtype=np.complex128)
    rho[0, 0] = 1.0
    rho = evolve(system, rho, pulses, 0.0, max(t_end, t_meas), open_system)
    diag = np.clip(np.real(np.diag(rho)), 0.0, None)
    diag = diag / diag.sum()
    # 每個 qubit 的讀出：能階 ≥ 1 判為激發態（|2⟩ 讀成 1）/ level ≥ 1 reads as excited
    n_clbits = program.logical_ir.n_clbits
    order = [(int(m["clbit"]), system.index(str(m["target"]))) for m in meas]
    probs: dict[str, float] = {}
    for idx, p in enumerate(diag):
        if p <= 0.0:
            continue
        levels = system.levels_of(idx)
        branches: list[list[tuple[int, float]]] = []
        for _, k in order:
            e01, e10 = system.qubits[k].assignment
            if levels[k] == 0:
                branches.append([(0, 1.0 - e01), (1, e01)])
            else:
                branches.append([(1, 1.0 - e10), (0, e10)])
        for combo in itertools.product(*branches):
            bits = ["0"] * n_clbits
            w = float(p)
            for (cb, _), (bit, pb) in zip(order, combo, strict=True):
                bits[cb] = str(bit)
                w *= pb
            key = "".join(bits)
            probs[key] = probs.get(key, 0.0) + w
    leak = {}
    for k, q in enumerate(system.qubits):
        leak[f"{q.id}.leakage"] = float(sum(p for idx, p in enumerate(diag) if system.levels_of(idx)[k] >= 2))
    effects: set[str] = set()
    for cid in rd.device.components:
        comp = rd.device.components[cid]
        if comp.type in ("transmon", "tunable_coupler", "readout_resonator"):
            from qcsope.physics.models import build_component

            effects.update(build_component(rd, cid).effects_included())
    details: dict[str, Any] = {"duration_s": float(doc["metadata"].get("duration_s", t_end))}
    return ProgramOutcome(
        {k: v for k, v in sorted(probs.items())},
        tuple(sorted(effects)),
        leak,
        {k: float(v) for k, v in details.items() if isinstance(v, int | float) and math.isfinite(float(v))},
    )

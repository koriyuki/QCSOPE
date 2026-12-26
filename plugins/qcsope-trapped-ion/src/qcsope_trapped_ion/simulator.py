"""離子阱結果萃取器（spec §5.5 ``qcsope.channel_extractors``）：Lindblad 主方程式 + 螢光偵測。

Trapped-ion channel extractor: the Lindblad master equation (spin dephasing, motional heating,
spontaneous Raman scattering) from a thermal phonon state along the PIR timeline, a partial trace
over the phonon mode, then the Poisson fluorescence assignment. 物理實體（含 fabrication 抽樣）來自
完整的 ``RealizedDevice``，不是編譯器的已知模型 / the physics uses the full instance.

|1⟩ 是明態（偵測光下散射螢光），|0⟩ 是暗態 / |1⟩ is the bright state, |0⟩ the dark state.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from qcsope.channels.extractors import ProgramOutcome, uncalibrated_frequency_warning
from qcsope.compiler.dialects import ArchitectureProgram
from qcsope.hardware import RealizedDevice
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import build_component, physics_model
from qcsope_trapped_ion.physics import Pulse, evolve

__all__ = ["simulate"]


def simulate(
    program: ArchitectureProgram,
    rd: RealizedDevice,
    env: EnvironmentSample,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> ProgramOutcome:
    """``qcsope.channel_extractors`` entry point（``overrides``：plugin override 通道，spec §5.5）。"""
    system = physics_model("trapped_ion")(rd, env, overrides)
    doc: Mapping[str, Any] = (
        program.physical_ir.doc
    )  # plugin 在 Mojo 核心之外 / plug-ins sit outside the Mojo core
    pulses = [
        Pulse(float(i["t_s"]), float(i["duration_s"]), i) for i in doc["instructions"] if i["op"] != "detect"
    ]
    dets = [i for i in doc["instructions"] if i["op"] == "detect"]
    t_end = max((p.end for p in pulses), default=0.0)
    t_det = min((float(m["t_s"]) for m in dets), default=t_end)
    rho = evolve(system, system.initial_state(), pulses, 0.0, max(t_end, t_det))
    ns, cut = 2**system.n, system.cutoff
    r4 = rho.reshape(ns, cut, ns, cut)
    spin = np.einsum("ajbj->ab", r4)
    phonon = np.real(np.einsum("ajak->jk", r4).diagonal())
    diag = np.clip(np.real(np.diag(spin)), 0.0, None)
    diag = diag / diag.sum()
    n_clbits = program.logical_ir.n_clbits
    order = [(int(m["clbit"]), system.index(str(m["target"]))) for m in dets]
    probs: dict[str, float] = {}
    for idx, p in enumerate(diag):
        if p <= 0.0:
            continue
        bits_in = [(idx >> (system.n - 1 - k)) & 1 for k in range(system.n)]
        branches: list[list[tuple[int, float]]] = []
        for _, k in order:
            e_dark, e_bright = system.assignment[k]
            if bits_in[k] == 0:
                branches.append([(0, 1.0 - e_dark), (1, e_dark)])
            else:
                branches.append([(1, 1.0 - e_bright), (0, e_bright)])
        for combo in itertools.product(*branches):
            bits = ["0"] * n_clbits
            w = float(p)
            for (cb, _), (bit, pb) in zip(order, combo, strict=True):
                bits[cb] = str(bit)
                w *= pb
            key = "".join(bits)
            probs[key] = probs.get(key, 0.0) + w
    effects: set[str] = set()
    for cid, comp in rd.device.components.items():
        if comp.type in ("trapped_ion", "ion_trap", "raman_laser", "fluorescence_detector"):
            effects.update(build_component(rd, cid).effects_included())
    pops = {"trap.mean_phonons_final": float(np.dot(np.arange(cut), phonon))}
    pops["trap.top_level_population"] = float(phonon[-1])
    # 只有 MS 閘用到聲子模 / only MS gates use the phonon mode
    assumed = {float(p.op["mode_frequency_hz"]) for p in pulses if p.op["op"] == "ms_gate"}
    offsets = [
        uncalibrated_frequency_warning(system.trap, "axial_frequency", system.mode_hz, f, t_end)
        for f in sorted(assumed)
    ]
    details: dict[str, Any] = {
        "duration_s": float(doc["metadata"].get("duration_s", t_end)),
        "lamb_dicke": system.eta,
    }
    return ProgramOutcome(
        {k: v for k, v in sorted(probs.items())},
        tuple(sorted(effects)),
        pops,
        {k: float(v) for k, v in details.items() if isinstance(v, int | float) and math.isfinite(float(v))},
        tuple(w for w in offsets if w is not None),
    )

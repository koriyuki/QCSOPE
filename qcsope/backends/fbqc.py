"""FBQC 程式在 T1 引擎上的執行（spec §8.3、§10.5，CP8）/ running FBQC programs on the T1 engine.

把 :class:`~qcsope.compiler.mbqc.MBQCProgram` 轉成 :class:`~qcsope.engines.t1.ExecutablePattern`：
instrument 由 **模擬的真實裝置**（``realized``）萃取，控制設定由編譯器以已知模型合成；因此製程誤差、
損耗與環境漂移都會出現在結果中。
Turns an MBQCProgram into an ExecutablePattern: instruments come from the **simulated true device**,
controls were synthesized by the compiler from the known model, so fabrication error, loss and
environmental drift all show up in the results.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from qcsope.compiler.mbqc import MBQCProgram, _assign_copies
from qcsope.compiler.modules import ModuleInstruments
from qcsope.engines.t1 import (
    AssemblyStep,
    ExecutablePattern,
    FuseStep,
    MeasStep,
    PrepStep,
    T1Engine,
    T1Result,
)
from qcsope.hardware import RealizedDevice
from qcsope.results.decode import SHOT_CLASSES, DecodedShots
from qcsope.rng import make_generator

__all__ = ["executable_pattern", "run_t1", "t1_decoded"]


def executable_pattern(
    prog: MBQCProgram,
    realized: RealizedDevice,
    mods: ModuleInstruments | None = None,
    *,
    sample_env: bool = True,
    independence_assumption: bool = False,
    environment: Any = None,
) -> tuple[ExecutablePattern, ModuleInstruments]:
    """建立 T1 可執行程式 / build the T1 executable.

    Args:
        environment: 固定的 ``EnvironmentSample``（``ExecutionSettings.environment``）：每條軌跡都用它，
            不抽樣 / a fixed environment used by every trajectory (no sampling).
        sample_env: 每條軌跡抽一個 ``EnvironmentSample``（§7.16 規則 3）/ one environment draw per
            trajectory.
        independence_assumption: 每個基元各自抽環境（i.i.d. 近似；須記錄於 manifest）/ per-primitive
            draws (i.i.d. approximation, recorded in the manifest).
    """
    mi = mods if mods is not None else ModuleInstruments(realized, known=realized.known())
    net = prog.network
    sched = prog.schedule
    m = prog.multiplexing
    stages = math.ceil(math.log2(m)) if m > 1 else 0
    eta_sw = mi.switch_transmission() ** stages if stages else 1.0
    # 延遲線透射由被模擬的裝置（含 overrides）重新計算，不用編譯器模型的值 / delay-line transmissions
    # are recomputed on the simulated device (with overrides), not taken from the compiler's model.
    delay_loss: dict[int, float] = {}
    for mid, comp in sched.delay_line.items():
        if comp is not None:
            delay_loss[net.measurements[mid].qubit] = 1.0 - mi.delay_transmission(comp)
    for q, chain in sched.wait_line.items():
        # fusion 前等待夥伴的延遲（可串接）/ delay while waiting for a fusion partner (may chain)
        t = math.prod(mi.delay_transmission(c) for c in chain)
        delay_loss[q] = 1.0 - (1.0 - delay_loss.get(q, 0.0)) * t
    # 節點組裝的重試（§10.5）：存活光子在最壞情況下緩衝 R − 1 個時槽 / node-assembly retries: the
    # surviving photons are buffered for up to R − 1 slots (worst case, fixed schedule)
    node_r = {f.nodes[0]: f.retries for f in net.fusions if f.purpose == "merge" and f.retries > 1}
    merged = {q for f in net.fusions if f.purpose == "merge" and f.nodes[0] in node_r for q in f.qubits}
    for r in net.resource_states:
        if r.node in node_r:
            t_buf = mi.buffer_transmission((node_r[r.node] - 1) * sched.slot_s, sched.buffer_line.get(r.node))
            for q in r.qubits:
                if q not in merged:
                    delay_loss[q] = 1.0 - (1.0 - delay_loss.get(q, 0.0)) * t_buf
    copies = _assign_copies(net)
    steps: list[PrepStep | FuseStep | MeasStep | AssemblyStep] = []
    group: tuple[int, list[PrepStep], list[FuseStep]] | None = None

    def close() -> None:
        nonlocal group
        if group is not None:
            steps.append(AssemblyStep(tuple(group[1]), tuple(group[2]), node_r[group[0]]))
            group = None

    for kind, i in net.steps:
        if kind == "prep":
            r = net.resource_states[i]
            p_h = mi.preparation(r.kind).herald_prob
            loss = tuple(1.0 - eta_sw * (1.0 - delay_loss.get(q, 0.0)) for q in r.qubits)
            st = PrepStep(r.qubits, r.kind, 1.0 - (1.0 - p_h) ** r.multiplexing, loss, r.multiplexing)
            if r.node in node_r:
                if group is None or group[0] != r.node or group[2]:
                    close()
                    group = (r.node, [], [])
                group[1].append(st)
                continue
            close()
            steps.append(st)
        elif kind == "fuse":
            f = net.fusions[i]
            fs = FuseStep(f.qubits, f.kind, (f"f{f.id}x", f"f{f.id}z"))
            if group is not None and f.purpose == "merge" and f.nodes[0] == group[0]:
                group[2].append(fs)
                continue
            close()
            steps.append(fs)
        else:
            close()
            ms = net.measurements[i]
            steps.append(
                MeasStep(
                    ms.qubit,
                    ms.module,
                    ms.basis,
                    ms.angle,
                    ms.x_signals,
                    ms.z_signals,
                    ms.z_const,
                    ms.signal,
                    ms.clbit,
                    copies[ms.id],
                    ms.c_terms,
                )
            )
    close()
    # 與模組 instrument 同一個環境模型（含覆寫）/ the environment model of the module instruments, overrides included
    env_model = mi.env_model
    if environment is None:
        environment = mi.fixed_environment
    sampler = None
    if environment is not None:
        fixed = environment

        def sampler(rng: np.random.Generator) -> Any:
            return fixed

    elif sample_env and env_model.stochastic:
        if independence_assumption:
            # 宣告的 i.i.d. 近似：每次抽樣取平穩分布 / declared i.i.d.: stationary draws

            def sampler(rng: np.random.Generator) -> Any:
                return env_model.sample(rng)

        else:
            # 每條軌跡推進一個 shot 的時間，共享過程在 shot 之間相關（§7.16 規則 3）/ one shot of time
            # per trajectory, so shared processes stay correlated between shots
            stream = env_model.stream(max(sched.duration_s, sched.slot_s))

            def sampler(rng: np.random.Generator) -> Any:
                return stream.draw(rng)

    exe = ExecutablePattern(
        tuple(steps),
        prog.logical_ir.n_clbits,
        mi.preparation,
        mi.fusion,
        mi.measurement,
        sampler,
        independence_assumption,
        prog.logical_ir.name,
    )
    return exe, mi


def run_t1(
    prog: MBQCProgram,
    realized: RealizedDevice,
    shots: int,
    seed: int = 0,
    *,
    max_live: int = 24,
    record: bool = False,
    mods: ModuleInstruments | None = None,
    sample_env: bool = True,
    independence_assumption: bool = False,
    condition_on_heralds: bool = False,
    condition_on_fusions: bool = False,
) -> T1Result:
    """在 T1 上執行 / run on T1.

    ``condition_on_fusions=True`` 隱含 ``condition_on_heralds``（重要性抽樣）/ implies conditioning on
    heralds (importance sampling)."""
    exe, _ = executable_pattern(
        prog, realized, mods, sample_env=sample_env, independence_assumption=independence_assumption
    )
    eng = T1Engine(max_live=max_live, rng=make_generator(int(seed)))
    return eng.run_pattern(
        exe,
        int(shots),
        record=record,
        condition_on_heralds=condition_on_heralds or condition_on_fusions,
        condition_on_fusions=condition_on_fusions,
    )


#: 歸為 ``erased`` 的 T1 中止原因（其餘為 ``aborted_herald``）/ T1 abort reasons counted as ``erased``
ERASURE_ABORTS = frozenset({"loss", "false_herald", "fusion_erased", "measurement_erased"})


def t1_decoded(res: T1Result, n_clbits: int) -> DecodedShots:
    """T1 結果 → DecodedShots（中止的 shot 歸為 aborted_herald 或 erased）/ T1 result → DecodedShots."""
    cls: list[int] = []
    rows: list[list[int]] = []
    for key, n in res.counts.items():
        cls.extend([0] * n)
        rows.extend([[int(c) for c in key]] * n)
    for reason, n in res.aborts.items():
        c = SHOT_CLASSES.index("erased") if reason in ERASURE_ABORTS else SHOT_CLASSES.index("aborted_herald")
        cls.extend([c] * n)
        rows.extend([[-1] * n_clbits] * n)
    bits = np.array(rows, dtype=np.int8).reshape(len(cls), n_clbits)
    return DecodedShots(np.array(cls, dtype=np.int8), bits)


def abort_budget(res: T1Result) -> Mapping[str, float]:
    """各中止原因的比例 / fraction of shots per abort reason."""
    return {k: v / res.shots for k, v in sorted(res.aborts.items())}

"""邏輯錯誤模型（spec §15）：由 FBQC 記憶實驗推導每個邏輯操作的 Pauli 通道。

Logical error model (spec §15): per-logical-operation Pauli channels derived from FBQC memory
experiments.

推導 / derivation (``build_logical_error_model``)::

    RealizedDevice ──device_qec_model──▶ fusion / GHZ-3 / switch / delay physics (T0 → T1 → T2)
        ──d × d × d memory experiment (UF/MWPM, latency feedback)──▶ per-shot failures:
              primal spatial cut → logical X,  dual spatial cut → logical Z,  both → Y
              primal / dual time cut → error of a ZZ / XX lattice-surgery parity measurement
        ──(d+2) run──▶ threshold verdict (QEC-W001 when above)
        ──mx measurement instrument at π/4 + GHZ-3 Pauli rates──▶ p_inj ──(15-to-1: 35 p³)──▶ T
        ──run bundles under run_dir──▶ derived_from

建模選擇（皆記錄於 trace）/ modelling choices (all recorded in the trace):

* 一個邏輯週期 = d 層 fusion；idle = 開放邊界 d × d patch（:func:`qcsope.qec.blocks.identity_block`）
  的 T2 模擬，換算成一個週期；週期環面的記憶實驗只用於閾值判定與 p_logical 摘要 / one logical cycle =
  d fusion layers; idle = T2 simulation of an open-boundary patch, scaled to one cycle; the periodic
  memory experiment only gives the threshold verdict and the p_logical summary.
* H = 時間方向 domain wall 區塊（:func:`qcsope.qec.blocks.hadamard_block`，max(d, 3) 層）、S = domain
  wall + twist（Y 量測）區塊（:func:`qcsope.qec.blocks.phase_block`，2d 層）的 T2 模擬 / H and S:
  T2 simulations of the domain-wall block and of the domain-wall-plus-twist block.
* CNOT = lattice surgery 區塊（:func:`qcsope.qec.blocks.cnot_block`，2 個週期）的 T2 模擬：由 6-ring
  fusion 圖樣推導 syndrome 圖與 membrane，以裝置的 fusion 錯誤抽樣、解碼，得到輸出上的 2-qubit
  Pauli 通道 / CNOT: T2 simulation of the lattice-surgery block (2 cycles) — syndrome graph and
  membranes derived from the fusion pattern, sampled with the device's fusion errors and decoded
  into the output two-qubit Pauli channel.
* 量測 = 以時間方向開放邊界結束的 patch（:func:`qcsope.qec.blocks.measure_block`，單 qubit 量測）的
  T2 模擬，解碼後被量測 membrane 的翻轉 = Z 量測前的 X 錯誤 / measurement: T2 simulation of a patch
  ended by a time-like open boundary; a decoded flip of the measured membrane is an X error.
* T = magic state 注入（1 個週期）+ 機率 1/2 的 S 修正（S 區塊的 T2 通道）；注入態的錯誤
  p_inj = 靜態旋轉 ``dr_rotate(π/4)`` 的錯誤（instrument，扣除 erasure 後重試）+ GHZ-3 qubit 的 Pauli
  錯誤率總和；twirl 後為 Z 錯誤。15-to-1 蒸餾（Bravyi & Kitaev 2005）：p_out = 35 p³，接受率 1 − 15p。
  T by injection (1 cycle) + the S correction (the S block's channel) with probability 1/2; p_inj =
  the error of the static ``dr_rotate(π/4)`` instrument (erasures retried) + the GHZ-3 qubit Pauli
  rates; a Z error after twirling. 15-to-1 distillation: p_out = 35 p³, acceptance 1 − 15p.
* 不同操作與不同 patch 的邏輯錯誤彼此獨立（丟棄 ``logical_error_temporal_correlation``）/ logical
  errors are independent between operations and patches.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from qcsope.channels.extraction import Instrument
from qcsope.channels.primitives import PreparationInstrument
from qcsope.compiler.fusion import DETECTORS, FUSION_PRIMITIVE, PHOTONS, HardwareResourceReport
from qcsope.compiler.modules import ModuleInstruments
from qcsope.compiler.provenance import lattice_trace
from qcsope.engines.t3.pauli import PauliChannel
from qcsope.errors import coded_warning
from qcsope.frontend.ir import LogicalIR, LogicalOp
from qcsope.hardware import RealizedDevice
from qcsope.logical.lowering import lower_ir, op_cost
from qcsope.physics.literature import literature_manifest_fields
from qcsope.physics.models import excluded_effects, source_wavelength, validity_manifest_fields
from qcsope.provenance.manifest import run_manifest
from qcsope.provenance.trace import ApproximationStep, ProvenanceTrace
from qcsope.provenance.vocabulary import check_effects
from qcsope.qec.blocks import (
    BlockErrorModel,
    LogicalBlock,
    block_error_model,
    cnot_block,
    hadamard_block,
    identity_block,
    measure_block,
    phase_block,
    sample_block_channel,
    sample_block_readout,
)
from qcsope.qec.decoders import Decoder, MWPMDecoder, UnionFindDecoder
from qcsope.qec.errors import ASSEMBLY_ASSUMED_IDEAL
from qcsope.qec.experiment import (
    DeviceQECModel,
    LogicalFailureSamples,
    check_shots,
    device_qec_model,
    lattice_model,
    logical_failure_samples,
    memory_warnings,
    threshold_verdict,
)
from qcsope.qec.lattice import FBQCLattice, Resource, build_fbqc_lattice
from qcsope.results.bundle import save_document_run
from qcsope.results.resources import LogicalResourceReport
from qcsope.results.result import Estimate
from qcsope.rng import make_generator

__all__ = [
    "FACTORY_15TO1_CYCLES",
    "FACTORY_15TO1_PATCHES",
    "OP_KEYS",
    "LogicalErrorModel",
    "LogicalResourceReport",
    "PatchCost",
    "build_logical_error_model",
    "distill_15to1",
]

OP_KEYS = ("idle", "h", "s", "cnot", "t", "measure")
#: 每個操作的邏輯週期數（量測為一層 = 1/d 週期，於建立時換算）/ logical cycles per op.
# T = 注入 1 個週期 + 機率 1/2 的 S 區塊（2d 層 = 2 個週期）→ 期望 2 個週期；H、S、CNOT、量測取區塊層數
# T = one injection cycle + the S block (2d layers = 2 cycles) with probability 1/2 → 2 cycles on
# average; H, S, CNOT and measurement from the block layers
_CYCLES = {"idle": 1.0, "t": 2.0}
#: 15-to-1 工廠的大小（建模假設：16 個 patch，6 個週期；與 Litinski 2019 的緊湊區塊同一量級）/
#: size of a 15-to-1 factory (modelling assumption of the same order as Litinski 2019's blocks).
FACTORY_15TO1_PATCHES = 16
FACTORY_15TO1_CYCLES = 6.0
W001 = coded_warning(
    "QEC-W001",
    "above threshold — 邏輯錯誤模型由高於閾值的參數得到",
    "the logical error model comes from above-threshold parameters",
    "先降低損耗與 fusion 失敗率（noise budget 列出最大的來源）；高於閾值時，加大碼距只會使 p_L 變大",
    "lower the loss and the fusion failures first (the noise budget lists the largest sources); above "
    "threshold a larger code distance only raises p_L",
)
W002 = coded_warning(
    "QEC-W002",
    "threshold inconclusive — 碼距 d 與 d+2 的差異不顯著",
    "d vs d+2 not significant",
    "提高建立邏輯錯誤模型的 shot 數，直到 d 與 d+2 的信賴區間分開",
    "use more shots for the logical error model until the confidence intervals of d and d+2 separate",
)
_DECODERS: dict[str, type[Decoder]] = {"union_find": UnionFindDecoder, "mwpm": MWPMDecoder}
_DISTILLATIONS = ("none", "15to1")


def distill_15to1(p_in: float) -> tuple[float, float]:
    """15-to-1 蒸餾（Bravyi & Kitaev, PRA 71, 022316 (2005)）→ (p_out, 接受率) / (p_out, acceptance)."""
    return min(0.5, 35.0 * p_in**3), max(0.0, 1.0 - 15.0 * p_in)


@dataclass(frozen=True, slots=True)
class PatchCost:
    """一個邏輯 patch 在一個週期（d 層）內的硬體用量 / hardware use of one patch for one cycle.

    Attributes:
        fusions: 物理 fusion 數：晶格（(2,2) 編碼時每個編碼 fusion = 4 個）加組裝 / physical fusions: the
            lattice's (4 per encoded fusion) plus the assembly's.
        photons: GHZ-3 態的光子數，全部由 fusion（RHG 另有單光子量測）消耗 / photons of the GHZ-3 states, all
            consumed by fusions (and by the single-photon measurements of an RHG lattice).
        resource_states: 資源態數 / resource states.
        generators: 同時運作的 GHZ-3 產生器（光源）數，含多工 / concurrent GHZ-3 generators incl.
            multiplexing.
        multiplexing: 每個 GHZ-3 位置的產生器數 M / generators per GHZ-3 slot.
        ghz3_states: GHZ-3 態數 / GHZ-3 states.
        assembly_fusions: 把 GHZ-3 連成資源態的 fusion 數（每個都成功時的下限）/ fusions that join GHZ-3
            states into resource states (a lower bound: every one succeeds).
    """

    fusions: int
    photons: int
    resource_states: int
    generators: int
    multiplexing: int
    ghz3_states: int = 0
    assembly_fusions: int = 0

    @staticmethod
    def of(lattice: FBQCLattice, multiplexing: int) -> PatchCost:
        # RHG 的光子由單 qubit 量測，不是 fusion / an RHG lattice measures its photons one by one
        own = 0 if lattice.resource == "rhg" else lattice.n_photons // 2
        ghz3, joins = lattice.n_ghz3, lattice.n_assembly_fusions
        m = int(multiplexing)
        per_layer = math.ceil(ghz3 / lattice.rounds)
        rs = max(1, lattice.n_resource_states)
        return PatchCost(own + joins, 3 * ghz3, rs, per_layer * m, m, ghz3, joins)

    def photons_generated(self, fusion_kind: str) -> int:
        """光源每個 patch·週期產生的光子數：每次 GHZ-3 嘗試 6 個（成功時留下 3 個）× M，加上每個 boosted fusion 的輔助
        光子 / photons the sources emit per patch-cycle: 6 per GHZ-3 attempt (3 remain on success) × M, plus
        the ancillas of each boosted fusion."""
        anc = PHOTONS[FUSION_PRIMITIVE.get(fusion_kind, "fusion_II")]
        return PHOTONS["ghz3_heralded"] * self.ghz3_states * self.multiplexing + anc * self.fusions


@dataclass(frozen=True, slots=True)
class LogicalErrorModel:
    """邏輯錯誤模型（spec §15）/ the logical error model.

    Attributes:
        per_op: ``"idle"``（每個週期）、``"h"``、``"s"``、``"cnot"``、``"t"``、``"measure"`` 的 Pauli
            通道 / Pauli channel per logical op.
        distillation: T 狀態蒸餾 / T-state distillation.
        time_per_op_s: 每個操作的時間 / time per op.
        derived_from: 使用的記憶實驗 run bundle id / run-bundle ids of the QEC experiments used.
        d, resource: 碼距與資源態網路 / distance and network.
        cycle_s: 一個邏輯週期（d 層）/ one logical cycle.
        verdict: ``below``、``above``、``inconclusive`` 或 ``ideal``。
        p_injection: 注入態錯誤率 / injected-state error.
        p_t: T 閘使用的 magic state 錯誤率（蒸餾後）/ magic-state error after distillation.
        distillation_acceptance: 15-to-1 的接受率 / 15-to-1 acceptance.
        injection_attempts: 每次注入的平均嘗試數（erasure 重試）/ mean attempts per injection.
        patch: 每個 patch·週期的硬體用量 / hardware per patch-cycle.
        op_sources: 每個操作通道 → run bundle id / channel → bundle ids.
        traces: 每個操作通道的 provenance trace / provenance trace per channel.
        summary: 報告用數值 / numbers for reports.
        bundle_root: run bundle 的根目錄 / bundle root directory.
        synthesis_epsilon: 任意角度的合成誤差 / synthesis error of arbitrary angles.
        fusion_kind: 晶格使用的 fusion 模組 / the fusion module the lattice uses.
    """

    per_op: Mapping[str, PauliChannel]
    distillation: Literal["none", "15to1"]
    time_per_op_s: Mapping[str, float]
    derived_from: tuple[str, ...]
    d: int = 3
    resource: str = "ring6_encoded22"
    cycle_s: float = 3 * 12.5e-9
    verdict: str = "ideal"
    p_injection: float = 0.0
    p_t: float = 0.0
    distillation_acceptance: float = 1.0
    injection_attempts: float = 1.0
    patch: PatchCost = field(default_factory=lambda: PatchCost(0, 0, 0, 0, 1))
    op_sources: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    traces: Mapping[str, ProvenanceTrace] = field(default_factory=dict)
    summary: Mapping[str, float] = field(default_factory=dict)
    bundle_root: str = ""
    synthesis_epsilon: float = 1e-4
    fusion_kind: str = "II_boosted"

    # -- constructors ------------------------------------------------------------------------------
    @staticmethod
    def ideal(
        d: int = 3,
        layer_period_s: float = 12.5e-9,
        resource: Resource = "ring6_encoded22",
        distillation: Literal["none", "15to1"] = "none",
    ) -> LogicalErrorModel:
        """邏輯錯誤率為 0 的模型（AC-12.2 的理想極限）/ the zero-error model (AC-12.2)."""
        per_op = {k: PauliChannel.identity(2 if k == "cnot" else 1) for k in OP_KEYS}
        cycle = d * layer_period_s
        lat = build_fbqc_lattice(d, d, resource)
        return LogicalErrorModel(
            per_op,
            distillation,
            _times(cycle, d),
            (),
            d,
            resource,
            cycle,
            "ideal",
            patch=PatchCost.of(lat, 1),
            synthesis_epsilon=0.0,  # 理想：任意角度也精確 / ideal: arbitrary angles are exact too
        )

    # -- warnings ----------------------------------------------------------------------------------
    @property
    def above_threshold(self) -> bool:
        return self.verdict == "above"

    def warnings(self) -> tuple[str, ...]:
        """Result manifest 的警告（spec §15）/ warnings for the result manifest."""
        if self.verdict == "ideal":
            return ()
        coded = {"above": (W001,), "inconclusive": (W002,)}.get(self.verdict, ())
        return (*coded, ASSEMBLY_ASSUMED_IDEAL)

    # -- per-op noise ------------------------------------------------------------------------------
    def cycles(self, key: str) -> float:
        return self.time_per_op_s.get(key, 0.0) / self.cycle_s if self.cycle_s > 0 else 0.0

    def _idle(self, cycles: float, cache: dict[float, PauliChannel]) -> PauliChannel:
        if cycles not in cache:
            cache[cycles] = self.per_op["idle"].power(cycles)
        return cache[cycles]

    def op_channels(
        self, op: LogicalOp, n_qubits: int, cache: dict[float, PauliChannel] | None = None
    ) -> list[tuple[tuple[int, ...], PauliChannel]]:
        """一個降階操作的錯誤通道（含其他 qubit 的 idle）/ channels of one lowered op incl. idle."""
        cache = {} if cache is None else cache
        cost = op_cost(op, self.synthesis_epsilon)
        if cost.key == "pauli":
            return []
        out: list[tuple[tuple[int, ...], PauliChannel]] = []
        q = op.qubits
        if cost.key == "rz_synth":
            ch = (
                self.per_op["t"]
                .power(cost.t_count)
                .then(PauliChannel.from_xyz(0.0, 0.0, cost.synthesis_error))
            )
            out.append(((q[0],), ch))
            dur = self.cycles("t") * cost.t_count
        else:
            ch = self.per_op[cost.key]
            if cost.s_count:
                ch = ch.then(self.per_op["s"])
            out.append((tuple(q), ch))
            dur = self.cycles(cost.key) + (self.cycles("s") if cost.s_count else 0.0)
        if dur > 0:
            idle = self._idle(dur, cache)
            if idle.error_probability > 0:
                out.extend(((k,), idle) for k in range(n_qubits) if k not in q)
        return out

    def noise(self, lowered: LogicalIR) -> Any:
        """T3 引擎的 noise 函式 / the noise function for the T3 engine."""
        cache: dict[float, PauliChannel] = {}
        # Clifford+T 序列大量重複同一個操作：依 (名稱, qubit, 參數) 共用通道清單 / Clifford+T sequences
        # repeat the same op many times: share the channel list per (name, qubits, params)
        memo: dict[
            tuple[str, tuple[int, ...], tuple[float, ...]], list[tuple[tuple[int, ...], PauliChannel]]
        ] = {}
        per: list[list[tuple[tuple[int, ...], PauliChannel]]] = []
        for op in lowered.ops:
            key = (op.name, tuple(op.qubits), tuple(op.params))
            got = memo.get(key)
            if got is None:
                got = memo[key] = self.op_channels(op, lowered.n_qubits, cache)
            per.append(got)

        def fn(i: int, op: LogicalOp) -> list[tuple[tuple[int, ...], PauliChannel]]:
            del op
            return per[i]

        return fn

    # -- time and resources ------------------------------------------------------------------------
    def op_time_s(self, op: LogicalOp) -> float:
        cost = op_cost(op, self.synthesis_epsilon)
        if cost.key == "pauli":
            return 0.0
        if cost.key == "rz_synth":
            return self.time_per_op_s["t"] * cost.t_count
        return self.time_per_op_s[cost.key] + (self.time_per_op_s["s"] if cost.s_count else 0.0)

    def total_resources(self, circuit: LogicalIR) -> HardwareResourceReport:
        """電路同時需要的硬體（spec §15、§10.5）：峰值 patch 數 × 每個 patch 每層的 GHZ-3 產生器（含多工）、
        fusion 模組與探測器；有 T 閘時加一個注入用的量測模組。數量與 FBQC 編譯器的
        :class:`HardwareResourceReport` 同一套計數（每個產生器 6 個光源與 6 個預告探測器、每個 fusion
        基元的輔助光子與探測器）。總量（光子、fusion、週期、magic state）見 :meth:`logical_resources`。
        The hardware a circuit needs at once (spec §15, §10.5): peak patches × each patch's per-layer
        GHZ-3 generators (incl. multiplexing), fusion modules and detectors, plus one measurement module
        for injection when there are T gates; counted as the FBQC compiler counts. Totals over the run
        are in :meth:`logical_resources`.
        """
        rep = self.logical_resources(circuit)
        p = self.patch
        peak = rep.peak_patches
        mux = max(1, p.multiplexing)
        gens = peak * p.generators
        slots = peak * (p.generators // mux)
        fus = peak * math.ceil(p.fusions / max(1, self.d))
        prim = FUSION_PRIMITIVE.get(self.fusion_kind, "fusion_II")
        mmods = {"injection": 1} if rep.t_count else {}
        anc = fus * PHOTONS[prim]
        det = gens * 6 + fus * DETECTORS[prim] + 2 * sum(mmods.values())
        return HardwareResourceReport(
            gens * 6 + anc,
            {"ghz3": gens},
            slots * (mux - 1),
            det,
            {self.fusion_kind: fus},
            mmods,
            0,
            0.0,
            anc,
        )

    def logical_resources(self, circuit: LogicalIR) -> LogicalResourceReport:
        """電路在整個執行中的資源總量（依序排程；所有邏輯 qubit 全程存在）/ resource totals of a
        circuit over the run (sequential schedule; all logical qubits live throughout)."""
        low = circuit if circuit.metadata.get("lowered_to") == "clifford+t" else lower_ir(circuit)[0]
        n = low.n_qubits
        patch_cycles = 0.0
        cycles = 0.0
        t_count = 0
        has_cnot = False
        for op in low.ops:
            cost = op_cost(op, self.synthesis_epsilon)
            c = self.op_time_s(op) / self.cycle_s if self.cycle_s > 0 else 0.0
            cycles += c
            extra = 1 if cost.key == "cnot" else 0
            has_cnot |= cost.key == "cnot"
            patch_cycles += c * (n + extra)
            t_count += cost.t_count
        magic = t_count * self.injection_attempts
        factories = 0
        if self.distillation == "15to1" and t_count:
            per_t = 15.0 / max(self.distillation_acceptance, 1e-12)
            magic = t_count * per_t * self.injection_attempts
            patch_cycles += t_count * per_t / 15.0 * FACTORY_15TO1_PATCHES * FACTORY_15TO1_CYCLES
            factories = FACTORY_15TO1_PATCHES
        peak = n + (1 if has_cnot else 0) + factories
        p = self.patch
        return LogicalResourceReport(
            logical_qubits=n,
            peak_patches=peak,
            cycles=cycles,
            machine_time_s=cycles * self.cycle_s,
            photons=patch_cycles * p.photons,
            photons_generated=patch_cycles * p.photons_generated(self.fusion_kind),
            fusions=patch_cycles * p.fusions,
            resource_states=patch_cycles * p.resource_states,
            sources=peak * p.generators,
            t_count=t_count,
            magic_states=magic,
            distillation=self.distillation,
            ghz3_states=patch_cycles * p.ghz3_states,
            assembly_fusions=patch_cycles * p.assembly_fusions,
            not_modelled=(ASSEMBLY_ASSUMED_IDEAL,),
        )

    # -- provenance --------------------------------------------------------------------------------
    def op_trace(
        self, keys: str | Sequence[str], op_index: int | None = None, logical_op: str | None = None
    ) -> ProvenanceTrace:
        """一個或多個操作通道合併的 trace（T0 → T1 → T2 → T3）：元件、參數、instrument 與效應取聯集，
        最後一步（T2 → T3）的丟棄資訊取聯集。The trace of one or several channels merged: union of
        components, parameters, instruments and effects; the final T2 → T3 step unions the discarded
        information."""
        ks = [keys] if isinstance(keys, str) else list(keys)
        parts = [self.traces[k] for k in ks]
        base = parts[0]

        def union(items: Sequence[Sequence[Any]]) -> tuple[Any, ...]:
            out: list[Any] = []
            for seq in items:
                out.extend(x for x in seq if x not in out)
            return tuple(out)

        last = base.approximations[-1]
        discarded = union([p.approximations[-1].discarded for p in parts])
        step = ApproximationStep(
            last.from_tier,
            last.to_tier,
            last.method,
            discarded,
            last.error_bound,
            "; ".join(p.approximations[-1].justification for p in parts),
        )
        params: list[Any] = []
        seen: set[str] = set()
        for p in parts:
            for prm in p.params:
                if prm.path not in seen:
                    seen.add(prm.path)
                    params.append(prm)
        fid: dict[str, str] = {}
        for p in parts:
            fid.update(dict(p.fidelity_levels))
        return ProvenanceTrace(
            op_index,
            logical_op or "+".join(ks),
            union([p.components for p in parts]),
            "+".join(p.compiled_path_id for p in parts),
            tuple(params),
            union([p.effects_included for p in parts]),
            union([p.effects_excluded for p in parts]),
            union([p.instrument_hashes for p in parts]),
            (*base.approximations[:-1], step),
            union([p.independence_assumptions for p in parts]),
            base.twin_level,
            fid,
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "qcsope.logical_error_model/0.1",
            "d": self.d,
            "resource": self.resource,
            "distillation": self.distillation,
            "verdict": self.verdict,
            "cycle_s": self.cycle_s,
            "per_op": {k: v.to_json() for k, v in self.per_op.items()},
            "time_per_op_s": dict(self.time_per_op_s),
            "derived_from": list(self.derived_from),
            "op_sources": {k: list(v) for k, v in self.op_sources.items()},
            "p_injection": self.p_injection,
            "p_t": self.p_t,
            "distillation_acceptance": self.distillation_acceptance,
            "injection_attempts": self.injection_attempts,
            "patch": asdict(self.patch),
            "summary": dict(self.summary),
            "bundle_root": self.bundle_root,
        }


def _block_layers(d: int) -> dict[str, int]:
    """邏輯區塊的層數（與 :mod:`qcsope.qec.blocks` 的建構一致）/ fusion layers of the logical blocks."""
    return {"h": max(d, 3), "s": 2 * d, "cnot": 2 * d, "measure": 1 if d >= 3 else 3}


def _times(cycle: float, d: int) -> dict[str, float]:
    out = {k: v * cycle for k, v in _CYCLES.items()}
    out.update({k: n * cycle / d for k, n in _block_layers(d).items()})
    return out


# ------------------------------------------------------------------------------ run bundles
def _save_bundle(
    root: Path,
    manifest: Mapping[str, Any],
    payload: Mapping[str, Any],
    trace: ProvenanceTrace,
    payload_name: str = "memory",
    realized: RealizedDevice | None = None,
) -> str:
    """以 §21.1 Run Bundle 配置寫出 T2 模擬（與 ``Result.save`` 同一套檔案，外加 ``qec/<名稱>.json``）
    / write a T2 simulation in the §21.1 run-bundle layout (the same files as ``Result.save`` plus
    ``qec/<name>.json``)."""
    # bundle id 只依物理設定（不含執行環境與時間）/ the id depends on the physical setup only
    volatile = {"wall_time_s", "git_commit", "python", "numpy", "stim", "platform"}
    key = json.dumps(
        {k: manifest[k] for k in sorted(manifest) if k not in volatile}, sort_keys=True, default=str
    )
    bid = "qec-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    man = json.loads(json.dumps({**manifest, "id": bid, "run_id": bid, "kind": "qec"}, default=str))
    body = {k: v for k, v in payload.items() if k != "schema"}
    # spec §21.1：provenance.jsonl 每行一個 ProvenanceTrace；晶格模擬本身是一個操作（完整近似鏈
    # physics → T0 → T1 → T2，SPEC-PROV-003）/ one ProvenanceTrace per line; the lattice simulation is
    # the one operation (full chain physics → T0 → T1 → T2)
    save_document_run(
        root / bid,
        man,
        {"experiment": payload_name, "payload_schema": payload.get("schema"), **body},
        realized=realized,
        traces=(trace,),
        documents={f"qec/{payload_name}.json": json.loads(json.dumps(payload))},
        log=({"event": "done", "experiment": payload_name, "run_id": bid},),
    )
    return bid


def _digest(*parts: Any) -> str:
    """數值（取 12 位小數，不受捨入誤差影響）與文字的 SHA-256 / SHA-256 of numbers (12 decimals, so
    round-off does not matter) and text."""

    def plain(x: Any) -> Any:
        if isinstance(x, np.ndarray | float | np.floating):
            return (np.round(np.asarray(x, dtype=float), 12) + 0.0).tolist()
        if isinstance(x, tuple | list):
            return [plain(y) for y in x]
        return x if x is None or isinstance(x, str | bool) else int(x)

    return "sha256:" + hashlib.sha256(json.dumps(plain(parts)).encode("utf-8")).hexdigest()


def _rates(s: LogicalFailureSamples) -> dict[str, float]:
    ps, ds = s.spatial()
    tp, td = s.temporal()
    n = max(1, s.shots)
    return {
        "p_x": float(np.sum(ps & ~ds)) / n,
        "p_z": float(np.sum(~ps & ds)) / n,
        "p_y": float(np.sum(ps & ds)) / n,
        "p_time_primal": float(np.sum(tp)) / n,
        "p_time_dual": float(np.sum(td)) / n,
    }


def _bundle(
    root: Path,
    device: RealizedDevice,
    s: LogicalFailureSamples,
    lattice: FBQCLattice,
    decoder: Decoder,
    seed: int,
    fusion_kind: str,
    wall_time_s: float,
    layer_period_s: float,
    instruments: Sequence[Instrument | PreparationInstrument],
    settings: Mapping[str, Any],
) -> tuple[str, Estimate]:
    ps, ds = s.spatial()
    k = int(np.sum(ps | ds))
    p_l = Estimate.proportion(k, s.shots)
    pe, pf = s.lattice_model.marginals()
    manifest = {
        **device.manifest_fields(),
        "tier": "T2",
        "abstraction_level": "syndrome",
        "experiment": "fbqc_memory",
        "d": lattice.d,
        "rounds": lattice.rounds,
        "resource": lattice.resource,
        "decoder": decoder.name,
        "fusion_kind": fusion_kind,
        # 裝置之外決定結果的輸入：單次執行的覆寫，與實際抽樣的錯誤模型 / the inputs beyond the device:
        # per-run overrides and the error model that was sampled
        **({"execution_settings": dict(settings)} if settings else {}),
        "error_model_hash": _digest(
            s.lattice_model.joint,
            [
                (g.p_event, g.effect, g.cause, np.asarray(g.p_conditional), len(g.edges))
                for g in s.lattice_model.groups
            ],
            s.lattice_model.iid,
        ),
        "seed": int(seed),
        "shots_requested": s.shots,
        "shots_completed": s.shots,
        **literature_manifest_fields(device.device, memory_warnings(float(pe.mean()), lattice.resource)),
        **validity_manifest_fields(device, source_wavelength(device)),  # spec §7.17
        "wall_time_s": wall_time_s,
        # 每個 shot 一層一個 pump 週期 / one pump period per layer per shot
        "simulated_machine_time_s": s.shots * lattice.rounds * layer_period_s,
    }
    payload = {
        "schema": "qcsope.qec_memory/0.1",
        "p_logical": p_l.to_json(),
        **_rates(s),
        "mean_p_erase": float(pe.mean()),
        "mean_p_flip": float(pf.mean()),
        "decoder_latency": s.latency.to_json(),
        "lattice": lattice.summary(),
    }
    trace = lattice_trace(
        device,
        "fbqc_memory",
        f"fbqc_memory:{lattice.resource}:d{lattice.d}",
        instruments,
        s.lattice_model.trace,
        tuple(s.lattice_model.independence_assumptions),
    )
    return _save_bundle(root, run_manifest(manifest), payload, trace, realized=device), p_l


_BLOCK_STEP = ApproximationStep(
    "T2",
    "T2",
    "logical_block_sampling",
    ("fine_grained_timing_correlations",),
    justification=(
        "block outcomes sampled from the memory experiment's fusion joint averaged over fusions (per-layer "
        "buffering variation dropped); boundary single-qubit measurements given the fusion-outcome marginal "
        "(conservative); lattice-wide drift groups transferred; ports read out perfectly (Bombin et al. 2023)"
    ),
)


def _block_bundle(
    root: Path,
    device: RealizedDevice,
    block: LogicalBlock,
    resource: str,
    model: BlockErrorModel,
    settings: Mapping[str, Any],
    errors: Mapping[str, float],
    shots: int,
    decoder: Decoder,
    seed: int,
    fusion_kind: str,
    wall_time_s: float,
    layer_period_s: float,
    instruments: Sequence[Instrument | PreparationInstrument],
    lattice_steps: Sequence[ApproximationStep],
    warnings: tuple[str, ...],
) -> str:
    """邏輯區塊 T2 模擬的 run bundle / run bundle of a logical-block simulation."""
    manifest = {
        **device.manifest_fields(),
        "tier": "T2",
        "abstraction_level": "syndrome",
        "experiment": f"fbqc_logical_block:{block.name}",
        "d": block.d,
        "rounds": block.layers,
        "resource": resource,
        "decoder": decoder.name,
        "fusion_kind": fusion_kind,
        **({"execution_settings": dict(settings)} if settings else {}),
        "error_model_hash": _digest(
            model.joint, model.single, model.groups, model.joint_long, model.groups_long_conditional
        ),
        "seed": int(seed),
        "shots_requested": shots,
        "shots_completed": shots,
        **literature_manifest_fields(device.device, warnings),
        **validity_manifest_fields(device, source_wavelength(device)),  # spec §7.17
        "wall_time_s": wall_time_s,
        "simulated_machine_time_s": shots * block.layers * layer_period_s,
    }
    payload = {
        "schema": "qcsope.qec_block/0.1",
        "block": block.name,
        "correlators": block.stabilizer_strings(),
        "distance": block.distance(),
        "syndrome_graph": {"nodes": block.graph.n_nodes, "edges": block.graph.n_edges},
        "output_pauli_errors": dict(errors),
        "p_logical": {
            "value": (pl := float(sum(errors.values()))),
            "stderr": float(np.sqrt(pl * (1.0 - pl) / max(shots, 1))),
            "shots": shots,
        },
    }
    trace = lattice_trace(
        device,
        "fbqc_logical_block",
        f"fbqc_logical_block:{block.name}:d{block.d}",
        instruments,
        (*lattice_steps, _BLOCK_STEP),
    )
    return _save_bundle(root, run_manifest(manifest), payload, trace, "block", realized=device)


# ------------------------------------------------------------------------------ build
def _injection_error(
    mi: ModuleInstruments, prep_pauli: tuple[float, float, float]
) -> tuple[float, float, Any]:
    """(p_inj, 平均嘗試數, 旋轉 instrument)：magic state 由量測模組的靜態旋轉 ``dr_rotate(π/4)``
    （spec §9.4，:meth:`ModuleInstruments.rotation`）把 T 本徵態轉到計算基底；p_inj = 旋轉後落在錯誤
    基底態的條件機率（erasure 重試）+ GHZ-3 qubit 的 Pauli 錯誤率。
    (p_inj, mean attempts, rotation instrument): the magic state comes from the static rotation
    ``dr_rotate(π/4)`` of a measurement module, which maps the T eigenstates to the computational
    basis; p_inj = the conditional probability of landing in the wrong basis state (erasures retried)
    + the GHZ-3 qubit Pauli rates."""
    kind = next((k for k in ("mx_eo", "mx_static") if k in mi.inv.measurement), None)
    if kind is None:
        return min(0.5, max(0.0, sum(prep_pauli))), 1.0, None
    rot = mi.rotation(kind, math.pi / 4)
    wrong, erased = [], []
    for s in (0, 1):
        v = np.array([1.0, (-1) ** s * np.exp(1j * math.pi / 4)], dtype=np.complex128) / math.sqrt(2)
        out = np.zeros(2)
        for k in rot.outcomes["ok"]:
            amp = k @ v
            out += np.abs(amp) ** 2
        p_ok = float(out.sum())
        wrong.append(float(out[1 - s]) / max(p_ok, 1e-300))
        # 迹保持的 instrument 數值上可能給 p_ok = 1 + ~1e-16；erasure 機率夾在 ≥ 0 / a trace-preserving
        # instrument can give p_ok = 1 + ~1e-16 numerically; the erasure probability is clamped to ≥ 0
        erased.append(max(0.0, 1.0 - p_ok))
    attempts = 1.0 / max(1e-12, 1.0 - float(np.mean(erased)))
    # 數值萃取的機率可能有 ~1e-17 的負值；機率夾到 [0, 0.5] / numerically extracted probabilities
    # can be ~1e-17 negative; clamp the probability to [0, 0.5]
    p = float(np.mean(wrong)) + float(sum(prep_pauli))
    return min(0.5, max(0.0, p)), attempts, rot


def _trace(
    key: str,
    device: RealizedDevice,
    instruments: Sequence[Any],
    lattice_trace: Sequence[ApproximationStep],
    bundles: Sequence[str],
    justification: str,
    extra_discarded: tuple[str, ...] = (),
) -> ProvenanceTrace:
    comps: list[str] = []
    params: list[Any] = []
    hashes: list[str] = []
    effects: list[str] = []
    fid: dict[str, str] = {}
    first: tuple[ApproximationStep, ...] = ()
    for ins in instruments:
        if ins is None:
            continue
        comps.extend(c for c in ins.provenance.component_ids if c not in comps)
        params.extend(ins.params)
        hashes.append(
            ins.preparation_hash() if isinstance(ins, PreparationInstrument) else ins.instrument_hash()
        )
        effects.extend(e for e in ins.effects_included if e not in effects)
        fid.update(dict(ins.provenance.fidelity_levels))
        if not first and ins.approximations:
            first = tuple(ins.approximations)
    effects.extend(e for e in ("switch_loss", "delay_line_loss", "decoder_latency") if e not in effects)
    step = ApproximationStep(
        "T2",
        "T3",
        "logical_channel",
        ("syndrome_history", "logical_error_temporal_correlation", *extra_discarded),
        justification=justification,
    )
    return ProvenanceTrace(
        None,
        key,
        tuple(comps),
        f"fbqc_logical:{key}:" + ",".join(bundles),
        tuple(params),
        check_effects(effects),  # 未登錄詞彙報錯，不靜默過濾 / undefined terms raise (§27.H)
        excluded_effects(device, comps, effects),
        tuple(hashes),
        (*first, *lattice_trace, step),
        ("logical errors independent between operations and patches",),
        device.twin_level,
        fid,
    )


def build_logical_error_model(
    device: RealizedDevice,
    d: int = 3,
    decoder: Decoder | str | None = None,
    shots: int = 2000,
    *,
    resource: Resource = "ring6_encoded22",
    distillation: Literal["none", "15to1"] = "none",
    fusion_kind: str = "II_boosted",
    seed: int = 0,
    run_dir: str | Path = "runs",
    synthesis_epsilon: float = 1e-4,
    model: DeviceQECModel | None = None,
    mods: ModuleInstruments | None = None,
) -> LogicalErrorModel:
    """由裝置推導邏輯錯誤模型（spec §15）/ derive the logical error model from a device.

    Args:
        device: 模擬的裝置實體 / the simulated device instance.
        d: 碼距；另以 d + 2 執行一次以判定是否低於閾值 / distance; a d + 2 run decides the verdict.
        decoder: :class:`Decoder` 或 ``"union_find"`` / ``"mwpm"``（預設 UF）。
        shots: 每個記憶實驗的 shot 數 / shots per memory experiment.
        run_dir: 記憶實驗 run bundle 寫入的目錄 / where the memory-experiment bundles are written.
        model: 預先計算的 :class:`DeviceQECModel`（重用）/ a precomputed device model.

    Raises:
        ValueError: ``shots`` < 1、``synthesis_epsilon`` 不在 (0, 1)，或未知的解碼器、蒸餾方式、fusion 種類 /
            ``shots`` < 1, ``synthesis_epsilon`` outside (0, 1), or an unknown decoder, distillation or
            fusion kind.
    """
    check_shots(shots)
    if not 0.0 < synthesis_epsilon < 1.0:  # 含 NaN / NaN included
        raise ValueError(
            f"synthesis_epsilon 必須滿足 / must satisfy 0 < ε < 1: {synthesis_epsilon!r}（≤ 0 會把任意角度當成沒有"
            "成本的精確旋轉 / ≤ 0 would make arbitrary angles exact and free）"
        )
    if distillation not in _DISTILLATIONS:
        raise ValueError(
            f"未知的蒸餾方式 / unknown distillation {distillation!r} ({' | '.join(_DISTILLATIONS)})"
        )
    if isinstance(decoder, str):
        if decoder not in _DECODERS:
            raise ValueError(f"未知的解碼器 / unknown decoder {decoder!r} ({' | '.join(_DECODERS)})")
        dec: Decoder = _DECODERS[decoder]()
    else:
        dec = decoder if decoder is not None else UnionFindDecoder()
    mi = mods if mods is not None else ModuleInstruments(device, known=device.known())
    mdl = model if model is not None else device_qec_model(device, fusion_kind=fusion_kind, mods=mi)
    rng = make_generator(seed)
    root = Path(run_dir)
    lat = build_fbqc_lattice(d, d, resource)
    lat2 = build_fbqc_lattice(d + 2, d + 2, resource)
    t0 = time.perf_counter()
    s1 = logical_failure_samples(lat, mdl, dec, shots, rng)
    w1 = time.perf_counter() - t0
    s2 = logical_failure_samples(lat2, mdl, dec, shots, rng)
    w2 = time.perf_counter() - t0 - w1
    fusion = mi.fusion(fusion_kind)
    prep = mi.preparation("ghz3")
    used, applied = (fusion, prep), mi.settings_json()
    period = mdl.layer_period_s
    b1, pl1 = _bundle(root, device, s1, lat, dec, seed, fusion_kind, w1, period, used, applied)
    b2, pl2 = _bundle(root, device, s2, lat2, dec, seed, fusion_kind, w2, period, used, applied)
    pe, pf = s1.lattice_model.marginals()
    verdict = threshold_verdict({d: pl1, d + 2: pl2}, float(pe.mean()), (d, d + 2), resource)

    r = _rates(s1)
    # H、S、CNOT：邏輯區塊的 T2 模擬（SPEC-QEC-005）/ T2 simulations of the logical blocks
    # 跨 domain wall 的 fusion 多緩衝一層（SPEC-QEC-009）/ wall-crossing fusions buffer one more layer
    bt = tuple(s1.latency.buffer_time_per_layer_s) or (s1.latency.buffer_time_s,)
    buf_long = np.asarray(bt, dtype=float) + mdl.layer_period_s
    long_lem = lattice_model(lat, mdl, buf_long)
    bmodel = block_error_model(s1.lattice_model, long_lem)
    block_ch: dict[str, PauliChannel] = {}
    block_ids: dict[str, str] = {}
    # idle 與量測也是開放邊界的區塊（SPEC-QEC-005），不再用週期環面的記憶實驗 / idle and measurement
    # are open-boundary blocks too, not the periodic-torus memory experiment
    makers: tuple[tuple[str, Any], ...] = (
        ("idle", lambda n: identity_block(n, max(n, 3))),
        ("h", hadamard_block),
        ("s", phase_block),
        ("cnot", cnot_block),
        ("measure", lambda n: measure_block(n, "Z")),
    )
    for key, make in makers:
        t0 = time.perf_counter()
        blk = make(d)
        want = max(d, 3) if key == "idle" else _block_layers(d)[key]
        if blk.layers != want:
            raise RuntimeError(f"block {key}: {blk.layers} layers, expected {want}")
        if key == "measure":
            # 讀出翻轉 = Z 量測前的 X 錯誤 / a readout flip is an X error before the Z measurement
            p_ro, _ = sample_block_readout(blk, bmodel, dec, shots, rng)
            err = {"X": p_ro} if p_ro > 0 else {}
            block_ch[key] = PauliChannel.from_xyz(p_ro, 0.0, 0.0)
        else:
            err, _ = sample_block_channel(blk, bmodel, dec, shots, rng)
            ch = PauliChannel.from_errors(len(blk.inputs), err)
            # idle 區塊 max(d, 3) 層 → 每週期（d 層）的通道 / per-cycle channel from the idle block
            block_ch[key] = ch.power(d / blk.layers) if key == "idle" and blk.layers != d else ch
        wb = time.perf_counter() - t0
        block_ids[key] = _block_bundle(
            root,
            device,
            blk,
            resource,
            bmodel,
            applied,
            err,
            shots,
            dec,
            seed,
            fusion_kind,
            wb,
            mdl.layer_period_s,
            (fusion, prep),
            tuple(s1.lattice_model.trace),
            memory_warnings(float(pe.mean()), resource),
        )
    idle = block_ch["idle"]
    p_inj, attempts, meas = _injection_error(mi, mdl.prep_pauli)
    p_t, acc = (p_inj, 1.0)
    if distillation == "15to1":
        p_t, acc = distill_15to1(p_inj)
    # T = 注入（1 個週期）後以機率 1/2 做 S 修正（S 區塊的 T2 通道）/ injection (one cycle), then the
    # S correction (the S block's T2 channel) with probability 1/2
    s_fix = block_ch["s"]
    half_s = PauliChannel.of(1, 0.5 * s_fix.probs + 0.5 * np.eye(1, 4, 0).ravel())
    t = PauliChannel.from_xyz(0.0, 0.0, p_t).then(idle).then(half_s)
    per_op = {**block_ch, "t": t}
    cycle = d * mdl.layer_period_s

    ltrace = tuple(s1.lattice_model.trace)
    bundles = (b1,)
    sources = {k: ((block_ids[k],) if k in block_ids else bundles) for k in OP_KEYS}
    why = {
        "idle": "T2 simulation of an open-boundary d×d patch over max(d,3) layers (one cycle = d layers); "
        "syndrome graph and membranes derived from the 6-ring fusion pattern; decoded output Pauli error",
        "h": "T2 simulation of the transversal-H block (time-like domain wall, max(d,3) layers); syndrome "
        "graph and membranes derived from the 6-ring fusion pattern; decoded output Pauli error",
        "s": "T2 simulation of the phase-gate block (domain wall + twist with Y measurements, 2d layers); "
        "syndrome graph and membranes derived from the 6-ring fusion pattern; decoded output Pauli error",
        "cnot": "T2 simulation of the lattice-surgery CNOT block (ZZ merge then XX merge, 2d layers); "
        "syndrome graph and membranes derived from the 6-ring fusion pattern; decoded output Pauli error",
        "measure": "T2 simulation of a Z readout: d×d patch ended by a time-like open boundary of single-qubit "
        "measurements; decoded flip of the measured logical membrane",
        "t": "magic-state injection via the static dr_rotate(π/4) instrument (erasures retried), twirled to a Z "
        "error, one idle cycle, then the S block channel with probability 1/2"
        + ("; 15-to-1 distillation p_out = 35 p^3" if distillation == "15to1" else ""),
    }
    traces = {
        k: _trace(
            k,
            device,
            (fusion, prep, meas) if k == "t" else (fusion, prep),
            (*ltrace, _BLOCK_STEP) if k in block_ids else ltrace,
            sources[k],
            why[k],
            ("coherent_error_components",) if k == "t" else (),
        )
        for k in OP_KEYS
    }
    summary = {
        **{k: float(v) for k, v in mdl.summary.items()},
        **r,
        f"p_logical_d{d}": pl1.value,
        f"p_logical_d{d + 2}": pl2.value,
        "p_logical": pl1.value,
        "p_logical_std_error": pl1.std_error,
        "mean_p_erase": float(pe.mean()),
        "mean_p_flip": float(pf.mean()),
        "buffer_time_s": s1.latency.buffer_time_s,
        "backlog_ok": float(s1.latency.backlog_ok),
        "p_injection": p_inj,
        "p_t": p_t,
    }
    return LogicalErrorModel(
        per_op=per_op,
        distillation=distillation,
        time_per_op_s=_times(cycle, d),
        derived_from=(b1, b2, *block_ids.values()),
        d=d,
        resource=resource,
        cycle_s=cycle,
        verdict=verdict,
        p_injection=p_inj,
        p_t=p_t,
        distillation_acceptance=acc,
        injection_attempts=attempts,
        patch=PatchCost.of(lat, round(mdl.summary.get("multiplexing", 1.0))),
        op_sources=sources,
        traces=traces,
        summary=summary,
        bundle_root=str(root),
        synthesis_epsilon=synthesis_epsilon,
        fusion_kind=fusion_kind,
    )

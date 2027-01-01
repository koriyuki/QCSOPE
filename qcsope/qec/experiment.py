"""記憶實驗、閾值估計與裝置 → syndrome 模型（spec §14.5、§14.6）。

Memory experiments, threshold estimation and the device → syndrome-model chain (spec §14.5, §14.6).

鏈 / chain::

    RealizedDevice ──ModuleInstruments──▶ fusion instrument, GHZ-3 preparation, switch, delay lines
        ──fusion_outcome_model / ghz_qubit_pauli_rates──▶ per-fusion joint (OK/FLIP/ERASE)²
        ──photon transmission (switch tree, one-layer delay, decoder buffering Δt)──▶ lattice model
        ──sample → UF/MWPM decode──▶ p_L, decode stats ──latency model──▶ Δt ──▶ (feedback, 1 pass)

每個 fusion 的兩個光子中，一個在時間方向延遲一層（自然延遲），並且是「依賴光子」：必須等前一層的
解碼（Pauli frame 更新）完成才能被量測，因此也承受緩衝 Δt（§14.6；保守假設，記錄於 trace）。
Of each fusion's two photons one is delayed by one layer (natural delay) and is the dependent photon
that waits for the previous layer's decode, so it also suffers the buffering Δt (conservative,
recorded in the trace).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import stim
from numpy.typing import NDArray

from qcsope.channels.extraction import Instrument
from qcsope.channels.primitives import PreparationInstrument
from qcsope.compiler.modules import ModuleInstruments
from qcsope.compiler.provenance import lattice_trace
from qcsope.engines.t1 import ExecutablePattern, FuseStep, PrepStep, T1Engine
from qcsope.engines.t1.engine import KrausInstrument
from qcsope.engines.t2 import joint_error_lines, pack_bits, stim_seed, unpack_bits
from qcsope.errors import coded_warning
from qcsope.hardware import RealizedDevice
from qcsope.physics.electronics import FeedForwardTiming, device_feedforward
from qcsope.physics.models import component_params, inert_overrides, override_error, override_value_error
from qcsope.provenance.trace import ApproximationStep, ProvenanceTrace
from qcsope.qec.decoders import Decoder, UnionFindDecoder, decode_batch
from qcsope.qec.errors import (
    ASSEMBLY_ASSUMED_IDEAL,
    ERASE,
    FLIP,
    OK,
    CorrelatedErrorGroup,
    FusionOutcomeModel,
    LatticeErrorModel,
    _MarginalMemo,
    fusion_outcome_model,
    ghz_qubit_pauli_rates,
    lattice_error_model,
)
from qcsope.qec.latency import (
    DecoderLatencyModel,
    FeedForwardChain,
    LatencyStats,
    buffer_transmission,
    latency_stats,
    layer_decode_times,
)
from qcsope.qec.lattice import FBQCLattice, Resource, build_fbqc_lattice
from qcsope.results.result import Estimate
from qcsope.rng import make_generator

__all__ = [
    "ERASURE_THRESHOLDS",
    "RING6_ERASURE_THRESHOLD",
    "DeviceQECModel",
    "LogicalFailureSamples",
    "QECResult",
    "SweepPoint",
    "crossing_threshold",
    "decode_times",
    "device_qec_model",
    "direct_fusion_erasures",
    "erasure_only_threshold",
    "lattice_model",
    "logical_failure_samples",
    "memory_experiment",
    "memory_warnings",
    "per_round",
    "run_memory",
    "threshold_verdict",
]

#: 6-ring 網路的 erasure 閾值（Bartolucci 2023：≈ 12 %；本實作 12.05 %）/ the 6-ring erasure threshold
RING6_ERASURE_THRESHOLD = 0.1198
#: 每種資源態的晶格的邊 erasure 閾值（沒有翻轉時）：平均邊 erasure 高於它就一定高於閾值。編碼的 6-ring 是同一個晶格；RHG
#: 是立方晶格的鍵滲流閾值 0.2488（Barrett & Stace, PRL 105, 200502 (2010)：24.9 %）/ the edge-erasure threshold of
#: each resource's lattice without flips: a mean edge erasure above it is certainly above threshold. The encoded
#: 6-ring has the same lattice; RHG is bond percolation on the cubic lattice, 0.2488
ERASURE_THRESHOLDS: Mapping[str, float] = {
    "ring6": RING6_ERASURE_THRESHOLD,
    "ring6_encoded22": RING6_ERASURE_THRESHOLD,
    "rhg": 0.2488,
}


# ------------------------------------------------------------------------------ device model
@dataclass(frozen=True, slots=True)
class DeviceQECModel:
    """由裝置推導、與晶格無關的 QEC 物理輸入 / lattice-independent physics inputs from a device.

    Attributes:
        fusion: 物理 fusion 的聯合分佈（未對稱化）/ physical fusion joint (not symmetrized).
        prep_pauli: GHZ-3 每個 qubit 的 (p_x, p_y, p_z) / per-qubit preparation Pauli rates.
        false_herald_fraction: 假預告比例（視為光子遺失）/ false heralds (treated as photon loss).
        eta_upstream: 來源之後、延遲線之前的透射（開關樹）/ transmission after the source, before delays.
        alpha_db_per_m: 光纖延遲線的損耗（由最短延遲線的透射與長度得到）/ fiber loss from the
            transmission and length of the shortest delay line.
        group_index: 光纖群折射率 / fiber group index.
        layer_period_s: 一層 fusion 的時間（1/f_rep）/ one fusion layer per pump period.
        latency: 解碼器時序模型 / decoder timing model.
        chain: feed-forward 鏈 / feed-forward chain.
        drift_nodes: 泵浦漂移的 Gauss–Hermite 節點 (權重, fusion 模型)；無漂移時為 None /
            Gauss–Hermite nodes (weight, fusion model) of the pump drift.
        drift_std: 泵浦功率因子的標準差 / pump-factor std.
        summary: 報告用的數值 / numbers for reports.
        flip_drifts: 改變 fusion 翻轉率的其他共享環境過程（例如晶片溫度 OU）：(過程名, σ,
            Gauss–Hermite 節點 (權重, fusion 模型))；共同漂移讓整片晶格的翻轉率一起上升，以
            ``env:<過程>`` 翻轉群組表示（spec §14.2）/ other shared environment processes that change
            fusion flip rates (e.g. the chip-temperature OU): (name, σ, nodes); represented as an
            ``env:<process>`` flip group (§14.2).
    """

    fusion: FusionOutcomeModel
    prep_pauli: tuple[float, float, float]
    false_herald_fraction: float
    eta_upstream: float
    alpha_db_per_m: float
    group_index: float
    layer_period_s: float
    latency: DecoderLatencyModel
    chain: FeedForwardChain
    drift_nodes: tuple[tuple[float, FusionOutcomeModel], ...] | None = None
    drift_std: float = 0.0
    summary: Mapping[str, float] = field(default_factory=dict)
    flip_drifts: tuple[tuple[str, float, tuple[tuple[float, FusionOutcomeModel], ...]], ...] = ()
    #: 資源態產生器的 instrument（provenance 用）/ the resource-state generator's instrument (provenance)
    preparation: PreparationInstrument | None = None
    #: L0 元件忽略的覆寫（:func:`~qcsope.physics.models.inert_overrides`）/ overrides that L0 parts ignore
    warnings: tuple[str, ...] = ()

    def instruments(self) -> tuple[Instrument | PreparationInstrument, ...]:
        """此模型由哪些萃取的 instrument 推導（trace 用）/ the extracted instruments behind this model."""
        out: list[Instrument | PreparationInstrument] = []
        if self.fusion.instrument is not None:
            out.append(self.fusion.instrument)
        if self.preparation is not None:
            out.append(self.preparation)
        return tuple(out)

    def with_latency(self, latency: DecoderLatencyModel) -> DeviceQECModel:
        return replace(self, latency=latency)

    def eta_pair(self, buffer_time_s: float) -> tuple[float, float]:
        """(非依賴光子, 依賴光子) 的透射 / transmissions of the (independent, dependent) photon."""
        fh = 1.0 - self.false_herald_fraction / 3.0
        nat = buffer_transmission(self.layer_period_s, self.alpha_db_per_m, self.group_index)
        buf = buffer_transmission(buffer_time_s, self.alpha_db_per_m, self.group_index)
        return self.eta_upstream * fh, self.eta_upstream * fh * nat * buf


def _opt(rd: RealizedDevice, path: str, default: float = 0.0) -> float:
    try:
        return float(rd.resolve(path).value_si)
    except Exception:
        return default


def _decoder_latency(ff: FeedForwardTiming, algorithm: str) -> DecoderLatencyModel:
    c0, c1, c2 = (
        dflt if math.isnan(v) else v for v, dflt in zip(ff.decoder_cycles, (1.0, 1.0, 0.25), strict=True)
    )
    return DecoderLatencyModel(
        t_fixed_s=ff.decoder_fixed_s,
        f_clk_hz=ff.decoder_clock_hz,
        c0=c0,
        c1=c1,
        c2=c2,
        algorithm=algorithm,
    )


def device_qec_model(
    rd: RealizedDevice,
    *,
    fusion_kind: str = "II_boosted",
    generator: str = "ghz3",
    mods: ModuleInstruments | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    multiplexing_target: float = 0.99,
    drift_points: int = 21,
    feedforward_route: str | None = None,
    decoder_algorithm: str = "union_find",
) -> DeviceQECModel:
    """由裝置推導 QEC 物理輸入 / derive the QEC physics inputs from a device.

    多工：M = ⌈ln(1 − target)/ln(1 − p_herald)⌉ 個產生器，開關樹 ⌈log₂ M⌉ 級 / multiplexing M
    generators so a resource state is ready with probability ``target``; ⌈log₂ M⌉ switch stages.

    Args:
        feedforward_route: QHDL ``fbqc.feedforward`` 的路線（``fpga``、``host``…）；None = ``fpga`` /
            the feed-forward route; None picks ``fpga``.
        decoder_algorithm: 模擬使用的解碼演算法（決定延遲模型）/ the decoding algorithm simulated
            (selects the latency model).
    """
    mi = mods if mods is not None else ModuleInstruments(rd, known=rd.known(), overrides=overrides)
    given, rd = rd, mi.rd  # 含覆寫的實體 / the instance, overrides included
    fus = fusion_outcome_model(mi.fusion(fusion_kind))
    prep = mi.preparation(generator)
    rates = ghz_qubit_pauli_rates(prep)
    p_h = float(prep.herald_prob)
    if p_h <= 0.0:
        # 永遠沒有預告（例如光源效率 0）：沒有資源態，每個光子都視為遺失，多工也沒有幫助 / never a herald (e.g.
        # a source of zero efficiency): no resource state exists, every photon counts as lost and
        # multiplexing does not help
        m, stages, eta_sw = 1, 0, 0.0
    else:
        # log1p：p_h 很小時 1 − p_h 會捨入成 1 / log1p: 1 − p_h rounds to 1 for a tiny p_h
        m = (
            1
            if p_h >= multiplexing_target
            else math.ceil(math.log1p(-multiplexing_target) / math.log1p(-p_h))
        )
        stages = math.ceil(math.log2(m)) if m > 1 else 0
        eta_sw = float(mi.switch_transmission()) ** stages
    lines = sorted(mi.inv.delay_lines, key=lambda d: d.length_m)
    n_g = lines[0].group_index if lines else 1.468
    # 緩衝與 ModuleInstruments.buffer_transmission 一樣用最短的延遲線 / buffering uses the shortest delay
    # line, as ModuleInstruments.buffer_transmission does
    alpha = 0.0
    if lines and lines[0].length_m > 0:
        t = max(mi.delay_transmission(lines[0].component), 1e-300)
        alpha = max(0.0, -10.0 * math.log10(t) / lines[0].length_m)
    f_rep = _opt(rd, "timing.f_rep", 0.0)
    raw_timing = rd.device.raw.get("timing") or {}
    if not f_rep and isinstance(raw_timing, Mapping) and "f_rep" in raw_timing:
        from qcsope.units import parse_quantity

        f_rep = float(parse_quantity(raw_timing["f_rep"], "rate"))
    period = 1.0 / f_rep if f_rep else 12.5e-9
    # feed-forward 鏈與解碼器時序全部由 QHDL 元件讀取（§5.4、§7.15；EDR DEF-PHYS-001）/ the whole
    # chain and the decoder timing come from the QHDL components
    ff = device_feedforward(rd, feedforward_route)
    latency = _decoder_latency(ff, decoder_algorithm)
    chain = FeedForwardChain(
        t_detector_readout_s=ff.readout_s,
        t_tagger_s=ff.tagger_s,
        t_dac_s=ff.dac_s,
        t_eo_s=ff.eo_s,
        slack_s=period,
    )
    sd = mi.pump_drift_std()
    nodes = None
    if sd > 0:
        xk, wk = np.polynomial.hermite_e.hermegauss(drift_points)
        wk = wk / wk.sum()
        nodes = tuple(
            (
                float(w),
                fusion_outcome_model(mi.fusion(fusion_kind, mi.pump_env(max(1e-3, 1.0 + sd * float(x))))),
            )
            for x, w in zip(xk, wk, strict=True)
        )
    # 共同環境漂移（泵浦以外的共享過程）造成的區域翻轉：先在 ±4σ 檢查是否有作用，有才建節點 /
    # regional flips from shared environment drifts other than the pump: checked at ±4σ first
    flip_drifts = []
    flip_summary: dict[str, float] = {}
    for proc in mi.env_model.processes:
        sd_p = float(mi.env_model.std(proc.name))
        if proc.name == "pump_power_factor" or sd_p <= 0:
            continue
        mean_p = float(np.ravel(mi.env_model.nominal().values[proc.name])[0])

        def at(x: float, name: str = proc.name, mu: float = mean_p, s: float = sd_p) -> FusionOutcomeModel:
            return fusion_outcome_model(mi.fusion_at(fusion_kind, mi.process_env(name, mu + s * x)))

        lo_m, hi_m = at(-4.0), at(4.0)
        span = max(abs(hi_m.p_flip(o) - lo_m.p_flip(o)) for o in (0, 1))
        flip_summary[f"flip_drift_span:{proc.name}"] = span
        if span <= 1e-12:
            continue
        xk, wk = np.polynomial.hermite_e.hermegauss(min(drift_points, 9))
        wk = wk / wk.sum()
        flip_drifts.append(
            (proc.name, sd_p, tuple((float(w), at(float(x))) for x, w in zip(xk, wk, strict=True)))
        )
    summary = {
        **flip_summary,
        "fusion_p_erase_xx": fus.p_erase(0),
        "fusion_p_erase_zz": fus.p_erase(1),
        "fusion_p_flip_xx": fus.p_flip(0),
        "fusion_p_flip_zz": fus.p_flip(1),
        "herald_prob": p_h,
        "multiplexing": float(m),
        "switch_stages": float(stages),
        "eta_switch": eta_sw,
        "alpha_db_per_m": alpha,
        "prep_p_x": rates[0],
        "prep_p_y": rates[1],
        "prep_p_z": rates[2],
        "false_herald_fraction": float(prep.false_herald_fraction),
        "t_readout_s": ff.readout_s,
        "t_tagger_s": ff.tagger_s,
        "t_dac_s": ff.dac_s,
        "t_eo_s": ff.eo_s,
        "t_decoder_fixed_s": ff.decoder_fixed_s,
        "f_clk_decoder_device_hz": ff.decoder_clock_hz,
    }
    return DeviceQECModel(
        fusion=fus,
        prep_pauli=rates,
        false_herald_fraction=float(prep.false_herald_fraction),
        eta_upstream=eta_sw,
        alpha_db_per_m=alpha,
        group_index=n_g,
        layer_period_s=period,
        latency=latency,
        chain=chain,
        drift_nodes=nodes,
        drift_std=sd,
        summary=summary,
        flip_drifts=tuple(flip_drifts),
        preparation=prep,
        warnings=inert_overrides(given, mi.overrides, mi.env_model.nominal(), mi.wavelength_m),
    )


def _layer_etas(
    lattice: FBQCLattice, model: DeviceQECModel, buffer_time_s: float | Sequence[float] | NDArray[np.float64]
) -> tuple[float, float] | NDArray[np.float64]:
    """每個 fusion 的 (非依賴, 依賴) 光子透射：Δt 為單一值時兩個數；每層一個 Δt_k 時 float[F, 2]
    （§7.16 backlog 佇列：依該 fusion 所在層的 Δt_k）/ per-fusion (independent, dependent) photon
    transmissions; with one Δt_k per layer each fusion uses its layer's value."""
    buf = np.atleast_1d(np.asarray(buffer_time_s, dtype=float))
    if buf.size == 1 or np.all(buf == buf[0]):
        return model.eta_pair(float(buf[0]))
    if buf.size != lattice.rounds:
        raise ValueError(
            f"buffer_time_s 需要 {lattice.rounds} 層的值 / needs one value per layer, got {buf.size}"
        )
    per = np.array([model.eta_pair(float(x)) for x in buf])  # [rounds, 2]
    return per[lattice.fusion_layer()]


def _pipeline(
    lattice: FBQCLattice,
    fusion: FusionOutcomeModel,
    model: DeviceQECModel,
    buffer_time_s: float | Sequence[float] | NDArray[np.float64],
) -> LatticeErrorModel:
    return lattice_error_model(
        lattice,
        fusion,
        eta_per_photon=_layer_etas(lattice, model, buffer_time_s),
        prep_pauli=model.prep_pauli,
    )


def lattice_model(
    lattice: FBQCLattice,
    model: DeviceQECModel,
    buffer_time_s: float | Sequence[float] | NDArray[np.float64] = 0.0,
    *,
    correlated: bool = True,
) -> LatticeErrorModel:
    """晶格錯誤模型（含泵浦漂移的相關群組）/ lattice model including the pump-drift group.

    ``buffer_time_s`` 可為每層一個 Δt_k（解碼器 backlog 佇列，§7.16）：依賴光子的緩衝損耗隨該層而定。
    ``buffer_time_s`` may hold one Δt_k per layer (the decoder-backlog queue, §7.16): the dependent
    photons' buffering loss then depends on their layer.

    泵浦漂移是整個 shot 共用的準靜態原因（§7.16）。以 Gauss–Hermite 節點求出「兩個結果都抹除」機率
    R(F) 的平均 m 與變異數 v；R 偏斜（多數 shot 接近最佳值 r0），因此用非對稱兩點分佈表示：基礎模型
    R = r0，``env:pump_power_factor`` 群組以 p_event = q 發生、發生時每個 fusion 的兩個結果一起以條件
    機率 c 抹除，使 R = r0 + Δ；Δ = (v + a²)/a、q = a/Δ（a = m − r0）恰好符合平均與變異數，也就是
    不同 fusion 之間的 erasure 共變異數。其他結果按比例縮放，使邊際與平均模型相同（只保留兩個結果都
    抹除的部分，記錄於 trace）。
    The pump drift is a quasi-static cause shared by a whole shot. Gauss–Hermite nodes give the mean m
    and variance v of the both-erased probability R(F); R is skewed, so an asymmetric two-point law is
    used: the base has R = r0 (the best case) and a group firing with p_event = q erases both outcomes
    of every fusion with probability c so that R = r0 + Δ, with Δ = (v + a²)/a and q = a/Δ
    (a = m − r0). This matches the mean and variance of R, i.e. the erasure covariance between
    fusions; the other entries are scaled so the marginals equal the averaged model.
    """
    if model.drift_nodes is None:
        base = _flip_drift_groups(
            lattice, model, buffer_time_s, _pipeline(lattice, model.fusion, model, buffer_time_s)
        )
        return base if correlated else base.iid_model()
    parts = [(w, _pipeline(lattice, f, model, buffer_time_s)) for w, f in model.drift_nodes]
    w = np.array([w for w, _ in parts])
    # 每個 fusion 各自做矩匹配（SPEC-QEC-007：不可只取第 0 個 fusion；backlog 讓各層不同）/
    # moment matching per fusion (SPEC-QEC-007: never only fusion 0; the backlog makes layers differ)
    j_mean = np.einsum("k,kfab->fab", w, np.stack([p.joint for _, p in parts]))  # [F, 3, 3]
    r = np.stack([p.joint[:, ERASE, ERASE] for _, p in parts])  # [K, F]
    m = j_mean[:, ERASE, ERASE]  # [F]
    var = np.einsum("k,kf->f", w, (r - m[None, :]) ** 2)
    r0 = np.minimum(r.min(axis=0), m)  # 最好的情況 / the best case
    a = m - r0
    # 共同事件機率 q 由對 fusion 平均的統計量決定（整個 shot 共用一個泵浦因子）；每個 fusion 的條件擊中
    # 機率 c_f = a_f / (q (1 − r0_f)) 使各 fusion 的平均值逐一相符 / the shared event probability q
    # comes from the fusion-averaged statistics (one pump factor per shot); per-fusion c_f makes every
    # fusion's mean exact.
    a_bar, v_bar = float(a.mean()), float(var.mean())
    if a_bar <= 1e-15 or v_bar <= 1e-18:
        q = 0.0
        c = np.zeros_like(m)
    else:
        q = a_bar / min((v_bar + a_bar * a_bar) / a_bar, 1.0 - float(r0.mean()))
        need = float(np.max(a / np.maximum(1e-300, 1.0 - r0)))  # c_f ≤ 1
        q = min(1.0, max(q, need))
        c = np.clip(a / (q * np.maximum(1e-300, 1.0 - r0)), 0.0, 1.0)
    b = j_mean * ((1.0 - r0) / np.maximum(1e-300, 1.0 - m))[:, None, None]
    b[:, ERASE, ERASE] = r0
    edges = np.arange(lattice.n_edges, dtype=np.int64)
    units = np.concatenate([lattice.primal_fusion, lattice.dual_fusion]).astype(np.int64)
    c_unit: float | NDArray[np.float64]
    c_unit = float(c[0]) if np.allclose(c, c[0], rtol=0, atol=1e-15) else c[np.unique(units)]
    grp = CorrelatedErrorGroup(edges, q, "erase", "env:pump_power_factor", p_conditional=c_unit, units=units)
    step = ApproximationStep(
        "T2",
        "T2",
        "pump_drift_moment_matching",
        ("environment_fast_fluctuations_averaged",),
        justification=(
            f"pump factor N(1, {model.drift_std:g}) quasi-static per shot; {len(parts)}-node Gauss–Hermite; "
            "per-fusion mean of the both-erased rate matched exactly (layer backlog kept); one shared "
            "asymmetric two-point event matches the fusion-averaged variance"
        ),
    )
    base = parts[0][1]
    lem = replace(
        base,
        joint=b,
        groups=(grp,),
        trace=(*base.trace, step),
        _marg=_MarginalMemo(),
    )
    lem = _flip_drift_groups(lattice, model, buffer_time_s, lem)
    return lem if correlated else lem.iid_model()


def _unflip(joint: NDArray[np.float64], d0: float, d1: float) -> NDArray[np.float64]:
    """XOR 翻轉的反運算：從聯合分佈移除每個結果的獨立翻轉機率 (d0, d1)（負值截為 0 再正規化）/
    inverse of independent XOR flips (d0, d1) on the two outcomes (negatives clipped, renormalized)."""
    j = np.array(joint, dtype=float, copy=True)
    for axis, dlt in ((1, d0), (2, d1)):
        if dlt <= 0:
            continue
        inv = np.array([[1 - dlt, -dlt], [-dlt, 1 - dlt]]) / (1 - 2 * dlt)
        sub = np.take(j, [OK, FLIP], axis=axis)
        new = np.einsum("ab,...b->...a", inv, np.moveaxis(sub, axis, -1))
        new = np.moveaxis(new, -1, axis)
        idx = [slice(None)] * 3
        idx[axis] = slice(OK, FLIP + 1)
        j[tuple(idx)] = new
    j = np.clip(j, 0.0, None)
    out: NDArray[np.float64] = j / j.sum(axis=(1, 2), keepdims=True)
    return out


def _flip_drift_groups(
    lattice: FBQCLattice,
    model: DeviceQECModel,
    buffer_time_s: float | Sequence[float] | NDArray[np.float64],
    lem: LatticeErrorModel,
) -> LatticeErrorModel:
    """共同環境漂移的翻轉群組（spec §14.2）：每個過程以 Gauss–Hermite 節點求每條邊翻轉率（未抹除時）的
    平均 m 與變異數 v；以非對稱兩點分佈表示：基礎翻轉率降到最小值 r0，``env:<過程>`` 群組以 q 發生，
    發生時每條邊以 c 翻轉，使翻轉率的平均與變異數（即不同邊之間的翻轉共變異數）相符。primal 與 dual
    圖各一個群組（兩者分開觸發：丟棄兩圖之間的漂移共變異數，記錄於 trace）。
    Flip groups for shared environment drifts (§14.2): Gauss–Hermite nodes give the mean m and
    variance v of the per-edge flip rate; an asymmetric two-point law lowers the base to the minimum r0
    and an ``env:<process>`` group firing with q flips each edge with c, matching the mean and the
    variance (i.e. the flip covariance between edges). One group per graph (fired independently; the
    primal–dual drift covariance is dropped and recorded in the trace)."""
    if not model.flip_drifts:
        return lem
    lat = lattice
    ep = lat.primal.n_edges
    joint = lem.joint
    groups = list(lem.groups)
    notes = []
    _pe_b, pf_b = lem.marginals()
    base = (float(pf_b[:ep].mean()), float(pf_b[ep:].mean()))
    for name, sd, nodes in model.flip_drifts:
        rates = []
        for _w, fm in nodes:
            _pe, pf = _pipeline(lat, fm, model, buffer_time_s).marginals()
            rates.append((float(pf[:ep].mean()), float(pf[ep:].mean())))
        r = np.array(rates)  # [K, 2]
        w = np.array([x for x, _ in nodes])
        m = (w[:, None] * r).sum(axis=0)
        v = (w[:, None] * (r - m) ** 2).sum(axis=0)
        r0 = r.min(axis=0)
        a = m - r0
        deltas = []
        for o, (lo, hi) in enumerate(((0, ep), (ep, ep + lat.dual.n_edges))):
            if a[o] <= 1e-15 or v[o] <= 1e-24:
                deltas.append(0.0)
                continue
            g = min((v[o] + a[o] ** 2) / a[o], 0.5)
            q = min(1.0, a[o] / g)
            c = min(1.0, g / max(1e-300, 1.0 - 2.0 * r0[o]))
            groups.append(
                CorrelatedErrorGroup(
                    np.arange(lo, hi, dtype=np.int64), q, "flip", f"env:{name}", p_conditional=c
                )
            )
            # 基礎翻轉率（名義環境）降到 r0：反 XOR δ，使 base = r0 ⊕ δ / lower the base to r0
            deltas.append(max(0.0, (base[o] - r0[o]) / max(1e-300, 1.0 - 2.0 * r0[o])))
        joint = _unflip(joint, deltas[0], deltas[1])
        notes.append(f"{name} σ = {sd:g}: {len(nodes)}-node Gauss–Hermite, flip-rate mean/variance matched")
    step = ApproximationStep(
        "T2",
        "T2",
        "environment_drift_flip_groups",
        ("environment_fast_fluctuations_averaged",),
        justification="; ".join(notes) + "; primal and dual groups fire independently",
    )
    return replace(lem, joint=joint, groups=tuple(groups), trace=(*lem.trace, step), _marg=_MarginalMemo())


def _const_fusion(instr: KrausInstrument) -> Callable[[str, Any], KrausInstrument]:
    """固定 fusion instrument 的提供者 / provider returning one fixed fusion instrument."""
    return lambda key, env: instr


def _no_measurement(key: str, angle: float, env: Any, copy: int) -> KrausInstrument:
    """直接取樣的模式沒有單光子量測 / the direct-sampling pattern has no single-photon measurements."""
    raise AssertionError(f"unexpected measurement {key} in the direct fusion pattern")


def direct_fusion_erasures(
    mods: ModuleInstruments,
    model: DeviceQECModel,
    n_fusions: int,
    shots: int,
    rng: np.random.Generator,
    *,
    fusion_kind: str = "II_boosted",
    buffer_time_s: float = 0.0,
    generator: str = "ghz3",
) -> NDArray[np.bool_]:
    """直接抽樣（AC-11.9 的參考，SPEC-QEC-010）：每個 shot 抽一個共享環境（含泵浦漂移的 OU 過程），
    在該環境下取得 fusion instrument（泵浦網格內插），再由 :class:`~qcsope.engines.t1.T1Engine` 對每個
    fusion 執行一條軌跡：兩個預告資源態（光子遺失為 ``PrepStep.loss``）、fusion instrument 作用在兩態
    各一個 qubit 上；引擎回報成功、失敗（``fusion_failed``）、抹除（``fusion_erased``）或遺失
    （``loss``）。同一 shot 內各 fusion 在給定環境下可交換，結果依計數隨機指派給 fusion。
    Direct sampling (the AC-11.9 reference): one shared environment per shot, the fusion instrument in
    that environment, then one :class:`T1Engine` trajectory per fusion (two heralded resource states
    with photon loss as ``PrepStep.loss``, the fusion instrument on one qubit of each); the engine
    reports success, failure, erasure or loss. Fusions of a shot are exchangeable given the
    environment, so outcomes are assigned to fusions at random.

    回傳 bool[shots, n_fusions, 2]（XX/ZZ 是否被抹除；失敗基底隨機化）/ returns whether XX/ZZ are
    erased (randomized failure basis)."""
    env_model = mods.env_model
    eta_i, eta_d = model.eta_pair(buffer_time_s)
    # 假預告已計入 eta_pair（每光子 1/3），引擎內不重複計算 / false heralds are already in eta_pair
    prep = replace(mods.preparation(generator), false_herald_fraction=0.0)
    k = int(prep.n_qubits)
    a, b = tuple(range(k)), tuple(range(k, 2 * k))
    steps = (
        PrepStep(a, generator, 1.0, (1.0 - eta_i, *([0.0] * (k - 1)))),
        PrepStep(b, generator, 1.0, (1.0 - eta_d, *([0.0] * (k - 1)))),
        FuseStep((a[0], b[0]), fusion_kind, ("fx", "fz")),
    )
    engine = T1Engine(max_live=2 * k, rng=rng)
    out = np.zeros((shots, n_fusions, 2), dtype=bool)
    for s in range(shots):
        procs = {kk: float(v[0]) for kk, v in env_model.sample_processes(np.zeros(1), rng).items()}
        env = env_model.sample(rng, processes=procs)
        instr = mods.fusion(fusion_kind, env)
        pattern = ExecutablePattern(
            steps,
            0,
            lambda key, e: prep,
            _const_fusion(instr),
            _no_measurement,
            name="direct_fusion",
        )
        res = engine.run_pattern(pattern, int(n_fusions))
        ab = dict(res.aborts)
        cats = np.concatenate(
            [
                np.zeros(res.accepted, dtype=np.int64),  # 成功 / success
                np.full(ab.get("fusion_failed", 0), 1),  # 失敗（一個結果可用）/ failure
                np.full(ab.get("fusion_erased", 0) + ab.get("loss", 0), 2),  # 全抹除 / both erased
            ]
        )
        if len(cats) != n_fusions:
            raise RuntimeError(f"T1 trajectories do not add up: {res.accepted} accepted, aborts {ab}")
        cat = rng.permutation(cats)
        side = rng.random(n_fusions) < 0.5
        both = cat == 2
        out[s, :, 0] = both | ((cat == 1) & side)
        out[s, :, 1] = both | ((cat == 1) & ~side)
    return out


# ------------------------------------------------------------------------------ experiments
def run_memory(
    lattice: FBQCLattice,
    lem: LatticeErrorModel,
    decoder: Decoder,
    shots: int,
    rng: np.random.Generator,
    *,
    use_weights: bool = True,
    cuts: Sequence[int] | None = None,
) -> tuple[NDArray[np.bool_], NDArray[np.float64], NDArray[np.float64], float]:
    """抽樣並解碼 primal 與 dual；回傳 (失敗 bool[S], 每 shot 成長步數, cluster 數, 每 shot 秒數)。
    Sample and decode both graphs; returns failures, growth steps and clusters per shot, and the
    software seconds per shot. 成長步數取 primal/dual 的最大值（兩個解碼器並行）/ growth is the max
    of the two parallel decoders."""
    cut = list(cuts) if cuts is not None else list(lattice.spatial_cuts)
    b = _decode_both(lattice, lem, decoder, shots, rng, use_weights, cut)
    fails = b.primal.any(axis=1) | b.dual.any(axis=1)
    return fails, b.growth, b.clusters, b.wall


@dataclass(frozen=True, slots=True)
class _Decoded:
    primal: NDArray[np.bool_]
    dual: NDArray[np.bool_]
    growth: NDArray[np.float64]
    clusters: NDArray[np.float64]
    work: NDArray[np.float64]
    wall: float


def check_shots(shots: int) -> None:
    """shot 數必須是正整數 / the number of shots must be a positive integer.

    Raises:
        ValueError: ``shots`` 不是正整數 / ``shots`` is no positive integer.
    """
    if isinstance(shots, bool) or not isinstance(shots, int | np.integer) or shots < 1:
        raise ValueError(f"shots 必須是正整數 / shots must be a positive integer, got {shots!r}")


#: 一個抹除單元在靜態電路中最多的邊數（m 條邊需要 2^m 個互斥結果）/ most edges of one erasing unit in
#: the static circuit (m edges need 2^m exclusive outcomes)
_MAX_ERASING_UNIT = 4
#: 一批抽樣的偵測器 × shot 數與 shot 數（64 的倍數）上限 / most detectors × shots, and most shots (a multiple of
#: 64), sampled per batch
_BATCH_BITS, _BATCH_SHOTS = 100_000_000, 65_536


@dataclass(frozen=True, slots=True)
class StimMemoryCircuit:
    """記憶實驗的 Stim 電路 / the Stim circuits of a memory experiment.

    Attributes:
        base: 每個 shot 都執行的錯誤：fusion 的聯合結果與可寫成單一指令鏈的群組 / the errors of every
            shot: the joint fusion outcomes and the groups one chain of instructions can express.
        events: ``(p_event, 電路)``：整個 shot 共用的原因（泵浦、環境漂移）與抹除群組，只在該原因觸發的
            shot 執行，不平均成獨立錯誤（spec §8.4 規則 1、2）/ shared causes of a whole shot (pump,
            environment drift) and erasing groups, run only on the shots where the cause fires, never
            averaged into independent errors (spec §8.4 rules 1 and 2).
        n_checks: 每個圖的檢查節點數（primal, dual）/ check nodes per graph.
        n_edges: 每個圖的邊數 / edges per graph.

    所有電路的偵測器順序相同：primal 檢查、dual 檢查、每條邊的 erasure 旗標；observable 為 primal 與
    dual 的每個切面。Every circuit has the same detectors (primal checks, dual checks, one erasure flag
    per edge) and observables (each cut of the primal, then of the dual graph).
    """

    base: stim.Circuit
    events: tuple[tuple[float, stim.Circuit], ...]
    n_checks: tuple[int, int]
    n_edges: tuple[int, int]


def _group_lines(g: CorrelatedErrorGroup, probability: NDArray[np.float64], n_edges: int) -> list[str]:
    """每個單元以 ``probability[u]`` 獨立被擊中的 Stim 指令 / Stim lines hitting unit u with
    ``probability[u]``, independently."""
    uid, n_units = g.unit_ids()
    order = np.argsort(uid, kind="stable")
    members = np.split(np.asarray(g.edges)[order], np.cumsum(np.bincount(uid, minlength=n_units))[:-1])
    lines: list[str] = []
    singles: dict[float, list[int]] = {}
    for p, edges in zip(probability.tolist(), members, strict=True):
        e = edges.tolist()
        if p <= 0.0 or not e:
            continue
        if g.effect == "flip":
            if len(e) == 1:
                singles.setdefault(p, []).append(e[0])
            else:
                lines.append(f"CORRELATED_ERROR({p!r}) " + " ".join(f"X{q}" for q in e))
            continue
        table = np.zeros((3,) * len(e))
        table[(ERASE,) * len(e)] = p if g.effect == "erase" else p / 2
        if g.effect == "erase_or_flip":
            table[(FLIP,) * len(e)] = p / 2
        lines += joint_error_lines(table, [(q, n_edges + q) for q in e])
    lines += [f"X_ERROR({p!r}) {' '.join(map(str, q))}" for p, q in singles.items()]
    return lines


def _stim_expressible(lem: LatticeErrorModel) -> bool:
    """抹除單元夠小（且邊不重複），可寫成 Stim 的互斥結果鏈 / every erasing unit is small enough for a Stim
    chain and repeats no edge."""
    return lem.iid or all(
        g.effect == "flip"
        or (
            not np.any(np.bincount(g.unit_ids()[0]) > _MAX_ERASING_UNIT)
            and np.unique(g.edges).size == len(g.edges)
        )
        for g in lem.groups
    )


def build_stim_circuit(
    lattice: FBQCLattice, lem: LatticeErrorModel, cuts: Sequence[int] | None = None
) -> StimMemoryCircuit:
    """把晶格錯誤模型寫成 Stim 電路（機率全部來自物理推導的 ``lem``，不做平均）。
    Write the lattice error model as Stim circuits; every probability comes from the physically derived
    ``lem`` and nothing is averaged.

    每條邊是一個資料 qubit（X = 翻轉）與一個旗標 qubit（X = 抹除）。fusion 的兩個結果、單元內的邊以
    ``CORRELATED_ERROR`` / ``ELSE_CORRELATED_ERROR`` 鏈一起抽樣。
    Each edge is one data qubit (X = flip) and one flag qubit (X = erased). The two outcomes of a fusion,
    and the edges of one unit, are drawn together by a chain of ``CORRELATED_ERROR`` /
    ``ELSE_CORRELATED_ERROR``.

    Raises:
        ValueError: 某個抹除單元超過 4 條邊（改用 :meth:`LatticeErrorModel.sample`）/ an erasing unit has
            more than 4 edges (use :meth:`LatticeErrorModel.sample`).
    """
    if not _stim_expressible(lem):
        raise ValueError(
            f"抹除單元超過 {_MAX_ERASING_UNIT} 條邊 / an erasing unit has more than {_MAX_ERASING_UNIT} edges"
        )
    cut = list(lattice.spatial_cuts) if cuts is None else list(cuts)
    ep, n_e = lattice.primal.n_edges, lattice.n_edges
    sides_of = ((lattice.primal, 0), (lattice.dual, ep))
    readout = [f"M {' '.join(map(str, range(2 * n_e)))}"]
    for graph, lo in sides_of:
        at: list[list[int]] = [[] for _ in range(graph.n_vertices)]
        for e, (a, b) in enumerate(graph.edges.tolist()):
            at[a].append(e + lo)
            at[b].append(e + lo)
        readout += ["DETECTOR " + " ".join(f"rec[{e - 2 * n_e}]" for e in es) for es in at[: graph.n_nodes]]
    readout += [f"DETECTOR rec[{e - n_e}]" for e in range(n_e)]
    for o, (graph, lo, k) in enumerate((graph, lo, k) for graph, lo in sides_of for k in cut):
        recs = (np.flatnonzero(graph.logical_cuts[k]) + lo - 2 * n_e).tolist()
        readout.append(f"OBSERVABLE_INCLUDE({o}) " + " ".join(f"rec[{r}]" for r in recs))

    lines: list[str] = []
    events: list[tuple[float, stim.Circuit]] = []
    if lem.iid:
        pe, pf = lem.marginals()
        tables = np.stack([(1 - pe) * (1 - pf), (1 - pe) * pf, pe], axis=1)
        sides = np.arange(n_e)[:, None]
    else:
        tables = lem.joint
        sides = np.full((lem.joint.shape[0], 2), -1, dtype=np.int64)
        sides[lattice.primal_fusion, 0] = np.arange(ep)
        sides[lattice.dual_fusion, 1] = ep + np.arange(lattice.dual.n_edges)
    # 相同的表只展開一次 / equal tables are expanded once
    uniq, inv = np.unique(tables.reshape(tables.shape[0], -1), axis=0, return_inverse=True)
    for k, row in enumerate(uniq):
        t = row.reshape(tables.shape[1:])
        members = sides[inv.reshape(-1) == k]
        for present in np.unique(members >= 0, axis=0):
            sel = members[((members >= 0) == present).all(axis=1)]
            names = [(f"{{{2 * i}}}", f"{{{2 * i + 1}}}") if on else None for i, on in enumerate(present)]
            template = "\n".join(joint_error_lines(t, names))
            if template:
                lines += [
                    template.format(*(x for q in row_q for x in (q, q + n_e))) for row_q in sel.tolist()
                ]
    for g in () if lem.iid else lem.groups:
        hit = g.unit_conditional()
        if g.effect == "flip" and (g.p_event >= 1.0 or hit.size == 1):
            lines += _group_lines(g, g.p_event * hit, n_e)
        elif g.effect == "flip" and np.all(hit == 1.0):
            # 所有單元一起翻轉：一個相關錯誤 / every unit flips together: one correlated error
            whole = replace(g, units=np.zeros(len(g.edges), dtype=np.int64), p_conditional=1.0)
            lines += _group_lines(whole, np.array([g.p_event]), n_e)
        elif g.p_event > 0.0:
            # 抹除群組另成一個電路：旗標在同一電路中會相加（兩次抹除互相抵消），分開抽樣後才能取聯集 /
            # erasing groups get a circuit of their own: within one circuit flags add up (two erasures
            # would cancel), sampled apart they can be united
            event = stim.Circuit("\n".join(_group_lines(g, hit, n_e) + readout))
            events.append((min(1.0, float(g.p_event)), event))
    return StimMemoryCircuit(
        stim.Circuit("\n".join(lines + readout)),
        tuple(events),
        (lattice.primal.n_nodes, lattice.dual.n_nodes),
        (ep, lattice.dual.n_edges),
    )


#: 一個圖的一批樣本，位元切片（最後一軸是 shot）/ one graph's batch of samples, bit-sliced with the shots on the
#: last axis: (syndromes uint64[n_nodes, W], erasures uint64[E, W], cut parities uint64[K, W])
_GraphSamples = tuple[NDArray[np.uint64], NDArray[np.uint64], NDArray[np.uint64]]


def _memory_batches(
    lattice: FBQCLattice, lem: LatticeErrorModel, shots: int, rng: np.random.Generator, cut: Sequence[int]
) -> Iterator[tuple[int, _GraphSamples, _GraphSamples]]:
    """分批抽樣 (shot 數, primal, dual)，記憶體與總 shot 數無關 / sample in batches of (shots, primal, dual), so
    memory does not grow with the total number of shots."""
    detectors = lattice.primal.n_nodes + lattice.dual.n_nodes + lattice.n_edges
    size = min(_BATCH_SHOTS, 64 * max(4, _BATCH_BITS // (64 * detectors)), 64 * ((shots + 63) // 64))
    counts = [min(size, shots - k) for k in range(0, shots, size)]
    if not _stim_expressible(lem):
        for n in counts:
            ep_, fp_, ed_, fd_ = lem.sample(n, rng)
            p, d = (
                (pack_bits(g.syndrome(f).T), pack_bits(e.T), pack_bits(g.logical_flips(f, cut).T))
                for g, e, f in ((lattice.primal, ep_, fp_), (lattice.dual, ed_, fd_))
            )
            yield n, p, d
        return
    circuit = build_stim_circuit(lattice, lem, cut)
    base, *events = (
        (
            p,
            c,
            stim.FlipSimulator(batch_size=size, disable_stabilizer_randomization=True, seed=stim_seed(rng)),
        )
        for p, c in ((1.0, circuit.base), *circuit.events)
    )
    checks = lattice.primal.n_nodes + lattice.dual.n_nodes
    for n in counts:
        det, obs = _run(base[1], base[2])
        for p_event, event, sim in events:
            fired = rng.random(size) < p_event
            if fired.any():
                # 奇偶相加、erasure 取聯集，只在觸發的 shot / parities add and erasures unite, where it fired
                mask = pack_bits(fired)
                more, flips = _run(event, sim)
                det[:checks] ^= more[:checks] & mask
                det[checks:] |= more[checks:] & mask
                obs ^= flips & mask
        w = (n + 63) // 64
        np_, ep = lattice.primal.n_nodes, checks + lattice.primal.n_edges
        yield (
            n,
            (det[:np_, :w], det[checks:ep, :w], obs[: len(cut), :w]),
            (det[np_:checks, :w], det[ep:, :w], obs[len(cut) :, :w]),
        )


def _run(circuit: stim.Circuit, sim: stim.FlipSimulator) -> tuple[NDArray[np.uint64], NDArray[np.uint64]]:
    """執行一次電路，回傳偵測器與 observable 的翻轉 uint64[rows, W] / run the circuit once and return the flips of
    its detectors and observables."""
    sim.clear()
    sim.do(circuit)
    det, obs = (
        np.ascontiguousarray(x).view(np.uint64)
        for x in (sim.get_detector_flips(bit_packed=True), sim.get_observable_flips(bit_packed=True))
    )
    return det, obs


def _decode_both(
    lattice: FBQCLattice,
    lem: LatticeErrorModel,
    decoder: Decoder,
    shots: int,
    rng: np.random.Generator,
    use_weights: bool,
    cut: Sequence[int],
) -> _Decoded:
    check_shots(shots)
    wp, wd = (m.weights() for m in lem.edge_models()) if use_weights else (None, None)
    parts: list[tuple[NDArray[Any], ...]] = []
    wall = 0.0
    for n, (syn_p, er_p, obs_p), (syn_d, er_d, obs_d) in _memory_batches(lattice, lem, shots, rng, cut):
        t0 = time.perf_counter()
        lp, sp = decoder.decode_shots(lattice.primal, syn_p, er_p, n, wp, cut)
        ld, sd = decoder.decode_shots(lattice.dual, syn_d, er_d, n, wd, cut)
        wall += time.perf_counter() - t0
        parts.append(
            (
                lp ^ unpack_bits(obs_p, n).T,
                ld ^ unpack_bits(obs_d, n).T,
                np.maximum(sp.growth_steps, sd.growth_steps),
                sp.clusters + sd.clusters,
                # 兩個圖並行：MWPM 工作量取較大者 / the two graphs run in parallel: the larger MWPM work
                np.maximum(sp.work, sd.work),
            )
        )
    primal, dual, *stats = (np.concatenate(x) for x in zip(*parts, strict=True))
    growth, clusters, work = (x.astype(float) for x in stats)
    return _Decoded(primal, dual, growth, clusters, work, wall / shots)


def _stats(
    lattice: FBQCLattice,
    model: DeviceQECModel,
    latency: DecoderLatencyModel,
    b: _Decoded,
    queue_seed: int,
    wall: float = 0.0,
) -> LatencyStats:
    """延遲統計；佇列的每層服務時間以 ``queue_seed`` 抽樣，定點迭代各輪共用同一亂數（common random
    numbers）/ latency stats; the queue's per-layer services use ``queue_seed`` so every fixed-point
    iteration shares the same random numbers."""
    r = lattice.rounds
    return latency_stats(  # 每層的統計與 decode_times 相同 / per-layer statistics as in decode_times
        latency,
        model.chain,
        b.growth,
        b.clusters / r,
        model.layer_period_s,
        model.alpha_db_per_m,
        model.group_index,
        wall,
        work_per_layer=b.work / r,
        layers=r,
        rng=make_generator(queue_seed),
    )


def decode_times(
    lattice: FBQCLattice,
    model: DeviceQECModel,
    decoder: Decoder,
    shots: int,
    rng: np.random.Generator,
    buffer_time_s: float | Sequence[float] = 0.0,
) -> NDArray[np.float64]:
    """每個 shot、每層的解碼延遲（s），計算方式與記憶實驗的 ``decoder_latency`` 相同：解碼器自己的演算法
    時序、primal 與 dual 並行、跨層佇列。
    Decode latency (s) of every shot and layer, computed as the ``decoder_latency`` of a memory
    experiment: the decoder's own algorithm timing, primal and dual in parallel, the queue across layers.

    Args:
        buffer_time_s: 記憶實驗所用的 Δt（``decoder_latency.buffer_time_per_layer_s``）/ the Δt the
            memory experiment used.
    Returns:
        float[shots, rounds].
    """
    r = lattice.rounds
    lem = lattice_model(lattice, model, buffer_time_s)
    b = _decode_both(lattice, lem, decoder, shots, rng, True, list(lattice.spatial_cuts))
    times, _, _ = layer_decode_times(
        decoder.hardware_latency_model().on_hardware(model.latency),
        b.growth,
        b.clusters / r,
        model.layer_period_s,
        work_per_layer=b.work / r,
        layers=r,
        rng=rng,
    )
    return times


#: 定點迭代的相對／絕對容差與上限 / fixed-point tolerances and iteration cap
_FP_RTOL, _FP_ATOL, _FP_MAX_ITER = 1e-3, 1e-12, 12


def _self_consistent(
    lattice: FBQCLattice,
    model: DeviceQECModel,
    decoder: Decoder,
    shots: int,
    rng: np.random.Generator,
    *,
    correlated: bool,
    pilot_shots: int,
    cuts: Sequence[int],
) -> tuple[LatticeErrorModel, _Decoded, LatencyStats]:
    """自洽求解緩衝時間 Δt（EDR DEF-PHYS-001）：Δt → 損耗 → 錯誤模型 → 解碼統計 → Δt，以 pilot shot
    做定點迭代；正式模擬使用收斂的 Δt，回報的 Δt 與 η 就是模擬所用的值。
    Solve for the buffering Δt self-consistently (Δt → loss → error model → decode stats → Δt) on
    pilot shots; the production run uses the converged Δt and the reported Δt and η are exactly the
    simulated ones."""
    # 解碼器提供演算法的時序模型（§14.4 ``hardware_latency_model``），裝置提供 FPGA 時脈與係數 /
    # the decoder supplies its algorithm's timing model, the device supplies the FPGA clock and cycles
    latency = decoder.hardware_latency_model().on_hardware(model.latency)
    n_pilot = max(1, min(shots, pilot_shots))
    # 每層一個 Δt_k（§7.16 佇列）；未過載時各層相同 / one Δt_k per layer; equal when not overloaded
    buf, n_iter = np.zeros(lattice.rounds), 0
    qseed = int(rng.integers(0, 2**62))
    for it in range(1, _FP_MAX_ITER + 1):
        n_iter = it
        lem = lattice_model(lattice, model, buf, correlated=correlated)
        est = _stats(
            lattice, model, latency, _decode_both(lattice, lem, decoder, n_pilot, rng, True, cuts), qseed
        )
        new = np.asarray(est.buffer_time_per_layer_s, dtype=float)
        if np.all(np.abs(new - buf) <= _FP_ATOL + _FP_RTOL * np.maximum(buf, new)):
            buf = new
            break
        buf = new
    lem = lattice_model(lattice, model, buf, correlated=correlated)
    spread = float(np.max(buf) - np.min(buf))
    step = ApproximationStep(
        "T2",
        "T2",
        "decoder_latency_fixed_point",
        ("fine_grained_timing_correlations",),
        justification=(
            f"self-consistent per-layer buffering Δt_k (mean {float(buf.mean()):.4g} s, spread {spread:.3g} s) "
            f"after {n_iter} iteration(s) on {n_pilot} pilot shots; Lindley queue waits averaged over shots "
            "within each layer (stochastic Lindley recursion, per-layer service drawn from the decoded "
            "shots) and applied to that layer's dependent photons"
        ),
    )
    lem = replace(lem, trace=(*lem.trace, step), _marg=lem._marg.copy())
    b = _decode_both(lattice, lem, decoder, shots, rng, True, cuts)
    lat = _stats(lattice, model, latency, b, qseed, b.wall).with_buffer(
        [float(x) for x in buf], model.alpha_db_per_m, model.group_index, n_iter
    )
    return lem, b, lat


@dataclass(frozen=True, slots=True)
class LogicalFailureSamples:
    """逐 shot 的邏輯失敗（primal 與 dual 分開、每個切面分開）/ per-shot logical failures.

    Attributes:
        primal, dual: bool[S, 3]：維度 0、1（空間）與 2（時間）切面上的非平凡錯誤鏈 / nontrivial
            chains across the spatial (0, 1) and time (2) cuts of each graph.
        latency: 延遲統計 / latency statistics.
        lattice_model: 使用的晶格錯誤模型 / the lattice model used.
    """

    primal: NDArray[np.bool_]
    dual: NDArray[np.bool_]
    latency: LatencyStats
    lattice_model: LatticeErrorModel

    @property
    def shots(self) -> int:
        return int(self.primal.shape[0])

    def spatial(self) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
        """(primal, dual) 的空間切面失敗 / spatial-cut failures."""
        return self.primal[:, :2].any(axis=1), self.dual[:, :2].any(axis=1)

    def temporal(self) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
        """(primal, dual) 的時間切面失敗（lattice surgery 的 parity 量測錯誤）/ time-cut failures."""
        return self.primal[:, 2], self.dual[:, 2]


def logical_failure_samples(
    lattice: FBQCLattice,
    model: DeviceQECModel,
    decoder: Decoder,
    shots: int,
    rng: np.random.Generator,
    *,
    correlated: bool = True,
    pilot_shots: int = 200,
) -> LogicalFailureSamples:
    """與 :func:`memory_experiment` 相同的鏈（含解碼延遲回饋），但保留 primal/dual 與時間切面。
    The same chain as :func:`memory_experiment` (with the latency feedback) keeping primal/dual and
    the time cut separate (used by the logical layer, spec §15)."""
    lem, b, lat = _self_consistent(
        lattice, model, decoder, shots, rng, correlated=correlated, pilot_shots=pilot_shots, cuts=(0, 1, 2)
    )
    lp, ld = b.primal, b.dual
    return LogicalFailureSamples(lp, ld, lat, lem)


def threshold_verdict(
    pl: Mapping[int, Estimate],
    mean_p_erase: float,
    distances: tuple[int, int],
    resource: str = "ring6_encoded22",
) -> str:
    """低於／高於閾值的判定：兩個碼距的 p_L 以 2.5σ 比較（零計數以 1/n 為標準誤下限）；邊平均
    erasure 超過該資源態的閾值（:data:`ERASURE_THRESHOLDS`）或 p_L > 0.5（飽和）時判為高於。
    Below/above verdict: p_L at two distances compared at 2.5σ (1/n floor for zero counts); the mean
    edge erasure above the threshold of the resource (:data:`ERASURE_THRESHOLDS`) or p_L > 0.5
    (saturation) means above.

    Returns:
        ``"below"``、``"above"`` 或 ``"inconclusive"``。
    """
    a, b = distances
    se_a = max(pl[a].std_error, 1.0 / max(1, pl[a].n))
    se_b = max(pl[b].std_error, 1.0 / max(1, pl[b].n))
    se = math.hypot(se_a, se_b)
    if pl[b].value + 2.5 * se < pl[a].value:
        return "below"
    if (
        pl[b].value > pl[a].value + 2.5 * se
        or mean_p_erase >= ERASURE_THRESHOLDS[resource]
        or pl[a].value > 0.5
    ):
        return "above"
    return "inconclusive"


def memory_warnings(mean_p_erase: float, resource: str) -> tuple[str, ...]:
    """一次記憶實驗的 manifest 警告：平均邊 erasure 高於閾值時為 QEC-W001，以及模型沒有涵蓋的部分。只看 erasure：
    低於它不代表低於閾值（翻轉也有影響），判定需要兩個碼距（:func:`threshold_verdict`）。
    Manifest warnings of one memory experiment: QEC-W001 when the mean edge erasure is above the threshold,
    and what the model leaves out. Only the erasure is judged: being below it does not mean below threshold
    (flips count, too); a verdict takes two distances (:func:`threshold_verdict`)."""
    limit = ERASURE_THRESHOLDS[resource]
    if mean_p_erase < limit:
        return (ASSEMBLY_ASSUMED_IDEAL,)
    return (
        coded_warning(
            "QEC-W001",
            f"above threshold — 平均邊 erasure {mean_p_erase:.4g} 高於 {resource} 的閾值 {limit:g}，增加碼距不會"
            "降低邏輯錯誤率",
            f"the mean edge erasure {mean_p_erase:.4g} is above the {resource} threshold {limit:g}; "
            "a larger distance does not lower the logical error rate",
            f"降低損耗與 fusion 失敗率，直到平均邊 erasure 低於 {limit:g}",
            f"lower the loss and the fusion failures until the mean edge erasure is below {limit:g}",
        ),
        ASSEMBLY_ASSUMED_IDEAL,
    )


@dataclass(frozen=True, slots=True)
class SweepPoint:
    """掃描的一個點 / one sweep point."""

    parameter: str
    value: float
    p_logical: Mapping[int, Estimate]
    p_erase: float
    p_flip: float


@dataclass(frozen=True, slots=True)
class QECResult:
    """記憶實驗的結果（spec §14.5）/ memory-experiment result.

    Attributes:
        p_logical: 整個實驗的邏輯失敗率（primal 或 dual 任一空間切面）/ logical failure probability.
        p_logical_per_round: 1 − (1 − p_L)^{1/rounds}.
        p_unencoded_per_round: 未編碼的裸 qubit 每層錯誤率 ε = p_e/2 + (1 − p_e) p_f（邊平均）/
            error per layer of a bare unencoded qubit.
        p_unencoded: 同樣層數的未編碼錯誤率 1 − (1 − ε)^rounds / the same duration unencoded.
        physical_summary: 平均 p_erase、p_flip、光子透射等 / physical summary.
        decoder_latency: 延遲統計 / latency statistics.
        backlog_ok: 吞吐量是否足夠 / whether decoder throughput keeps up.
        threshold_estimate: 只掃描一個參數時由 d=3/d=5 交點估計（該參數的 SI 值）；掃描多個參數時為 None，見
            ``threshold_estimates`` / from the d=3 vs d=5 crossing when one parameter is swept (an SI value of
            that parameter); None when several are, see ``threshold_estimates``.
        threshold_estimates: 每個掃描的參數各自的交點（None = 掃描範圍內沒有交點）/ the crossing of each
            swept parameter (None = no crossing in its range).
        warnings: 給 manifest 的警告（:func:`memory_warnings`）/ warnings for the manifest.
        sweep: 掃描結果 / sweep results.
        trace: 近似步驟 / approximation steps.
        independence_assumptions: 宣告的獨立性假設（§7.16）/ declared independence assumptions.
    """

    d: int
    rounds: int
    resource: str
    decoder: str
    shots: int
    p_logical: Estimate
    p_logical_per_round: Estimate
    p_unencoded_per_round: float
    p_unencoded: float
    physical_summary: Mapping[str, float]
    decoder_latency: LatencyStats
    backlog_ok: bool
    threshold_estimate: Estimate | None = None
    sweep: tuple[SweepPoint, ...] = ()
    correlated: bool = True
    trace: tuple[ApproximationStep, ...] = ()
    independence_assumptions: tuple[str, ...] = ()
    #: 完整的 provenance trace（元件、參數、instrument 雜湊、physics → T2 近似鏈；spec §9.5）/ the
    #: full provenance trace (components, parameters, instrument hashes, chain physics → T2)
    provenance: ProvenanceTrace | None = None
    threshold_estimates: Mapping[str, Estimate | None] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "qcsope.qec_result/0.1",
            "d": self.d,
            "rounds": self.rounds,
            "resource": self.resource,
            "decoder": self.decoder,
            "shots": self.shots,
            "correlated": self.correlated,
            "p_logical": self.p_logical.to_json(),
            "p_logical_per_round": self.p_logical_per_round.to_json(),
            "p_unencoded_per_round": self.p_unencoded_per_round,
            "p_unencoded": self.p_unencoded,
            "physical_summary": dict(self.physical_summary),
            "decoder_latency": self.decoder_latency.to_json(),
            "backlog_ok": self.backlog_ok,
            "threshold_estimate": None
            if self.threshold_estimate is None
            else self.threshold_estimate.to_json(),
            "threshold_estimates": {
                k: None if v is None else v.to_json() for k, v in self.threshold_estimates.items()
            },
            "erasure_threshold": ERASURE_THRESHOLDS[self.resource],
            "warnings": list(self.warnings),
            "sweep": [
                {
                    "parameter": s.parameter,
                    "value": s.value,
                    "p_erase": s.p_erase,
                    "p_flip": s.p_flip,
                    "p_logical": {str(k): v.to_json() for k, v in s.p_logical.items()},
                }
                for s in self.sweep
            ],
            "trace": [
                {"from": t.from_tier, "to": t.to_tier, "method": t.method, "discarded": list(t.discarded)}
                for t in self.trace
            ],
            "independence_assumptions": list(self.independence_assumptions),
            "provenance": None if self.provenance is None else self.provenance.to_json(),
        }


def per_round(p: Estimate, rounds: int) -> Estimate:
    def f(x: float) -> float:
        return float(1.0 - (1.0 - min(max(x, 0.0), 1.0)) ** (1.0 / rounds))

    se = p.std_error * (1.0 / rounds) * (1.0 - min(p.value, 1 - 1e-12)) ** (1.0 / rounds - 1.0)
    return Estimate(f(p.value), f(p.low), f(p.high), float(se), p.n, p.method)


def _simulate(
    lattice: FBQCLattice,
    model: DeviceQECModel,
    decoder: Decoder,
    shots: int,
    rng: np.random.Generator,
    correlated: bool,
    pilot_shots: int,
) -> tuple[Estimate, LatencyStats, LatticeErrorModel, int]:
    lem, b, lat = _self_consistent(
        lattice,
        model,
        decoder,
        shots,
        rng,
        correlated=correlated,
        pilot_shots=pilot_shots,
        cuts=list(lattice.spatial_cuts),
    )
    fails = b.primal.any(axis=1) | b.dual.any(axis=1)
    k = int(fails.sum())
    return Estimate.proportion(k, shots), lat, lem, k


def _unencoded(lem: LatticeErrorModel) -> tuple[float, float, float]:
    pe, pf = lem.marginals()
    eps = float(np.mean(pe / 2 + (1 - pe) * pf))
    return eps, float(pe.mean()), float(pf.mean())


def memory_experiment(
    device: RealizedDevice,
    d: int,
    rounds: int,
    shots: int,
    decoder: Decoder | None = None,
    sweep: Mapping[str, Sequence[float]] | None = None,
    *,
    resource: Resource = "ring6_encoded22",
    seed: int = 0,
    correlated: bool = True,
    model: DeviceQECModel | None = None,
    latency: DecoderLatencyModel | None = None,
    pilot_shots: int = 200,
    sweep_distances: tuple[int, int] = (3, 5),
    fusion_kind: str = "II_boosted",
) -> QECResult:
    """FBQC 記憶實驗（spec §14.5）/ FBQC memory experiment.

    Args:
        device: 模擬的裝置 / the simulated device.
        d, rounds: 碼距與層數（週期邊界）/ distance and layers (periodic boundaries).
        decoder: 預設 :class:`UnionFindDecoder` / defaults to union-find.
        sweep: ``{"元件.參數": [SI 值, …]}`` 或 ``{"decoder.f_clk_scale": [...]}``；給定時對每個值以
            ``sweep_distances`` 兩個碼距執行並估計閾值交點 / per-value runs at two distances and the
            threshold crossing. 掃描解碼器或 feed-forward 鏈的元件參數時，延遲跟著改變 / sweeping a
            parameter of the decoder or the feed-forward chain changes the latency.
        resource: ``ring6``、``ring6_encoded22``（預設，見 spec §14.1）或 ``rhg``.
        correlated: False = 宣告的 i.i.d. 對照模型（§7.16 (c)）/ declared i.i.d. comparison model.
        model: 預先計算的 :class:`DeviceQECModel`（掃描時重用）/ precomputed device model.
        latency: 取代裝置的解碼器時序模型 / replaces the device's decoder timing model.

    Raises:
        ValueError: ``shots`` < 1，或 ``sweep`` 的元件、參數或數值不正確、對實驗沒有作用 / ``shots`` < 1, or a
            component, parameter or value of ``sweep`` is wrong or has no effect on the experiment.
    """
    check_shots(shots)
    dec = decoder if decoder is not None else UnionFindDecoder()
    rng = make_generator(seed)
    for name, values in (sweep or {}).items():
        _check_sweep(device, name, values)
    mdl = model if model is not None else device_qec_model(device, fusion_kind=fusion_kind)
    if latency is not None:
        mdl = mdl.with_latency(latency)
    lattice = build_fbqc_lattice(d, rounds, resource)
    p_l, lat, lem, _ = _simulate(lattice, mdl, dec, shots, rng, correlated, pilot_shots)
    eps, pe, pf = _unencoded(lem)
    pairs = {mdl.eta_pair(x) for x in lat.buffer_time_per_layer_s} or {mdl.eta_pair(lat.buffer_time_s)}
    eta_i, eta_d = (
        pairs.pop()
        if len(pairs) == 1
        else tuple(float(np.mean([mdl.eta_pair(x)[k] for x in lat.buffer_time_per_layer_s])) for k in (0, 1))
    )
    summary = {
        **dict(mdl.summary),
        "mean_p_erase": pe,
        "mean_p_flip": pf,
        "eta_independent_photon": eta_i,
        "eta_dependent_photon": eta_d,
        "layer_period_s": mdl.layer_period_s,
        "f_clk_decoder_hz": mdl.latency.f_clk_hz,
    }
    points: list[SweepPoint] = []
    thresholds: dict[str, Estimate | None] = {}
    if sweep:
        for name, values in sweep.items():
            models = [_sweep_model(device, name, float(v), mdl, fusion_kind) for v in values]
            _check_acts(device, name, values, mdl, models)
            pts = [
                _sweep_point(
                    name,
                    float(v),
                    m,
                    resource,
                    rounds,
                    shots,
                    dec,
                    rng,
                    correlated,
                    pilot_shots,
                    sweep_distances,
                )
                for v, m in zip(values, models, strict=True)
            ]
            points.extend(pts)
            xs = np.array([p.value for p in pts])
            a, b = sweep_distances
            thresholds[name] = crossing_threshold(
                xs,
                np.array([p.p_logical[a].value for p in pts]),
                np.array([p.p_logical[b].value for p in pts]),
                shots,
                shots,
                rng=rng,
            )
    return QECResult(
        d=d,
        rounds=rounds,
        resource=resource,
        decoder=dec.name,
        shots=shots,
        p_logical=p_l,
        p_logical_per_round=per_round(p_l, rounds),
        p_unencoded_per_round=eps,
        p_unencoded=1.0 - (1.0 - eps) ** rounds,
        physical_summary=summary,
        decoder_latency=lat,
        backlog_ok=lat.backlog_ok,
        threshold_estimate=next(iter(thresholds.values())) if len(thresholds) == 1 else None,
        sweep=tuple(points),
        correlated=correlated,
        trace=lem.trace,
        independence_assumptions=lem.independence_assumptions,
        provenance=lattice_trace(
            device,
            "fbqc_memory",
            f"fbqc_memory:{resource}:d{d}",
            mdl.instruments(),
            lem.trace,
            tuple(lem.independence_assumptions),
        ),
        threshold_estimates=thresholds,
        warnings=(*memory_warnings(pe, resource), *mdl.warnings),
    )


#: 只透過 feed-forward 鏈影響記憶實驗的元件型別 / types that act on the experiment only through the chain
_CHAIN_TYPES = ("time_tagger", "fpga_controller", "realtime_decoder")


def _check_sweep(device: RealizedDevice, name: str, values: Sequence[float]) -> None:
    """掃描的參數必須存在、數值合乎物理，且對實驗有作用 / a swept parameter must exist, take physical
    values and act on the experiment."""
    vals = [float(v) for v in values]
    if not vals:
        raise ValueError(f"sweep[{name!r}] 沒有數值 / has no values")
    if name == "decoder.f_clk_scale":
        bad = [v for v in vals if not (math.isfinite(v) and v > 0.0)]
        why = f"{bad} (must be > 0)" if bad else None
    else:
        cid, _, param = name.partition(".")
        why = override_error(device, cid, [param])
        if why is None:
            why = "; ".join(filter(None, (override_value_error(device, cid, {param: v}) for v in vals)))
        if not why and device.device.components[cid].type in _CHAIN_TYPES:
            ff = device_feedforward(device)
            if cid not in ff.sources.values():
                used = sorted({s for s in ff.sources.values() if s in device.device.components})
                why = (
                    f"{cid} 不在模擬的 feed-forward 路線 {ff.route!r} 上 / is not on the simulated "
                    f"feed-forward route {ff.route!r} (used: {', '.join(used)})"
                )
    if why:
        raise ValueError(f"sweep[{name!r}]: {why}")


def _sweep_model(
    device: RealizedDevice, name: str, value: float, base: DeviceQECModel, fusion_kind: str
) -> DeviceQECModel:
    """掃描參數為 ``value`` 時的物理輸入 / the physics inputs with the swept parameter at ``value``."""
    if name == "decoder.f_clk_scale":
        return base.with_latency(base.latency.scaled_clock(value))
    comp, _, param = name.partition(".")
    mdl = device_qec_model(device, fusion_kind=fusion_kind, overrides={comp: {param: value}})
    nominal = _decoder_latency(device_feedforward(device), base.latency.algorithm)
    if mdl.latency.for_algorithm(base.latency.algorithm) == nominal:
        return mdl.with_latency(base.latency)  # 掃描不影響解碼器：沿用給定的時序 / keep the given timing
    if base.latency != nominal:
        raise ValueError(
            f"{name} 改變解碼器時序，但呼叫者已指定另一個時序模型；請改掃 decoder.f_clk_scale，或不給 "
            f"latency / {name} changes the decoder timing, but the caller gave another timing model; "
            "sweep decoder.f_clk_scale instead, or do not give a latency"
        )
    return mdl


def _same_physics(a: DeviceQECModel, b: DeviceQECModel) -> bool:
    """兩組物理輸入的數值是否完全相同 / whether two sets of physics inputs hold exactly the same numbers."""

    def arrays(m: DeviceQECModel) -> list[Any]:
        fusions = [
            m.fusion,
            *(f for _, f in m.drift_nodes or ()),
            *(f for _, _, nodes in m.flip_drifts for _, f in nodes),
        ]
        out: list[Any] = [
            [*m.prep_pauli, m.false_herald_fraction, m.eta_upstream, m.alpha_db_per_m, m.group_index],
            [m.layer_period_s, m.drift_std],
        ]
        for f in fusions:
            out.append(f.joint)
            if f.instrument is not None:  # 編碼 fusion 直接由它組合 / the encoded fusion is built from it
                out += [k for key in sorted(f.instrument.outcomes) for k in f.instrument.outcomes[key]]
        return out

    x, y = arrays(a), arrays(b)
    return (
        (a.latency, a.chain) == (b.latency, b.chain)
        and len(x) == len(y)
        and all(np.array_equal(i, j) for i, j in zip(x, y, strict=True))
    )


def _check_acts(
    device: RealizedDevice,
    name: str,
    values: Sequence[float],
    base: DeviceQECModel,
    models: Sequence[DeviceQECModel],
) -> None:
    """不同的數值給出完全相同的物理輸入時報錯：該元件在其精度層級忽略這個參數，曲線沒有意義。
    An error when different values give exactly the same physics inputs: the part ignores the parameter at
    its fidelity level, and the curve would mean nothing."""
    cid, _, param = name.partition(".")
    if name == "decoder.f_clk_scale":
        nominal = 1.0
    else:
        given = component_params(device, cid).get(param)
        nominal = math.nan if given is None else float(given.value_si)
    if all(float(v) == nominal for v in values) or not all(_same_physics(m, base) for m in models):
        return
    if math.isnan(nominal) and len({float(v) for v in values}) < 2:
        return  # 裝置沒有給名義值，無從比較 / the device gives no nominal value to compare with
    level = device.device.components[cid].fidelity if cid in device.device.components else ""
    raise ValueError(
        f"sweep[{name!r}] 對實驗沒有作用：{cid} 的精度層級 {level} 不使用這個參數，或元件不在模擬的路徑上；請提高層級"
        f"（例如 overrides={{'{cid}.fidelity': 'L1'}}）/ has no effect on the experiment: {cid} at fidelity "
        f"{level} does not use this parameter, or the part is not on the simulated path; raise the level "
        f"(e.g. overrides={{'{cid}.fidelity': 'L1'}})"
    )


def _sweep_point(
    name: str,
    value: float,
    mdl: DeviceQECModel,
    resource: Resource,
    rounds: int,
    shots: int,
    dec: Decoder,
    rng: np.random.Generator,
    correlated: bool,
    pilot_shots: int,
    distances: tuple[int, int],
) -> SweepPoint:
    pls: dict[int, Estimate] = {}
    pe = pf = 0.0
    for dd in distances:
        lattice = build_fbqc_lattice(dd, rounds, resource)
        est, _, lem, _ = _simulate(lattice, mdl, dec, shots, rng, correlated, pilot_shots)
        pls[dd] = est
        _, pe, pf = _unencoded(lem)
    return SweepPoint(name, value, pls, pe, pf)


# ------------------------------------------------------------------------------ thresholds
#: 交點兩側各需有一點的差異達到這個顯著性（σ）。只差一次失敗（0 對 1）是 1/√2 σ，不算證據；其餘的統計
#: 不確定度由 bootstrap 回報 / each side of a crossing needs a point with a difference of this many σ. A
#: difference of a single failure (0 vs 1) is 1/√2 σ and no evidence; beyond that the bootstrap reports the
#: statistical uncertainty
_CROSSING_SIGMAS = 0.75


def crossing_threshold(
    x: NDArray[np.float64],
    p_small: NDArray[np.float64],
    p_large: NDArray[np.float64],
    n_small: int,
    n_large: int,
    *,
    rng: np.random.Generator | None = None,
    n_boot: int = 300,
) -> Estimate | None:
    """兩個碼距的 p_L 曲線交點（線性內插 p_large − p_small 的變號）；以參數 bootstrap 求不確定度。
    Crossing of two p_L curves (linear interpolation of the sign change of the difference), with a
    parametric-bootstrap uncertainty.

    兩個估計相等的點（例如都是零失敗或都飽和）不帶資訊，不算交點。有多個變號時取兩側證據最強的一個；
    兩側都要有差異達 ``_CROSSING_SIGMAS`` 的點，否則是統計起伏。
    Points where both estimates are equal (both without failures, or both saturated) carry no
    information and are no crossing. Of several sign changes the one with the strongest evidence on
    both sides counts; each side needs a point that differs by ``_CROSSING_SIGMAS``, otherwise the
    sign change is a statistical fluctuation.

    回傳 None 表示掃描範圍內沒有交點 / None when the scan shows no crossing."""
    xs = np.asarray(x, dtype=float)
    order = np.argsort(xs)
    xs = xs[order]
    a, b = np.asarray(p_small, dtype=float)[order], np.asarray(p_large, dtype=float)[order]

    def cross(pa: NDArray[np.float64], pb: NDArray[np.float64]) -> tuple[float, float]:
        """(交點, 較弱一側的顯著性) / (crossing, significance of its weaker side)."""
        keep = pb != pa
        xk, diff = xs[keep], (pb - pa)[keep]
        sa = np.maximum(np.sqrt(np.clip(pa * (1.0 - pa), 0.0, None) / n_small), 1.0 / n_small)[keep]
        sb = np.maximum(np.sqrt(np.clip(pb * (1.0 - pb), 0.0, None) / n_large), 1.0 / n_large)[keep]
        z = diff / np.hypot(sa, sb)
        best, where = 0.0, math.nan
        for i in range(len(diff) - 1):
            if diff[i] * diff[i + 1] >= 0:
                continue
            side = math.copysign(1.0, diff[i])
            weaker = min(float(np.max(side * z[: i + 1])), float(np.max(-side * z[i + 1 :])))
            if weaker > best:
                t = diff[i] / (diff[i] - diff[i + 1])
                best, where = weaker, float(xk[i] + t * (xk[i + 1] - xk[i]))
        return where, best

    v, evidence = cross(a, b)
    if not np.isfinite(v) or evidence < _CROSSING_SIGMAS:
        return None
    g = rng if rng is not None else make_generator(12345)
    boots = []
    for _ in range(n_boot):
        ra = g.binomial(n_small, np.clip(a, 0, 1)) / n_small
        rb = g.binomial(n_large, np.clip(b, 0, 1)) / n_large
        c, _ = cross(ra, rb)
        if np.isfinite(c):
            boots.append(c)
    if len(boots) < 10:
        return Estimate(v, v, v, math.nan, len(boots), "bootstrap")
    bs = np.asarray(boots)
    lo, hi = np.quantile(bs, [0.025, 0.975])
    return Estimate(
        v, float(min(lo, v)), float(max(hi, v)), float(bs.std(ddof=1)), int(n_small + n_large), "bootstrap"
    )


def erasure_only_threshold(
    graph_builder: Any,
    sizes: Sequence[int],
    p_values: Sequence[float],
    shots: int,
    *,
    decoder: Decoder | None = None,
    seed: int = 0,
) -> tuple[Estimate | None, dict[int, list[Estimate]]]:
    """純 erasure（被抹除邊以 1/2 翻轉）的閾值：最小與最大尺寸曲線的交點 / pure-erasure threshold.

    ``graph_builder(size)`` 回傳 :class:`~qcsope.qec.graph.SyndromeGraph`；失敗 = 任一切面奇偶為 1。
    """
    check_shots(shots)
    dec = decoder if decoder is not None else UnionFindDecoder()
    rng = make_generator(seed)
    curves: dict[int, list[Estimate]] = {}
    for s in sizes:
        g = graph_builder(s)
        row = []
        for p in p_values:
            er = rng.random((shots, g.n_edges)) < p
            fl = er & (rng.random(er.shape) < 0.5)
            lf, _ = decode_batch(dec, g, fl, er)
            row.append(Estimate.proportion(int(lf.any(axis=1).sum()), shots))
        curves[s] = row
    lo, hi = min(sizes), max(sizes)
    thr = crossing_threshold(
        np.asarray(p_values),
        np.array([e.value for e in curves[lo]]),
        np.array([e.value for e in curves[hi]]),
        shots,
        shots,
        rng=rng,
    )
    return thr, curves

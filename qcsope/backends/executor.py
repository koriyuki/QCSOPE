"""PIR 執行器（T0）：控制設定 → 光路 → 光子數分布 → 探測器事件（spec §8.1、§12.2、§13.1）。

PIR executor (T0): control settings → optical network → photon-number distribution → detector
events (spec §8.1, §12.2, §13.1).

流程 / flow (每批環境樣本 / per environment batch)::

    runtime = 裝置初始 runtime + PIR static settings + set_switch
    光源 derive_dynamics → SourceEmission（光子數分布、偏振、發射延遲）
    NetworkBuilder → LinearOpticalNetwork（光源模式 → 探測器模式）
    FockEngine → 各探測器光子數的聯合分布（遺失光子已 trace out）
    每個 shot：多項式抽樣佔據數 → Binomial(η) 偵測 → Bernoulli(p_dark(視窗)) → 時間戳（含抖動）

探測器的 dead time 記憶效應不在 CP3 範圍（每個 shot 獨立，shot 週期涵蓋全部偵測視窗）；
afterpulsing 與波包時間形狀於 CP5 加入。
Detector dead-time memory is outside CP3 (shots are independent; the shot period covers every
detection window); afterpulsing and temporal wavepackets arrive in CP5.
"""

from __future__ import annotations

import itertools
import math
import multiprocessing
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from qcsope.compiler.pir import PhysicalIR
from qcsope.engines.t0.detection import capture_probability, click_pattern_distribution, detector_occupations
from qcsope.engines.t0.fock import FockEngine, MixedInput
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.engines.t0.wavepacket import ExponentialWavepacket, overlap
from qcsope.errors import BackendError
from qcsope.hardware import RealizedDevice, RuntimeState
from qcsope.hardware.thermal import crosstalk_environment
from qcsope.physics.base import C_LIGHT, DetectorPOVM, SourceEmission
from qcsope.physics.detectors.dynamics import apply_memory
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.results.decode import SHOT_CLASSES, classify_clicks
from qcsope.results.events import CAUSE_AFTERPULSE, CAUSE_DARK, CAUSE_MULTI, CAUSE_PHOTON, EventBatch

__all__ = [
    "BatchPhysics",
    "ExecutionSettings",
    "batch_physics",
    "environment_samples",
    "exact_outcomes",
    "pir_runtime",
    "resolve_workers",
    "sample_events",
    "shot_period",
    "simulate_events",
    "wavelength_of",
    "with_crosstalk",
]


@dataclass(frozen=True, slots=True)
class ExecutionSettings:
    """執行選項 / execution options.

    Attributes:
        overrides: 元件 → 參數 → SI 值（noise budget 的理想化）/ per-component parameter overrides.
        fidelity: 元件 → 精度層級覆蓋 / per-component fidelity override.
        env_batches: 環境抽樣批數（上限）/ maximum number of environment draws.
        environment: 固定環境（不抽樣）/ fixed environment (no sampling).
        max_photons: Fock 引擎的光子上限；超過的光源組態計入截斷權重 / photon cap of the Fock engine;
            source configurations above it count as truncated weight.
        max_source_occupation: 每個光源輸出埠的光子數上限（None = 不限）；用於多光子 ablation，被丟棄
            的組態計入截斷權重並重新正規化 / cap on photons per source port (None = none), for
            multi-photon ablations; dropped configurations count as truncated and are renormalized.
        spectral_bins: 0 = 單色光路（中心波長）；K > 0 時在 K 個頻率格點上重新推導每個元件作用，光子帶
            光源頻譜的內部態（T0 光譜相位 φ(ω)，spec §7.2、§7.8、§8.1）/ 0 = monochromatic network at
            the centre wavelength; K > 0 re-derives every component on a K-point frequency grid and
            the photons carry their source spectrum as internal state (T0 spectral phase φ(ω)).
    """

    overrides: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    fidelity: Mapping[str, str] = field(default_factory=dict)
    env_batches: int = 16
    environment: EnvironmentSample | None = None
    max_photons: int = 8
    max_source_occupation: int | None = None
    spectral_bins: int = 0


@dataclass(frozen=True, slots=True)
class BatchPhysics:
    """一個環境樣本下的物理結果 / physics for one environment sample.

    Attributes:
        detectors: 探測器表 / detector table.
        occupations: int[K, n_det]，各探測器的光子數組態 / photon-number configurations.
        probabilities: float[K]，總和 1（已除去截斷權重）/ probabilities, normalized.
        truncated_weight: 光源截斷與引擎截斷的權重 / weight lost to truncation.
        responses: 探測器響應 / detector responses.
        arrival_s: 探測器 → 平均到達時間（相對於 shot 起點）/ mean arrival from shot start.
        windows: 探測器 → (起點, 寬度) / detector → (start, width).
    """

    detectors: tuple[str, ...]
    occupations: NDArray[np.int64]
    probabilities: NDArray[np.float64]
    truncated_weight: float
    responses: Mapping[str, DetectorPOVM]
    arrival_s: Mapping[str, float]
    windows: Mapping[str, tuple[float, float]]
    effects: tuple[str, ...] = ()


def pir_runtime(rd: RealizedDevice, pir: PhysicalIR) -> RuntimeState:
    """裝置初始 runtime + PIR 的靜態設定與開關路由 / initial runtime + PIR settings and routes."""
    rt = rd.device.runtime_state()
    for s in pir.static_settings:
        rt.set(f"{s.component}.{s.field}", s.value, 0.0)
    for ins in pir.instructions:
        if ins.op == "set_switch" and ins.value is not None:
            rt.set(f"{ins.target}.route", float(ins.value), ins.slot * pir.slot_s + ins.offset_s)
        elif ins.op == "set_eo_phase" and ins.value is not None:
            t = ins.slot * pir.slot_s + ins.offset_s
            path = f"{ins.target}.voltage"
            # 切換：記下步階前的電壓（L2 erf 邊緣用，SPEC-ENV-005）/ a transition: keep the voltage
            # before the step for the L2 erf edge
            before = rt.get(path) if rt.has(path) else 0.0
            if before != float(ins.value):
                rt.set(f"{ins.target}.voltage_previous", before, t)
            rt.set(path, float(ins.value), t)
    return rt


def with_crosstalk(rd: RealizedDevice, runtime: RuntimeState, env: EnvironmentSample) -> EnvironmentSample:
    """把熱串擾溫升（``thermal`` 區塊 × 加熱功率）加入環境樣本 / add crosstalk temperature rises.

    已有的 ``crosstalk_delta_T`` 鍵（例如測試直接給定）會與計算值相加。
    Existing ``crosstalk_delta_T`` keys (e.g. given directly by a test) are added to.
    """
    links = rd.crosstalk_links()
    if not links:
        return env
    powers = {
        ln.heater: runtime.get(f"{ln.heater}.power") if runtime.has(f"{ln.heater}.power") else 0.0
        for ln in links
    }
    vals = dict(env.values)
    for key, dt in crosstalk_environment(links, powers).items():
        base = vals.get(key)
        vals[key] = (base + dt) if base is not None else np.array([dt])
    return EnvironmentSample(vals, env.seed_key)


def wavelength_of(pir: PhysicalIR) -> float:
    v = pir.metadata.get("wavelength_m")
    return float(v) if isinstance(v, int | float) else 925e-9


def shot_period(pir: PhysicalIR) -> float:
    """涵蓋所有偵測視窗的 shot 週期（時槽整數倍）/ shot period covering every window (whole slots)."""
    end = max((s + w for s, w in pir.windows().values()), default=pir.slot_s)
    return max(1, math.ceil(end / pir.slot_s - 1e-12)) * pir.slot_s


def _triggered(pir: PhysicalIR) -> tuple[str, ...]:
    return tuple(sorted({i.target for i in pir.instructions if i.op == "trigger_source"}))


def batch_physics(
    rd: RealizedDevice,
    pir: PhysicalIR,
    env: EnvironmentSample,
    settings: ExecutionSettings | None = None,
    wavelength_m: float | None = None,
) -> BatchPhysics:
    """在一個環境樣本下計算探測器光子數分布 / detector photon-number distribution for one sample.

    Raises:
        BackendError: BACK-E002，光路無法組裝 / the network cannot be assembled.
    """
    opts = settings or ExecutionSettings()
    lam = wavelength_m if wavelength_m is not None else wavelength_of(pir)
    runtime = pir_runtime(rd, pir)
    env = with_crosstalk(rd, runtime, env)
    nb = NetworkBuilder(rd, runtime, env, lam, opts.overrides, opts.fidelity)
    sources = _triggered(pir)
    if not sources:
        raise BackendError("BACK-E002", "PIR 沒有觸發任何光源", "the PIR triggers no source")
    emissions: list[SourceEmission] = []
    starts: list[PortMode] = []
    for sid in sources:
        em = nb.action(sid)
        if not isinstance(em, SourceEmission):
            raise BackendError("BACK-E002", f"{sid} 不是光源", f"{sid} is not a source")
        emissions.append(em)
        starts.extend(PortMode(f"{sid}.{m}", em.polarization.get(m, "")) for m in em.modes_out)
    windows = pir.windows()
    grid = _spectral_grid(emissions, lam, opts.spectral_bins)
    net = (
        nb.network(starts)
        if grid is None
        else nb.spectral_network(starts, [float(x) for x in C_LIGHT / grid])
    )
    responses: dict[str, DetectorPOVM] = {}
    for d in sorted({lab.split(":", 1)[0] for lab in net.modes_out} | set(windows)):
        r = nb.action(d)
        if not isinstance(r, DetectorPOVM):
            raise BackendError("BACK-E002", f"{d} 不是探測器", f"{d} is not a detector")
        responses[d] = r
    # 光源組態的笛卡兒積 / Cartesian product of source configurations
    n_in = len(starts)
    eye = np.eye(n_in, dtype=np.complex128)
    inputs: list[MixedInput] = []
    offsets = np.cumsum([0] + [len(e.modes_out) for e in emissions])
    in_delay = net.input_delays_s if net.input_delays_s.size == n_in else np.zeros(n_in)
    t_arrive = [float(np.mean(in_delay[offsets[k] : offsets[k + 1]])) for k in range(len(emissions))]
    for combo in itertools.product(*[sorted(e.distribution.items()) for e in emissions]):
        w = math.prod(p for _, p in combo)
        n_ph = sum(sum(config) for config, _ in combo)
        if n_ph > opts.max_photons or (
            opts.max_source_occupation is not None
            and any(max(config, default=0) > opts.max_source_occupation for config, _ in combo)
        ):
            continue  # 權重計入截斷 / the weight counts as truncated
        photons = []
        origin: list[int] = []
        for k, (config, _) in enumerate(combo):
            for j, n_j in enumerate(config):
                photons.extend([eye[offsets[k] + j]] * n_j)
                origin.extend([k] * n_j)
        inp = MixedInput(w, tuple(photons))
        if grid is not None and photons:
            inputs.append(_spectral_input(inp, origin, emissions, grid))
        elif len(set(origin)) >= 2:
            inputs.extend(_distinguishable(inp, origin, emissions, t_arrive))
        else:
            inputs.append(inp)
    occ = detector_occupations(net, inputs, FockEngine(opts.max_photons), tuple(windows))
    det_ids = list(occ.detectors)
    col = occ.mode_detector
    trunc = occ.truncated_weight  # 光源 + 引擎截斷 / source + engine truncation
    emit = {s: e.emission_delay_s for s, e in zip(sources, emissions, strict=True)}
    mean_emit = float(np.mean(list(emit.values())))
    arrival: dict[str, float] = {}
    for d in det_ids:
        ds = [float(net.delays_s[m]) for m in range(len(net.modes_out)) if col[m] == det_ids.index(d)]
        arrival[d] = mean_emit + (float(np.mean(ds)) if ds else 0.0)
    effects = sorted(
        {e for em in emissions for e in em.effects} | {e for r in responses.values() for e in r.effects}
    )
    return BatchPhysics(
        occ.detectors,
        occ.occupations,
        occ.probabilities,
        trunc,
        responses,
        arrival,
        {d: windows.get(d, (0.0, shot_period(pir))) for d in det_ids},
        tuple(effects),
    )


def _source_spectrum(em: SourceEmission, nu: NDArray[np.float64]) -> NDArray[np.complex128]:
    """光源單光子頻譜振幅 f(ν)（格點上正規化）/ the source's single-photon spectral amplitude.

    SPDC：濾波後的高斯（``bandwidth_hz`` = 強度 FWHM）；量子點：Lorentzian（``linewidth_hz`` = FWHM，
    中心 ``center_frequency_hz``）。SPDC: filtered Gaussian; QD: Lorentzian line.
    """
    nu0 = C_LIGHT / em.wavelength_m
    if "linewidth_hz" in em.internal:
        gam = 0.5 * float(em.internal["linewidth_hz"])
        c = float(em.internal.get("center_frequency_hz", nu0)) + float(
            em.internal.get("frequency_offset_hz", 0.0)
        )
        amp = 1.0 / (gam + 1j * (nu - c))  # 指數衰減波包的頻譜 / spectrum of an exponential wavepacket
    elif "bandwidth_hz" in em.internal:
        sig = float(em.internal["bandwidth_hz"]) / (2.0 * math.sqrt(2.0 * math.log(2.0)))
        amp = np.exp(-0.25 * ((nu - nu0) / sig) ** 2).astype(np.complex128)
    else:
        raise BackendError(
            "BACK-E003",
            f"{em.component_id} 沒有頻譜資訊，無法使用 spectral_bins",
            f"{em.component_id} gives no spectrum; spectral_bins cannot be used",
        )
    out: NDArray[np.complex128] = np.asarray(amp / np.linalg.norm(amp), dtype=np.complex128)
    return out


def _spectral_grid(emissions: Sequence[SourceEmission], lam: float, bins: int) -> NDArray[np.float64] | None:
    """涵蓋所有光源頻譜的共同頻率格點（高斯 ±4σ、Lorentzian ±16 FWHM）/ a common frequency grid
    covering every source spectrum (Gaussian ±4σ, Lorentzian ±16 FWHM)."""
    if bins <= 0:
        return None
    lo, hi = math.inf, -math.inf
    for em in emissions:
        c = C_LIGHT / em.wavelength_m
        if "linewidth_hz" in em.internal:
            c = float(em.internal.get("center_frequency_hz", c)) + float(
                em.internal.get("frequency_offset_hz", 0.0)
            )
            half = 16.0 * float(em.internal["linewidth_hz"])  # Lorentzian 的翼 / Lorentzian wings
        elif "bandwidth_hz" in em.internal:
            half = 4.0 * float(em.internal["bandwidth_hz"]) / (2.0 * math.sqrt(2.0 * math.log(2.0)))
        else:
            _source_spectrum(em, np.array([C_LIGHT / lam]))  # 報錯 / raises BACK-E003
            continue
        lo, hi = min(lo, c - half), max(hi, c + half)
    grid: NDArray[np.float64] = np.linspace(lo, hi, int(bins)) if bins > 1 else np.array([0.5 * (lo + hi)])
    return grid


def _spectral_input(
    inp: MixedInput, origin: Sequence[int], emissions: Sequence[SourceEmission], nu: NDArray[np.float64]
) -> MixedInput:
    """頻譜模式的輸入組態：每個光子帶其光源的頻譜振幅 / photons carry their source's spectrum.

    目前每個組態只能來自單一發射：不同光源光子的雜質分支（Gram 模型的 √M 私有模式）不在頻率格點上。
    One emission per configuration for now: the impurity branch of photons from different sources
    (the Gram model's private √M modes) does not live on the frequency grid.
    """
    if len(set(origin)) > 1:
        raise BackendError(
            "BACK-E003",
            "spectral_bins 目前只支援每個組態的光子來自同一個發射",
            "spectral_bins supports photons from a single emission per configuration only",
            "多光源干涉請用預設的 Gram 模型（spectral_bins=0）",
            "use the default Gram model (spectral_bins=0) for multi-source interference",
        )
    xi = _source_spectrum(emissions[origin[0]], nu)
    internal = np.repeat(xi[:, None], len(inp.photons), axis=1)
    return MixedInput(inp.weight, inp.photons, internal=internal)


def _distinguishable(
    inp: MixedInput,
    origin: Sequence[int],
    emissions: Sequence[SourceEmission],
    arrival_s: Sequence[float] | None = None,
) -> list[MixedInput]:
    """不同光源的光子：波包 Gram 矩陣 + 正交雜質（x = √M）/ photons from different sources.

    同一次發射的光子共享內部態與雜質分支；量子點以指數波包（γ = 1/τ、中心頻率差、到達時間差）表示。
    每個發射以機率 x_k = √M_k 處於其波包，否則處於與其他發射正交的私有模式。
    Photons of one emission share the internal state and the impurity branch; QDs use exponential
    wavepackets (γ = 1/τ, centre-frequency difference, arrival-time difference). Emission k is in its
    wavepacket with probability √M_k, otherwise private.

    Args:
        arrival_s: 每個發射到達輸出的平均群延遲（波包起點）/ mean group delay of each emission to the
            outputs (wavepacket onset); None 為全部同時 / None = simultaneous.
    """
    kinds = sorted(set(origin))
    packets: dict[int, ExponentialWavepacket | None] = {}
    purity: dict[int, float] = {}
    nu_ref = float(emissions[kinds[0]].internal.get("center_frequency_hz", 0.0))
    for k in kinds:
        em = emissions[k]
        tau = em.emission_delay_s
        nu = float(em.internal.get("center_frequency_hz", nu_ref)) - nu_ref
        omega = 2.0 * math.pi * (nu + float(em.internal.get("frequency_offset_hz", 0.0)))
        t0 = float(arrival_s[k]) if arrival_s is not None else 0.0
        packets[k] = ExponentialWavepacket(1.0 / tau, t0, omega) if tau > 0 else None
        m = float(em.internal.get("indistinguishability", em.internal.get("purity", 1.0)))
        purity[k] = math.sqrt(max(min(m, 1.0), 0.0))
    impure = [k for k in kinds if purity[k] < 1.0]
    n = len(origin)
    out: list[MixedInput] = []
    for mask in itertools.product((True, False), repeat=len(impure)):
        private = {k for k, good in zip(impure, mask, strict=True) if not good}
        w = inp.weight * math.prod(purity[k] if k not in private else 1.0 - purity[k] for k in impure)
        if w <= 0.0:
            continue
        gram = np.eye(n, dtype=np.complex128)
        for i in range(n):
            for j in range(i + 1, n):
                ki, kj = origin[i], origin[j]
                if ki == kj:
                    gram[i, j] = 1.0
                elif ki in private or kj in private:
                    gram[i, j] = 0.0
                else:
                    pa, pb = packets[ki], packets[kj]
                    gram[i, j] = overlap(pa, pb) if pa is not None and pb is not None else 1.0
                gram[j, i] = np.conj(gram[i, j])
        out.append(MixedInput(w, inp.photons, gram))
    return out


def exact_outcomes(
    phys: BatchPhysics,
    logical_bits: Sequence[tuple[int, tuple[str, str]]],
    heralds: Sequence[str],
    n_clbits: int,
) -> dict[str, float]:
    """精確的結果機率（點擊樣式 → 解碼）/ exact outcome probabilities.

    Returns:
        位元串（accepted）與 ``aborted_herald``、``erased``、``invalid`` → 機率 / bitstrings and
        rejected classes → probability.
    """
    eff = np.array(
        [
            phys.responses[d].efficiency
            * capture_probability(phys.responses[d], phys.arrival_s[d], phys.windows[d])
            for d in phys.detectors
        ]
    )
    p_dark = np.array([phys.responses[d].dark_probability(phys.windows[d][1]) for d in phys.detectors])
    patterns, probs = click_pattern_distribution(phys.occupations, phys.probabilities, eff, p_dark)
    dec = classify_clicks(patterns, phys.detectors, logical_bits, heralds, n_clbits)
    out: dict[str, float] = {}
    for i in range(len(patterns)):
        c = int(dec.shot_class[i])
        key = "".join(str(int(b)) for b in dec.bits[i]) if c == 0 else SHOT_CLASSES[c]
        out[key] = out.get(key, 0.0) + float(probs[i])
    return dict(sorted(out.items()))


def sample_events(
    phys: BatchPhysics, n_shots: int, rng: np.random.Generator, period_s: float, first_shot: int = 0
) -> EventBatch:
    """逐 shot 抽樣偵測事件 / sample detector events shot by shot.

    Args:
        first_shot: 此批第一個 shot 的編號（時間戳以此位移）/ index of the batch's first shot.
    """
    n_det = len(phys.detectors)
    idx = rng.choice(len(phys.probabilities), size=n_shots, p=phys.probabilities)
    occ = phys.occupations[idx]  # [n, n_det]
    eta = np.array([phys.responses[d].efficiency for d in phys.detectors])
    detected = rng.binomial(occ, eta[None, :])
    p_dark = np.array([phys.responses[d].dark_probability(phys.windows[d][1]) for d in phys.detectors])
    dark = rng.random((n_shots, n_det)) < p_dark[None, :]
    jitter = rng.normal(0.0, 1.0, (n_shots, n_det))
    u = rng.random((n_shots, n_det))
    shots_l, dets_l, t_l, cause_l = [], [], [], []
    shot_ids = np.arange(n_shots, dtype=np.int64) + first_shot
    for j, d in enumerate(phys.detectors):
        resp = phys.responses[d]
        start, width = phys.windows[d]
        ph = detected[:, j] > 0
        dk = dark[:, j] & ~ph
        t_ph = shot_ids[ph] * period_s + phys.arrival_s[d] + resp.jitter_sigma_s * jitter[ph, j]
        if resp.jitter_tail_weight > 0 and resp.jitter_tail_time_s > 0:
            tail = rng.random(t_ph.size) < resp.jitter_tail_weight
            t_ph = t_ph + tail * rng.exponential(resp.jitter_tail_time_s, t_ph.size)
        t_dk = shot_ids[dk] * period_s + start + width * u[dk, j]
        cause_ph = np.where(detected[ph, j] >= 2, CAUSE_MULTI, CAUSE_PHOTON)
        s_j = np.concatenate([shot_ids[ph], shot_ids[dk]])
        t_j = np.concatenate([t_ph, t_dk])
        c_j = np.concatenate([cause_ph, np.full(int(dk.sum()), CAUSE_DARK)])
        if resp.memory != "none" or resp.afterpulse_probability > 0:
            # 探測器記憶跨 shot（spec §7.12、§7.16）/ detector memory across shots
            order_j = np.argsort(t_j, kind="stable")
            s_j, t_j, c_j = s_j[order_j], t_j[order_j], c_j[order_j]
            keep, ap = apply_memory(t_j, resp, rng)
            ap = ap[ap < (first_shot + n_shots) * period_s]
            s_j = np.concatenate([s_j[keep], np.floor(ap / period_s).astype(np.int64)])
            t_j = np.concatenate([t_j[keep], ap])
            c_j = np.concatenate([c_j[keep], np.full(ap.size, CAUSE_AFTERPULSE)])
        shots_l.append(s_j)
        dets_l.append(np.full(s_j.size, j))
        t_l.append(t_j)
        cause_l.append(c_j)
    shot = np.concatenate(shots_l).astype(np.int64)
    order = np.lexsort((np.concatenate(t_l), shot))
    return EventBatch(
        shot[order] - first_shot,
        np.concatenate(dets_l).astype(np.int32)[order],
        np.concatenate(t_l)[order] - first_shot * period_s,
        np.concatenate(cause_l).astype(np.int8)[order],
        phys.detectors,
        n_shots,
        period_s,
    )


def environment_samples(
    rd: RealizedDevice, pir: PhysicalIR, n_shots: int, seed: int, settings: ExecutionSettings
) -> list[tuple[int, EnvironmentSample]]:
    """(shot 數, 環境樣本) 的清單 / list of (shot count, environment sample)."""
    from qcsope.rng import make_generator

    if settings.environment is not None:
        return [(n_shots, settings.environment)]
    model = EnvironmentModel.from_device(rd)
    stochastic = model.stochastic
    n_b = max(1, min(settings.env_batches, n_shots)) if stochastic else 1
    sizes = [n_shots // n_b + (1 if i < n_shots % n_b else 0) for i in range(n_b)]
    rt = pir_runtime(rd, pir)
    # 共享過程：每個 batch 取同一條軌跡在其起始時間的值 / shared trajectory at each batch start
    period = shot_period(pir)
    starts = np.cumsum([0, *sizes[:-1]]) * period
    paths = model.sample_processes(np.asarray(starts, dtype=float), make_generator(seed, (3,)))
    out = []
    for b, size in enumerate(sizes):
        if stochastic:
            now = {k: float(v[b]) for k, v in paths.items()}
            env = model.sample(make_generator(seed, (1, b)), rt, now)
        else:
            env = model.nominal()
        out.append((size, env))
    return out


def _simulate_batch(
    job: tuple[RealizedDevice, PhysicalIR, EnvironmentSample, ExecutionSettings, int, int, int, float],
) -> tuple[EventBatch, float, tuple[str, ...]]:
    """一個環境批次：物理 → 抽樣（模組頂層，供 spawn 的 worker 使用）/ one environment batch:
    physics → sampling (module level, so spawned workers can import it)."""
    from qcsope.rng import make_generator

    rd, pir, env, settings, n_b, seed, b, period = job
    phys = batch_physics(rd, pir, env, settings)
    events = sample_events(phys, n_b, make_generator(seed, (2, b)), period)
    return events, phys.truncated_weight, tuple(phys.effects)


#: ``workers="auto"`` 只在第一批的物理計算超過這個時間時才開 worker（spawn 本身約需數秒）/
#: ``workers="auto"`` starts workers only when the first batch's physics takes longer (spawning
#: itself costs seconds).
AUTO_PARALLEL_MIN_BATCH_S = 2.0


def resolve_workers(workers: int | Literal["auto"], n_jobs: int, first_job_s: float) -> int:
    """實際使用的 worker 數 / the number of workers actually used.

    Raises:
        ValueError: ``workers`` 不是正整數或 ``"auto"`` / not a positive integer or ``"auto"``.
    """
    if workers == "auto":
        if first_job_s < AUTO_PARALLEL_MIN_BATCH_S:
            return 1
        return max(1, min(os.cpu_count() or 1, n_jobs))
    if isinstance(workers, bool) or not isinstance(workers, int | np.integer) or workers < 1:
        raise ValueError(
            f"workers must be a positive integer or 'auto' (got {workers!r}) / workers 必須為正整數或 'auto'"
        )
    return max(1, min(int(workers), n_jobs))


def simulate_events(
    rd: RealizedDevice,
    pir: PhysicalIR,
    n_shots: int,
    seed: int,
    settings: ExecutionSettings,
    workers: int | Literal["auto"] = 1,
) -> tuple[EventBatch, float, tuple[str, ...], int]:
    """完整的 T0 事件模擬（環境批次 → 物理 → 抽樣）/ full T0 event simulation.

    環境批次彼此獨立（每批有自己的 SeedSequence 子串流），所以可以用 ``multiprocessing``（spawn，
    Windows 安全）平行計算；結果與 worker 數無關，位元相同（spec §12.2）。
    Environment batches are independent (each has its own SeedSequence child stream), so they run in
    parallel with ``multiprocessing`` (spawn, Windows-safe); the result is bit-identical for any number
    of workers (spec §12.2).

    Args:
        workers: worker 程序數；``"auto"`` 在第一批夠慢時用 ``min(CPU 數, 批數)`` / worker processes;
            ``"auto"`` uses ``min(CPUs, batches)`` when the first batch is slow enough.

    Returns:
        (事件, 最大截斷權重, 效應, 環境批數) / (events, max truncated weight, effects, env batches).
    """
    period = shot_period(pir)
    envs = environment_samples(rd, pir, int(n_shots), seed, settings)
    jobs = [(rd, pir, env, settings, n_b, seed, b, period) for b, (n_b, env) in enumerate(envs)]
    t0 = time.perf_counter()
    outs = [_simulate_batch(jobs[0])]
    n_workers = resolve_workers(workers, len(jobs) - 1, time.perf_counter() - t0)
    if n_workers > 1:
        with multiprocessing.get_context("spawn").Pool(n_workers) as pool:
            outs.extend(pool.map(_simulate_batch, jobs[1:]))
    else:
        outs.extend(_simulate_batch(j) for j in jobs[1:])
    trunc = max(o[1] for o in outs)
    effects = sorted({e for o in outs for e in o[2]})
    return EventBatch.concatenate([o[0] for o in outs]), trunc, tuple(effects), len(envs)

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

import ast
import contextlib
import functools
import itertools
import math
import multiprocessing
import os
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, TypeVar

import numpy as np
from numpy.typing import NDArray

from qcsope.compiler.pir import PhysicalIR, eo_volts
from qcsope.engines.t0.detection import capture_probability, click_pattern_distribution, detector_occupations
from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput
from qcsope.engines.t0.network import NetworkBuilder, PortMode, RotatorStage
from qcsope.engines.t0.wavepacket import ExponentialWavepacket, GaussianWavepacket, Wavepacket, overlap
from qcsope.errors import BackendError
from qcsope.hardware import RealizedDevice, RuntimeState
from qcsope.physics.base import C_LIGHT, ClassicalTiming, DetectorPOVM, SourceEmission
from qcsope.physics.detectors.dynamics import apply_memory
from qcsope.physics.electronics import detector_tagger
from qcsope.physics.env_model import EnvironmentModel, with_crosstalk
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import source_wavelength
from qcsope.results.decode import SHOT_CLASSES, DecodedShots, classify_clicks, decode_frame
from qcsope.results.events import CAUSE_AFTERPULSE, CAUSE_DARK, CAUSE_MULTI, CAUSE_PHOTON, EventBatch

__all__ = [
    "BatchPhysics",
    "ExecutionSettings",
    "ReferenceOptics",
    "batch_physics",
    "environment_samples",
    "exact_outcomes",
    "operating_wavelength",
    "pir_runtime",
    "resolve_workers",
    "run_instance",
    "sample_events",
    "settings_from_json",
    "settings_to_json",
    "shot_period",
    "simulate_events",
    "spawned",
    "wavelength_of",
    "with_crosstalk",
]

_J = TypeVar("_J")
_R = TypeVar("_R")


@dataclass(frozen=True, slots=True)
class ReferenceOptics:
    """斷層掃描的參考光學：裝置旋轉元件的另一組，只用於準備輸入態或轉換量測基底（T0 直接路徑）。

    它是校正好的光學：與控制系統的模型 ``device`` 完全相同（含損耗），沒有製程抽樣與注入的故障，處於環境設定點，且
    消色差（只以中心波長求值）。所以斷層掃描看到的是受測元件的誤差，不是參考光學的。
    The reference optics of a tomography: a second set of the device's rotator parts that only prepares the
    input state or changes the measurement basis (T0 direct path). They are calibrated: exactly as the
    control system's model ``device`` has them (losses included), without sampled fabrication or injected
    faults, at the environment set-points, and achromatic (evaluated at the centre wavelength only). A
    tomography therefore shows the errors of the parts under test, not of the reference.

    Attributes:
        device: 這組元件的模型（控制系統的模型）/ the model of these parts (the control system's).
        controls: ``元件.欄位`` → SI 值 / ``component.field`` → SI value.
        entry / exit: |0⟩、|1⟩ 的輸入與輸出模式 ``(埠, 偏振)`` / input and output modes ``(port, pol)``.
        before: True = 在受測元件之前（製備）；False = 之後（分析，左右相反地放置，見
            :class:`~qcsope.engines.t0.network.RotatorStage`）/ before the parts under test (preparation) or
            after them (analysis; mirrored, see :class:`~qcsope.engines.t0.network.RotatorStage`).
    """

    device: RealizedDevice
    controls: Mapping[str, float]
    entry: tuple[tuple[str, str], tuple[str, str]]
    exit: tuple[tuple[str, str], tuple[str, str]]
    before: bool

    def to_json(self) -> dict[str, Any]:
        """manifest 的 ``reference_optics`` / the manifest's ``reference_optics``."""
        return {"role": "preparation" if self.before else "analysis", "controls": dict(self.controls)}

    def stage(self, wavelength_m: float, fidelity: Mapping[str, str]) -> RotatorStage:
        """組出這組元件 / build these parts."""
        rd = self.device
        runtime = rd.device.runtime_state()
        for path, value in self.controls.items():
            runtime.set(path, float(value), 0.0)
        env = with_crosstalk(rd, runtime, EnvironmentModel.from_device(rd).nominal(), wavelength_m)
        a, b = (PortMode(*m) for m in self.entry)
        c, d = (PortMode(*m) for m in self.exit)
        nb = NetworkBuilder(rd, runtime, env, wavelength_m, None, fidelity)
        return RotatorStage(nb, (a, b), (c, d), self.before)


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
        w_min: 權重低於此值的光源組態不計算，計入截斷權重（spec §8.1）；:meth:`VirtualBackend.exact` 在接受率
            很低時自動降低 / source configurations below this weight are skipped and count as truncated
            (spec §8.1); :meth:`VirtualBackend.exact` lowers it when the acceptance is small.
        spectral_bins: None（預設）= 自動：光路在光源頻寬內有色散，或同一發射的光子走不同群延遲時用
            ``AUTO_SPECTRAL_BINS`` 個頻率格點（量子點的 Lorentzian 譜線則加密到收斂），否則單色（見
            :func:`auto_spectral_mode`）；0 = 單色光路
            （中心波長）；K > 0 時在 K 個頻率格點上重新推導每個元件作用，光子帶光源頻譜的內部態（T0 光譜
            相位 φ(ω)，spec §7.2、§7.8、§8.1）/ None (default) = automatic: ``AUTO_SPECTRAL_BINS``
            frequency points (refined until converged for a QD's Lorentzian line) when the network
            disperses across the source band or photons of one
            emission see different group delays, else monochromatic; 0 = monochromatic network at the
            centre wavelength; K > 0 re-derives every component on a K-point frequency grid and the
            photons carry their source spectrum as internal state (T0 spectral phase φ(ω)).
        ideal_fusion: FBQC（T1）路線的 ``fusion_failure`` 反事實：fusion 的固有失敗當作成功，損耗與雜訊
            不變（spec §17；以 fusion 條件化抽樣執行）；其他路線拒絕（BACK-E003）/ the FBQC (T1)
            ``fusion_failure`` counterfactual: intrinsic fusion failures count as successes, loss and
            noise unchanged (run with fusion-conditioned sampling); other routes refuse it.
        reference: 斷層掃描的參考光學（只有 T0 直接路徑）/ the reference optics of a tomography (T0 direct path
            only).
    """

    overrides: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    fidelity: Mapping[str, str] = field(default_factory=dict)
    env_batches: int = 16
    environment: EnvironmentSample | None = None
    max_photons: int = 8
    max_source_occupation: int | None = None
    w_min: float = 1e-7
    spectral_bins: int | None = None
    ideal_fusion: bool = False
    reference: ReferenceOptics | None = None


@dataclass(frozen=True, slots=True)
class BatchPhysics:
    """一個環境樣本下的物理結果 / physics for one environment sample.

    Attributes:
        detectors: 探測器表 / detector table.
        occupations: int[K, n_det]，各探測器的光子數組態 / photon-number configurations.
        probabilities: float[K]，總和 1（已除去截斷權重）/ probabilities, normalized.
        truncated_weight: 光源截斷與引擎截斷的權重 / weight lost to truncation.
        below_w_min: 其中低於 ``w_min`` 的光源組態 / the part of it from configurations below ``w_min``.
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
    below_w_min: float = 0.0
    #: 探測器 → 它的時間標記器的時序（沒有標記器的不列出）/ detector → the timing of its time tagger (left out
    #: when there is none)
    taggers: Mapping[str, ClassicalTiming] = field(default_factory=dict)


def settings_to_json(settings: ExecutionSettings | None) -> dict[str, Any] | None:
    """``ExecutionSettings`` 的 JSON 形式（``job.json`` 與 run manifest），以 :func:`settings_from_json` 還原
    （spec §12.2）；``reference`` 不寫入（manifest 另有 ``reference_optics``）。
    ``ExecutionSettings`` as JSON for ``job.json`` and the run manifest, restored by
    :func:`settings_from_json`; ``reference`` is left out (the manifest's ``reference_optics`` names it)."""
    if settings is None:
        return None
    env = settings.environment
    return {
        "overrides": {c: {k: float(v) for k, v in p.items()} for c, p in settings.overrides.items()},
        "fidelity": dict(settings.fidelity),
        "environment": None
        if env is None
        else {
            "values": {k: np.asarray(v, dtype=float).tolist() for k, v in env.values.items()},
            "seed_key": list(env.seed_key),
        },
        "env_batches": settings.env_batches,
        "max_photons": settings.max_photons,
        "max_source_occupation": settings.max_source_occupation,
        "w_min": settings.w_min,
        "spectral_bins": settings.spectral_bins,
        "ideal_fusion": settings.ideal_fusion,
    }


def settings_from_json(doc: Mapping[str, Any] | None) -> ExecutionSettings | None:
    """:func:`settings_to_json` 的反函數（較早的檔案缺少的欄位取預設值）/ inverse of :func:`settings_to_json`
    (fields an older file lacks take their defaults)."""
    if doc is None:
        return None
    default = ExecutionSettings()
    env_doc = doc.get("environment")
    env = (
        None
        if env_doc is None
        else EnvironmentSample(
            {k: np.asarray(v, dtype=np.float64) for k, v in env_doc["values"].items()},
            tuple(int(x) for x in env_doc["seed_key"]),
        )
    )
    return ExecutionSettings(
        overrides={c: {k: float(v) for k, v in p.items()} for c, p in doc["overrides"].items()},
        fidelity=dict(doc.get("fidelity") or {}),
        environment=env,
        env_batches=doc.get("env_batches", default.env_batches),
        max_photons=doc.get("max_photons", default.max_photons),
        max_source_occupation=doc.get("max_source_occupation", default.max_source_occupation),
        w_min=doc.get("w_min", default.w_min),
        spectral_bins=doc.get("spectral_bins", default.spectral_bins),
        ideal_fusion=doc.get("ideal_fusion", default.ideal_fusion),
    )


def run_instance(rd: RealizedDevice, settings: ExecutionSettings | None) -> RealizedDevice:
    """一次執行模擬的實體：``rd`` 加上 ``settings`` 的覆寫與精度層級。每個執行入口都先呼叫它，之後的模組只讀回傳的實體 /
    the instance a run simulates: ``rd`` with the overrides and fidelity levels of ``settings``. Every entry
    of a run calls it first, and the modules after it read the returned instance only."""
    return rd if settings is None else rd.with_run_overrides(settings.overrides, settings.fidelity)


def pir_runtime(rd: RealizedDevice, pir: PhysicalIR) -> RuntimeState:
    """裝置初始 runtime + PIR 的靜態設定與開關路由 / initial runtime + PIR settings and routes."""
    rt = rd.device.runtime_state()
    for s in pir.static_settings:
        rt.set(f"{s.component}.{s.field}", s.value, 0.0)
    for ins in pir.instructions:
        if ins.op == "set_switch" and ins.value is not None:
            rt.set(f"{ins.target}.route", float(ins.value), ins.slot * pir.slot_s + ins.offset_s)
        elif (volts := eo_volts(ins)) is not None:
            t = ins.slot * pir.slot_s + ins.offset_s
            path = f"{ins.target}.voltage"
            # 切換：記下步階前的電壓（L2 erf 邊緣用，SPEC-ENV-005）/ a transition: keep the voltage
            # before the step for the L2 erf edge
            before = rt.get(path) if rt.has(path) else 0.0
            if before != volts:
                rt.set(f"{ins.target}.voltage_previous", before, t)
            rt.set(path, volts, t)
    return rt


def wavelength_of(pir: PhysicalIR) -> float:
    v = pir.metadata.get("wavelength_m")
    return float(v) if isinstance(v, int | float) else 925e-9


def operating_wavelength(rd: RealizedDevice, pir: PhysicalIR) -> float:
    """光路求值的波長：被觸發的光源實際發出的波長 / the wavelength at which the optics work: what the triggered
    source really emits.

    PIR 記的是編譯器所知的波長；製程偏差或單次執行的覆寫會使光源偏離它，分束比、相位與吸收都隨實際的光而變 /
    the PIR records the wavelength the compiler knew; a fabrication deviation or a per-run override moves the
    source away from it, and splitting ratios, phases and absorption follow the actual light.
    """
    for s in _triggered(pir):
        if s in rd.device.components:
            return source_wavelength(rd, s)
    return wavelength_of(pir)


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
    rd = run_instance(rd, opts)
    lam = wavelength_m if wavelength_m is not None else operating_wavelength(rd, pir)
    runtime = pir_runtime(rd, pir)
    env = with_crosstalk(rd, runtime, env, lam)
    stage = None if opts.reference is None else opts.reference.stage(lam, opts.fidelity)
    nb = NetworkBuilder(rd, runtime, env, lam, stage=stage)
    sources = _triggered(pir)
    if not sources:
        raise BackendError(
            "BACK-E002",
            "PIR 沒有觸發任何光源",
            "the PIR triggers no source",
            "使用含 trigger_source 指令的 PIR；以此裝置的 VirtualBackend(...).compile(circuit) 重新產生",
            "use a PIR with a trigger_source instruction; make it again with "
            "VirtualBackend(...).compile(circuit) for this device",
        )
    emissions: list[SourceEmission] = []
    starts: list[PortMode] = []
    for sid in sources:
        em = nb.action(sid)
        if not isinstance(em, SourceEmission):
            raise BackendError(
                "BACK-E002",
                f"{sid} 不是光源",
                f"{sid} is not a source",
                "trigger_source 的 target 必須是光源元件；PIR 可能屬於別的裝置，請以目前的裝置重新編譯電路",
                "the target of trigger_source must be a source component; the PIR may belong to another "
                "device, so compile the circuit again for this one",
            )
        emissions.append(em)
        starts.extend(PortMode(f"{sid}.{m}", em.polarization.get(m, "")) for m in em.modes_out)
    windows = pir.windows()
    offsets = np.cumsum([0] + [len(e.modes_out) for e in emissions])
    if opts.spectral_bins is None:
        mode = auto_spectral_mode(nb, starts, emissions, lam)
        bins = AUTO_SPECTRAL_BINS if mode != "monochromatic" else 0
        if bins and any("linewidth_hz" in e.internal for e in emissions):
            bins = -1  # Lorentzian 的長尾：自適應格點 / Lorentzian tails need the adaptive grid
    else:
        mode = "spectral" if opts.spectral_bins > 0 else "monochromatic"
        bins = opts.spectral_bins
    grid = _spectral_grid(emissions, lam, bins, widen=opts.spectral_bins is None)
    weights: NDArray[np.float64] | None = None
    if bins < 0:
        net, grid, weights = _adaptive_network(nb, starts, emissions, lam, mode == "delay")
    elif grid is None:
        net = nb.network(starts)
    elif mode == "delay":
        # 光路無色散：群延遲只依輸入模式而定，以 internal_phase 表示（一次建構）/ dispersion-free: the
        # group delay depends on the input mode only and is carried as internal_phase (one build)
        centre = nb.network(starts)
        net = replace(centre, internal_phase=_delay_phases(centre.input_delays_s, grid - C_LIGHT / lam))
    else:
        net = nb.spectral_network(starts, [float(x) for x in C_LIGHT / grid])
    if grid is not None and _private_slots(emissions):
        net = _with_private_copies(net, _private_slots(emissions))
    responses: dict[str, DetectorPOVM] = {}
    for d in sorted({lab.split(":", 1)[0] for lab in net.modes_out} | set(windows)):
        r = nb.action(d)
        if not isinstance(r, DetectorPOVM):
            raise BackendError(
                "BACK-E002",
                f"{d} 不是探測器",
                f"{d} is not a detector",
                "detect_window 的 target 與光路的終點必須是探測器元件；PIR 可能屬於別的裝置，請以目前的裝置"
                "重新編譯電路",
                "the targets of detect_window and the ends of the optical paths must be detector "
                "components; the PIR may belong to another device, so compile the circuit again for this "
                "one",
            )
        responses[d] = r
    # 光源組態的笛卡兒積 / Cartesian product of source configurations
    n_in = len(starts)
    eye = np.eye(n_in, dtype=np.complex128)
    inputs: list[MixedInput] = []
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
        ports: list[int] = []
        for k, (config, _) in enumerate(combo):
            for j, n_j in enumerate(config):
                photons.extend([eye[offsets[k] + j]] * n_j)
                origin.extend([k] * n_j)
                ports.extend([j] * n_j)
        inp = MixedInput(w, tuple(photons))
        if grid is not None and photons:
            inputs.extend(_spectral_input(inp, origin, emissions, grid, weights, ports))
        elif len(set(zip(origin, ports, strict=True))) >= 2:
            inputs.extend(_distinguishable(inp, origin, emissions, t_arrive, ports))
        else:
            inputs.append(inp)
    occ = detector_occupations(net, inputs, FockEngine(opts.max_photons, w_min=opts.w_min), tuple(windows))
    det_ids = list(occ.detectors)
    col = occ.mode_detector
    trunc = occ.truncated_weight  # 光源 + 引擎截斷 / source + engine truncation
    # 光子在光源觸發後才發出；PIR 的視窗從時槽 0 起算 / photons leave after their source's trigger, and the
    # PIR's windows are timed from slot 0
    fired: dict[str, float] = {}
    for i in pir.instructions:
        if i.op == "trigger_source":
            t_trig = i.slot * pir.slot_s + i.offset_s
            fired[i.target] = min(fired.get(i.target, t_trig), t_trig)
    emit = {s: fired[s] + e.emission_delay_s for s, e in zip(sources, emissions, strict=True)}
    mean_emit = float(np.mean(list(emit.values())))
    arrival: dict[str, float] = {}
    for d in det_ids:
        ds = [float(net.delays_s[m]) for m in range(len(net.modes_out)) if col[m] == det_ids.index(d)]
        arrival[d] = mean_emit + (float(np.mean(ds)) if ds else 0.0)
    taggers = {d: t for d in det_ids if (t := detector_tagger(rd, d)) is not None}
    effects = sorted(
        {e for em in emissions for e in em.effects}
        | {e for r in responses.values() for e in r.effects}
        | ({"timing_jitter"} if any(t.jitter_s > 0.0 for t in taggers.values()) else set())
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
        occ.below_w_min,
        taggers,
    )


def _source_spectrum(
    em: SourceEmission,
    nu: NDArray[np.float64],
    weights: NDArray[np.float64] | None = None,
    port: int = 0,
) -> NDArray[np.complex128]:
    """光源單光子頻譜振幅 f(ν)（格點上正規化）/ the source's single-photon spectral amplitude.

    ``weights``：不等距格點的求積權重（振幅乘 √w）/ quadrature weights of an uneven grid (amplitude × √w).
    ``port``：光子的輸出埠（SPDC 的信號與閒置頻移相反）/ the photon's output port (the shifts of an SPDC
    signal and idler are opposite).

    SPDC：濾波後的高斯（``bandwidth_hz`` = 強度 FWHM）；量子點：Lorentzian（``linewidth_hz`` = FWHM，
    中心 ``center_frequency_hz``）。SPDC: filtered Gaussian; QD: Lorentzian line.
    """
    nu0 = C_LIGHT / em.wavelength_m
    if "linewidth_hz" in em.internal:
        gam = 0.5 * float(em.internal["linewidth_hz"])
        c = float(em.internal.get("center_frequency_hz", nu0)) + em.frequency_offset_hz(port)
        amp = 1.0 / (gam + 1j * (nu - c))  # 指數衰減波包的頻譜 / spectrum of an exponential wavepacket
    elif "bandwidth_hz" in em.internal:
        sig = float(em.internal["bandwidth_hz"]) / (2.0 * math.sqrt(2.0 * math.log(2.0)))
        c = nu0 + em.frequency_offset_hz(port)  # 如溫度造成的失諧 / e.g. temperature
        amp = np.exp(-0.25 * ((nu - c) / sig) ** 2).astype(np.complex128)
    else:
        raise BackendError(
            "BACK-E003",
            f"{em.component_id} 沒有頻譜資訊，無法使用 spectral_bins",
            f"{em.component_id} gives no spectrum; spectral_bins cannot be used",
            f"使用 spectral_bins=0（單色）或 None（自動），或把 {em.component_id} 的 fidelity 提高到 L1；"
            "L0 光源沒有線寬",
            "use spectral_bins=0 (monochromatic) or None (automatic), or raise the fidelity of "
            f"{em.component_id} to L1; an L0 source has no linewidth",
        )
    if weights is not None:
        amp = amp * np.sqrt(weights)
    out: NDArray[np.complex128] = np.asarray(amp / np.linalg.norm(amp), dtype=np.complex128)
    return out


def _adaptive_network(
    nb: NetworkBuilder,
    starts: Sequence[PortMode],
    emissions: Sequence[SourceEmission],
    lam: float,
    delay: bool,
) -> tuple[LinearOpticalNetwork, NDArray[np.float64], NDArray[np.float64]]:
    """Lorentzian 光源的自動頻率格點：(光路, 頻率, 求積權重) / the automatic frequency grid for
    Lorentzian lines: (network, frequencies, quadrature weights).

    格點為 ν = c + γ·sinh t、t 等距：中心密、長尾疏，涵蓋 ±``_LORENTZ_REACH`` 個半寬。每次把間距減半
    （沿用已算過的點），直到單光子輸出（功率與同調）和各光源的頻譜重疊變化小於 ``_SPECTRAL_CONVERGED``，
    或達到 ``_SPECTRAL_MAX_POINTS``。等距 16 點的間距約 2 個線寬，連譜線本身都取樣不到。
    Points ν = c + γ·sinh t with even t: dense in the line, sparse in the tails, out to
    ±``_LORENTZ_REACH`` half-widths. The step is halved (reusing the points already built) until the
    single-photon outputs (powers and coherences) and the sources' spectral overlaps change by less than
    ``_SPECTRAL_CONVERGED``, or ``_SPECTRAL_MAX_POINTS`` is reached. Sixteen even points lie about two
    linewidths apart and hardly sample the line at all.
    """
    nu0 = C_LIGHT / lam
    lines = [e for e in emissions if "linewidth_hz" in e.internal]
    centres = [
        float(e.internal.get("center_frequency_hz", nu0)) + e.frequency_offset_hz(j)
        for e in lines
        for j in range(len(e.modes_out))
    ]
    c = 0.5 * (min(centres) + max(centres))
    gam = 0.5 * max(float(e.internal["linewidth_hz"]) for e in lines)
    top = math.asinh(_LORENTZ_REACH + 0.5 * (max(centres) - min(centres)) / gam)
    centre = nb.network(starts)
    offsets = np.cumsum([0] + [len(e.modes_out) for e in emissions])

    def matrices(nu: NDArray[np.float64]) -> NDArray[np.complex128]:
        if delay:  # 無色散：只有每個輸入模式的群延遲 / dispersion-free: group delays per input mode only
            phase = _delay_phases(centre.input_delays_s, nu - nu0)
            return np.asarray(centre.S[None, :, :] * phase.T[:, None, :], dtype=np.complex128)
        return np.asarray(nb.spectral_network(starts, [float(x) for x in C_LIGHT / nu]).spectral)

    n = 2 * AUTO_SPECTRAL_BINS + 1
    t = np.linspace(-top, top, n)
    s = matrices(c + gam * np.sinh(t))
    last: NDArray[np.complex128] | None = None
    while True:
        nu, w = c + gam * np.sinh(t), np.cosh(t)
        f = np.stack([_source_spectrum(e, nu, w, j) for e in emissions for j in range(len(e.modes_out))])
        figures = [np.conj(f) @ f.T]
        for k in range(len(emissions)):
            a = s[:, :, offsets[k] : offsets[k + 1]] * f[offsets[k] : offsets[k + 1]].T[:, None, :]
            figures.append(np.einsum("kmi,kmj->mij", np.conj(a), a))
        now = np.concatenate([np.ravel(x) for x in figures])
        done = last is not None and float(np.max(np.abs(now - last))) < _SPECTRAL_CONVERGED
        if done or 2 * n - 1 > _SPECTRAL_MAX_POINTS:
            break
        last = now
        mid = 0.5 * (t[1:] + t[:-1])
        extra = matrices(c + gam * np.sinh(mid))
        n = 2 * n - 1
        t2, s2 = np.empty(n), np.empty((n, *s.shape[1:]), dtype=np.complex128)
        t2[::2], t2[1::2], s2[::2], s2[1::2] = t, mid, s, extra
        t, s = t2, s2
    if delay:
        return replace(centre, internal_phase=_delay_phases(centre.input_delays_s, nu - nu0)), nu, w
    return replace(centre, spectral=s), nu, w


def _spectral_grid(
    emissions: Sequence[SourceEmission], lam: float, bins: int, *, widen: bool = False
) -> NDArray[np.float64] | None:
    """涵蓋所有光源頻譜的共同頻率格點（高斯 ±4σ、Lorentzian ±16 FWHM）/ a common frequency grid
    covering every source spectrum (Gaussian ±4σ, Lorentzian ±16 FWHM).

    ``widen``：互相失諧的高斯光源使範圍變大時增加點數，維持最窄頻譜的取樣間距（自動模式）/ add points
    when mutually detuned Gaussian sources widen the range, keeping the sampling of the narrowest
    spectrum (automatic mode)."""
    if bins <= 0:
        return None
    lo, hi, finest = math.inf, -math.inf, math.inf
    for em, port in ((e, j) for e in emissions for j in range(len(e.modes_out))):
        c = C_LIGHT / em.wavelength_m
        if "linewidth_hz" in em.internal:
            c = float(em.internal.get("center_frequency_hz", c)) + em.frequency_offset_hz(port)
            half = 16.0 * float(em.internal["linewidth_hz"])  # Lorentzian 的翼 / Lorentzian wings
        elif "bandwidth_hz" in em.internal:
            c += em.frequency_offset_hz(port)
            half = 4.0 * float(em.internal["bandwidth_hz"]) / (2.0 * math.sqrt(2.0 * math.log(2.0)))
            finest = min(finest, half)
        else:
            _source_spectrum(em, np.array([C_LIGHT / lam]))  # 報錯 / raises BACK-E003
            continue
        lo, hi = min(lo, c - half), max(hi, c + half)
    if widen and bins > 1 and math.isfinite(finest):
        need = math.ceil((bins - 1) * (hi - lo) / (2.0 * finest) * (1.0 - 1e-9)) + 1
        bins = max(bins, min(need, _SPECTRAL_MAX_POINTS))
    grid: NDArray[np.float64] = np.linspace(lo, hi, int(bins)) if bins > 1 else np.array([0.5 * (lo + hi)])
    return grid


def _spectral_input(
    inp: MixedInput,
    origin: Sequence[int],
    emissions: Sequence[SourceEmission],
    nu: NDArray[np.float64],
    weights: NDArray[np.float64] | None = None,
    ports: Sequence[int] | None = None,
) -> list[MixedInput]:
    """頻譜模式的輸入組態：每個光子帶其光源的頻譜振幅 / photons carry their source's spectrum.

    多個發射時內部基底是多份頻率格點（:func:`_with_private_copies`）：第 0 份是共同的頻譜模式，其餘各份
    是私有模式，與其他各份正交。發射 k 以 :func:`_purity` 的機率處於其頻譜，否則移到一份私有模式；量子點
    的額外光子一律各用一份（與 Gram 模型 :func:`_distinguishable` 相同的分支）。
    With several emissions the internal basis is a number of copies of the frequency grid: copy 0 is the
    shared spectral mode, the others are private modes orthogonal to every other copy. Emission k is in its
    spectrum with the probability of :func:`_purity`, otherwise it moves to a private copy; every extra
    photon of a quantum dot has a private copy of its own (the same branches as the Gram model).
    單獨一對 SPDC 光子見 :func:`_lone_pair_exchange` / for a lone SPDC pair see :func:`_lone_pair_exchange`.
    """
    kinds = sorted(set(origin))
    ports = [0] * len(origin) if ports is None else ports
    k_bins = len(nu)
    dim = k_bins * (1 + _private_slots(emissions))
    spectra = {
        c: _source_spectrum(emissions[c[0]], nu, weights, c[1]) for c in zip(origin, ports, strict=True)
    }
    e = _lone_pair_exchange(origin, ports, emissions)
    if e is not None:
        k = kinds[0]
        same, apart = np.zeros((2, dim, 2), dtype=np.complex128)
        centred = replace(emissions[k], internal={**emissions[k].internal, **_no_offsets(emissions[k])})
        same[:k_bins] = _source_spectrum(centred, nu, weights)[:, None]
        for col, port in enumerate(ports):
            apart[col * k_bins : (col + 1) * k_bins, col] = spectra[k, port]
        return [
            MixedInput(inp.weight * x, inp.photons, internal=internal)
            for x, internal in ((e, same), (1.0 - e, apart))
            if x != 0.0
        ]
    purity = {k: _purity(emissions[k], list(origin).count(k)) for k in kinds}
    # 只有一個發射時沒有可干涉的對象，內部態不影響結果 / a single emission has nothing to interfere with
    extra = _extra_photons(origin, emissions) if len(kinds) > 1 else [False] * len(origin)
    impure = [k for k in kinds if purity[k] < 1.0] if len(kinds) > 1 else []
    out: list[MixedInput] = []
    for mask in itertools.product((True, False), repeat=len(impure)):
        private = {k for k, good in zip(impure, mask, strict=True) if not good}
        w = inp.weight * math.prod(purity[k] if k not in private else 1.0 - purity[k] for k in impure)
        if w <= 0.0:
            continue
        internal = np.zeros((dim, len(inp.photons)), dtype=np.complex128)
        slot = {k: 1 + i for i, k in enumerate(sorted(private))}
        used = len(slot)
        for col, k in enumerate(origin):
            if extra[col]:
                used += 1
            start = (used if extra[col] else slot.get(k, 0)) * k_bins
            internal[start : start + k_bins, col] = spectra[k, ports[col]]
        out.append(MixedInput(w, inp.photons, internal=internal))
    return out


def _purity(em: SourceEmission, n_photons: int) -> float:
    """有 ``n_photons`` 個光子的發射處於其波包的機率 / the probability that an emission of ``n_photons``
    is in its wavepacket.

    兩個以上光子時是 √M；只有一個時，它也可能是額外光子
    （:meth:`~qcsope.physics.base.SourceEmission.lone_photon_purity`）。
    √M for two photons or more; a lone photon may also be the extra one.
    """
    return em.lone_photon_purity() if n_photons == 1 else math.sqrt(em.indistinguishability)


def _extra_photons(origin: Sequence[int], emissions: Sequence[SourceEmission]) -> list[bool]:
    """每個光子是否為量子點的額外光子（再激發、雷射洩漏），與所有光子可區分（spec §7.10）。
    Whether each photon is a quantum dot's extra photon (re-excitation, laser leakage), which is
    distinguishable from every photon. Two pairs of one SPDC emission share their states."""
    seen: set[int] = set()
    out = []
    for k in origin:
        out.append(k in seen and emissions[k].separate_extra_photons)
        seen.add(k)
    return out


def _lone_pair_exchange(
    origin: Sequence[int], ports: Sequence[int], emissions: Sequence[SourceEmission]
) -> float | None:
    """組態只有同一發射的一對 SPDC 光子時，其交換重疊 E（JSA，spec §7.11）；否則 None。
    The exchange overlap E (JSA) when the configuration is one SPDC pair and nothing else, otherwise None.

    這對光子頻率相關，不是兩個獨立波包：分束器後的分布恰為 E × 相同 + (1 − E) × 可區分（E 可為負，頻譜的
    反對稱部分使兩光子分開）。與其他光子共存時，每個光子以自己的波包表示（不含對內的頻率相關）。
    The pair is correlated in frequency and is not two separate wavepackets: behind any network its
    distribution is exactly E × identical + (1 − E) × distinguishable (E may be negative: the antisymmetric
    part of the spectrum keeps the photons apart). Next to other photons each photon is represented by its
    own wavepacket, without the correlation inside the pair.
    """
    if len(origin) != 2 or origin[0] != origin[1] or ports[0] == ports[1]:
        return None
    e = emissions[origin[0]].internal.get("pair_exchange_overlap")
    return None if e is None else float(e)


def _no_offsets(em: SourceEmission) -> dict[str, float]:
    """把所有頻移設為 0 的 ``internal`` 項 / the ``internal`` entries that remove every frequency shift."""
    return {key: 0.0 for key in em.internal if key.startswith("frequency_offset_hz")}


def _private_slots(emissions: Sequence[SourceEmission]) -> int:
    """一個組態最多需要幾份私有模式：每個發射一份，每個額外光子再一份 / private copies that a
    configuration can need: one per emission, plus one per extra photon.

    只有一個發射時沒有可干涉的對象，不需要私有模式；SPDC 對的可區分分支需要一份 / a single emission has
    nothing to interfere with and needs none, except one for the distinguishable branch of an SPDC pair."""
    if len(emissions) == 1:
        return int("pair_exchange_overlap" in emissions[0].internal)
    return sum(
        max([1, *(sum(occ) for occ in e.distribution)]) if e.separate_extra_photons else 1 for e in emissions
    )


def _with_private_copies(net: LinearOpticalNetwork, n_private: int) -> LinearOpticalNetwork:
    """把內部基底擴成 1 + ``n_private`` 份頻率格點：每份上的光路作用相同 / the internal basis as
    1 + ``n_private`` copies of the frequency grid, with the same network action on every copy."""
    reps = 1 + int(n_private)
    if net.spectral is not None:
        return replace(net, spectral=np.tile(np.asarray(net.spectral), (reps, 1, 1)))
    if net.internal_phase is not None:
        return replace(net, internal_phase=np.tile(np.asarray(net.internal_phase), (1, reps)))
    return net


def _delay_phases(delays_s: NDArray[np.float64], dnu: NDArray[np.float64]) -> NDArray[np.complex128]:
    """延遲 τ_c 在頻率格點上的相位 e^{iΔω_k τ_c}（[m_in, K]）/ delay phases on the frequency grid."""
    out: NDArray[np.complex128] = np.exp(
        2j * math.pi * np.outer(np.asarray(delays_s, dtype=float), np.asarray(dnu, dtype=float))
    )
    return out


#: 自動模式的頻率格點數（高斯頻譜；Lorentzian 由此開始加密）/ frequency points of the automatic mode
#: (Gaussian spectra; the starting point of the refinement for Lorentzian lines)
AUTO_SPECTRAL_BINS = 16
#: Lorentzian 自適應格點：涵蓋的半寬數、收斂容差、點數上限 / the adaptive grid for Lorentzian lines:
#: reach in half-widths, convergence tolerance, largest number of points
_LORENTZ_REACH = 400.0
_SPECTRAL_CONVERGED = 2e-3
_SPECTRAL_MAX_POINTS = 513
#: 自動模式的容差：光路在頻寬邊緣與「中心矩陣 × 輸出相位 × 輸入延遲相位」的最大差（相對 max|S|），以及
#: 同一發射的模式間延遲相位差 / tolerances of the automatic mode: the largest deviation at the band
#: edges from "centre matrix × output phases × input delay phases" (relative to max|S|), and the delay
#: phase difference between the modes of one emission
AUTO_SPECTRAL_TOL = 1e-4


def auto_spectral_mode(
    nb: NetworkBuilder, starts: Sequence[PortMode], emissions: Sequence[SourceEmission], lam: float
) -> Literal["monochromatic", "delay", "spectral"]:
    """``spectral_bins=None`` 時選擇頻譜處理（spec §7.8、§8.1）/ how to treat the spectrum by default.

    在光源頻帶邊緣（Gaussian ±2σ、Lorentzian ±FWHM）重新推導光路並與中心比較：
    ``"spectral"``：去掉每個輸出模式的共同相位與每個輸入模式的群延遲相位後仍有差（色散：波片 Γ(λ)、
    不等臂干涉儀…），用 :meth:`NetworkBuilder.spectral_network`；``"delay"``：只差群延遲，但同一發射的
    兩個模式延遲不同（例如 SPDC 的信號/閒置臂），用 ``internal_phase``；``"monochromatic"``：都可忽略，
    中心矩陣加 Gram 模型即精確。沒有頻譜資訊的光源一律單色。
    Re-derive the network at the source band edges and compare with the centre: ``"spectral"`` when
    a difference remains after removing a common phase per output mode and the group-delay phase per
    input mode (dispersion); ``"delay"`` when only group delays differ but two modes of one emission
    are delayed differently (e.g. SPDC signal/idler arms), carried as ``internal_phase``;
    ``"monochromatic"`` when both are negligible, so the centre matrix plus the Gram model is exact.
    Sources without a spectrum are always monochromatic.
    """
    half: list[float] = []
    for em in emissions:
        if "linewidth_hz" in em.internal:
            half.append(float(em.internal["linewidth_hz"]))
        elif "bandwidth_hz" in em.internal:
            sigma = float(em.internal["bandwidth_hz"]) / (2.0 * math.sqrt(2.0 * math.log(2.0)))
            half.append(2.0 * sigma + max(abs(em.frequency_offset_hz(j)) for j in range(len(em.modes_out))))
        else:
            return "monochromatic"
    centre = nb.network(starts)
    s0 = centre.S
    scale = float(np.max(np.abs(s0))) if s0.size else 0.0
    if scale == 0.0:
        return "monochromatic"
    nu0 = C_LIGHT / lam
    keys = [
        (lab.split(":", 1)[0], lab.split(":", 1)[1]) if ":" in lab else (lab, "") for lab in centre.modes_out
    ]
    dnu_max = max(half)
    for dnu in (-dnu_max, dnu_max):
        s_e = nb.at(C_LIGHT / (nu0 + dnu)).network(starts, keys).S
        t = s0 * _delay_phases(centre.input_delays_s, np.array([dnu]))[:, 0][None, :]
        rows = np.sum(s_e * np.conj(t), axis=1)
        r = np.where(np.abs(rows) > 0, rows / np.where(np.abs(rows) > 0, np.abs(rows), 1.0), 1.0)
        if float(np.max(np.abs(s_e - r[:, None] * t))) > AUTO_SPECTRAL_TOL * scale:
            return "spectral"
    offsets = np.cumsum([0] + [len(e.modes_out) for e in emissions])
    for k, h in enumerate(half):
        tau = centre.input_delays_s[offsets[k] : offsets[k + 1]]
        if tau.size > 1 and 2.0 * math.pi * h * float(np.ptp(tau)) > AUTO_SPECTRAL_TOL:
            return "delay"
    return "monochromatic"


def _distinguishable(
    inp: MixedInput,
    origin: Sequence[int],
    emissions: Sequence[SourceEmission],
    arrival_s: Sequence[float] | None = None,
    ports: Sequence[int] | None = None,
) -> list[MixedInput]:
    """不同光源的光子：波包 Gram 矩陣 + 正交雜質（x = √M）/ photons from different sources.

    SPDC 同一次發射的光子共享雜質分支，信號與閒置的中心頻率反向偏移（單獨一對見
    :func:`_lone_pair_exchange`）；量子點雙光子發射的額外光子與所有光子可區分（:func:`_extra_photons`）；
    量子點以指數波包（γ = 1/τ）、SPDC 以高斯波包（濾波頻寬）表示，皆含中心頻率差與到達時間差。
    每個發射以 :func:`_purity` 的機率處於其波包，否則處於與其他發射正交的私有模式。
    Photons of one SPDC emission share the impurity branch, and the centre frequencies of signal and idler
    shift in opposite directions (a lone pair: :func:`_lone_pair_exchange`); the extra photon of a
    quantum dot's two-photon emission is distinguishable from every photon (:func:`_extra_photons`). QDs
    use exponential wavepackets (γ = 1/τ), SPDC Gaussian ones (filter bandwidth), both with the
    centre-frequency and arrival-time differences. Emission k is in its wavepacket with the probability
    of :func:`_purity`, otherwise private.

    Args:
        arrival_s: 每個發射到達輸出的平均群延遲（波包起點）/ mean group delay of each emission to the
            outputs (wavepacket onset); None 為全部同時 / None = simultaneous.
        ports: 每個光子的輸出埠索引 / each photon's output-port index; None 為全部是第一個埠 / None = the first.
    """
    n = len(origin)
    ports = [0] * n if ports is None else ports
    e = _lone_pair_exchange(origin, ports, emissions)
    if e is not None:
        branches = ((e, np.ones((2, 2), dtype=np.complex128)), (1.0 - e, np.eye(2, dtype=np.complex128)))
        return [MixedInput(inp.weight * x, inp.photons, gram) for x, gram in branches if x != 0.0]
    kinds = sorted(set(origin))
    packets: dict[tuple[int, int], Wavepacket | None] = {}
    nu_ref = float(emissions[kinds[0]].internal.get("center_frequency_hz", 0.0))
    for k, port in zip(origin, ports, strict=True):
        em = emissions[k]
        nu = float(em.internal.get("center_frequency_hz", nu_ref)) - nu_ref
        omega = 2.0 * math.pi * (nu + em.frequency_offset_hz(port))
        t0 = float(arrival_s[k]) if arrival_s is not None else 0.0
        packets[k, port] = _packet(em, em.emission_delay_s, t0, omega)
    purity = {k: _purity(emissions[k], list(origin).count(k)) for k in kinds}
    extra = _extra_photons(origin, emissions)
    # 只有一個發射時雜質沒有干涉對象 / the impurity of a single emission has nothing to interfere with
    impure = [k for k in kinds if purity[k] < 1.0] if len(kinds) > 1 else []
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
                if extra[i] or extra[j] or (ki != kj and (ki in private or kj in private)):
                    gram[i, j] = 0.0
                elif (ki, ports[i]) == (kj, ports[j]):
                    gram[i, j] = 1.0
                else:
                    pa, pb = packets[ki, ports[i]], packets[kj, ports[j]]
                    gram[i, j] = overlap(pa, pb) if pa is not None and pb is not None else 1.0
                gram[j, i] = np.conj(gram[i, j])
        out.append(MixedInput(w, inp.photons, gram))
    return out


def _packet(em: SourceEmission, tau: float, t0: float, omega: float) -> Wavepacket | None:
    """發射的時間波包：量子點為指數（γ = 1/τ），SPDC 為高斯（濾波後強度 FWHM）/ the emission's
    temporal wavepacket: exponential for a QD, Gaussian for SPDC (filtered intensity FWHM)."""
    if tau > 0:
        return ExponentialWavepacket(1.0 / tau, t0, omega)
    bw = float(em.internal.get("bandwidth_hz", 0.0))
    if bw > 0.0 and "linewidth_hz" not in em.internal:
        # 強度 FWHM → 角頻率 σ_ω；變換極限的時間強度 σ_t = 1/(2σ_ω) / transform-limited σ_t
        sigma_w = 2.0 * math.pi * bw / (2.0 * math.sqrt(2.0 * math.log(2.0)))
        return GaussianWavepacket(1.0 / (2.0 * sigma_w), t0, omega)
    return None


def _decode_patterns_with_frame(
    phys: BatchPhysics,
    patterns: NDArray[np.bool_],
    measurements: Sequence[Mapping[str, Any]],
    heralds: Sequence[str],
    n_clbits: int,
) -> DecodedShots:
    """點擊樣式 → 事件（每個樣式一個 shot，在該探測器的量測視窗內點擊）→ :func:`decode_frame`。
    Click patterns as events (one shot per pattern, clicking inside each detector's measurement
    window) decoded by :func:`decode_frame`."""
    start = {str(d): float(m["t_s"]) for m in measurements for d in m["detectors"]}
    shots, dets = np.nonzero(np.asarray(patterns, dtype=bool))
    t = np.array(
        [start.get(phys.detectors[d], phys.windows[phys.detectors[d]][0]) for d in dets], dtype=float
    )
    period = 1.0  # 樣式 k 的事件在 [k, k + 1) 秒 / pattern k's events lie in [k, k + 1) s
    events = EventBatch(
        shots.astype(np.int64),
        dets.astype(np.int32),
        shots * period + t,
        np.zeros(len(shots), dtype=np.int8),
        tuple(phys.detectors),
        len(patterns),
        period,
    )
    return decode_frame(events, measurements, heralds, n_clbits)


def exact_outcomes(
    phys: BatchPhysics,
    logical_bits: Sequence[tuple[int, tuple[str, str]]],
    heralds: Sequence[str],
    n_clbits: int,
    measurements: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, float]:
    """精確的結果機率（點擊樣式 → 解碼）/ exact outcome probabilities.

    ``measurements``（PIR 的量測紀錄）給定時，每個點擊樣式以 :func:`decode_frame` 解碼（Pauli frame
    XOR；每個樣式當成一個在視窗起點點擊的 shot）/ with the PIR's measurement records every click
    pattern is decoded by :func:`decode_frame` (Pauli-frame XOR; each pattern is one shot clicking at
    its windows' starts).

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
    if measurements is not None:
        dec = _decode_patterns_with_frame(phys, patterns, measurements, heralds, n_clbits)
    else:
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
    tagger_rng = rng.spawn(1)[0]  # 獨立串流：標記器不改變抽到的光子 / its own stream: photons stay the same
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
        tagger = phys.taggers.get(d)
        if tagger is not None:
            # 時間標記器：電子抖動與時間格（不影響探測器本身）/ the time tagger: electronic jitter and time bins
            # (the detector itself is not affected)
            if tagger.jitter_s > 0.0:
                t_j = t_j + tagger_rng.normal(0.0, tagger.jitter_s, t_j.size)
            if tagger.resolution_s > 0.0:
                t_j = np.round(t_j / tagger.resolution_s) * tagger.resolution_s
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
    # 環境過程也讀裝置參數（頻譜擴散、閃爍、低溫 ε、旋轉台…）/ environment processes read device parameters
    # too (spectral diffusion, blinking, the cryostat ε, rotation stages, ...)
    rd = run_instance(rd, settings)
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


@functools.cache
def _main_guarded(path: str) -> bool:
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return False
    for node in tree.body:
        if (
            isinstance(node, ast.If)
            and "__main__" in ast.unparse(node.test)
            and "__name__" in ast.unparse(node.test)
        ):
            return True
    return False


@contextlib.contextmanager
def spawned(n: int) -> Iterator[Callable[[Callable[[_J], _R], Iterable[_J]], Iterator[_R]]]:
    """``n`` 個 spawn worker：產生依序回傳結果的 ``map``。worker 一啟動就結束時（例如沒有 ``__main__`` 保護的腳本
    在 worker 中重跑）只報錯一次；``multiprocessing.Pool`` 會不斷補上新的 worker，永遠不結束。
    ``n`` spawned workers: yields a ``map`` whose results come in order. When workers die, e.g. because an
    unguarded script re-runs in them, there is one error; a ``multiprocessing.Pool`` replaces them forever.

    Raises:
        BackendError: BACK-E003，worker 沒有完成工作就結束 / a worker ended before its work was done.
    """
    # Windows 的 ProcessPoolExecutor 最多 61 個 worker / the limit of ProcessPoolExecutor on Windows
    size = min(n, 61) if sys.platform == "win32" else n
    pool = ProcessPoolExecutor(size, mp_context=multiprocessing.get_context("spawn"))
    try:
        yield pool.map
    except BaseException as exc:
        # 中斷（Ctrl-C）或失敗時不等 worker 做完手上的工作；shutdown 會等 / leave at once when interrupted or
        # failed: shutdown alone would wait for the jobs that the workers have already taken
        for process in list((pool._processes or {}).values()):
            process.terminate()
        if not isinstance(exc, BrokenProcessPool):
            raise
        raise BackendError(
            "BACK-E003",
            "平行運算的 worker 在完成工作前就結束了（記憶體不足，或腳本在 worker 中從頭重跑）",
            "a parallel worker ended before finishing its work (out of memory, or the script re-ran in the worker)",
            'workers=1，或把腳本的程式放進 if __name__ == "__main__": 之內',
            'use workers=1, or put the code of the script under if __name__ == "__main__":',
        ) from exc
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def _main_script() -> str | None:
    """主程式的腳本檔；互動環境、``python -c``、``python -m`` 與 zip 為 None。從 stdin 讀入的腳本是不存在的
    ``"<stdin>"``：spawn worker 無法載入它，一啟動就失敗並不斷被取代，永遠不會有結果。
    The script file of the main program; None when interactive, for ``python -c``, ``python -m`` and a zip.
    A script read from stdin is ``"<stdin>"``, which does not exist: spawned workers cannot load it, die at
    once and are replaced forever, so no result ever comes."""
    main = sys.modules.get("__main__")
    if main is None or main.__spec__ is not None:
        return None
    try:
        return main.__file__
    except AttributeError:  # 互動環境或 python -c / interactive or python -c
        return None


def spawn_safe() -> bool:
    """``"auto"`` 能否啟動 spawn worker：不在 worker 之內，且主程式是互動環境、模組（``python -m``、
    pytest）或有 ``if __name__ == "__main__":`` 的腳本。沒有這個保護的腳本在每個 spawn worker 中會從頭
    重跑，從 stdin 讀入的腳本（``python - < file``）則無法在 worker 中載入，所以 ``"auto"`` 在這兩種情況改為循序，
    而明確給的 worker 數（> 1）會報錯。
    Whether ``"auto"`` may start spawned workers: not inside a worker, and the main program is
    interactive, a module (``python -m``, pytest) or a script with an ``if __name__ == "__main__":``
    guard. An unguarded script would re-run from the top in every spawned worker, and a script read from
    stdin (``python - < file``) cannot be loaded in one, so ``"auto"`` stays serial in both cases, and an
    explicit count above 1 is an error."""
    if multiprocessing.parent_process() is not None:
        return False
    script = _main_script()
    return script is None or _main_guarded(script)


def resolve_workers(workers: int | Literal["auto"], n_jobs: int, first_job_s: float) -> int:
    """實際使用的 worker 數 / the number of workers actually used.

    Raises:
        ValueError: ``workers`` 不是正整數或 ``"auto"``，或 ``workers`` > 1 而腳本從 stdin 讀入或沒有 ``__main__``
            保護 / not a positive integer or ``"auto"``, or more than one worker for a script that is read from
            stdin or has no ``__main__`` guard.
    """
    if workers == "auto":
        if first_job_s < AUTO_PARALLEL_MIN_BATCH_S or not spawn_safe():
            return 1
        return max(1, min(os.cpu_count() or 1, n_jobs))
    if isinstance(workers, bool) or not isinstance(workers, int | np.integer) or workers < 1:
        raise ValueError(
            f"workers must be a positive integer or 'auto' (got {workers!r}) / workers 必須為正整數或 'auto'"
        )
    script = _main_script()
    if workers > 1 and script is not None and not Path(script).is_file():
        raise ValueError(
            f"從 stdin 讀入的腳本不能使用 {workers} 個 worker；請存成檔案，或用 workers=1 / a script read from stdin "
            f"cannot use {workers} workers; save it to a file or use workers=1"
        )
    if workers > 1 and script is not None and not _main_guarded(script):
        raise ValueError(
            f'{script} 沒有 if __name__ == "__main__":，每個 worker 都會從頭重跑它；請把執行的程式放進這個條件之內，或用 '
            f'workers=1 / {script} has no if __name__ == "__main__":, so each of the {workers} workers would run '
            "it again from the top; put the code that runs under that condition, or use workers=1"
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
        with spawned(n_workers) as run_all:
            outs.extend(run_all(_simulate_batch, jobs[1:]))
    else:
        outs.extend(_simulate_batch(j) for j in jobs[1:])
    trunc = max(o[1] for o in outs)
    effects = sorted({e for o in outs for e in o[2]})
    return EventBatch.concatenate([o[0] for o in outs]), trunc, tuple(effects), len(envs)

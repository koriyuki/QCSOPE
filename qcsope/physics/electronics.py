"""古典時序電子學（spec §7.15、§5.4）：時間標記器、FPGA 控制器、即時解碼器與 feed-forward 鏈。

Classical timing electronics (spec §7.15, §5.4): time tagger, FPGA controller, real-time decoder and
the feed-forward chain.

::

    LatencyModel:  t = fixed + per_item · n_events (+ Gaussian jitter)，吞吐量上限 throughput
    預設鏈 / default chain (§5.4):
        readout 5 ns → tagger 10 ns → FPGA (cycles / f_clk) → DAC 10 ns → EO 1 ns

元件數值一律由 QHDL 讀取；QHDL 未提供時才使用 §5.4 預設值（並在 :class:`FeedForwardTiming` 的
``sources`` 標記為 ``"spec_default"``）。
Values are read from the QHDL; the §5.4 defaults apply only where the QHDL gives none (marked
``"spec_default"`` in :class:`FeedForwardTiming.sources`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar

import numpy as np

from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ClassicalTiming, ParamMap, PhysicalComponent
from qcsope.physics.environment import EnvironmentSample

if TYPE_CHECKING:
    from qcsope.hardware.device import RealizedDevice

__all__ = [
    "DEFAULT_CHAIN_S",
    "FPGAController",
    "FeedForwardTiming",
    "LatencyModel",
    "RealtimeDecoder",
    "TimeTagger",
    "detection_window",
    "detector_tagger",
    "device_feedforward",
    "total_feedforward_latency",
]

#: spec §5.4 預設延遲（秒）/ spec §5.4 default latencies (s)
DEFAULT_CHAIN_S: Mapping[str, float] = {
    "readout": 5e-9,
    "tagger": 10e-9,
    "dac": 10e-9,
    "eo": 1e-9,
}

#: 計入 EO 級的零件類型 → 其切換時間參數 / part types of the EO stage → their switching-time parameter
_EO_TIME: Mapping[str, str] = {"eo_phase_modulator": "rise_time", "eo_switch": "switching_time"}


@dataclass(frozen=True, slots=True)
class LatencyModel:
    """一個時序級的延遲模型（spec §7.15）/ latency model of one timing stage.

    Attributes:
        fixed_ns: 管線延遲 / pipeline latency.
        per_item_ns: 每個事件的處理成本 / per-event processing cost.
        jitter_ns_rms: 延遲抖動 / latency jitter.
        throughput_events_per_ns: 吞吐量上限（inf = 無上限）/ throughput limit.
    """

    fixed_ns: float
    per_item_ns: float = 0.0
    jitter_ns_rms: float = 0.0
    throughput_events_per_ns: float = math.inf

    def latency_ns(self, n_events: int, rng: np.random.Generator | None = None) -> float:
        """處理 ``n_events`` 個事件的延遲；超出吞吐量時事件排隊 / latency incl. queueing past throughput."""
        n = max(0, int(n_events))
        t = self.fixed_ns + self.per_item_ns * n
        if math.isfinite(self.throughput_events_per_ns) and self.throughput_events_per_ns > 0:
            t = max(t, self.fixed_ns + n / self.throughput_events_per_ns)
        if rng is not None and self.jitter_ns_rms > 0:
            t += float(rng.normal(0.0, self.jitter_ns_rms))
        return max(0.0, t)


def total_feedforward_latency(
    chain: Sequence[LatencyModel], n_events: int, rng: np.random.Generator | None = None
) -> float:
    """整條鏈的延遲（ns）/ latency of the whole chain in ns (spec §7.15)."""
    return float(sum(stage.latency_ns(n_events, rng) for stage in chain))


# ------------------------------------------------------------------------------- components
# L0：理想電子學（§4.4 理想元件規格）— 零延遲、零抖動，不納入任何效應 / at L0 the electronics are
# ideal (§4.4 ideal spec): zero latency, zero jitter, no effect included
_EFFECTS = {"L0": (), "L1": ("feedforward_latency", "timing_jitter")}
_DOMAINS = {
    "L0": ValidityDomain(
        assumptions_zh=("理想電子學：瞬時、無抖動",),
        assumptions_en=("ideal electronics: instantaneous, no jitter",),
        neglected_effects=("feedforward_latency", "timing_jitter"),
    ),
    "L1": ValidityDomain(
        ranges={"latency": (0.0, 1e-3), "jitter_rms": (0.0, 1e-6)},
        assumptions_zh=("固定管線延遲 + 每事件成本，高斯抖動",),
        assumptions_en=("fixed pipeline latency plus per-event cost, Gaussian jitter",),
        references=("Prevedel2007",),
    ),
}


class TimeTagger(PhysicalComponent):
    """時間標記器（TDC）/ time tagger."""

    type_name: ClassVar[str] = "time_tagger"
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = _EFFECTS
    validity_domains: ClassVar[dict[str, ValidityDomain]] = _DOMAINS
    failure_modes_: ClassVar[tuple[str, ...]] = ()

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> ClassicalTiming:
        del env, wavelength_m
        given = self._opt(params, "latency")
        ideal = self.fidelity == "L0"
        lat = 0.0 if ideal else (DEFAULT_CHAIN_S["tagger"] if given is None else given)
        return ClassicalTiming(
            lat,
            self.id,
            self.fidelity,
            self.effects_included(),
            jitter_s=0.0 if ideal else self._opt(params, "jitter_rms") or 0.0,
            resolution_s=0.0 if ideal else self._opt(params, "resolution") or 0.0,
        )


class FPGAController(PhysicalComponent):
    """FPGA 控制器：固定 I/O 延遲 + 一個時脈週期的決策邏輯，與 DAC / FPGA controller."""

    type_name: ClassVar[str] = "fpga_controller"
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("feedforward_latency",),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _DOMAINS["L0"],
        "L1": ValidityDomain(
            ranges={"clock_frequency": (1e7, 2e9), "io_latency": (0.0, 1e-5)},
            assumptions_zh=("同步邏輯，無繞線壅塞",),
            assumptions_en=("synchronous logic, no routing congestion",),
            references=("Prevedel2007",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("decoder_latency",)

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> ClassicalTiming:
        del env, wavelength_m
        f = self._get(params, "clock_frequency")
        if self.fidelity == "L0":
            return ClassicalTiming(0.0, self.id, self.fidelity, (), clock_hz=f, dac_s=0.0)
        io = self._opt(params, "io_latency") or 0.0
        dac = self._opt(params, "dac_latency")
        return ClassicalTiming(
            io + 1.0 / f,  # I/O 管線 + 一個時脈的決策 / I/O pipeline plus one clock of logic
            self.id,
            self.fidelity,
            self.effects_included(),
            clock_hz=f,
            dac_s=DEFAULT_CHAIN_S["dac"] if dac is None else dac,
        )


class RealtimeDecoder(PhysicalComponent):
    """即時解碼器（UF / MWPM / 查表）的時序參數 / timing parameters of a real-time decoder."""

    type_name: ClassVar[str] = "realtime_decoder"
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("decoder_latency",),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": _DOMAINS["L0"],
        "L1": ValidityDomain(
            ranges={"clock_frequency": (1e7, 2e9), "fixed_latency": (0.0, 1e-3)},
            assumptions_zh=("週期數模型 n = c0 + c1·成長步數 + c2·群集數（UF）",),
            assumptions_en=("cycle model n = c0 + c1·growth + c2·clusters (UF)",),
            references=("Delfosse2021", "Liyanage2023"),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("decoder_latency",)

    def derive_dynamics(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> ClassicalTiming:
        del env, wavelength_m
        f = self._get(params, "clock_frequency")
        algo = self._setting("algorithm", "union_find")
        if self.fidelity == "L0":
            # 理想解碼器：瞬時 / an ideal decoder is instantaneous
            return ClassicalTiming(
                0.0, self.id, self.fidelity, (), clock_hz=f, algorithm=algo, cycles=(0.0, 0.0, 0.0)
            )
        c0, c1, c2 = (self._opt(params, f"cycles_c{k}") for k in range(3))
        return ClassicalTiming(
            self._opt(params, "fixed_latency") or 0.0,
            self.id,
            self.fidelity,
            self.effects_included(),
            clock_hz=f,
            algorithm=algo,
            cycles=(
                math.nan if c0 is None else c0,
                math.nan if c1 is None else c1,
                math.nan if c2 is None else c2,
            ),
        )


# ------------------------------------------------------------------------------- device chain
@dataclass(frozen=True, slots=True)
class FeedForwardTiming:
    """由裝置讀出的 feed-forward 鏈（§5.4）/ the feed-forward chain read from a device.

    Attributes:
        readout_s, tagger_s, controller_s, dac_s, eo_s: 各級延遲 / stage latencies.
        decoder_fixed_s: 解碼器固定延遲 / decoder fixed latency.
        decoder_clock_hz: 解碼器時脈 / decoder clock.
        decoder_algorithm: 解碼演算法 / decoder algorithm.
        decoder_cycles: (c0, c1, c2)；NaN = QHDL 未提供 / NaN where the QHDL gives none.
        route: ``fpga`` 或 ``host`` 等路線名 / route name.
        sources: 每級的來源（元件 id 或 ``spec_default``）/ source of each stage.
    """

    readout_s: float
    tagger_s: float
    controller_s: float
    dac_s: float
    eo_s: float
    decoder_fixed_s: float
    decoder_clock_hz: float
    decoder_algorithm: str
    decoder_cycles: tuple[float, float, float]
    route: str
    sources: Mapping[str, str] = field(default_factory=dict)

    def chain(self) -> tuple[LatencyModel, ...]:
        """不含解碼的 §7.15 延遲鏈 / the §7.15 chain without decoding."""
        return tuple(
            LatencyModel(t * 1e9)
            for t in (self.readout_s, self.tagger_s, self.controller_s, self.dac_s, self.eo_s)
        )


#: 元件 → 參數 → SI 值 / component → parameter → SI value
_Overrides = Mapping[str, Mapping[str, float]]


def _timing(rd: RealizedDevice, cid: str, overrides: _Overrides | None = None) -> ClassicalTiming:
    from qcsope.physics.models import build_component  # 避免循環匯入 / avoid an import cycle

    act = build_component(rd, cid).derive_dynamics(_params(rd, cid, overrides), EnvironmentSample(), 0.0)
    assert isinstance(act, ClassicalTiming)
    return act


def _params(rd: RealizedDevice, cid: str, overrides: _Overrides | None = None) -> ParamMap:
    from qcsope.physics.models import component_params

    return component_params(rd, cid, overrides=overrides)


def _readout(rd: RealizedDevice, overrides: _Overrides | None = None) -> tuple[float, str]:
    """探測器讀出放大延遲：取所有探測器 ``readout_latency`` 的最大值 / the slowest detector readout."""
    best: tuple[float, str] | None = None
    for cid, comp in rd.device.components.items():
        if comp.type in ("snspd", "spad"):
            p = _params(rd, cid, overrides)
            if comp.fidelity == "L0" or "readout_latency" in p:
                # L0 理想探測器讀出瞬時 / an L0 (ideal) detector reads out instantaneously
                v = 0.0 if comp.fidelity == "L0" else float(p["readout_latency"].value_si)
                if best is None or v > best[0]:
                    best = (v, cid)
    return best if best is not None else (DEFAULT_CHAIN_S["readout"], "spec_default")


def detector_tagger(rd: RealizedDevice, detector: str) -> ClassicalTiming | None:
    """探測器接到的時間標記器的時序；沒有接線時取裝置唯一的標記器，否則 None / the timing of the time tagger the
    detector is wired to; without a wire, the only tagger of the device, else None."""
    comps = rd.device.components
    taggers = [cid for cid, c in comps.items() if c.type == "time_tagger"]
    wired = [
        x
        for e in rd.device.connections
        if e.src.partition(".")[0] == detector and (x := e.dst.partition(".")[0]) in taggers
    ]
    found = wired or (taggers if len(taggers) == 1 else [])
    return _timing(rd, found[0]) if found else None


def detection_window(rd: RealizedDevice, detector: str, jitter_sigma_s: float, minimum_s: float) -> float:
    """偵測視窗寬度：至少 ``minimum_s``，並涵蓋時間戳 ±5σ 的抖動（探測器與時間標記器合計）/ the width of a detection
    window: at least ``minimum_s``, and wide enough for ±5σ of the time stamps' jitter (detector and tagger)."""
    tagger = detector_tagger(rd, detector)
    sigma = jitter_sigma_s if tagger is None else math.hypot(jitter_sigma_s, tagger.jitter_s)
    return max(minimum_s, 10.0 * sigma)


def device_feedforward(
    rd: RealizedDevice, route: str | None = None, overrides: _Overrides | None = None
) -> FeedForwardTiming:
    """由 QHDL 讀出 feed-forward 鏈：探測器讀出 → 時間標記器 → 控制器 → DAC → EO（§5.4）。
    Read the feed-forward chain from the QHDL: readout → tagger → controller → DAC → EO.

    解碼器：路線的控制器若為 ``realtime_decoder``（例如主機路線 ``host``），其固定延遲、時脈、演算法與
    週期係數都由該元件讀取；否則解碼在路線的 FPGA 控制器上執行（固定延遲 = I/O + 一個時脈）。
    Decoder: when the route's controller is a ``realtime_decoder`` (e.g. the ``host`` route) its fixed
    latency, clock, algorithm and cycle coefficients are read from it; otherwise decoding runs on the
    route's FPGA controller (fixed latency = I/O plus one clock).

    Args:
        route: QHDL ``feedforward`` 的路線名；None 時取 ``fpga``，否則第一條 / route name.
        overrides: 元件 → 參數 → SI 值的覆寫 / per-component parameter overrides.
    """
    raw = rd.device.raw.get("fbqc")
    routes: Mapping[str, Mapping[str, str]] = (
        (raw.get("feedforward") or {}) if isinstance(raw, Mapping) else {}
    )
    src: dict[str, str] = {}
    readout, src["readout"] = _readout(rd, overrides)
    tagger_s, ctrl_s, dac_s = DEFAULT_CHAIN_S["tagger"], 0.0, DEFAULT_CHAIN_S["dac"]
    src.update({"tagger": "spec_default", "controller": "none", "dac": "spec_default"})
    dec_fixed, dec_clk, algo = 0.0, 250e6, "union_find"
    cycles: tuple[float, float, float] = (math.nan, math.nan, math.nan)
    name = route if route is not None else ("fpga" if "fpga" in routes else next(iter(routes), ""))
    if name and name in routes:
        tagger, ctrl = str(routes[name]["tagger"]), str(routes[name]["controller"])
        tt = _timing(rd, tagger, overrides)
        tagger_s, src["tagger"] = tt.latency_s, tagger
        ct = _timing(rd, ctrl, overrides)
        dec_clk = ct.clock_hz
        if rd.device.components[ctrl].type == "realtime_decoder":
            # 主機／專用解碼器路線：解碼器即控制器 / host or dedicated decoder route
            dec_fixed, algo, cycles = ct.latency_s, ct.algorithm, ct.cycles
            src["controller"] = ctrl
            src["decoder"] = ctrl
        else:
            ctrl_s, dac_s = ct.latency_s, ct.dac_s
            src["controller"] = ctrl
            dac_given = "dac_latency" in _params(rd, ctrl, overrides)
            src["dac"] = ctrl if dac_given else "spec_default"
            dec_fixed = ct.latency_s
            src["decoder"] = ctrl
    # EO 級等最慢的零件切換完；L0 零件瞬時，未給時間的零件取預設 / the EO stage waits for its slowest
    # part; an L0 part is instantaneous, a part that gives no time counts with the default
    eo, src["eo"] = -1.0, "spec_default"
    for cid, comp in sorted(rd.device.components.items()):
        if comp.type not in _EO_TIME:
            continue
        given = _params(rd, cid, overrides).get(_EO_TIME[comp.type])
        if comp.fidelity == "L0":
            t, origin = 0.0, cid
        elif given is not None:
            t, origin = float(given.value_si), cid
        else:
            t, origin = DEFAULT_CHAIN_S["eo"], "spec_default"
        if t > eo:
            eo, src["eo"] = t, origin
    if eo < 0.0:  # 裝置沒有 EO 零件 / no EO part on the device
        eo = DEFAULT_CHAIN_S["eo"]
    return FeedForwardTiming(
        readout, tagger_s, ctrl_s, dac_s, eo, dec_fixed, dec_clk, algo, cycles, name, src
    )

"""解碼延遲與 feed-forward（spec §14.6）/ decoder latency and feed-forward (spec §14.6).

模型 / model::

    t_decode(layer) = t_fixed + n_cycles / f_clk
    n_cycles        = c0 + c1 · (growth steps per layer) + c2 · (clusters per layer)
    t_ff            = t_detector_readout + t_tagger + t_decode + t_dac + t_eo
    Δt              = max(0, t_ff − natural slack)
    η_buffer        = 10^(−α_dB/m · c · Δt / (n_g · 10))
    backlog_ok      ⇔ mean n_cycles / f_clk ≤ layer period（Terhal, RMP 87, 307 (2015)）

係數 c0、c1、c2 是可調參數；Liyanage et al. 2023（arXiv 2301.08419，Helios 分散式 UF FPGA 解碼器）
在 d = 21、0.1 % 現象學雜訊下報告平均每輪 11.5 ns，作為量級參考（報告中並列）。預設係數不是由該論文
擬合而來，trace 中標記為 ``[verify]``。
The coefficients are tunable; Liyanage et al. 2023 report an average of 11.5 ns per measurement round
at d = 21 with 0.1 % phenomenological noise, shown in reports as an order-of-magnitude reference.
The defaults are not fitted to that paper and are flagged ``[verify]`` in the trace.

軟體實際解碼時間（wall-clock）只作資訊，不影響物理 / software wall-clock is informational only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

__all__ = [
    "C_LIGHT",
    "DecoderLatencyModel",
    "FeedForwardChain",
    "LatencyStats",
    "buffer_transmission",
    "latency_stats",
]

C_LIGHT = 299_792_458.0


@dataclass(frozen=True, slots=True)
class DecoderLatencyModel:
    """FPGA union-find 解碼的時序模型 / FPGA timing model of union-find decoding.

    Attributes:
        t_fixed_s: 固定延遲（I/O、管線）/ fixed latency (I/O, pipeline).
        f_clk_hz: 解碼器時脈 / decoder clock.
        c0, c1, c2: 每層週期數 = c0 + c1·成長步數 + c2·cluster 數 / cycles per layer.
    """

    t_fixed_s: float = 30e-9
    f_clk_hz: float = 250e6
    c0: float = 1.0
    c1: float = 1.0
    c2: float = 0.25

    def cycles(self, growth_steps: float, clusters: float) -> float:
        return float(self.c0 + self.c1 * growth_steps + self.c2 * clusters)

    def t_decode(self, growth_steps: float, clusters: float) -> float:
        """一層的解碼延遲 / decode latency of one layer."""
        return self.t_fixed_s + self.cycles(growth_steps, clusters) / self.f_clk_hz

    def throughput_time(self, growth_steps: float, clusters: float) -> float:
        """管線化時每層佔用的時間（不含固定延遲）/ pipelined time per layer (no fixed latency)."""
        return self.cycles(growth_steps, clusters) / self.f_clk_hz

    def scaled_clock(self, factor: float) -> DecoderLatencyModel:
        return replace(self, f_clk_hz=self.f_clk_hz * factor)


@dataclass(frozen=True, slots=True)
class FeedForwardChain:
    """feed-forward 鏈（不含解碼）/ the feed-forward chain except decoding.

    Attributes:
        t_detector_readout_s: 探測器讀出 / detector readout.
        t_tagger_s: 時間標記器 / time tagger.
        t_dac_s: 控制器輸出（DAC / I/O）/ controller output.
        t_eo_s: EO 致動器建立時間 / EO actuator settling.
        slack_s: 自然排程餘裕（下一層光子本來就要等的時間）/ natural schedule slack.
    """

    t_detector_readout_s: float = 0.0
    t_tagger_s: float = 20e-9
    t_dac_s: float = 30e-9
    t_eo_s: float = 0.0
    slack_s: float = 12.5e-9

    def t_ff(self, t_decode_s: float) -> float:
        return self.t_detector_readout_s + self.t_tagger_s + t_decode_s + self.t_dac_s + self.t_eo_s

    def buffer_time(self, t_decode_s: float) -> float:
        """依賴光子需要額外緩衝的時間 Δt / extra buffering of dependent photons."""
        return max(0.0, self.t_ff(t_decode_s) - self.slack_s)


def buffer_transmission(delta_t_s: float, alpha_db_per_m: float, group_index: float) -> float:
    """η_buffer = 10^(−α · c · Δt / (n_g · 10))（α 以 dB/m 表示）/ fiber buffering transmission."""
    length = C_LIGHT * max(0.0, delta_t_s) / group_index
    return float(10.0 ** (-alpha_db_per_m * length / 10.0))


@dataclass(frozen=True, slots=True)
class LatencyStats:
    """記憶實驗的解碼延遲統計 / decoder-latency statistics of a memory experiment.

    Attributes:
        mean_cycles_per_layer: 平均每層週期數 / mean cycles per layer.
        t_decode_mean_s / t_decode_p99_s: 每層解碼延遲（模型）/ modelled per-layer latency.
        t_ff_s: 平均 feed-forward 延遲 / mean feed-forward latency.
        buffer_time_s: 平均額外緩衝 Δt / mean extra buffering.
        eta_buffer: 對應的光纖緩衝透射 / matching buffer transmission.
        layer_period_s: syndrome 產生的層週期 / syndrome generation period per layer.
        wallclock_per_shot_s: 軟體解碼時間（僅資訊）/ software decode time (information only).
        f_clk_hz: 解碼器時脈 / decoder clock.
    """

    mean_cycles_per_layer: float
    t_decode_mean_s: float
    t_decode_p99_s: float
    t_ff_s: float
    buffer_time_s: float
    eta_buffer: float
    layer_period_s: float
    wallclock_per_shot_s: float

    f_clk_hz: float = math.nan

    @property
    def backlog_ok(self) -> bool:
        """平均解碼吞吐量 ≥ syndrome 產生速率 / mean decoder throughput keeps up with syndrome generation."""
        return self.mean_cycles_per_layer / self.f_clk_hz <= self.layer_period_s

    def to_json(self) -> dict[str, float | bool]:
        return {
            "mean_cycles_per_layer": self.mean_cycles_per_layer,
            "t_decode_mean_s": self.t_decode_mean_s,
            "t_decode_p99_s": self.t_decode_p99_s,
            "t_ff_s": self.t_ff_s,
            "buffer_time_s": self.buffer_time_s,
            "eta_buffer": self.eta_buffer,
            "layer_period_s": self.layer_period_s,
            "wallclock_per_shot_s": self.wallclock_per_shot_s,
            "f_clk_hz": self.f_clk_hz,
            "backlog_ok": self.backlog_ok,
        }


def latency_stats(
    model: DecoderLatencyModel,
    chain: FeedForwardChain,
    growth_per_layer: np.ndarray,
    clusters_per_layer: np.ndarray,
    layer_period_s: float,
    alpha_db_per_m: float,
    group_index: float,
    wallclock_per_shot_s: float = 0.0,
) -> LatencyStats:
    """由每個 shot 的每層成長步數與 cluster 數計算延遲統計 / latency statistics from decode stats."""
    g = np.asarray(growth_per_layer, dtype=float)
    c = np.asarray(clusters_per_layer, dtype=float)
    cyc = model.c0 + model.c1 * g + model.c2 * c
    t_dec = model.t_fixed_s + cyc / model.f_clk_hz
    mean_t = float(t_dec.mean()) if t_dec.size else model.t_fixed_s + model.c0 / model.f_clk_hz
    dt = chain.buffer_time(mean_t)
    return LatencyStats(
        mean_cycles_per_layer=float(cyc.mean()) if cyc.size else model.c0,
        t_decode_mean_s=mean_t,
        t_decode_p99_s=float(np.quantile(t_dec, 0.99)) if t_dec.size else mean_t,
        t_ff_s=chain.t_ff(mean_t),
        buffer_time_s=dt,
        eta_buffer=buffer_transmission(dt, alpha_db_per_m, group_index),
        layer_period_s=layer_period_s,
        wallclock_per_shot_s=wallclock_per_shot_s,
        f_clk_hz=model.f_clk_hz,
    )

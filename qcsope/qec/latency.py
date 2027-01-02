"""解碼延遲與 feed-forward（spec §14.6、§5.4、§7.16）/ decoder latency and feed-forward.

模型 / model::

    t_service(layer) = n_cycles / f_clk
    n_cycles (UF)    = c0 + c1 · (growth steps per layer) + c2 · (clusters per layer)
    n_cycles (MWPM)  = c0 + c_work · W,  W = k·(E + V)·⌈log₂ V⌉ + k³   （k 個 defect 的 Dijkstra +
                       blossom 的循序運算量；隨碼距成長，嚴格不快於 UF / serial work of Dijkstra plus
                       blossom for k defects; grows with distance, never faster than UF）
    佇列 / queue      w_{k+1} = max(0, w_k + t_service − T_layer)      （Lindley，跨層 backlog）
    t_decode(k)      = t_fixed + w_k + t_service
    t_ff             = t_readout + t_tagger + t_decode + t_dac + t_eo   （§5.4 預設 5、10、—、10、1 ns）
    Δt               = max(0, t_ff − natural slack)
    η_buffer         = 10^(−α_dB/m · c · Δt / (n_g · 10))
    backlog_ok      ⇔ mean t_service ≤ T_layer（Terhal, RMP 87, 307 (2015)）

過載時佇列等待隨層數線性成長，平均 Δt 與損耗隨之上升（§7.16 的解碼器 backlog 列）；記憶實驗以
自洽定點迭代求得模擬所用的 Δt（:mod:`qcsope.qec.experiment`）。
When overloaded the queue wait grows linearly with the layer index, raising the mean Δt and the
loss (the §7.16 decoder-backlog row); memory experiments solve for the Δt they simulate with by a
self-consistent fixed-point iteration.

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
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TypeVar

import numpy as np
from numpy.typing import NDArray

__all__ = [
    "C_LIGHT",
    "DecoderLatencyModel",
    "FeedForwardChain",
    "LatencyStats",
    "buffer_transmission",
    "latency_stats",
    "layer_decode_times",
    "mwpm_work",
    "queue_waits",
]

C_LIGHT = 299_792_458.0


@dataclass(frozen=True, slots=True)
class DecoderLatencyModel:
    """FPGA 解碼器的時序模型 / FPGA timing model of the decoder.

    Attributes:
        t_fixed_s: 固定延遲（I/O、管線）/ fixed latency (I/O, pipeline).
        f_clk_hz: 解碼器時脈 / decoder clock.
        c0, c1, c2: UF 每層週期數 = c0 + c1·成長步數 + c2·cluster 數 / UF cycles per layer.
        algorithm: ``union_find``、``mwpm`` 或 ``lookup``。
        c_work: MWPM 每個循序運算的週期數 / cycles per serial MWPM operation.
    """

    t_fixed_s: float = 30e-9
    f_clk_hz: float = 250e6
    c0: float = 1.0
    c1: float = 1.0
    c2: float = 0.25
    algorithm: str = "union_find"
    c_work: float = 1.0

    def cycles(self, growth_steps: float, clusters: float, work: float = 0.0) -> float:
        """每層週期數 / cycles per layer."""
        if self.algorithm == "mwpm":
            return float(self.c0 + self.c_work * work)
        if self.algorithm == "lookup":
            return float(self.c0 + self.c1)  # 一次查表 / one table access
        return float(self.c0 + self.c1 * growth_steps + self.c2 * clusters)

    def t_decode(self, growth_steps: float, clusters: float, work: float = 0.0) -> float:
        """一層的解碼延遲（無佇列）/ decode latency of one layer without queueing."""
        return self.t_fixed_s + self.cycles(growth_steps, clusters, work) / self.f_clk_hz

    def throughput_time(self, growth_steps: float, clusters: float, work: float = 0.0) -> float:
        """管線化時每層佔用的時間（不含固定延遲）/ pipelined time per layer (no fixed latency)."""
        return self.cycles(growth_steps, clusters, work) / self.f_clk_hz

    def scaled_clock(self, factor: float) -> DecoderLatencyModel:
        """時脈乘上 ``factor`` 的模型 / the model with its clock multiplied by ``factor``.

        Raises:
            ValueError: ``factor`` 不是正的有限值 / ``factor`` is not positive and finite.
        """
        if not 0.0 < factor < math.inf:
            raise ValueError(
                f"時脈倍率必須為正 / the clock factor must be positive and finite, got {factor!r}"
            )
        return replace(self, f_clk_hz=self.f_clk_hz * factor)

    def on_hardware(self, hardware: DecoderLatencyModel) -> DecoderLatencyModel:
        """此解碼器的演算法時序（``algorithm``、``c_work``）在裝置 FPGA 上執行：固定延遲、時脈與
        UF 週期係數取自 ``hardware``（QHDL 的解碼器元件）。
        This decoder's algorithmic timing (``algorithm``, ``c_work``) on the device's FPGA: fixed
        latency, clock and UF cycle coefficients come from ``hardware`` (the QHDL decoder component)."""
        return replace(
            self,
            t_fixed_s=hardware.t_fixed_s,
            f_clk_hz=hardware.f_clk_hz,
            c0=hardware.c0,
            c1=hardware.c1,
            c2=hardware.c2,
        )

    def for_algorithm(self, algorithm: str) -> DecoderLatencyModel:
        """同一硬體上執行另一個演算法 / the same hardware running another algorithm."""
        return self if algorithm == self.algorithm else replace(self, algorithm=algorithm)


#: 一個 shot 的整數，或每個 shot 一個的陣列 / one shot's integer, or an array with one per shot
_Count = TypeVar("_Count", int, NDArray[np.int64])


def mwpm_work(defects: _Count, n_vertices: int, n_edges: int) -> _Count:
    """MWPM 的循序運算量 W = k·(E + V)·⌈log₂ V⌉ + k³ / serial MWPM work for k defects."""
    log_v = max(1, math.ceil(math.log2(max(2, n_vertices))))
    return defects * (n_edges + n_vertices) * log_v + defects**3


@dataclass(frozen=True, slots=True)
class FeedForwardChain:
    """feed-forward 鏈（不含解碼）；預設值為 spec §5.4 / the feed-forward chain except decoding,
    defaults from spec §5.4.

    Attributes:
        t_detector_readout_s: 探測器讀出放大（5 ns）/ detector readout amplifier.
        t_tagger_s: 時間標記器（10 ns）/ time tagger.
        t_dac_s: DAC 與驅動（10 ns）/ DAC and driver.
        t_eo_s: EO 調變器穩定（1 ns）/ EO modulator settling.
        slack_s: 自然排程餘裕（下一層光子本來就要等的時間）/ natural schedule slack.
    """

    t_detector_readout_s: float = 5e-9
    t_tagger_s: float = 10e-9
    t_dac_s: float = 10e-9
    t_eo_s: float = 1e-9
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
        t_decode_mean_s / t_decode_p99_s: 每層解碼延遲（含佇列等待）/ per-layer latency incl. queueing.
        t_ff_s: 平均 feed-forward 延遲 / mean feed-forward latency.
        buffer_time_s: 額外緩衝 Δt；由記憶實驗回傳時就是模擬所用的值 / extra buffering Δt; when
            returned by a memory experiment it is exactly the value the simulation used.
        eta_buffer: 對應 ``buffer_time_s`` 的光纖緩衝透射 / matching buffer transmission.
        layer_period_s: syndrome 產生的層週期 / syndrome generation period per layer.
        wallclock_per_shot_s: 軟體解碼時間（僅資訊）/ software decode time (information only).
        f_clk_hz: 解碼器時脈 / decoder clock.
        mean_queue_wait_s / final_queue_wait_s: 佇列平均與最後一層的等待 / mean and last-layer wait.
        algorithm: 解碼演算法 / decoder algorithm.
        buffer_time_estimate_s: 由這批解碼統計重新估計的 Δt（與 ``buffer_time_s`` 之差為定點殘差）/
            Δt re-estimated from this batch (the difference is the fixed-point residual).
        fixed_point_iterations: 自洽迭代次數 / self-consistency iterations.
        buffer_time_per_layer_s: 每層的 Δt_k（§7.16 解碼器 backlog 的佇列模型：過載時等待隨層數增加，
            延遲與損耗在時間上相關）；``buffer_time_s`` 是其平均 / per-layer Δt_k (the §7.16
            decoder-backlog queue: when overloaded the wait grows layer by layer, so latency and loss
            are temporally correlated); ``buffer_time_s`` is their mean.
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
    mean_queue_wait_s: float = 0.0
    final_queue_wait_s: float = 0.0
    algorithm: str = "union_find"
    buffer_time_estimate_s: float = math.nan
    fixed_point_iterations: int = 0
    buffer_time_per_layer_s: tuple[float, ...] = ()

    @property
    def backlog_ok(self) -> bool:
        """平均解碼吞吐量 ≥ syndrome 產生速率 / mean decoder throughput keeps up with syndrome generation."""
        return self.mean_cycles_per_layer / self.f_clk_hz <= self.layer_period_s

    def to_json(self) -> dict[str, float | bool | str | int | list[float]]:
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
            "mean_queue_wait_s": self.mean_queue_wait_s,
            "final_queue_wait_s": self.final_queue_wait_s,
            "algorithm": self.algorithm,
            "buffer_time_estimate_s": self.buffer_time_estimate_s,
            "fixed_point_iterations": self.fixed_point_iterations,
            "buffer_time_per_layer_s": list(self.buffer_time_per_layer_s),
            "backlog_ok": self.backlog_ok,
        }

    def with_buffer(
        self,
        buffer_time_s: float | Sequence[float],
        alpha_db_per_m: float,
        group_index: float,
        iterations: int,
    ) -> LatencyStats:
        """把 Δt（單一值或每層一個）設為模擬實際使用的值（保留本批估計值）/ pin Δt (one value or one
        per layer) to the value the simulation used."""
        per = tuple(float(x) for x in np.atleast_1d(np.asarray(buffer_time_s, dtype=float)))
        mean = per[0] if len(set(per)) == 1 else float(np.mean(per))
        etas = {buffer_transmission(x, alpha_db_per_m, group_index) for x in per}
        eta = (
            etas.pop()
            if len(etas) == 1
            else float(np.mean([buffer_transmission(x, alpha_db_per_m, group_index) for x in per]))
        )
        return replace(
            self,
            buffer_time_estimate_s=self.buffer_time_s,
            buffer_time_s=mean,
            eta_buffer=eta,
            fixed_point_iterations=iterations,
            buffer_time_per_layer_s=per,
        )


def layer_services(service_s: np.ndarray, layers: int, rng: np.random.Generator | None = None) -> np.ndarray:
    """每個 shot 每層的服務時間 s_k / per-shot, per-layer service times s_k.

    有 ``rng`` 時，每層的服務時間由各 shot 每層服務時間的經驗分佈獨立抽樣（G/D/1 佇列：解碼負載隨
    syndrome 逐層隨機變動）；無 ``rng`` 時 shot 內每層相同（常數服務）。
    With ``rng`` each layer's service is drawn independently from the empirical per-layer service
    distribution over shots (a G/D/1 queue: the decoding load varies randomly from layer to layer
    with the syndrome); without ``rng`` every layer of a shot has the same service.

    Returns:
        float[S, layers]
    """
    s = np.asarray(service_s, dtype=float).reshape(-1)
    n = max(1, layers)
    if rng is None or s.size <= 1:
        return np.repeat(s.reshape(-1, 1), n, axis=1)
    out: np.ndarray = s[rng.integers(0, s.size, size=(s.size, n))]
    return out


def queue_waits(service_s: np.ndarray, period_s: float, layers: int) -> np.ndarray:
    """Lindley 佇列遞迴 w_0 = 0、w_{k+1} = max(0, w_k + s_k − T) / the Lindley recursion.

    Args:
        service_s: float[S]（每層相同）或 float[S, layers]（每層各自的服務時間）/ float[S] (same
            service every layer) or float[S, layers].

    Returns:
        float[S, layers]
    """
    n = max(1, layers)
    s = np.asarray(service_s, dtype=float)
    if s.ndim < 2:
        s = np.repeat(s.reshape(-1, 1), n, axis=1)
    out = np.zeros((s.shape[0], n))
    for k in range(1, n):
        out[:, k] = np.maximum(0.0, out[:, k - 1] + s[:, k - 1] - period_s)
    return out


def layer_decode_times(
    model: DecoderLatencyModel,
    growth_per_layer: np.ndarray,
    clusters_per_layer: np.ndarray,
    layer_period_s: float,
    *,
    work_per_layer: np.ndarray | None = None,
    layers: int = 1,
    rng: np.random.Generator | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """每個 shot、每層的解碼延遲 t_decode(k) = t_fixed + w_k + s_k（引數見 :func:`latency_stats`）。
    Decode latency t_decode(k) = t_fixed + w_k + s_k of every shot and layer (arguments as in
    :func:`latency_stats`).

    Returns:
        (t_decode float[S, layers], 佇列等待 w_k / queue waits float[S, layers], 每層週期數 / cycles
        per layer float[S]).
    """
    g = np.asarray(growth_per_layer, dtype=float)
    c = np.asarray(clusters_per_layer, dtype=float)
    w = np.zeros_like(g) if work_per_layer is None else np.asarray(work_per_layer, dtype=float)
    if g.size:
        cyc = np.array([model.cycles(a, b, x) for a, b, x in zip(g, c, w, strict=True)])
    else:
        cyc = np.array([model.cycles(0.0, 0.0, 0.0)])
    service = layer_services(cyc / model.f_clk_hz, layers, rng)
    waits = queue_waits(service, layer_period_s, layers)
    return model.t_fixed_s + service + waits, waits, cyc


def latency_stats(
    model: DecoderLatencyModel,
    chain: FeedForwardChain,
    growth_per_layer: np.ndarray,
    clusters_per_layer: np.ndarray,
    layer_period_s: float,
    alpha_db_per_m: float,
    group_index: float,
    wallclock_per_shot_s: float = 0.0,
    *,
    work_per_layer: np.ndarray | None = None,
    layers: int = 1,
    rng: np.random.Generator | None = None,
) -> LatencyStats:
    """由每個 shot 的解碼統計計算延遲（含跨層佇列）/ latency statistics including the queue.

    Args:
        growth_per_layer, clusters_per_layer: UF 統計 / UF statistics.
        work_per_layer: MWPM 循序運算量（:func:`mwpm_work`）/ MWPM work.
        layers: 佇列跨越的層數 / layers the queue runs over.
        rng: 有則每層服務時間隨機（:func:`layer_services`），佇列為隨機 Lindley 過程 / if given, per-layer
            service times are random and the queue is a stochastic Lindley process.
    """
    t_dec, waits, cyc = layer_decode_times(
        model,
        growth_per_layer,
        clusters_per_layer,
        layer_period_s,
        work_per_layer=work_per_layer,
        layers=layers,
        rng=rng,
    )
    mean_t = float(t_dec.mean())
    buf = np.vectorize(chain.buffer_time, otypes=[float])(t_dec)  # [S, layers]
    dt = float(buf.mean())
    per_layer = tuple(float(x) for x in buf.mean(axis=0))
    return LatencyStats(
        mean_cycles_per_layer=float(cyc.mean()),
        t_decode_mean_s=mean_t,
        t_decode_p99_s=float(np.quantile(t_dec, 0.99)),
        t_ff_s=chain.t_ff(mean_t),
        buffer_time_s=dt,
        eta_buffer=buffer_transmission(dt, alpha_db_per_m, group_index),
        layer_period_s=layer_period_s,
        wallclock_per_shot_s=wallclock_per_shot_s,
        f_clk_hz=model.f_clk_hz,
        mean_queue_wait_s=float(waits.mean()),
        final_queue_wait_s=float(waits[:, -1].mean()),
        algorithm=model.algorithm,
        buffer_time_per_layer_s=per_layer,
    )

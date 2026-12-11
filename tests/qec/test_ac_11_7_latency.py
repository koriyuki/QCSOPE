"""AC-11.7：解碼延遲單調性與 backlog（spec §14.6）/ decoder-latency coupling and backlog.

把 ``f_clk_decoder`` 降低 10 倍：每層解碼延遲上升 → 依賴光子的緩衝 Δt 上升 → 光纖延遲線損耗增加 →
邏輯錯誤率上升；吞吐量不足時 ``backlog_ok`` 為 False。
Lowering ``f_clk_decoder`` 10× raises the per-layer decode latency, the buffering of dependent
photons, the fiber delay loss and the logical error rate; ``backlog_ok`` is False when throughput is
insufficient.
"""

from __future__ import annotations

import numpy as np
import pytest
from conftest import near_threshold_device

from qcsope.qec import DecoderLatencyModel, FeedForwardChain, device_qec_model, memory_experiment
from qcsope.qec.latency import buffer_transmission, latency_stats


def test_ac_11_7_latency_model_units() -> None:
    m = DecoderLatencyModel(t_fixed_s=30e-9, f_clk_hz=250e6, c0=1, c1=1, c2=0.25)
    assert m.t_decode(3, 4) == pytest.approx(30e-9 + 5 / 250e6)
    slow = m.scaled_clock(0.1)
    assert slow.t_decode(3, 4) > m.t_decode(3, 4)
    chain = FeedForwardChain(t_tagger_s=20e-9, t_dac_s=30e-9, slack_s=12.5e-9)
    # §5.4 預設讀出 5 ns 與 EO 1 ns 也在鏈中 / the §5.4 default readout 5 ns and EO 1 ns are in the chain
    assert chain.buffer_time(m.t_decode(3, 4)) == pytest.approx(5e-9 + 20e-9 + 50e-9 + 30e-9 + 1e-9 - 12.5e-9)
    # 3 dB/km、n_g 1.468、1 µs → 204 m → 0.613 dB / 3 dB/km for 1 µs of buffering
    assert buffer_transmission(1e-6, 3e-3, 1.468) == pytest.approx(10 ** (-3e-3 * 204.2 / 10), rel=1e-3)
    st = latency_stats(m, chain, np.array([2.0, 4.0]), np.array([1.0, 3.0]), 12.5e-9, 3e-3, 1.468)
    assert st.backlog_ok == (st.mean_cycles_per_layer / 250e6 <= 12.5e-9)
    st_slow = latency_stats(slow, chain, np.array([2.0, 4.0]), np.array([1.0, 3.0]), 12.5e-9, 3e-3, 1.468)
    assert not st_slow.backlog_ok
    assert st_slow.eta_buffer < st.eta_buffer


def test_ac_11_7_slower_decoder_raises_loss_and_logical_error() -> None:
    rd = near_threshold_device(delay_l1=True)
    model = device_qec_model(rd)
    assert model.alpha_db_per_m == pytest.approx(2e-3, rel=1e-6)  # §5.2：2 dB/km
    fast = memory_experiment(rd, 3, 3, 3000, resource="ring6_encoded22", model=model, seed=7)
    slow = memory_experiment(
        rd,
        3,
        3,
        3000,
        resource="ring6_encoded22",
        model=model,
        seed=7,
        latency=model.latency.scaled_clock(0.1),
    )
    assert slow.decoder_latency.t_decode_mean_s > fast.decoder_latency.t_decode_mean_s
    assert slow.decoder_latency.buffer_time_s > fast.decoder_latency.buffer_time_s
    assert slow.physical_summary["eta_dependent_photon"] < fast.physical_summary["eta_dependent_photon"]
    assert slow.physical_summary["mean_p_erase"] > fast.physical_summary["mean_p_erase"]
    se = np.hypot(slow.p_logical.std_error, fast.p_logical.std_error)
    assert slow.p_logical.value - fast.p_logical.value > 2 * se, (fast.p_logical, slow.p_logical)
    # backlog：250 MHz 跟得上 80 MHz 的層速率，25 MHz 跟不上 / 250 MHz keeps up, 25 MHz does not
    assert fast.backlog_ok
    assert not slow.backlog_ok

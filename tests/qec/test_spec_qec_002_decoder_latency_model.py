"""SPEC-QEC-002（spec §14.4、§14.6）：記憶實驗透過 ``decoder.hardware_latency_model()`` 取得解碼器時序；
FPGA 時脈與係數來自裝置，feed-forward 鏈的讀出延遲來自 QHDL／§5.4 預設（不再寫死為 0）。

SPEC-QEC-002: memory experiments get the decoder timing from ``decoder.hardware_latency_model()``;
the FPGA clock and coefficients come from the device, and the readout latency of the chain comes from
the QHDL / §5.4 default (no hard-coded 0).
"""

from __future__ import annotations

import pytest
from conftest import near_threshold_device
from fbqc_helpers import p2_device

from qcsope.qec import DecoderLatencyModel, UnionFindDecoder, device_qec_model, memory_experiment


class _CountingLookupTiming(UnionFindDecoder):
    """以 UF 解碼、但宣告查表式硬體時序的解碼器 / UF decoding with a declared lookup-style timing."""

    calls = 0

    def hardware_latency_model(self) -> DecoderLatencyModel:
        type(self).calls += 1
        return DecoderLatencyModel(algorithm="lookup", t_fixed_s=1.0, f_clk_hz=1.0)  # 硬體值會被裝置取代


def test_spec_qec_002_memory_uses_decoder_hardware_latency_model() -> None:
    rd = near_threshold_device(delay_l1=True)
    model = device_qec_model(rd)
    dec = _CountingLookupTiming()
    res = memory_experiment(rd, 3, 2, 120, dec, resource="ring6_encoded22", model=model, seed=5)
    assert _CountingLookupTiming.calls >= 1
    lat = res.decoder_latency
    assert lat.algorithm == "lookup"
    # 查表時序：每層 c0 + c1 個週期，與成長步數無關 / lookup timing: c0 + c1 cycles per layer
    assert lat.mean_cycles_per_layer == pytest.approx(model.latency.c0 + model.latency.c1)
    # 時脈來自裝置的 FPGA，不是解碼器預設的 1 Hz / the clock is the device FPGA's
    assert lat.f_clk_hz == pytest.approx(model.latency.f_clk_hz)
    # 標準 UF 解碼器：演算法時序隨成長步數變化 / plain UF: cycles depend on growth steps
    ref = memory_experiment(
        rd, 3, 2, 120, UnionFindDecoder(), resource="ring6_encoded22", model=model, seed=5
    )
    assert ref.decoder_latency.algorithm == "union_find"
    assert ref.decoder_latency.mean_cycles_per_layer != lat.mean_cycles_per_layer


def test_spec_qec_002_readout_latency_is_in_the_chain() -> None:
    # literature 預設下電子學為 L1（L0 為瞬時）/ electronics are L1 under the literature preset
    model = device_qec_model(p2_device("literature_2026"))
    assert model.chain.t_detector_readout_s > 0
    assert model.chain.t_ff(0.0) >= model.chain.t_detector_readout_s


def test_spec_qec_002_on_hardware_keeps_algorithm_takes_clock() -> None:
    hw = DecoderLatencyModel(t_fixed_s=7e-9, f_clk_hz=1e9, c0=2.0, c1=3.0, c2=0.5)
    alg = DecoderLatencyModel(algorithm="mwpm", c_work=4.0)
    m = alg.on_hardware(hw)
    assert (m.algorithm, m.c_work) == ("mwpm", 4.0)
    assert (m.t_fixed_s, m.f_clk_hz, m.c0, m.c1, m.c2) == (7e-9, 1e9, 2.0, 3.0, 0.5)

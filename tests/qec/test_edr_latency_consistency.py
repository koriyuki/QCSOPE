"""EDR DEF-PHYS-001：延遲自洽、§5.4 預設鏈由 QHDL 讀取、MWPM 延遲與 backlog 佇列。

Self-consistent latency, the §5.4 chain read from the QHDL, MWPM latency and the backlog queue.
"""

from __future__ import annotations

import numpy as np
import pytest
from conftest import near_threshold_device

from qcsope.hardware import load_device
from qcsope.physics.electronics import DEFAULT_CHAIN_S, device_feedforward
from qcsope.qec import (
    DecoderLatencyModel,
    FeedForwardChain,
    MWPMDecoder,
    UnionFindDecoder,
    build_fbqc_lattice,
    device_qec_model,
    memory_experiment,
)
from qcsope.qec.decoders import decode_batch
from qcsope.qec.experiment import lattice_model
from qcsope.qec.latency import latency_stats


def test_edr_reported_eta_equals_simulated_eta() -> None:
    """回報的 η_dependent 與 Δt 正是模擬錯誤模型所用的值 / the reported η and Δt are the simulated ones."""
    rd = near_threshold_device(delay_l1=True)
    model = device_qec_model(rd)
    res = memory_experiment(rd, 3, 3, 400, resource="ring6_encoded22", model=model, seed=3)
    buf = res.decoder_latency.buffer_time_s
    assert res.physical_summary["eta_dependent_photon"] == model.eta_pair(buf)[1]
    lat = build_fbqc_lattice(3, 3, "ring6_encoded22")
    ref = lattice_model(lat, model, buf).marginals()[0]
    assert res.physical_summary["mean_p_erase"] == pytest.approx(float(ref.mean()), rel=0, abs=0)
    # 定點殘差（pilot 與正式批次的統計差異）遠小於 feed-forward 延遲 / the fixed-point residual
    # (pilot vs production sampling noise) is far below the feed-forward latency
    est = res.decoder_latency.buffer_time_estimate_s
    assert abs(est - buf) <= 0.01 * res.decoder_latency.t_ff_s
    assert res.decoder_latency.fixed_point_iterations >= 1
    assert any(t.method == "decoder_latency_fixed_point" for t in res.trace)


def test_edr_spec_default_chain_and_device_values() -> None:
    """§5.4 預設 (5, 10, 10, 1) ns；QHDL 有值時用 QHDL / spec defaults unless the QHDL gives values."""
    assert FeedForwardChain().t_ff(0.0) == pytest.approx(26e-9)
    assert dict(DEFAULT_CHAIN_S) == {"readout": 5e-9, "tagger": 10e-9, "dac": 10e-9, "eo": 1e-9}
    rd = load_device("devices/photonic/p2_fbqc_small.qhdl.yaml").realize(0)
    fpga = device_feedforward(rd, "fpga")
    assert fpga.tagger_s == pytest.approx(10e-9)  # tt0.latency（§5.4 值，但讀自 QHDL / read from the QHDL）
    assert fpga.sources["tagger"] == "tt0"
    assert fpga.decoder_fixed_s == pytest.approx(8e-9 + 1 / 250e6)  # fpga0 I/O（§5.2 8 ns）+ 1 clock
    assert fpga.sources["decoder"] == "fpga0"
    assert fpga.sources["readout"] == "spec_default"
    host = device_feedforward(rd, "host")
    assert host.decoder_fixed_s == pytest.approx(1e-6)  # dec0.fixed_latency
    assert host.decoder_algorithm == "lookup"
    m_host = device_qec_model(rd, feedforward_route="host")
    m_fpga = device_qec_model(rd)
    assert m_host.latency.t_fixed_s == pytest.approx(1e-6)
    assert m_fpga.chain.t_detector_readout_s == pytest.approx(5e-9)
    assert m_fpga.chain.t_dac_s == pytest.approx(10e-9)


def test_edr_mwpm_latency_grows_with_distance_and_not_faster_than_uf() -> None:
    rd = near_threshold_device(delay_l1=True)
    model = device_qec_model(rd)
    rng = np.random.default_rng(1)
    t_mwpm, t_uf = {}, {}
    for d in (3, 5):
        lat = build_fbqc_lattice(d, d, "ring6_encoded22")
        lem = lattice_model(lat, model, 0.0)
        ep, fp, _, _ = lem.sample(60, rng)
        for name, dec, out in (("mwpm", MWPMDecoder(), t_mwpm), ("uf", UnionFindDecoder(), t_uf)):
            _, st = decode_batch(dec, lat.primal, fp, ep)
            lm = model.latency.for_algorithm(name)
            g = np.array([s.growth_steps for s in st], dtype=float)
            c = np.array([s.clusters for s in st], dtype=float)
            w = np.array([s.work for s in st], dtype=float)
            out[d] = latency_stats(
                lm, model.chain, g, c / d, model.layer_period_s, 3e-3, 1.468, work_per_layer=w / d, layers=d
            ).t_decode_mean_s
        assert t_mwpm[d] >= t_uf[d]
    assert t_mwpm[5] > t_mwpm[3]


def test_edr_backlog_queue_accumulates_and_raises_loss() -> None:
    """過載時佇列等待隨層數增加，層數越多平均 Δt 與損耗越大 / overload: waits grow with the layer
    index; more layers → larger mean Δt and loss."""
    m = DecoderLatencyModel(t_fixed_s=30e-9, f_clk_hz=25e6)  # 太慢 / too slow
    chain = FeedForwardChain(slack_s=12.5e-9)
    g, c = np.array([3.0, 3.0]), np.array([4.0, 4.0])
    s3 = latency_stats(m, chain, g, c, 12.5e-9, 3e-3, 1.468, layers=3)
    s30 = latency_stats(m, chain, g, c, 12.5e-9, 3e-3, 1.468, layers=30)
    assert not s3.backlog_ok
    assert s30.final_queue_wait_s > s3.final_queue_wait_s > 0
    assert s30.buffer_time_s > s3.buffer_time_s
    assert s30.eta_buffer < s3.eta_buffer
    one = np.array([1.0, 1.0])  # 2.25 週期 = 9 ns < 12.5 ns / 2.25 cycles = 9 ns
    ok = latency_stats(DecoderLatencyModel(), chain, one, one, 12.5e-9, 3e-3, 1.468, layers=30)
    assert ok.backlog_ok
    assert ok.final_queue_wait_s == 0.0


def test_edr_batched_decoding_covers_every_shot(monkeypatch: pytest.MonkeyPatch) -> None:
    """分批抽樣解碼（記憶體與 shot 數無關）：每個 shot 都被解碼，結果與統計長度一致。
    Batched sampling and decoding (memory independent of the shot count) decodes every shot."""
    import qcsope.qec.experiment as qe

    rd = near_threshold_device()
    model = device_qec_model(rd)
    lattice = build_fbqc_lattice(3, 3, "ring6_encoded22")
    lem = lattice_model(lattice, model, 0.0)
    monkeypatch.setattr(qe, "_BATCH_SHOTS", 64)  # 64 的倍數 / a multiple of 64
    b = qe._decode_both(lattice, lem, UnionFindDecoder(), 150, np.random.default_rng(0), True, [0, 1, 2])
    assert b.primal.shape[0] == b.dual.shape[0] == 150
    assert b.growth.shape == b.clusters.shape == b.work.shape == (150,)
    assert b.wall > 0.0
    # 批次大小不影響失敗率的期望（同一模型、獨立 shot）/ batching keeps the failure statistics
    res = memory_experiment(rd, 3, 3, 400, seed=2)
    monkeypatch.undo()
    res_b = memory_experiment(rd, 3, 3, 400, seed=2)
    diff = abs(res.p_logical.value - res_b.p_logical.value)
    assert diff <= 5 * np.hypot(res.p_logical.std_error, res_b.p_logical.std_error) + 1e-12

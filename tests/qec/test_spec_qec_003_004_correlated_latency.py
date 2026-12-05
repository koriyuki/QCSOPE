"""SPEC-QEC-003（spec §14.2）與 SPEC-QEC-004（spec §7.16、§14.6）。

* 延遲線損耗依每個光子的排程延遲（不取平均）；``syndrome_error_model`` 回傳的邊模型帶有
  ``photon_loss`` 相關群組；晶片溫度等共同環境漂移以 ``env:<過程>`` 翻轉群組表示。
* 解碼器 backlog 佇列：過載時每層的等待與緩衝 Δt_k 逐層增加，依賴光子的損耗隨層而定（時間相關）。

Per-photon delay-line loss; ``photon_loss`` groups on the returned edge models; ``env:<process>``
flip groups for shared drifts; per-layer backlog queue with layer-dependent buffering loss.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from conftest import near_threshold_device
from fbqc_helpers import p2_device

from qcsope.compiler.modules import ModuleInstruments
from qcsope.qec import (
    DecoderLatencyModel,
    UnionFindDecoder,
    build_fbqc_lattice,
    device_qec_model,
    lattice_model,
    memory_experiment,
)
from qcsope.qec.errors import fusion_outcome_model, lattice_error_model, syndrome_error_model
from qcsope.qec.latency import FeedForwardChain, latency_stats

ALPHA = 0.2  # dB/m（誇大的光纖損耗，讓延遲差異可見）/ exaggerated fiber loss so delays matter


def _mods() -> ModuleInstruments:
    rd = near_threshold_device()
    return ModuleInstruments(rd, known=rd.known())


def test_spec_qec_003_per_photon_delays_not_averaged() -> None:
    mi = _mods()
    lat = build_fbqc_lattice(3, 3, "ring6")
    fus, prep = mi.fusion("II_boosted"), mi.preparation("ghz3")
    f = lat.n_fusions
    # 一半的光子延遲 0、另一半 200 ns / half the photons wait 0, the other half 200 ns
    delays = np.zeros((f, 2))
    delays[:, 1] = 200e-9
    p_per, _d_per = syndrome_error_model(lat, fus, prep, delays, ALPHA)
    p_mean, _ = syndrome_error_model(lat, fus, prep, float(delays.mean()), ALPHA)
    # 損耗以 dB 隨延遲線性：η(0)·η(200 ns) = η(100 ns)²，所以兩者相同；逐光子的差異以每個 fusion
    # 不同的延遲檢查 / loss is linear in dB, so these agree; per-photon handling is checked per fusion
    assert np.allclose(p_per.p_erase, p_mean.p_erase, rtol=1e-12)
    ramp = np.linspace(0.0, 2e-6, f)[:, None] * np.ones((1, 2))
    p_ramp, _ = syndrome_error_model(lat, fus, prep, ramp, ALPHA)
    pe_by_fusion = np.zeros(f)
    pe_by_fusion[lat.primal_fusion] = p_ramp.p_erase
    assert np.all(np.diff(pe_by_fusion) >= -1e-15)  # 延遲越長、erasure 越高 / longer delay, more erasure
    assert pe_by_fusion[-1] > pe_by_fusion[0] + 1e-3
    p_avg, _ = syndrome_error_model(lat, fus, prep, float(ramp.mean()), ALPHA)
    assert np.ptp(p_avg.p_erase) < 1e-12  # 平均後各 fusion 相同 / averaging flattens it
    assert not np.allclose(p_ramp.p_erase, p_avg.p_erase)
    with pytest.raises(ValueError, match="shape"):
        syndrome_error_model(lat, fus, prep, np.zeros(7), ALPHA)


def test_spec_qec_003_photon_loss_groups_are_exact() -> None:
    """``photon_loss`` 群組只是重新參數化：邊際相同，同 fusion 的 primal/dual 一起抹除。
    The groups are an exact re-parametrization: same marginals, primal and dual erased together."""
    mi = _mods()
    lat = build_fbqc_lattice(3, 3, "ring6")
    fm = fusion_outcome_model(mi.fusion("II_boosted"))
    lem = lattice_error_model(lat, fm, eta_per_photon=0.9)
    grp = lem.with_erasure_groups()
    assert grp.groups
    assert all(g.cause.startswith("photon_loss") and g.effect == "erase" for g in grp.groups)
    pe0, pf0 = lem.marginals()
    pe1, pf1 = grp.marginals()
    np.testing.assert_allclose(pe1, pe0, atol=1e-12)
    np.testing.assert_allclose(pf1, pf0, atol=1e-12)
    # 抽樣：同一 fusion 兩個結果都被抹除的頻率 = 聯合分佈的 J[E, E] / sampled both-erased frequency
    ep_, _fp, ed_, _fd = grp.sample(4000, np.random.default_rng(3))
    by_p = np.zeros((ep_.shape[0], lat.n_fusions), dtype=bool)
    by_d = np.zeros_like(by_p)
    by_p[:, lat.primal_fusion] = ep_
    by_d[:, lat.dual_fusion] = ed_
    both = by_p & by_d
    q = float(lem.joint[0, 2, 2])
    assert abs(float(both.mean()) - q) < 4 * np.sqrt(q * (1 - q) / both.size) + 1e-3
    pm, dm = syndrome_error_model(lat, mi.fusion("II_boosted"), None, 0.0, ALPHA)
    assert pm.correlated_groups
    assert dm.correlated_groups


def _chip_drift(doc: dict[str, Any]) -> None:
    doc["environment"]["chip_temperature"]["residual_std"] = {"value": 20.0, "unit": "K"}


def test_spec_qec_003_chip_temperature_drift_is_a_flip_group() -> None:
    """晶片溫度 OU（L2 方向耦合器的熱光相位）讓整片晶格的翻轉率一起變動 → ``env:chip_temperature``
    翻轉群組；平均翻轉率不變，不同邊的翻轉共變異數為正。
    The chip-temperature OU moves every coupler's phase together → an ``env:chip_temperature`` flip
    group; the mean flip rate is preserved and edges' flips covary positively."""
    rd = p2_device("ideal", edit=_chip_drift, overrides={"bf_*.fidelity": "L2"})
    model = device_qec_model(rd)
    assert [name for name, _sd, _n in model.flip_drifts] == ["chip_temperature"]
    lat = build_fbqc_lattice(3, 3, "ring6")
    lem = lattice_model(lat, model)
    flips = [g for g in lem.groups if g.cause == "env:chip_temperature"]
    assert flips
    assert all(g.effect == "flip" for g in flips)
    assert any(t.method == "environment_drift_flip_groups" for t in lem.trace)
    # 平均翻轉率等於各節點的加權平均 / the mean flip rate equals the node average
    _name, _sd, nodes = model.flip_drifts[0]
    ep = lat.primal.n_edges
    ref = sum(
        w * float(lattice_model(lat, _with_fusion(model, fm)).marginals()[1][:ep].mean()) for w, fm in nodes
    )
    assert float(lem.marginals()[1][:ep].mean()) == pytest.approx(ref, rel=1e-3)
    # 無漂移的裝置沒有翻轉群組 / no drift, no flip group
    assert device_qec_model(near_threshold_device()).flip_drifts == ()


def _with_fusion(model: Any, fm: Any) -> Any:
    from dataclasses import replace

    return replace(model, fusion=fm, flip_drifts=())


def test_spec_qec_004_queue_makes_buffer_loss_layer_dependent() -> None:
    chain = FeedForwardChain(slack_s=10e-9)
    lat_fast = DecoderLatencyModel(t_fixed_s=1e-9, f_clk_hz=1e9)
    lat_slow = DecoderLatencyModel(t_fixed_s=1e-9, f_clk_hz=1e7)
    g = np.full(50, 5.0)
    c = np.full(50, 2.0)
    fast = latency_stats(lat_fast, chain, g, c, 10e-9, ALPHA, 1.468, layers=4)
    slow = latency_stats(lat_slow, chain, g, c, 10e-9, ALPHA, 1.468, layers=4)
    assert len(set(fast.buffer_time_per_layer_s)) == 1  # 未過載：各層相同 / not overloaded
    assert not slow.backlog_ok
    assert np.all(np.diff(slow.buffer_time_per_layer_s) > 0)  # 過載：逐層增加 / grows per layer
    assert slow.buffer_time_s == pytest.approx(float(np.mean(slow.buffer_time_per_layer_s)))
    # 晶格模型：各層的依賴光子損耗不同 / layer-dependent loss in the lattice model
    model = device_qec_model(near_threshold_device(delay_l1=True))
    lat = build_fbqc_lattice(3, 4, "ring6")
    lem = lattice_model(lat, model, np.array([0.0, 1e-6, 2e-6, 3e-6]))
    pe = np.zeros(lat.n_fusions)
    pe[lat.primal_fusion] = lem.marginals()[0][: lat.primal.n_edges]
    layer = lat.fusion_layer()
    per_layer = [float(pe[layer == k].mean()) for k in range(4)]
    assert np.all(np.diff(per_layer) > 0)
    with pytest.raises(ValueError, match="per layer"):
        lattice_model(lat, model, np.array([0.0, 1e-6]))


def test_spec_qec_004_overloaded_memory_reports_per_layer_buffers() -> None:
    rd = near_threshold_device(delay_l1=True)
    model = device_qec_model(rd)
    slow = model.with_latency(model.latency.scaled_clock(1e-3))
    res = memory_experiment(rd, 3, 3, 150, UnionFindDecoder(), resource="ring6_encoded22", model=slow, seed=2)
    lat = res.decoder_latency
    assert not res.backlog_ok
    assert len(lat.buffer_time_per_layer_s) == 3
    assert np.all(np.diff(lat.buffer_time_per_layer_s) > 0)
    assert lat.to_json()["buffer_time_per_layer_s"] == list(lat.buffer_time_per_layer_s)
    ok = memory_experiment(rd, 3, 3, 150, UnionFindDecoder(), resource="ring6_encoded22", model=model, seed=2)
    assert ok.backlog_ok
    assert len(set(ok.decoder_latency.buffer_time_per_layer_s)) == 1

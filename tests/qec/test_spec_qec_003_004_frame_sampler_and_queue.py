"""SPEC-QEC-003（spec §14.2：晶格錯誤由 T2 frame 模擬器抽樣）與 SPEC-QEC-004（spec §7.16：隨機的
每層 Lindley 佇列）。

* ``LatticeErrorModel.sample`` 經 :class:`FrameSimulator` 注入錯誤：每條邊一個 frame qubit，成對的
  fusion 結果以 ``inject_joint``、相關群組以 ``inject_group`` 注入，翻轉 = frame 的 Z 量測。
* 佇列：每層服務時間由解碼統計的經驗分佈隨機抽樣，等待為 Lindley 遞迴；常數服務時回到 k(s − T)。

Lattice errors are sampled by the T2 frame simulator; the decoder backlog queue is a stochastic
per-layer Lindley recursion.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from conftest import near_threshold_device

from qcsope.engines.t2 import frame as frame_mod
from qcsope.engines.t2.frame import FrameSimulator
from qcsope.qec import DecoderLatencyModel, build_fbqc_lattice, device_qec_model, lattice_model
from qcsope.qec.errors import LatticeErrorModel
from qcsope.qec.latency import FeedForwardChain, latency_stats, layer_services, queue_waits
from qcsope.qec.lattice import FBQCLattice
from qcsope.rng import make_generator


def _lem() -> tuple[FBQCLattice, LatticeErrorModel]:
    lat = build_fbqc_lattice(3, 3, "ring6")
    return lat, lattice_model(lat, device_qec_model(near_threshold_device()), 0.0)


def test_spec_qec_003_sample_runs_through_frame_simulator(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    for name in ("inject", "inject_joint", "erased_mask", "measure"):
        orig = getattr(FrameSimulator, name)

        def wrap(self, *a, _o=orig, _n=name, **k):  # type: ignore[no-untyped-def]
            calls.append(_n)
            return _o(self, *a, **k)

        monkeypatch.setattr(FrameSimulator, name, wrap)
    _, lem = _lem()
    lem.sample(50, make_generator(1))
    assert {"inject_joint", "erased_mask", "measure"} <= set(calls)
    calls.clear()
    replace(lem, iid=True).sample(50, make_generator(1))
    assert {"inject", "erased_mask", "measure"} <= set(calls)
    assert frame_mod.FrameSimulator is FrameSimulator


def test_spec_qec_003_frame_sampling_matches_the_joint_model() -> None:
    lat, lem = _lem()
    shots = 40_000
    ep_, fp_, ed_, fd_ = lem.sample(shots, make_generator(7))
    pe, pf = lem.marginals()
    ep = lat.primal.n_edges
    erased = np.concatenate([ep_, ed_], axis=1).astype(float)
    flips = np.concatenate([fp_, fd_], axis=1).astype(float)
    # pf 是「未抹除時」的翻轉機率；被抹除的邊以 1/2 翻轉 / pf is conditional on not erased
    for got, want in ((erased.mean(0), pe), (flips.mean(0), pe / 2 + (1 - pe) * pf)):
        se = np.sqrt(np.maximum(want * (1 - want), 1e-6) / shots)
        assert np.max(np.abs(got - want) / se) < 5.0
    # 同一 fusion 的 primal/dual 抹除相關性等於聯合表 / same-fusion erasure correlation = joint table
    inv_d = {int(f): j for j, f in enumerate(lat.dual_fusion)}
    z = []
    for i, f in enumerate(lat.primal_fusion):
        j = inv_d.get(int(f))
        if j is None:
            continue
        pab = float(lem.joint[f, 2, 2])
        both = float(np.mean(erased[:, i] * erased[:, ep + j]))
        z.append((both - pab) / np.sqrt(max(pab, 1e-6) / shots))
    assert z
    assert np.max(np.abs(z)) < 5.0
    # 被抹除的邊翻轉機率 1/2 / erased edges flip with probability 1/2
    m = erased > 0
    assert flips[m].mean() == pytest.approx(0.5, abs=0.02)


def test_spec_qec_003_group_injection_hits_whole_units() -> None:
    sim = FrameSimulator(6, 4000)
    rng = make_generator(3)
    sim.inject_group(np.arange(6), 0.5, np.array([0, 0, 1, 1, 2, 2]), np.array([1.0, 0.0, 0.5]), "erase", rng)
    e = sim.erased_mask(np.arange(6)).T
    assert np.array_equal(e[:, 0], e[:, 1])
    assert np.array_equal(e[:, 4], e[:, 5])
    assert not e[:, 2:4].any()
    assert e[:, 0].mean() == pytest.approx(0.5, abs=0.04)
    assert e[:, 4].mean() == pytest.approx(0.25, abs=0.04)
    sim2 = FrameSimulator(2, 2000)
    sim2.inject_group(np.arange(2), 1.0, np.array([0, 0]), np.array([1.0]), "flip", rng)
    assert sim2.measure(np.arange(2), "Z").all()
    assert not sim2.erased_mask(np.arange(2)).any()
    with pytest.raises(ValueError, match="effect"):
        sim2.inject_group(np.arange(2), 1.0, np.array([0, 0]), np.array([1.0]), "melt", rng)


def test_spec_qec_004_lindley_queue_is_stochastic_per_layer() -> None:
    # 常數服務：回到 w_k = k (s − T)⁺ / constant service gives k (s − T)⁺
    w = queue_waits(np.array([3.0, 1.0]), 2.0, 4)
    assert np.allclose(w, [[0, 1, 2, 3], [0, 0, 0, 0]])
    # 隨機服務：w_{k+1} = max(0, w_k + s_k − T) / random service follows the recursion
    s = layer_services(np.array([1.0, 2.0, 4.0]), 6, make_generator(5))
    assert s.shape == (3, 6)
    assert set(np.unique(s)) <= {1.0, 2.0, 4.0}
    assert len({tuple(r) for r in s}) > 1
    w = queue_waits(s, 2.0, 6)
    for k in range(5):
        assert np.allclose(w[:, k + 1], np.maximum(0.0, w[:, k] + s[:, k] - 2.0))
    # 平均服務恰等於週期時（臨界）的等待成長如隨機漫步 √k，而常數服務則為 0
    # at critical load the random queue grows like a random walk while a constant one stays at 0
    chain = FeedForwardChain(slack_s=10e-9)
    lat = DecoderLatencyModel(t_fixed_s=1e-9, f_clk_hz=1e9)
    g = np.array([1.0, 30.0] * 200)
    c = np.ones_like(g)
    cyc = np.array([lat.cycles(a, b) for a, b in zip(g, c, strict=True)])
    period = float(cyc.mean() / lat.f_clk_hz)
    det = latency_stats(lat, chain, g, c, period, 3e-3, 1.468, layers=20)
    sto = latency_stats(lat, chain, g, c, period, 3e-3, 1.468, layers=20, rng=make_generator(2))
    assert det.final_queue_wait_s > 0.0  # 高服務 shot 線性累積 / slow shots pile up linearly
    assert sto.final_queue_wait_s > 0.0
    assert sto.t_decode_p99_s != det.t_decode_p99_s
    a = latency_stats(lat, chain, g, c, period, 3e-3, 1.468, layers=20, rng=make_generator(2))
    assert a.buffer_time_per_layer_s == sto.buffer_time_per_layer_s  # 可重現 / reproducible

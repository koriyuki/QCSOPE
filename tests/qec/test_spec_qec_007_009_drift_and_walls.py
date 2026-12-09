"""SPEC-QEC-007（spec §14.6、§7.16）與 SPEC-QEC-009（spec §14.2、§15）。

* 泵浦漂移的相關群組逐 fusion 做矩匹配：每層 backlog 造成的額外緩衝損耗必須保留，每條邊的 erasure
  邊際等於對漂移節點平均的值（不可只取第 0 個 fusion 再廣播）。
* 邏輯區塊中跨 domain wall 的次近鄰 fusion（``Outcome.long``）多緩衝一層，必須用較長延遲的聯合分佈抽樣。

Pump-drift groups are moment-matched per fusion so the per-layer backlog loss survives (marginals equal
the drift-averaged ones edge by edge); wall-crossing fusions in logical blocks are sampled with the
longer-delay joint.
"""

from __future__ import annotations

import dataclasses

import numpy as np
from conftest import pump_drift_device

from qcsope.compiler.modules import ModuleInstruments
from qcsope.qec import build_fbqc_lattice, device_qec_model, lattice_model
from qcsope.qec.blocks import BlockErrorModel, _sample_outcomes, block_error_model, hadamard_block
from qcsope.qec.errors import ERASE
from qcsope.qec.experiment import _pipeline


def _drift_model(alpha: float = 0.05) -> object:
    rd = pump_drift_device(0.1)
    mi = ModuleInstruments(rd, known=rd.known())
    model = device_qec_model(rd, mods=mi)
    assert model.drift_nodes is not None
    # 誇大的延遲線損耗，讓每層 backlog 的差異可見 / exaggerated delay loss so layers differ
    return dataclasses.replace(model, alpha_db_per_m=alpha)


def test_spec_qec_007_drift_keeps_per_layer_backlog_loss() -> None:
    model = _drift_model()
    lat = build_fbqc_lattice(3, 3, "ring6")
    buf = np.linspace(0.0, 2e-6, lat.rounds)  # 解碼器過載：每層等待遞增 / growing backlog per layer
    lem = lattice_model(lat, model, buf)  # type: ignore[arg-type]
    pe, _ = lem.marginals()
    # 參考：對 Gauss–Hermite 漂移節點直接平均每條邊的 erasure 邊際 / reference: drift-node average
    ref = sum(
        w * _pipeline(lat, f, model, buf).marginals()[0]  # type: ignore[arg-type]
        for w, f in model.drift_nodes  # type: ignore[attr-defined]
    )
    np.testing.assert_allclose(pe, ref, atol=1e-12)
    # 後面的層損耗較大（舊實作只取 layer 0，所有層相同）/ later layers lose more (the old code made
    # every layer equal to layer 0)
    layer = lat.fusion_layer()
    edge_layer = np.concatenate([layer[lat.primal_fusion], layer[lat.dual_fusion]])
    by_layer = [float(pe[edge_layer == k].mean()) for k in range(lat.rounds)]
    assert by_layer[-1] > by_layer[0] + 1e-3, by_layer
    # 共享漂移群組仍在，並帶逐 fusion 的條件機率 / the shared drift group remains, per fusion
    (grp,) = [g for g in lem.groups if g.cause == "env:pump_power_factor"]
    assert np.ndim(grp.p_conditional) == 1
    assert 0.0 < grp.p_event <= 1.0
    # 抽樣的 erasure 率與邊際相符 / sampled erasure rates match the marginals
    ep, _, ed, _ = lem.sample(20000, np.random.default_rng(1))
    sampled = np.concatenate([ep, ed], axis=1).mean(axis=0)
    assert np.max(np.abs(sampled - pe)) < 0.02


def test_spec_qec_007_uniform_buffer_unchanged_and_edge_models_split() -> None:
    model = _drift_model()
    lat = build_fbqc_lattice(3, 3, "ring6")
    lem = lattice_model(lat, model, 1e-7)  # type: ignore[arg-type]
    (grp,) = [g for g in lem.groups if g.cause == "env:pump_power_factor"]
    assert np.ndim(grp.p_conditional) == 0  # 所有 fusion 相同時仍是單一值 / scalar when uniform
    lem2 = lattice_model(lat, model, np.linspace(0, 1e-6, lat.rounds))  # type: ignore[arg-type]
    p, d = lem2.edge_models()
    for em, n in ((p, lat.primal.n_edges), (d, lat.dual.n_edges)):
        (g,) = [g for g in em.correlated_groups if g.cause == "env:pump_power_factor"]
        assert g.edges.max() < n
        assert g.unit_conditional().shape == (g.unit_ids()[1],)


def test_spec_qec_009_long_fusions_use_the_longer_delay_joint() -> None:
    blk = hadamard_block(3)
    outs = [blk.net.outcomes[k] for k in blk.edge_outcome]
    is_long = np.array([o.long for o in outs])
    assert is_long.any()
    assert (~is_long).any()
    ok = np.diag([1.0, 0.0, 0.0])
    lost = np.zeros((3, 3))
    lost[ERASE, ERASE] = 1.0
    m = BlockErrorModel(ok, (0.0, 0.0), (), lost)
    erased, _ = _sample_outcomes(blk, m, 50, np.random.default_rng(0))
    fusion = np.array([o.kind == "fusion" for o in outs])
    assert erased[:, is_long & fusion].all()  # 長延遲的 fusion 用 joint_long / long fusions use it
    assert not erased[:, ~is_long].any()  # 其他照舊 / the others do not


def test_spec_qec_009_block_model_from_a_longer_buffer_loses_more() -> None:
    model = _drift_model(0.5)
    lat = build_fbqc_lattice(3, 3, "ring6")
    short = lattice_model(lat, model, 0.0)  # type: ignore[arg-type]
    long_ = lattice_model(lat, model, model.layer_period_s)  # type: ignore[attr-defined, arg-type]
    bm = block_error_model(short, long_)
    assert bm.joint_long is not None
    assert bm.joint_long[ERASE].sum() > bm.joint[ERASE].sum()

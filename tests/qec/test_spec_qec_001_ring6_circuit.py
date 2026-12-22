"""SPEC-QEC-001 / AC-11.5：6-ring 製備 + fusion 網路的電路層交叉驗證（spec §14.3）。

d = 2、3 的週期 6-ring fusion 網路以 T2 完整模擬（ring 製備 → Pauli → CZ → 光子遺失 → XX/ZZ fusion）；
邏輯錯誤率與 ``build_fbqc_lattice(d, d, "ring6")`` 上的 syndrome 圖模型在 3σ 內一致；完整 tableau
shot 與 frame 模擬在 d = 2、3 都在 3σ 內一致；無雜訊時每個 FCC 檢查節點的實際結果奇偶為定值（網路 → 圖的對應）。
The periodic 6-ring fusion network at d = 2, 3 is simulated explicitly with T2; its logical error rate
agrees with the syndrome-graph model on the ``ring6`` lattice within 3σ, full noisy tableau shots agree
with the frame simulation at d = 2 and 3, and in the noiseless network every FCC check parity of the raw outcomes is
deterministic (the network → graph mapping).
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.qec import UnionFindDecoder, decode_batch
from qcsope.qec.circuit import (
    ring6_frame_samples,
    ring6_network,
    ring6_syndrome_model,
    ring6_tableau_samples,
)

NOISE = ((0.0015, 0.0005, 0.002), 0.006, 0.0015)  # (p_x, p_y, p_z), p_loss（每光子）, p_meas


def _p_logical(net, samples) -> tuple[float, float]:  # type: ignore[no-untyped-def]
    ep, fp, ed, fd = samples
    dec = UnionFindDecoder()
    a, _ = decode_batch(dec, net.lattice.primal, fp, ep, cuts=[0, 1, 2])
    b, _ = decode_batch(dec, net.lattice.dual, fd, ed, cuts=[0, 1, 2])
    f = a.any(axis=1) | b.any(axis=1)
    p = float(f.mean())
    return p, float(np.sqrt(max(p * (1 - p), 1e-12) / len(f)))


@pytest.mark.parametrize(("d", "rounds"), [(2, 2), (3, 3), (2, 3)])
def test_spec_qec_001_network_geometry(d: int, rounds: int) -> None:
    """2 個 ring／晶胞、每個 fusion 2 個 qubit，且每個 fusion 恰為一條 primal 與一條 dual 邊。"""
    net = ring6_network(d, rounds)
    lat = net.lattice
    assert net.n_qubits == 12 * d * d * rounds
    assert net.fusions.shape == (lat.n_fusions, 2)
    assert sorted(net.fusions.ravel().tolist()) == list(range(net.n_qubits))
    ep = lat.primal.n_edges
    both = np.sort(np.stack([net.xx_edge, net.zz_edge], axis=1), axis=1)
    assert (both[:, 0] < ep).all()
    assert (both[:, 1] >= ep).all()
    assert (lat.dual_fusion[both[:, 1] - ep] == np.arange(lat.n_fusions)).all()


@pytest.mark.parametrize("d", [2, 3])
def test_spec_qec_001_noiseless_check_parities_are_deterministic(d: int) -> None:
    net = ring6_network(d)
    rng = np.random.default_rng(d)
    _, xp, _, xd = ring6_tableau_samples(net, (0, 0, 0), 0, 0, 4, rng, raw=True)
    assert xp.std(axis=0).mean() > 0.3  # 個別結果是隨機的 / single outcomes are random
    assert not net.lattice.primal.syndrome(xp).any()
    assert not net.lattice.dual.syndrome(xd).any()
    for s in (
        ring6_frame_samples(net, (0, 0, 0), 0, 0, 8, rng),
        ring6_tableau_samples(net, (0, 0, 0), 0, 0, 2, rng),
    ):
        assert not s[1].any()
        assert not s[3].any()


@pytest.mark.parametrize("d", [2, 3])
def test_spec_qec_001_circuit_vs_syndrome_model(d: int) -> None:
    net = ring6_network(d)
    rng = np.random.default_rng(10 + d)
    shots = 3000
    pc, sc = _p_logical(net, ring6_frame_samples(net, *NOISE, shots, rng))
    pm, sm = _p_logical(net, ring6_syndrome_model(net, *NOISE).sample(shots, rng))
    assert 0.02 < pc < 0.4  # 未飽和 / not saturated
    assert abs(pc - pm) < 3 * np.hypot(sc, sm), (pc, pm)


@pytest.mark.parametrize(
    ("d", "tableau_shots", "seed"),
    [(2, 300, 21), pytest.param(3, 400, 31, marks=pytest.mark.slow)],
)
def test_spec_qec_001_tableau_vs_frame(d: int, tableau_shots: int, seed: int) -> None:
    """完整含噪 tableau shot（每個 shot 隨機結果）與 frame 模擬的邏輯錯誤率一致；d = 3 約 60 s
    （每 shot 0.15 s），標為 slow / full noisy tableau shots agree with the frame simulation; d = 3
    takes about 60 s, so it is marked slow."""
    net = ring6_network(d)
    rng = np.random.default_rng(seed)
    pt, st = _p_logical(net, ring6_tableau_samples(net, *NOISE, tableau_shots, rng))
    pf, sf = _p_logical(net, ring6_frame_samples(net, *NOISE, 5000, rng))
    assert pt > 0.0  # 有雜訊效應 / noise is visible
    assert pf > 0.0
    assert abs(pt - pf) < 3 * np.hypot(st, sf), (pt, pf)

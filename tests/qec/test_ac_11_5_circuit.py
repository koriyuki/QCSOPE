"""AC-11.5：電路層交叉驗證（spec §14.3）/ circuit-level cross-check.

d = 2、3 的週期 RHG 叢集態以 T2 完整模擬（|+⟩ 製備 → Pauli → CZ → erasure → X 量測）；邏輯錯誤率
與 syndrome 圖模型（含 X → 4 鄰居翻轉的相關群組）在 3σ 內一致。tableau 的完整 shot 與 frame 模擬
也在 3σ 內一致。6-ring 網路本身見 ``test_spec_qec_001_ring6_circuit.py``。
The periodic RHG cluster at d = 2, 3 is simulated explicitly with T2; its logical error rate agrees
with the syndrome-graph model (including the X → four-neighbour flip groups) within 3σ, and full
tableau shots agree with the frame simulation. The 6-ring network itself: ``test_spec_qec_001_ring6_circuit.py``.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.qec import UnionFindDecoder, decode_batch
from qcsope.qec.circuit import rhg_cluster, rhg_frame_samples, rhg_syndrome_model, rhg_tableau_samples

NOISE = ((0.004, 0.001, 0.006), 0.03, 0.004)  # (p_x, p_y, p_z), p_erase, p_meas


def _p_logical(cl, samples) -> tuple[float, float]:  # type: ignore[no-untyped-def]
    ep, fp, ed, fd = samples
    dec = UnionFindDecoder()
    a, _ = decode_batch(dec, cl.lattice.primal, fp, ep, cuts=[0, 1, 2])
    b, _ = decode_batch(dec, cl.lattice.dual, fd, ed, cuts=[0, 1, 2])
    f = a.any(axis=1) | b.any(axis=1)
    p = float(f.mean())
    return p, float(np.sqrt(max(p * (1 - p), 1e-12) / len(f)))


def test_ac_11_5_noiseless_cluster_has_no_flips() -> None:
    cl = rhg_cluster(2)
    rng = np.random.default_rng(0)
    for s in (
        rhg_frame_samples(cl, (0, 0, 0), 0, 0, 8, rng),
        rhg_tableau_samples(cl, (0, 0, 0), 0, 0, 3, rng),
    ):
        assert not s[1].any()
        assert not s[3].any()


@pytest.mark.parametrize("d", [2, 3])
def test_ac_11_5_circuit_vs_syndrome_model(d: int) -> None:
    cl = rhg_cluster(d)
    assert cl.n_qubits == 6 * d**3
    rng = np.random.default_rng(10 + d)
    shots = 3000
    pc, sc = _p_logical(cl, rhg_frame_samples(cl, *NOISE, shots, rng))
    pm, sm = _p_logical(cl, rhg_syndrome_model(cl, *NOISE).sample(shots, rng))
    assert 0.02 < pc < 0.5  # 未飽和 / not saturated
    assert abs(pc - pm) < 3 * np.hypot(sc, sm), (pc, pm)


def test_ac_11_5_tableau_vs_frame() -> None:
    """完整 tableau shot（每個 shot 隨機結果）與 frame 模擬的邏輯錯誤率一致 / full tableau shots."""
    cl = rhg_cluster(2)
    rng = np.random.default_rng(21)
    pt, st = _p_logical(cl, rhg_tableau_samples(cl, *NOISE, 300, rng))
    pf, sf = _p_logical(cl, rhg_frame_samples(cl, *NOISE, 3000, rng))
    assert abs(pt - pf) < 3 * np.hypot(st, sf), (pt, pf)

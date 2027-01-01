"""AC-11.2：解碼器測試（spec §14.4）/ decoder tests.

(1) 純 erasure 下 peeling 在 erasure 數 < d 時永不失敗；(2) UF 與 MWPM 在小錯誤率時邏輯錯誤率比值
0.5–2；(3) MWPM 的權重等於窮舉的最小值（對 Fusion Blossom 與舊版的比對在 tests/reference、tests/golden）；(4) 單一錯誤必被
修正。(1) peeling never fails with fewer than d erasures; (2) UF/MWPM ratio 0.5–2 at low error;
(3) MWPM's weight equals the exhaustive minimum (Fusion Blossom and the old decoder: tests/reference and
tests/golden); (4) every single error is corrected.
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from qcsope.qec import (
    LookupDecoder,
    MWPMDecoder,
    UnionFindDecoder,
    cubic_graph,
    decode_batch,
    planar_code_graph,
    ring6_graph,
)

GRAPHS = {
    "planar3": lambda: planar_code_graph(3),
    "planar5": lambda: planar_code_graph(5),
    "ring6_L3": lambda: ring6_graph(3),
    "ring6_L2": lambda: ring6_graph(2),
    "cubic_L4": lambda: cubic_graph(4),
}


@pytest.mark.parametrize("name", sorted(GRAPHS))
def test_ac_11_2_graph_distance(name: str) -> None:
    g = GRAPHS[name]()
    expected = {"planar3": 3, "planar5": 5, "ring6_L3": 3, "ring6_L2": 2, "cubic_L4": 4}[name]
    assert g.distance() == expected


def test_ac_11_2_1_peeling_never_fails_below_d() -> None:
    """平面碼 d = 3、5：所有（d=3 窮舉）或隨機的 < d 個 erasure 與其上所有翻轉型樣 / exhaustive for d=3."""
    dec = UnionFindDecoder()
    g = planar_code_graph(3)
    for k in (1, 2):
        for es in itertools.combinations(range(g.n_edges), k):
            for flips in itertools.product((0, 1), repeat=k):
                er = np.zeros((1, g.n_edges), dtype=bool)
                fl = np.zeros((1, g.n_edges), dtype=bool)
                er[0, list(es)] = True
                fl[0, [e for e, f in zip(es, flips, strict=True) if f]] = True
                lf, _ = decode_batch(dec, g, fl, er)
                assert not lf.any(), (es, flips)
    rng = np.random.default_rng(5)
    for g, d in ((planar_code_graph(5), 5), (ring6_graph(3), 3), (cubic_graph(4), 4)):
        for _ in range(400):
            k = int(rng.integers(1, d))
            es = rng.choice(g.n_edges, k, replace=False)
            er = np.zeros((1, g.n_edges), dtype=bool)
            er[0, es] = True
            fl = er & (rng.random(er.shape) < 0.5)
            lf, _ = decode_batch(dec, g, fl, er)
            assert not lf.any()


def test_ac_11_2_2_uf_vs_mwpm_low_error() -> None:
    rng = np.random.default_rng(9)
    for g, p_f, p_e, shots in ((planar_code_graph(5), 0.04, 0.0, 3000), (ring6_graph(4), 0.012, 0.03, 1500)):
        er = rng.random((shots, g.n_edges)) < p_e
        fl = np.where(er, rng.random(er.shape) < 0.5, rng.random(er.shape) < p_f)
        a, _ = decode_batch(UnionFindDecoder(), g, fl, er)
        b, _ = decode_batch(MWPMDecoder(), g, fl, er)
        pa, pb = a.any(axis=1).mean(), b.any(axis=1).mean()
        assert pb > 0
        assert pa > 0
        assert 0.5 <= pa / pb <= 2.0, (g.name, pa, pb)


def test_ac_11_2_3_mwpm_is_minimum_weight() -> None:
    """MWPM 修正的權重 = 窮舉查表的最小權重（平面碼 d = 3，含 erasure）/ equals the exhaustive minimum."""
    g = planar_code_graph(3)
    lookup, mwpm = LookupDecoder(), MWPMDecoder()
    rng = np.random.default_rng(2)
    for _ in range(300):
        er = rng.random(g.n_edges) < 0.15
        fl = np.where(er, rng.random(g.n_edges) < 0.5, rng.random(g.n_edges) < 0.15)
        syn = g.syndrome(fl[None])[0]
        a = lookup.decode(g, syn, er)
        b = mwpm.decode(g, syn, er)
        assert np.array_equal(g.syndrome(b[None])[0], syn)
        assert int((a & ~er).sum()) == int((b & ~er).sum())


@pytest.mark.parametrize("name", sorted(GRAPHS))
def test_ac_11_2_4_single_error_corrected(name: str) -> None:
    """d ≥ 3：每個單一翻轉；d ≥ 2：每個單一 erasure（d = 2 只能偵測翻轉）/ every single flip for
    d ≥ 3 and every single erasure for d ≥ 2 (d = 2 only detects flips)."""
    g = GRAPHS[name]()
    flips = np.eye(g.n_edges, dtype=bool)
    if g.distance() >= 3:
        decs = [UnionFindDecoder(), MWPMDecoder()] + ([LookupDecoder()] if g.n_edges <= 16 else [])
        for dec in decs:
            lf, _ = decode_batch(dec, g, flips)
            assert not lf.any(), dec.name
    for dec in (UnionFindDecoder(), MWPMDecoder()):
        lf, _ = decode_batch(dec, g, flips, flips.copy())
        assert not lf.any(), dec.name


def test_ac_11_2_lookup_d2() -> None:
    """d = 2 平面碼（5 條邊）：查表修正每個單一 erasure；每個修正都符合 syndrome；單一翻轉的修正權重
    為 1（d = 2 只能偵測）/ the d = 2 lookup corrects single erasures and returns weight-1 corrections."""
    g = planar_code_graph(2)
    assert g.n_edges == 5
    assert g.distance() == 2
    lk = LookupDecoder()
    for e in range(g.n_edges):
        f = np.zeros((1, g.n_edges), dtype=bool)
        f[0, e] = True
        assert not decode_batch(lk, g, f, f.copy())[0].any()
        c = lk.decode(g, g.syndrome(f)[0])
        assert c.sum() == 1
        assert np.array_equal(g.syndrome(c[None]), g.syndrome(f))


def test_ac_11_2_3_mwpm_prefers_the_erased_parallel_edge() -> None:
    """L = 2 的平行邊：修正使用被抹除的那一條，否則邏輯切面會算錯 / of two parallel edges the erased one is
    used; the other may cross a logical cut the first does not."""
    g = ring6_graph(2)
    pair = np.sort(g.edges, axis=1)
    twins = np.flatnonzero((pair == pair[0]).all(axis=1))
    assert twins.size > 1
    for e in twins:
        flip = np.zeros(g.n_edges, dtype=bool)
        flip[e] = True
        corr = MWPMDecoder().decode(g, g.syndrome(flip[None])[0], flip)
        assert np.flatnonzero(corr).tolist() == [e]
    w = np.ones(g.n_edges)
    w[twins[-1]] = 0.5
    flip = np.zeros(g.n_edges, dtype=bool)
    flip[twins[0]] = True
    corr = MWPMDecoder().decode(g, g.syndrome(flip[None])[0], None, w)
    assert np.flatnonzero(corr).tolist() == [twins[-1]]


def test_ac_11_2_3_mwpm_refuses_what_has_no_matching() -> None:
    g = cubic_graph(3)
    syn = np.zeros(g.n_nodes, dtype=bool)
    syn[4] = True
    with pytest.raises(ValueError, match="perfect"):
        MWPMDecoder().decode(g, syn)
    syn[5] = True
    with pytest.raises(ValueError, match="finite"):
        MWPMDecoder().decode(g, syn, None, np.full(g.n_edges, np.inf))


def test_ac_11_2_3_mwpm_rebuilds_for_changed_weights() -> None:
    """同一個陣列原地改值後，不得沿用舊的求解器 / weights changed in place must not reuse the old solver."""
    g = planar_code_graph(2)
    syn = np.ones(g.n_nodes, dtype=bool)
    w = np.ones(g.n_edges)
    dec = MWPMDecoder()
    first = dec.decode(g, syn, None, w)
    w[first] = 50.0
    second = dec.decode(g, syn, None, w)
    assert w[second].sum() < w[first].sum()

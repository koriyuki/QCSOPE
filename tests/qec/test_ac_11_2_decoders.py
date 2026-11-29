"""AC-11.2：解碼器測試（spec §14.4）/ decoder tests.

(1) 純 erasure 下 peeling 在 erasure 數 < d 時永不失敗；(2) UF 與 MWPM 在小錯誤率時邏輯錯誤率比值
0.5–2；(3) MWPM 與參考一致（自寫 blossom 對暴力 DP；networkx 若已安裝則一併比對）；(4) 單一錯誤必被
修正。(1) peeling never fails with fewer than d erasures; (2) UF/MWPM ratio 0.5–2 at low error;
(3) MWPM agrees with references; (4) every single error is corrected.
"""

from __future__ import annotations

import functools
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
from qcsope.qec.blossom import max_weight_matching, min_weight_perfect_matching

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


def _brute_mwpm(n: int, edges: list[tuple[int, int, float]]) -> float:
    w: dict[tuple[int, int], float] = {}
    for a, b, x in edges:
        k = (min(a, b), max(a, b))
        w[k] = min(w.get(k, np.inf), x)

    @functools.cache
    def f(mask: int) -> float:
        if mask == (1 << n) - 1:
            return 0.0
        i = next(k for k in range(n) if not mask >> k & 1)
        best = np.inf
        for j in range(i + 1, n):
            if not mask >> j & 1 and (i, j) in w:
                best = min(best, w[(i, j)] + f(mask | 1 << i | 1 << j))
        return best

    return f(0)


def test_ac_11_2_3_blossom_matches_reference() -> None:
    rng = np.random.default_rng(1)
    for _ in range(400):
        n = int(rng.integers(1, 6)) * 2
        edges = [
            (a, b, float(rng.integers(0, 20)))
            for a in range(n)
            for b in range(a + 1, n)
            if rng.random() < 0.7
        ]
        ref = _brute_mwpm(n, edges)
        if not np.isfinite(ref):
            with pytest.raises(ValueError, match="perfect"):
                min_weight_perfect_matching(n, edges)
            continue
        mate = min_weight_perfect_matching(n, edges)
        w = {(min(a, b), max(a, b)): x for a, b, x in edges}
        assert sum(w[(i, mate[i])] for i in range(n) if i < mate[i]) == pytest.approx(ref)
    nx = pytest.importorskip("networkx", reason="networkx 為選配參考 / optional reference")
    for _ in range(50):
        n = int(rng.integers(2, 12))
        edges = [
            (a, b, int(rng.integers(1, 30))) for a in range(n) for b in range(a + 1, n) if rng.random() < 0.5
        ]
        g = nx.Graph()
        g.add_weighted_edges_from(edges)
        ref = sum(g[a][b]["weight"] for a, b in nx.max_weight_matching(g))
        mate = max_weight_matching(edges, n=n)
        w = {(min(a, b), max(a, b)): x for a, b, x in edges}
        assert sum(w[(i, mate[i])] for i in range(n) if mate[i] > i) == ref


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

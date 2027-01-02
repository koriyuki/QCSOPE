"""參考交叉驗證：MWPM 解碼器（PyMatching）對 Fusion Blossom（spec §14.4；選配，缺套件時 skip）。

Reference cross-check of the MWPM decoder (PyMatching) against Fusion Blossom (spec §14.4; optional, skipped
when the package is absent). Fusion Blossom takes each shot's erased edges as an argument of its own. Matchings
of equal weight may use different edges, so weights are compared; they are integers and therefore exact.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.qec import MWPMDecoder, SyndromeGraph, cubic_graph, planar_code_graph, ring6_graph

fusion_blossom = pytest.importorskip("fusion_blossom")

GRAPHS = {
    "planar5": lambda: planar_code_graph(5),
    "ring6_L2": lambda: ring6_graph(2),
    "ring6_L4": lambda: ring6_graph(4),
    "cubic_L4": lambda: cubic_graph(4),
}


def _reference_weight(g: SyndromeGraph, syn: np.ndarray, er: np.ndarray, w: np.ndarray) -> int:
    """最小總權重；平行邊只留最輕的一條，因為求解器不區分它們 / the least total weight; of parallel edges, which
    the solver does not tell apart, only the lightest is kept."""
    cost = np.where(er, 0, w)
    lightest: dict[tuple[int, int], int] = {}
    for k in np.argsort(cost, kind="stable").tolist():
        u, v = sorted(g.edges[k].tolist())
        lightest.setdefault((u, v), k)
    kept = np.array(list(lightest.values()))
    # 求解器要求偶數權重 / the solver needs even weights
    edges = [(u, v, 2 * int(w[k])) for (u, v), k in lightest.items()]
    virtual = [g.n_nodes] if g.has_boundary else []
    solver = fusion_blossom.SolverSerial(fusion_blossom.SolverInitializer(g.n_vertices, edges, virtual))
    solver.solve(
        fusion_blossom.SyndromePattern(
            defect_vertices=np.flatnonzero(syn).tolist(), erasures=np.flatnonzero(er[kept]).tolist()
        )
    )
    used = kept[np.asarray(solver.subgraph(), dtype=np.int64)]
    assert np.array_equal(np.bincount(g.edges[used].ravel(), minlength=g.n_vertices)[: g.n_nodes] % 2, syn)
    return int(cost[used].sum())


@pytest.mark.parametrize("weighting", ["unit", "classes", "random"])
@pytest.mark.parametrize("name", sorted(GRAPHS))
def test_reference_mwpm_weight_matches_fusion_blossom(name: str, weighting: str) -> None:
    g = GRAPHS[name]()
    rng = np.random.default_rng(21)
    w = {
        "unit": np.ones(g.n_edges, dtype=np.int64),
        "classes": np.array([23, 51])[g.edge_type % 2],
        "random": rng.integers(1, 1000, g.n_edges),
    }[weighting]
    dec = MWPMDecoder()
    for _ in range(40):
        er = rng.random(g.n_edges) < 0.06
        fl = np.where(er, rng.random(g.n_edges) < 0.5, rng.random(g.n_edges) < 0.03)
        syn = g.syndrome(fl[None])[0]
        corr = dec.decode(g, syn, er, w.astype(float))
        assert np.array_equal(g.syndrome(corr[None])[0], syn)
        assert w[corr & ~er].sum() == _reference_weight(g, syn, er, w)

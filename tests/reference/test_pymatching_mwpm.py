"""參考交叉驗證：MWPM 解碼器（Fusion Blossom）對 PyMatching（spec §14.4；選配，缺套件時 skip）。

Reference cross-check of the MWPM decoder (Fusion Blossom) against PyMatching (spec §14.4; optional, skipped
when the package is absent). Matchings of equal weight may use different edges, so weights are compared.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.qec import MWPMDecoder, SyndromeGraph, cubic_graph, planar_code_graph, ring6_graph

pymatching = pytest.importorskip("pymatching")

GRAPHS = {
    "planar5": lambda: planar_code_graph(5),
    "ring6_L2": lambda: ring6_graph(2),
    "ring6_L4": lambda: ring6_graph(4),
    "cubic_L4": lambda: cubic_graph(4),
}


def _reference(g: SyndromeGraph, syn: np.ndarray, w: np.ndarray) -> np.ndarray:
    m = pymatching.Matching()
    lightest: dict[tuple[int, int], int] = {}  # 平行邊只留最輕的一條 / of parallel edges keep the lightest
    for k in np.argsort(w, kind="stable").tolist():
        a, b = sorted(g.edges[k].tolist())
        lightest.setdefault((a, b), k)
    for (a, b), k in lightest.items():
        m.add_edge(a, b, fault_ids=k, weight=float(w[k]))
    if g.has_boundary:
        m.set_boundary_nodes({g.n_nodes})
    full = np.zeros(g.n_vertices, dtype=bool)
    full[: g.n_nodes] = syn
    out = np.zeros(g.n_edges, dtype=bool)
    got = m.decode(full).astype(bool)
    out[: got.size] = got
    return out


@pytest.mark.parametrize("weighting", ["unit", "classes", "continuous"])
@pytest.mark.parametrize("name", sorted(GRAPHS))
def test_reference_mwpm_weight_matches_pymatching(name: str, weighting: str) -> None:
    g = GRAPHS[name]()
    rng = np.random.default_rng(21)
    w = {
        "unit": np.ones(g.n_edges),
        "classes": np.array([2.3, 5.1])[g.edge_type % 2],
        "continuous": rng.uniform(0.5, 12.0, g.n_edges),
    }[weighting]
    dec = MWPMDecoder()
    for _ in range(40):
        er = rng.random(g.n_edges) < 0.06
        fl = np.where(er, rng.random(g.n_edges) < 0.5, rng.random(g.n_edges) < 0.03)
        syn = g.syndrome(fl[None])[0]
        here = np.where(er, 0.0, w)
        a, b = dec.decode(g, syn, er, w), _reference(g, syn, here)
        assert np.array_equal(g.syndrome(a[None])[0], syn)
        assert np.array_equal(g.syndrome(b[None])[0], syn)
        assert here[a].sum() == pytest.approx(here[b].sum(), abs=1e-12)

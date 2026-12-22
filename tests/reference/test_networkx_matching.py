"""參考交叉驗證：自寫的 blossom 匹配（MWPM 解碼器）對 NetworkX（spec §11、§23.2；選配，缺套件時 skip）。

Reference cross-check: the in-house blossom matching behind the MWPM decoder against NetworkX
(spec §11, §23.2; optional, skipped when the package is absent). On random weighted graphs the
maximum-weight matching (with and without maximum cardinality) and the minimum-weight perfect
matching must reach the same total weight as NetworkX.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.qec.blossom import max_weight_matching, min_weight_perfect_matching

nx = pytest.importorskip("networkx")


def _graph(seed: int, complete: bool) -> tuple[int, list[tuple[int, int, float]]]:
    rng = np.random.default_rng(seed)
    n = 2 * int(rng.integers(2, 9))
    edges = [
        (i, j, float(rng.integers(1, 40)))
        for i in range(n)
        for j in range(i + 1, n)
        if complete or rng.random() < 0.45
    ]
    return n, edges


def _weight(mate: list[int], edges: list[tuple[int, int, float]]) -> float:
    w = {(min(i, j), max(i, j)): x for i, j, x in edges}
    return sum(w[(v, m)] for v, m in enumerate(mate) if m > v)


def _nx_weight(matching: set[tuple[int, int]], edges: list[tuple[int, int, float]]) -> float:
    w = {(min(i, j), max(i, j)): x for i, j, x in edges}
    return sum(w[(min(a, b), max(a, b))] for a, b in matching)


@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("maxcardinality", [False, True])
def test_reference_max_weight_matching_matches_networkx(seed: int, maxcardinality: bool) -> None:
    n, edges = _graph(seed, complete=False)
    if not edges:
        pytest.skip("empty graph")
    g = nx.Graph()
    g.add_nodes_from(range(n))
    g.add_weighted_edges_from(edges)
    ref = nx.max_weight_matching(g, maxcardinality=maxcardinality)
    mate = max_weight_matching(edges, maxcardinality=maxcardinality, n=n)
    assert all(mate[mate[v]] == v for v in range(n) if mate[v] >= 0)
    assert _weight(mate, edges) == pytest.approx(_nx_weight(ref, edges))
    if maxcardinality:
        assert sum(m >= 0 for m in mate) == 2 * len(ref)


@pytest.mark.parametrize("seed", range(20))
def test_reference_min_weight_perfect_matching_matches_networkx(seed: int) -> None:
    n, edges = _graph(seed, complete=True)
    g = nx.Graph()
    g.add_weighted_edges_from(edges)
    ref = nx.min_weight_matching(g)
    mate = min_weight_perfect_matching(n, edges)
    assert all(m >= 0 for m in mate)  # 完全圖、偶數頂點：完美匹配 / complete graph, even n: perfect
    assert len(ref) == n // 2
    assert _weight(mate, edges) == pytest.approx(_nx_weight(ref, edges))

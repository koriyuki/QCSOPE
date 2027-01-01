"""解碼器（spec §14.4）：union-find（erasure 優先 + peeling）、MWPM（Fusion Blossom）、查表。

Decoders (spec §14.4): union-find with erasure-first peeling, MWPM on Fusion Blossom, and an exact lookup
table for tiny codes.

* :class:`UnionFindDecoder` — Delfosse & Nickerson, Quantum 5, 595 (2021)：被抹除的邊一開始就是
  完整長成的邊；奇數 cluster 以半邊同步成長直到全部為偶（或碰到邊界），再以 peeling（Delfosse &
  Zémor, PRR 2, 033042 (2020)）在每個 cluster 的生成樹上由葉往根求修正。成長為「全部奇 cluster 同步
  成長」（未加權版本），記錄成長步數與 cluster 數供 FPGA 延遲模型使用（§14.6）。
  Erased edges start fully grown; odd clusters grow by half-edges in lockstep until every cluster is
  even (or touches the boundary); peeling on a spanning forest then yields the correction. Growth
  is the unweighted lockstep variant; growth steps and cluster counts feed the latency model.
* :class:`MWPMDecoder` — 最小權重完美匹配，由 Fusion Blossom（Wu & Zhong, arXiv 2305.08307）求解；每個
  shot 被抹除的邊以它的 erasure 參數傳入，權重為 0。Minimum-weight perfect matching solved by Fusion
  Blossom; each shot's erased edges go in through its erasure argument and have weight 0.
* :class:`LookupDecoder` — 窮舉所有修正（E ≤ 16），只用於 d = 2 的測試 / exhaustive table, d = 2 tests.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass

import fusion_blossom
import numpy as np
from numpy.typing import NDArray
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import breadth_first_order, connected_components

from qcsope.qec.graph import SyndromeGraph
from qcsope.qec.latency import DecoderLatencyModel, mwpm_work

__all__ = [
    "DecodeStats",
    "Decoder",
    "LookupDecoder",
    "MWPMDecoder",
    "UnionFindDecoder",
    "decode_batch",
    "union_find_growth",
]

#: 匹配求解器的權重是 32 位元整數：最長路徑的總權重不得超過此值 / the solver's weights are 32-bit integers:
#: the weight of the longest path stays below this
_MAX_PATH_WEIGHT = 2**29


@dataclass(frozen=True, slots=True)
class DecodeStats:
    """一次解碼的統計（FPGA 延遲模型的輸入）/ per-decode statistics (inputs to the latency model).

    Attributes:
        growth_steps: UF 成長步數 / UF growth rounds.
        clusters: 含 defect 或 erasure 的 cluster 數（MWPM：defect 數）/ non-trivial clusters
            (MWPM: number of defects).
        defects: defect 數 / number of defects.
        work: MWPM 的循序運算量（:func:`~qcsope.qec.latency.mwpm_work`），UF 為 0 / MWPM serial work.
    """

    growth_steps: int
    clusters: int
    defects: int
    work: int = 0


class Decoder(ABC):
    """解碼器介面 / decoder interface."""

    name = "decoder"

    def __init__(self) -> None:
        self.last_stats = DecodeStats(0, 0, 0)

    @abstractmethod
    def decode(
        self,
        graph: SyndromeGraph,
        syndrome: NDArray[np.bool_],
        erased: NDArray[np.bool_] | None = None,
        weights: NDArray[np.float64] | None = None,
    ) -> NDArray[np.bool_]:
        """回傳修正 bool[E]，其 syndrome 等於輸入 / return a correction bool[E] with the given syndrome.

        Args:
            syndrome: bool[n_nodes]（邊界節點不含在內）/ syndrome without the boundary node.
            erased: bool[E] 已知被抹除的邊 / heralded erased edges.
            weights: float[E] 非抹除邊的權重（例如 log((1−p)/p)）；預設均為 1 / weights of
                non-erased edges; 1 by default. UF 忽略 / ignored by UF.
        """

    def hardware_latency_model(self) -> DecoderLatencyModel:
        """預設 FPGA 延遲模型（§14.6），演算法與此解碼器一致 / default hardware latency model for
        this decoder's algorithm."""
        return DecoderLatencyModel(algorithm=self.algorithm)

    #: 延遲模型使用的演算法名 / algorithm name used by the latency model
    algorithm = "union_find"


def _vertex_syndrome(graph: SyndromeGraph, syndrome: NDArray[np.bool_]) -> NDArray[np.bool_]:
    s = np.zeros(graph.n_vertices, dtype=bool)
    s[: graph.n_nodes] = np.asarray(syndrome, dtype=bool)
    return s


def _components(nv: int, edges: NDArray[np.int64]) -> NDArray[np.int64]:
    if edges.shape[0] == 0:
        return np.arange(nv, dtype=np.int64)
    m = coo_matrix((np.ones(edges.shape[0]), (edges[:, 0], edges[:, 1])), shape=(nv, nv)).tocsr()
    _, lab = connected_components(m, directed=False)
    return np.asarray(lab, dtype=np.int64)


def _uf_grow(
    graph: SyndromeGraph,
    d: NDArray[np.bool_],
    er: NDArray[np.bool_],
    frames: list[tuple[NDArray[np.bool_], NDArray[np.bool_]]] | None = None,
) -> tuple[int, NDArray[np.int64], NDArray[np.bool_]]:
    """union-find 的叢集成長（每輪奇數叢集向外長半條邊）；``frames`` 給定時記錄每輪的 (全邊, 半邊) /
    union-find cluster growth (odd clusters grow by half an edge per round); with ``frames`` each
    round's (full edges, half edges) is recorded."""
    nv = graph.n_vertices
    support = np.where(er, 2, 0).astype(np.int8)
    full = er.copy()
    a, b = graph.edges[:, 0], graph.edges[:, 1]
    steps = 0
    lab = _components(nv, graph.edges[full])
    if frames is not None:
        frames.append((full.copy(), support == 1))
    while True:
        par = np.bincount(lab, weights=d.astype(np.float64), minlength=nv).astype(np.int64) % 2
        if graph.has_boundary:
            par[lab[graph.n_nodes]] = 0
        odd = par[lab].astype(bool)
        if not odd.any():
            break
        grow = (odd[a].astype(np.int8) + odd[b].astype(np.int8)) * (~full)
        support = np.minimum(support + grow, 2).astype(np.int8)
        full = support >= 2
        lab = _components(nv, graph.edges[full])
        steps += 1
        if frames is not None:
            frames.append((full.copy(), support == 1))
        if steps > 4 * nv:  # 不應發生 / cannot happen on a connected graph
            raise RuntimeError("union-find growth did not terminate")
    return steps, lab, full


def union_find_growth(
    graph: SyndromeGraph, syndrome: NDArray[np.bool_], erased: NDArray[np.bool_] | None = None
) -> list[dict[str, list[int]]]:
    """union-find 解碼的叢集成長逐輪快照（儀表板 QEC 頁的成長動畫，spec §20.2）：第 0 幀為 erasure，
    之後每輪一幀；``full`` 為已長滿的邊、``half`` 為長了一半的邊。與 :class:`UnionFindDecoder` 用同一個
    成長迴圈，所以幀數 − 1 = ``growth_steps``。
    Round-by-round snapshots of union-find cluster growth (the QEC page's growth animation, §20.2):
    frame 0 holds the erasures, then one frame per round; ``full`` are fully grown edges, ``half``
    half-grown ones. The same growth loop as :class:`UnionFindDecoder`, so frames − 1 =
    ``growth_steps``."""
    d = _vertex_syndrome(graph, syndrome)
    er = np.zeros(graph.n_edges, dtype=bool) if erased is None else np.asarray(erased, dtype=bool)
    frames: list[tuple[NDArray[np.bool_], NDArray[np.bool_]]] = []
    _uf_grow(graph, d, er, frames)
    return [{"full": np.flatnonzero(f).tolist(), "half": np.flatnonzero(h).tolist()} for f, h in frames]


def _peel(graph: SyndromeGraph, full: NDArray[np.bool_], d: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """Peeling：在滿邊子圖的每個連通分量上建 BFS 生成樹（根 = 邊界頂點，否則編號最小的頂點；鄰邊依邊編號），
    由葉往根，頂點有缺陷就翻轉往父節點的邊並把缺陷移到父節點。沒有缺陷的分量不需修正，直接略過。
    Peeling: a BFS tree on each component of the full subgraph (rooted at the boundary vertex, else at the
    lowest vertex; neighbours by edge index), leaves first: a defect flips the edge to its parent and moves
    there. Components without a defect need no correction and are skipped."""
    corr = np.zeros(graph.n_edges, dtype=bool)
    adj: dict[int, list[tuple[int, int]]] = {}
    on = np.flatnonzero(full)
    for k, (u, v) in zip(on.tolist(), graph.edges[on].tolist(), strict=True):
        adj.setdefault(u, []).append((k, v))
        adj.setdefault(v, []).append((k, u))
    defects = set(np.flatnonzero(d).tolist())
    roots = sorted(adj)
    if graph.has_boundary and graph.n_nodes in adj:
        roots.insert(0, graph.n_nodes)
    seen: set[int] = set()
    for root in roots:
        if not defects:
            break
        if root in seen:
            continue
        seen.add(root)
        order: list[tuple[int, int, int]] = []  # (頂點 vertex, 往父節點的邊 edge, 父節點 parent)
        queue = deque([root])
        while queue:
            u = queue.popleft()
            for k, v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    order.append((v, k, u))
                    queue.append(v)
        for v, k, parent in reversed(order):
            if v in defects:
                corr[k] = True
                defects.remove(v)
                defects ^= {parent}
        if graph.has_boundary:
            defects.discard(graph.n_nodes)
    return corr


class UnionFindDecoder(Decoder):
    """Union-find 解碼器（erasure 優先 + peeling）/ union-find decoder with erasure-first peeling."""

    name = "union_find"

    def decode(
        self,
        graph: SyndromeGraph,
        syndrome: NDArray[np.bool_],
        erased: NDArray[np.bool_] | None = None,
        weights: NDArray[np.float64] | None = None,
    ) -> NDArray[np.bool_]:
        del weights
        nv = graph.n_vertices
        d = _vertex_syndrome(graph, syndrome)
        n_def = int(d.sum())
        er = np.zeros(graph.n_edges, dtype=bool) if erased is None else np.asarray(erased, dtype=bool)
        a, b = graph.edges[:, 0], graph.edges[:, 1]
        steps, lab, full = _uf_grow(graph, d, er)
        touched = np.zeros(nv, dtype=bool)
        touched[a[full]] = True
        touched[b[full]] = True
        touched |= d
        clusters = int(np.unique(lab[touched]).size)
        self.last_stats = DecodeStats(steps, clusters, n_def)
        return _peel(graph, full, d)


@dataclass(frozen=True, slots=True, eq=False)
class _MatchingProblem:
    """一個圖與一組權重的匹配問題 / the matching problem of one graph with one set of weights.

    求解器不區分平行邊，所以每對頂點只給它一條邊，解出後再換回原圖的邊（有抹除的優先，其次權重最小）。
    The solver does not tell parallel edges apart, so it gets one edge per vertex pair; the answer is mapped
    back to the graph's edges (an erased one first, else the lightest).

    Attributes:
        graph: 原圖 / the graph.
        weights: float64[E] 建立時的權重（None = 全為 1）/ the weights it was built with (None = all 1).
        solver: Fusion Blossom 求解器 / the solver.
        pair_of: int64[E] 每條邊所屬的頂點對，自環為 −1 / vertex pair per edge, −1 for self-loops.
        lightest: int64[P] 每對頂點權重最小的邊 / the lightest edge of each pair.
        component: int64[n_vertices] 連通分量 / connected component per vertex.
    """

    graph: SyndromeGraph
    weights: NDArray[np.float64] | None
    solver: fusion_blossom.SolverSerial
    pair_of: NDArray[np.int64]
    lightest: NDArray[np.int64]
    component: NDArray[np.int64]


def _matching_problem(graph: SyndromeGraph, weights: NDArray[np.float64] | None) -> _MatchingProblem:
    nv, e = graph.n_vertices, graph.edges
    w = np.ones(graph.n_edges) if weights is None else np.maximum(np.asarray(weights, dtype=float), 0.0)
    if w.shape != (graph.n_edges,) or not np.all(np.isfinite(w)):
        raise ValueError("weights 須為每條邊一個有限值 / weights must hold one finite value per edge")
    order = np.argsort(w, kind="stable")
    order = order[e[order, 0] != e[order, 1]]
    key = np.minimum(e[order, 0], e[order, 1]) * nv + np.maximum(e[order, 0], e[order, 1])
    _, first, inverse = np.unique(key, return_index=True, return_inverse=True)
    lightest = order[first]
    pair_of = np.full(graph.n_edges, -1, dtype=np.int64)
    pair_of[order] = inverse
    component = _components(nv, e)
    # 直徑 ≤ 2 × 每個分量中某頂點的離心率 / the diameter is at most twice the eccentricity of any vertex
    hops = 2 * max(1, _eccentricity(nv, e, component))
    top = float(np.max(w, initial=0.0))
    scale = _MAX_PATH_WEIGHT / (2 * hops * top) if top > 0.0 else 0.0
    # 求解器要求偶數權重 / the solver needs even weights
    even = 2 * np.rint(w[lightest] * scale).astype(np.int64)
    edges = [(u, v, x) for (u, v), x in zip(e[lightest].tolist(), even.tolist(), strict=True)]
    virtual = [graph.n_nodes] if graph.has_boundary else []
    solver = fusion_blossom.SolverSerial(fusion_blossom.SolverInitializer(nv, edges, virtual))
    kept = None if weights is None else np.array(weights, dtype=np.float64)
    return _MatchingProblem(graph, kept, solver, pair_of, lightest, component)


def _eccentricity(nv: int, edges: NDArray[np.int64], component: NDArray[np.int64]) -> int:
    """每個連通分量取一個頂點，其最大 BFS 深度 / the largest BFS depth from one vertex per component."""
    m = coo_matrix((np.ones(edges.shape[0]), (edges[:, 0], edges[:, 1])), shape=(nv, nv)).tocsr()
    depth = np.zeros(nv, dtype=np.int64)
    for start in np.unique(component, return_index=True)[1]:
        nodes, parent = breadth_first_order(m, int(start), directed=False)
        for v in nodes[1:]:
            depth[v] = depth[parent[v]] + 1
    return int(np.max(depth, initial=0))


class MWPMDecoder(Decoder):
    """最小權重完美匹配解碼器 / minimum-weight perfect-matching decoder.

    權重以 32 位元整數求解，相對解析度約 2⁻²⁸ × 圖的直徑；總權重差在此以內的匹配視為等價，任一組都可能被
    選中。Weights are solved as 32-bit integers with a relative resolution of about 2⁻²⁸ times the graph's
    diameter; matchings whose total weights differ by less count as equal and either may be returned.
    """

    name = "mwpm"
    algorithm = "mwpm"
    #: 保留的匹配問題數：記憶實驗輪流解 primal 與 dual / problems kept: primal and dual take turns
    max_problems = 4

    def __init__(self) -> None:
        super().__init__()
        self._problems: list[_MatchingProblem] = []

    def _problem(self, graph: SyndromeGraph, weights: NDArray[np.float64] | None) -> _MatchingProblem:
        for p in self._problems:
            if p.graph is graph and (
                p.weights is None
                if weights is None
                else p.weights is not None and np.array_equal(p.weights, weights)
            ):
                return p
        new = _matching_problem(graph, weights)
        self._problems = [new, *self._problems[: self.max_problems - 1]]
        return new

    def decode(
        self,
        graph: SyndromeGraph,
        syndrome: NDArray[np.bool_],
        erased: NDArray[np.bool_] | None = None,
        weights: NDArray[np.float64] | None = None,
    ) -> NDArray[np.bool_]:
        """見 :meth:`Decoder.decode` / see :meth:`Decoder.decode`.

        Raises:
            ValueError: 某個不含邊界的連通分量有奇數個 defect，沒有修正存在 / a component without a
                boundary holds an odd number of defects, so no correction exists.
        """
        corr = np.zeros(graph.n_edges, dtype=bool)
        defects = np.flatnonzero(np.asarray(syndrome, dtype=bool))
        k = int(defects.size)
        self.last_stats = DecodeStats(0, k, k, mwpm_work(k, graph.n_vertices, graph.n_edges))
        if k == 0:
            return corr
        p = self._problem(graph, weights)
        odd = np.bincount(p.component[defects], minlength=graph.n_vertices) % 2
        if graph.has_boundary:
            odd[p.component[graph.n_nodes]] = 0
        if odd.any():
            raise ValueError("圖沒有完美匹配 / the graph has no perfect matching for this syndrome")
        er = np.zeros(0, dtype=np.int64) if erased is None else np.flatnonzero(np.asarray(erased, dtype=bool))
        er = er[p.pair_of[er] >= 0]
        pairs, at = np.unique(p.pair_of[er], return_index=True)
        p.solver.clear()
        p.solver.solve(
            fusion_blossom.SyndromePattern(defect_vertices=defects.tolist(), erasures=pairs.tolist())
        )
        chosen = np.asarray(p.solver.subgraph(), dtype=np.int64)
        edge_of = p.lightest.copy()
        edge_of[pairs] = er[at]
        corr[edge_of[chosen]] = True
        return corr


class LookupDecoder(Decoder):
    """窮舉查表（E ≤ 16）：在與 syndrome 一致的修正中取非抹除邊最少者 / exhaustive table decoder.

    最少非抹除邊數 = 在 erasure 下的最可能修正（i.i.d. 翻轉，p < 1/2）/ the fewest non-erased edges is
    the most likely correction for i.i.d. flips with p < 1/2.
    """

    name = "lookup"
    algorithm = "lookup"
    max_edges = 16

    def __init__(self) -> None:
        super().__init__()
        # 快取保留圖的強參考：只用 id() 當鍵時，圖被回收後位址可能被新圖重用而拿到錯的表 / the cache
        # keeps a strong reference to the graph: with a bare id() key a collected graph's address could
        # be reused by a new graph and hit the wrong table
        self._tables: dict[int, tuple[SyndromeGraph, NDArray[np.bool_], NDArray[np.int64]]] = {}

    def _table(self, graph: SyndromeGraph) -> tuple[NDArray[np.bool_], NDArray[np.int64]]:
        key = id(graph)
        hit = self._tables.get(key)
        if hit is not None and hit[0] is graph:
            return hit[1], hit[2]
        e = graph.n_edges
        if e > self.max_edges:
            raise ValueError(f"LookupDecoder 只支援 E ≤ {self.max_edges} / only for tiny graphs (E = {e})")
        subsets = ((np.arange(2**e)[:, None] >> np.arange(e)) & 1).astype(bool)
        syn = graph.syndrome(subsets)
        code = (syn.astype(np.int64) << np.arange(graph.n_nodes)).sum(axis=1)
        self._tables[key] = (graph, subsets, code)
        return subsets, code

    def decode(
        self,
        graph: SyndromeGraph,
        syndrome: NDArray[np.bool_],
        erased: NDArray[np.bool_] | None = None,
        weights: NDArray[np.float64] | None = None,
    ) -> NDArray[np.bool_]:
        subsets, code = self._table(graph)
        s = int((np.asarray(syndrome, dtype=np.int64) << np.arange(graph.n_nodes)).sum())
        cand = subsets[code == s]
        er = np.zeros(graph.n_edges, dtype=bool) if erased is None else np.asarray(erased, dtype=bool)
        w = np.ones(graph.n_edges) if weights is None else np.asarray(weights, dtype=np.float64)
        cost = (cand & ~er) @ w + 1e-6 * cand.sum(axis=1)
        self.last_stats = DecodeStats(0, 0, int(np.asarray(syndrome).sum()))
        return np.asarray(cand[int(np.argmin(cost))], dtype=bool).copy()


def decode_batch(
    decoder: Decoder,
    graph: SyndromeGraph,
    flips: NDArray[np.bool_],
    erased: NDArray[np.bool_] | None = None,
    weights: NDArray[np.float64] | None = None,
    cuts: list[int] | None = None,
) -> tuple[NDArray[np.bool_], list[DecodeStats]]:
    """解碼多個 shot：回傳每個 shot、每個切面的邏輯翻轉 bool[S, K] 與統計 / decode many shots.

    ``flips`` 為實際錯誤（含被抹除邊上的隨機翻轉）/ the actual errors including the random flips on
    erased edges.
    """
    f = np.asarray(flips, dtype=bool)
    syn = graph.syndrome(f)
    out = np.zeros((f.shape[0], len(cuts) if cuts is not None else graph.logical_cuts.shape[0]), dtype=bool)
    stats: list[DecodeStats] = []
    for s in range(f.shape[0]):
        er = None if erased is None else erased[s]
        if not syn[s].any():
            corr = np.zeros(graph.n_edges, dtype=bool)
            stats.append(DecodeStats(0, 0, 0))
        else:
            corr = decoder.decode(graph, syn[s], er, weights)
            stats.append(decoder.last_stats)
        out[s] = graph.logical_flips(f[s] ^ corr, cuts)
    return out, stats

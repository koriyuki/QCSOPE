"""解碼器（spec §14.4）：union-find（erasure 優先 + peeling）、MWPM（自寫 blossom）、查表。

Decoders (spec §14.4): union-find with erasure-first peeling, MWPM on our own blossom, and an exact
lookup table for tiny codes.

* :class:`UnionFindDecoder` — Delfosse & Nickerson, Quantum 5, 595 (2021)：被抹除的邊一開始就是
  完整長成的邊；奇數 cluster 以半邊同步成長直到全部為偶（或碰到邊界），再以 peeling（Delfosse &
  Zémor, PRR 2, 033042 (2020)）在每個 cluster 的生成樹上由葉往根求修正。成長為「全部奇 cluster 同步
  成長」（未加權版本），記錄成長步數與 cluster 數供 FPGA 延遲模型使用（§14.6）。
  Erased edges start fully grown; odd clusters grow by half-edges in lockstep until every cluster is
  even (or touches the boundary); peeling on a spanning forest then yields the correction. Growth
  is the unweighted lockstep variant; growth steps and cluster counts feed the latency model.
* :class:`MWPMDecoder` — 以 Dijkstra 求 defect 間（及到邊界）的最短距離，邊界以每個 defect 一個
  複本表示，再以 :mod:`qcsope.qec.blossom` 求最小權重完美匹配。被抹除的邊權重為 0（數值上取 1e-9）。
  Dijkstra distances between defects (and to the boundary), one boundary copy per defect, then our
  own minimum-weight perfect matching; erased edges have weight 0 (1e-9 numerically).
* :class:`LookupDecoder` — 窮舉所有修正（E ≤ 16），只用於 d = 2 的測試 / exhaustive table, d = 2 tests.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra

from qcsope.kernels import kernel
from qcsope.qec.blossom import min_weight_perfect_matching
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

_EPS_W = 1e-9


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
        # 上面的迴圈只計算延遲模型用的統計（成長步數、叢集數）；修正本身由 uf_decode kernel 從原始
        # erasure 成長並 peeling（spec §8.6；C++ 或 NumPy 參考實作）/ the loop above only counts the
        # statistics of the latency model; the correction itself comes from the uf_decode kernel, which
        # grows from the raw erasures and peels (spec §8.6; C++ or the NumPy reference)
        self.last_stats = DecodeStats(steps, clusters, n_def)
        bnd = np.zeros(nv, dtype=bool)
        if graph.has_boundary:
            bnd[graph.n_nodes] = True
        return np.asarray(
            kernel("uf_decode")(np.asarray(graph.edges, dtype=np.int64), er, d, bnd), dtype=bool
        )


class MWPMDecoder(Decoder):
    """最小權重完美匹配解碼器 / minimum-weight perfect-matching decoder."""

    name = "mwpm"
    algorithm = "mwpm"

    def _matrices(
        self, graph: SyndromeGraph, w: NDArray[np.float64]
    ) -> tuple[csr_matrix, dict[tuple[int, int], int]]:
        nv = graph.n_vertices
        e = graph.edges
        order = np.argsort(w, kind="stable")
        pair = np.minimum(e[:, 0], e[:, 1]) * nv + np.maximum(e[:, 0], e[:, 1])
        _, first = np.unique(pair[order], return_index=True)
        sel = order[first]
        sel = sel[e[sel, 0] != e[sel, 1]]
        m = csr_matrix((w[sel], (e[sel, 0], e[sel, 1])), shape=(nv, nv))
        ids = {}
        for k in sel:
            u, v = int(e[k, 0]), int(e[k, 1])
            ids[(u, v)] = int(k)
            ids[(v, u)] = int(k)
        return m, ids

    def decode(
        self,
        graph: SyndromeGraph,
        syndrome: NDArray[np.bool_],
        erased: NDArray[np.bool_] | None = None,
        weights: NDArray[np.float64] | None = None,
    ) -> NDArray[np.bool_]:
        corr = np.zeros(graph.n_edges, dtype=bool)
        defects = np.flatnonzero(np.asarray(syndrome, dtype=bool))
        k = int(defects.size)
        self.last_stats = DecodeStats(0, k, k, mwpm_work(k, graph.n_vertices, graph.n_edges))
        if k == 0:
            return corr
        w = np.ones(graph.n_edges) if weights is None else np.asarray(weights, dtype=np.float64).copy()
        w = np.maximum(w, _EPS_W)
        if erased is not None:
            w[np.asarray(erased, dtype=bool)] = _EPS_W
        m, ids = self._matrices(graph, w)
        dist, pred = dijkstra(m, directed=False, indices=defects, return_predecessors=True)
        medges: list[tuple[int, int, float]] = []
        bd = dist[:, graph.n_nodes] if graph.has_boundary else None
        for i in range(k):
            for j in range(i + 1, k):
                dij = float(dist[i, defects[j]])
                if not np.isfinite(dij):
                    continue
                if bd is not None and dij > float(bd[i]) + float(bd[j]):
                    continue  # 兩者都接邊界不會更差 / matching both to the boundary is no worse
                medges.append((i, j, dij))
        n_match = k
        if bd is not None:
            n_match = 2 * k
            for i in range(k):
                if np.isfinite(bd[i]):
                    medges.append((i, k + i, float(bd[i])))
                for j in range(i + 1, k):
                    medges.append((k + i, k + j, 0.0))
        mate = min_weight_perfect_matching(n_match, medges)
        for i in range(k):
            j = mate[i]
            if j < i and j < k:
                continue
            target = defects[j] if j < k else graph.n_nodes
            v = int(target)
            while v != int(defects[i]):
                p = int(pred[i, v])
                corr[ids[(p, v)]] ^= True
                v = p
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

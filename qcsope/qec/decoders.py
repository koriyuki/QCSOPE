"""解碼器（spec §14.4）：union-find（erasure 優先 + peeling）、MWPM（PyMatching）、查表。

Decoders (spec §14.4): union-find with erasure-first peeling, MWPM on PyMatching, and an exact lookup table for
tiny codes.

* :class:`UnionFindDecoder` — Delfosse & Nickerson, Quantum 5, 595 (2021)：被抹除的邊一開始就是
  完整長成的邊；奇數 cluster 以半邊同步成長直到全部為偶（或碰到邊界），再以 peeling（Delfosse &
  Zémor, PRR 2, 033042 (2020)）在每個 cluster 的生成樹上由葉往根求修正。成長為「全部奇 cluster 同步
  成長」（未加權版本），記錄成長步數與 cluster 數供 FPGA 延遲模型使用（§14.6）。
  Erased edges start fully grown; odd clusters grow by half-edges in lockstep until every cluster is
  even (or touches the boundary); peeling on a spanning forest then yields the correction. Growth
  is the unweighted lockstep variant; growth steps and cluster counts feed the latency model.
* :class:`MWPMDecoder` — 最小權重完美匹配，由 PyMatching（Higgott & Gidney, Quantum 9, 1600 (2025)）求解；每個
  shot 被抹除的邊權重為 0。一次解多個 shot 時，:mod:`~qcsope.qec.batch` 先解完不需要匹配的 shot。
  Minimum-weight perfect matching solved by PyMatching; each shot's erased edges have weight 0. For many shots
  at once :mod:`~qcsope.qec.batch` first solves the shots that need no matching.
* :class:`LookupDecoder` — 窮舉所有修正（E ≤ 16），只用於 d = 2 的測試 / exhaustive table, d = 2 tests.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import coo_matrix, csc_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components

from qcsope.engines.t2 import pack_bits, unpack_bits
from qcsope.qec.batch import ErasedClusters, count_bits, pair_clusters, shot_columns
from qcsope.qec.graph import SyndromeGraph
from qcsope.qec.latency import DecoderLatencyModel, mwpm_work

if TYPE_CHECKING:
    import pymatching

__all__ = [
    "BatchStats",
    "DecodeStats",
    "Decoder",
    "LookupDecoder",
    "MWPMDecoder",
    "UnionFindDecoder",
    "decode_batch",
    "union_find_growth",
]

#: 一次配對或匹配的節點 × shot 數，限制工作記憶體 / nodes × shots paired or matched at once, which bounds the
#: working memory
_BATCH_NODES = 80_000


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


@dataclass(frozen=True, slots=True)
class BatchStats:
    """多個 shot 的 :class:`DecodeStats`，每個欄位為 int64[S] / the :class:`DecodeStats` of many shots, one
    int64[S] per field."""

    growth_steps: NDArray[np.int64]
    clusters: NDArray[np.int64]
    defects: NDArray[np.int64]
    work: NDArray[np.int64]

    def per_shot(self) -> list[DecodeStats]:
        columns = (self.growth_steps, self.clusters, self.defects, self.work)
        return [DecodeStats(*row) for row in zip(*(c.tolist() for c in columns), strict=True)]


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

    def decode_shots(
        self,
        graph: SyndromeGraph,
        syndromes: NDArray[np.uint64],
        erased: NDArray[np.uint64],
        shots: int,
        weights: NDArray[np.float64] | None = None,
        cuts: Sequence[int] | None = None,
    ) -> tuple[NDArray[np.bool_], BatchStats]:
        """解碼多個 shot / decode many shots.

        Args:
            syndromes: uint64[n_nodes, W]，位元切片（:func:`~qcsope.engines.t2.pack_bits`，最後一軸是 shot）/
                bit-sliced with the shots on the last axis, as :func:`~qcsope.engines.t2.pack_bits` does.
            erased: uint64[E, W]，同上 / likewise.
            shots: shot 數，W = ⌈shots / 64⌉ / number of shots.
            cuts: 要回傳的切面，預設為全部 / the cuts to return; all by default.
        Returns:
            (每個修正在每個切面的奇偶 bool[S, K], 統計)；與實際錯誤的奇偶 XOR 後即為邏輯翻轉 / the parity of every
            correction across every cut, and the statistics. XOR with the parity of the actual error gives the
            logical flips.
        """
        # 每個 shot 連續存放 / one contiguous row per shot
        syn, er = (unpack_bits(x, shots).T.copy() for x in (syndromes, erased))
        cut = _cuts(graph, cuts)
        parity = np.zeros((shots, len(cut)), dtype=bool)
        stats = np.zeros((4, shots), dtype=np.int64)
        for s in np.flatnonzero(syn.any(axis=1)).tolist():
            parity[s] = graph.logical_flips(self.decode(graph, syn[s], er[s], weights), cut)
            last = self.last_stats
            stats[:, s] = last.growth_steps, last.clusters, last.defects, last.work
        return parity, BatchStats(*stats)

    def hardware_latency_model(self) -> DecoderLatencyModel:
        """預設 FPGA 延遲模型（§14.6），演算法與此解碼器一致 / default hardware latency model for
        this decoder's algorithm."""
        return DecoderLatencyModel(algorithm=self.algorithm)

    #: 延遲模型使用的演算法名 / algorithm name used by the latency model
    algorithm = "union_find"


def _cuts(graph: SyndromeGraph, cuts: Sequence[int] | None) -> tuple[int, ...]:
    return tuple(range(graph.logical_cuts.shape[0]) if cuts is None else cuts)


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
    成長迴圈，所以幀數 − 1 = ``growth_steps``。只供動畫與教學，不是高速解碼核：大量 shot 用
    :meth:`MWPMDecoder.decode_shots`。
    Round-by-round snapshots of union-find cluster growth (the QEC page's growth animation, §20.2):
    frame 0 holds the erasures, then one frame per round; ``full`` are fully grown edges, ``half``
    half-grown ones. The same growth loop as :class:`UnionFindDecoder`, so frames − 1 =
    ``growth_steps``. For the animation and for teaching only, not a fast decoding kernel: many shots go
    to :meth:`MWPMDecoder.decode_shots`."""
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

    PyMatching 的圖是固定的，沒有逐 shot 的抹除參數，所以在每條邊 u–v（權重 w）中間放一個節點 x，兩段各重 w/2：
    PyMatching's graph is fixed and takes no erasures per shot, so a node x splits every edge u–v of weight w into
    two halves of weight w/2:

    * 沒被抹除：x 沒有 defect，兩段都用（w）或都不用（0），與原來的邊相同 / not erased: x has no defect; both halves
      are used (w) or neither (0), which is the original edge.
    * 被抹除：x 有 defect，並翻轉 u 的 syndrome。x 恰好接上一段：接 u–x 表示不用這條邊，接 x–v 表示使用；兩者都花
      w/2，所以使用它不多花權重 / erased: x has a defect and the syndrome of u is toggled. x uses exactly one half:
      u–x leaves the edge out, x–v uses it. Both cost w/2, so using the edge adds no weight.

    因此 x–v 這一段代表原邊；接到邊界的一段只有一端 / hence the half x–v stands for the edge; a half at the boundary
    has one end only.

    Attributes:
        graph: 原圖 / the graph.
        weights: float64[E] 建立時的權重（None = 全為 1）/ the weights it was built with (None = all 1).
        cuts: 要回傳奇偶的切面；None 表示回傳每條邊是否使用 / the cuts whose parity is returned; None returns
            whether each edge is used.
        matching: 節點為檢查節點與每條邊的 x / its nodes are the checks and the x of every edge.
        tails: int32[n_nodes, E] 每條邊的第一個端點 u / the first end u of every edge.
        clusters: 先解完不需要匹配的 shot；圖不是週期晶格時為 None / solves the shots that need no matching;
            None unless the graph is a periodic lattice.
        equal: 權重是否全部相同 / whether all weights are equal.
    """

    graph: SyndromeGraph
    weights: NDArray[np.float64] | None
    cuts: tuple[int, ...] | None
    matching: pymatching.Matching
    tails: csr_matrix
    clusters: ErasedClusters | None
    equal: bool

    def solve(self, syndromes: NDArray[np.bool_], erased: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """每個 shot 的最小權重匹配 / the minimum-weight matching of every shot.

        Args:
            syndromes: bool[n_nodes, S].
            erased: bool[E, S].
        Returns:
            bool[S, E]，給定 ``cuts`` 時為 bool[S, K] / bool[S, E], or bool[S, K] with ``cuts``.
        Raises:
            ValueError: 沒有修正存在 / no correction exists.
        """
        toggled = (self.tails @ erased & 1).astype(bool)
        try:
            used = self.matching.decode_batch(np.concatenate([syndromes ^ toggled, erased]).T)
        except ValueError as exc:
            if "perfect matching" not in str(exc):
                raise
            raise ValueError("圖沒有完美匹配 / the graph has no perfect matching for this syndrome") from exc
        return np.asarray(used, dtype=bool)


def _matching_problem(
    graph: SyndromeGraph, weights: NDArray[np.float64] | None, cuts: tuple[int, ...] | None
) -> _MatchingProblem:
    import pymatching  # 連帶載入 matplotlib，所以用到時才匯入 / loads matplotlib too, so only when needed

    n, n_edges = graph.n_nodes, graph.n_edges
    w = np.ones(n_edges) if weights is None else np.maximum(np.asarray(weights, dtype=float), 0.0)
    if w.shape != (n_edges,) or not np.all(np.isfinite(w)):
        raise ValueError("weights 須為每條邊一個有限值 / weights must hold one finite value per edge")
    # 第 2e 欄是 u–x、第 2e + 1 欄是 x–v / column 2e is u–x, column 2e + 1 is x–v
    half = np.arange(2 * n_edges)
    end = graph.edges.ravel()
    inner = end < n
    rows = np.concatenate([end[inner], n + half // 2])
    columns = np.concatenate([half[inner], half])
    checks = csc_matrix(
        (np.ones(rows.size, dtype=np.uint8), (rows, columns)), shape=(n + n_edges, 2 * n_edges)
    )
    fault, edge = np.nonzero(graph.logical_cuts[list(cuts)]) if cuts is not None else (half[:n_edges],) * 2
    faults = csc_matrix(
        (np.ones(edge.size, dtype=np.uint8), (fault, 2 * edge + 1)),
        shape=(n_edges if cuts is None else len(cuts), 2 * n_edges),
    )
    inner = graph.edges[:, 0] < n
    tails: csr_matrix = csr_matrix(
        (np.ones(np.count_nonzero(inner), dtype=np.int32), (graph.edges[inner, 0], np.flatnonzero(inner))),
        shape=(n, n_edges),
    )
    return _MatchingProblem(
        graph,
        None if weights is None else np.array(weights, dtype=np.float64),
        cuts,
        pymatching.Matching(checks, weights=np.repeat(w / 2, 2), faults_matrix=faults),
        tails,
        ErasedClusters(graph, cuts) if cuts is not None and ErasedClusters.supports(graph) else None,
        bool(np.ptp(w) <= 1e-9 * np.max(w)),
    )


class MWPMDecoder(Decoder):
    """最小權重完美匹配解碼器 / minimum-weight perfect-matching decoder.

    PyMatching 以整數權重求解，解析度為最大權重的 2⁻²⁴；總權重差在此以內的匹配視為等價，任一組都可能被選中。
    PyMatching solves with integer weights of resolution 2⁻²⁴ times the largest weight; matchings whose total
    weights differ by less count as equal and either may be returned.
    """

    name = "mwpm"
    algorithm = "mwpm"
    #: 保留的匹配問題數：記憶實驗輪流解 primal 與 dual / problems kept: primal and dual take turns
    max_problems = 4

    def __init__(self) -> None:
        super().__init__()
        self._problems: list[_MatchingProblem] = []

    def _problem(
        self, graph: SyndromeGraph, weights: NDArray[np.float64] | None, cuts: tuple[int, ...] | None = None
    ) -> _MatchingProblem:
        for p in self._problems:
            if (
                p.graph is graph
                and p.cuts == cuts
                and (
                    p.weights is None
                    if weights is None
                    else p.weights is not None and np.array_equal(p.weights, weights)
                )
            ):
                return p
        new = _matching_problem(graph, weights, cuts)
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
        syn = np.asarray(syndrome, dtype=bool)
        k = int(np.count_nonzero(syn))
        self.last_stats = DecodeStats(0, k, k, mwpm_work(k, graph.n_vertices, graph.n_edges))
        if k == 0:
            return np.zeros(graph.n_edges, dtype=bool)
        er = np.zeros(graph.n_edges, dtype=bool) if erased is None else np.asarray(erased, dtype=bool)
        used: NDArray[np.bool_] = self._problem(graph, weights).solve(syn[:, None], er[:, None])[0]
        return used

    def decode_shots(
        self,
        graph: SyndromeGraph,
        syndromes: NDArray[np.uint64],
        erased: NDArray[np.uint64],
        shots: int,
        weights: NDArray[np.float64] | None = None,
        cuts: Sequence[int] | None = None,
    ) -> tuple[NDArray[np.bool_], BatchStats]:
        """見 :meth:`Decoder.decode_shots` / see :meth:`Decoder.decode_shots`.

        週期晶格上，:class:`~qcsope.qec.batch.ErasedClusters` 先解完只靠抹除叢集就能修正的 shot，
        :func:`~qcsope.qec.batch.pair_clusters` 再解權重相同時能配成相鄰對的 shot，其餘交給匹配求解器；三者
        都是最小權重。
        On periodic lattices :class:`~qcsope.qec.batch.ErasedClusters` first solves the shots that the erased
        clusters alone can correct, then :func:`~qcsope.qec.batch.pair_clusters`, for equal weights, those
        whose odd clusters pair up with neighbours; the solver takes the rest. All three are of minimum weight.

        Raises:
            ValueError: 某個 shot 沒有修正存在 / no correction exists for some shot.
        """
        p = self._problem(graph, weights, _cuts(graph, cuts))
        assert p.cuts is not None
        bit = np.arange(len(p.cuts))
        if p.clusters is None:
            parity = np.zeros((shots, bit.size), dtype=bool)
            rest = np.flatnonzero(unpack_bits(syndromes, shots).any(axis=0))
        else:
            inside, rest = p.clusters.decode(syndromes, erased)
            parity, rest = unpack_bits(inside, shots).T.copy(), rest[rest < shots]
        size = max(64, _BATCH_NODES // graph.n_nodes)
        for lo in range(0, rest.size, size):
            at = rest[lo : lo + size]
            syn, er = shot_columns(syndromes, at), shot_columns(erased, at)
            if p.clusters is not None:
                crossed, syn, done = pair_clusters(graph, p.clusters.crossing, bit.size, syn, er, p.equal)
                parity[at] = crossed[:, None] >> bit & 1
                at, syn, er = at[~done], syn[:, ~done], er[:, ~done]
            if at.size:
                parity[at] ^= p.solve(syn, er)
        defects = count_bits(syndromes)[:shots]
        work = mwpm_work(defects, graph.n_vertices, graph.n_edges)
        return parity, BatchStats(np.zeros_like(defects), defects, defects, work)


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
    shots = f.shape[0]
    er = np.zeros_like(f) if erased is None else np.asarray(erased, dtype=bool)
    parity, stats = decoder.decode_shots(
        graph, pack_bits(graph.syndrome(f).T), pack_bits(er.T), shots, weights, cuts
    )
    return parity ^ graph.logical_flips(f, cuts), stats.per_shot()

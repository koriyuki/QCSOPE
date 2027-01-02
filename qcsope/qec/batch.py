"""一次處理一整批 shot 的最小權重匹配（spec §14.4、§23.6）：不需要求解器的 shot 在這裡精確解完。

Minimum-weight matching for a whole batch of shots (spec §14.4, §23.6): the shots that need no matching solver
are solved exactly here.

資料是位元切片：一列是一個節點或一條邊，每個 uint64 字放 64 個 shot（與 :func:`~qcsope.engines.t2.pack_bits`
相同），所以一個位元運算同時處理 64 個 shot。
Data are bit-sliced: one row per node or edge and 64 shots per uint64 word, as in
:func:`~qcsope.engines.t2.pack_bits`, so one bitwise operation handles 64 shots.

* :class:`ErasedClusters` — 被抹除的邊權重為 0。每個抹除叢集的 defect 數都是偶數時，叢集內的修正總權重為 0，
  一定是最小權重。Erased edges weigh 0, so when every erased cluster holds an even number of defects, a
  correction inside the clusters has weight 0 and is a minimum-weight one.
* :func:`pair_clusters` — 有奇數叢集的 shot。k 個奇數叢集至少需要 k/2 條未抹除的邊；權重都相同時，能把它們兩兩配成
  相鄰的對就達到這個下界。Shots with odd clusters: k of them need at least k/2 edges that are not erased, so with
  equal weights a pairing of adjacent odd clusters reaches that bound.

兩者都解不了的 shot 由 :class:`~qcsope.qec.decoders.MWPMDecoder` 交給匹配求解器。等權重的修正不只一組時，選中的
可能與求解器不同。What neither solves goes to the matching solver of
:class:`~qcsope.qec.decoders.MWPMDecoder`. Among corrections of equal weight the choice may differ from the
solver's.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t2 import unpack_bits
from qcsope.qec.graph import SyndromeGraph

__all__ = ["ErasedClusters", "count_bits", "pair_clusters", "shot_columns"]

#: 位元切片的陣列 / a bit-sliced array
Words = NDArray[np.uint64]

#: 每批的節點數 × 字數：工作陣列留在 CPU 快取內 / nodes × words per batch: the work arrays stay in the CPU cache
_BATCH_WORDS = 13_500
#: 剝除停止的條件：平均每個 shot 剩下的葉少於此數，其餘交給連通分量 / peeling stops below this many leaves per
#: shot; the connected components take the rest
_FEW_LEAVES = 5
#: 嘗試配對的奇數叢集數上限；更多時幾乎都有三個以上孤立 / most odd clusters a pairing is tried for; with more, three
#: or more are nearly always isolated
_MAX_PAIRED = 100


def shot_columns(words: Words, shots: NDArray[np.int64]) -> NDArray[np.bool_]:
    """取出指定 shot 的位元 bool[rows, len(shots)] / the bits of the given shots."""
    return ((words[:, shots >> 6] >> (shots & 63).astype(np.uint64)) & np.uint64(1)).astype(bool)


def count_bits(words: Words) -> NDArray[np.int64]:
    """每個 shot 為 1 的列數 int64[64 W] / the rows set to 1 in every shot."""
    total = np.zeros(64 * words.shape[1], dtype=np.int64)
    for k in range(0, words.shape[0], 255):  # 255 個位元的和放得進 uint8 / the sum of 255 bits fits a uint8
        total += unpack_bits(words[k : k + 255], total.size).view(np.uint8).sum(axis=0, dtype=np.uint8)
    return total


def _where(mask: NDArray[np.bool_]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """每個 True 的 (列, 行) / row and column of every True; faster than :func:`numpy.nonzero`."""
    row, column = np.divmod(np.flatnonzero(mask), mask.shape[1])
    return row, column


def _set_bits(words: Words) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """所有為 1 的位元的 (列, shot)，不排序 / row and shot of every set bit, in no particular order."""
    at = np.flatnonzero(words)
    left = words.reshape(-1)[at]
    row, column = np.divmod(at, words.shape[1])
    rows, shots = [], []
    while row.size:
        rest = left & (left - np.uint64(1))  # 去掉最低的 1 / without the lowest set bit
        rows.append(row)
        shots.append(64 * column + np.bitwise_count((left ^ rest) - np.uint64(1)))
        more = rest != 0
        row, column, left = row[more], column[more], rest[more]
    none = np.zeros(0, dtype=np.int64)
    return np.concatenate([none, *rows]), np.concatenate([none, *shots])


def _clusters(
    n: int, u: NDArray[np.int64], v: NDArray[np.int64], crossing: NDArray[np.int64], n_cuts: int
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """抹除的邊 u–v 形成的叢集：每個節點的 (叢集中編號最小的節點, 沿抹除的邊走到它跨過哪些切面)，後者為位元遮罩。
    Clusters of the erased edges u–v: each node's (lowest node of its cluster, the cuts crossed by an erased path
    to that node), the latter as a bit mask.

    標籤 = 根 · 2^K + 遮罩。每一輪把每個根掛到相鄰的較小的根，再把所有節點接到新的根；兩端已是同一個根的邊不再需要。叢集
    含非平凡環時有多種走法，權重都是 0，任一種都可以。
    A label is root · 2^K + mask. Every round hangs each root on a smaller neighbouring root, then moves all nodes to
    their new root; an edge whose ends share a root is done with. In a cluster with a nontrivial cycle there are
    several ways to go, all of weight 0, and any will do."""
    mask = (1 << n_cuts) - 1
    roots = np.arange(n, dtype=np.int64) << n_cuts
    label = roots.copy()
    while u.size:
        np.minimum.at(label, np.maximum(u, v), np.minimum(u, v) << n_cuts | crossing)
        below = np.flatnonzero(label != roots)
        old = label[below]
        while not np.array_equal(new := label[old >> n_cuts] ^ (old & mask), old):
            label[below] = old = new
        at_u, at_v = label[u], label[v]
        u, v, crossing = at_u >> n_cuts, at_v >> n_cuts, crossing ^ ((at_u ^ at_v) & mask)
        apart = u != v
        u, v, crossing = u[apart], v[apart], crossing[apart]
    return label >> n_cuts, label & mask


class ErasedClusters:
    """週期晶格上的抹除叢集 / the erased clusters on a periodic lattice.

    步驟 / steps:

    1. 三條邊都被抹除的三角形拿掉一條：叢集仍然相連 / drop one edge of every fully erased triangle: the cluster
       stays connected.
    2. 剝除（Delfosse & Zémor, PRR 2, 033042 (2020)）：只剩一條抹除邊的節點若有 defect，就用那條邊把 defect 移到
       鄰居，然後拿掉這條邊 / peeling: a node with one erased edge left uses it iff it has a defect, which moves to
       the neighbour; then the edge goes.
    3. 剩下的環由連通分量處理 / connected components take the remaining cycles.

    Args:
        graph: :func:`~qcsope.qec.graph.periodic_graph` 的圖 / a graph of :func:`periodic_graph`.
        cuts: 要回傳奇偶的切面 / the cuts whose parity is returned.
    """

    def __init__(self, graph: SyndromeGraph, cuts: Sequence[int]) -> None:
        if not self.supports(graph):
            raise ValueError("只支援週期晶格 / only periodic lattices are supported")
        n = graph.n_nodes
        self.graph, self.cuts = graph, tuple(cuts)
        # 型別 t 的邊 t·n + v 由節點 v 到 succ[t, v]；pred 為反方向 / edge t·n + v of type t runs from node v to
        # succ[t, v]; pred is the way back
        self._succ = graph.edges[:, 1].reshape(-1, n).astype(np.intp)
        self._pred = np.argsort(self._succ, axis=1)
        cut = graph.logical_cuts[list(cuts)]
        self._seam = [[np.flatnonzero(t) for t in c.reshape(-1, n)] for c in cut]
        #: 每條邊跨過哪些切面（位元遮罩）/ the cuts each edge crosses, as a bit mask
        self.crossing = (cut.astype(np.int64) << np.arange(len(cut))[:, None]).sum(axis=0)
        self._triangles = self._find_triangles()

    @staticmethod
    def supports(graph: SyndromeGraph) -> bool:
        """每個型別的邊都由每個節點出發一次、到達每個節點一次 / every edge type leaves and enters each node once."""
        n = graph.n_nodes
        if graph.has_boundary or n == 0 or graph.n_edges % n:
            return False
        tail, head = graph.edges.reshape(-1, n, 2).transpose(2, 0, 1)
        nodes = np.arange(n)
        return bool(np.all(tail == nodes) and np.all(np.sort(head, axis=1) == nodes))

    def _find_triangles(self) -> list[tuple[int, int, NDArray[np.intp], int, NDArray[np.intp]]]:
        """(t, a, 列, b, 列)：型別 t 的邊與型別 a、b 的兩條邊構成三角形；a、b < t，所以同時拿掉所有這樣的 t 邊時
        另外兩條都還在 / an edge of type t closes a triangle with one edge of type a and one of type b. As a, b < t,
        both stay while all those t edges are dropped at once."""
        nodes = np.arange(self.graph.n_nodes)
        # (型別, 該邊所在的列, 到達的節點)，往前與往後 / (type, row of the edge, node reached), both directions
        steps = [(t, nodes, s) for t, s in enumerate(self._succ)] + [
            (t, p, p) for t, p in enumerate(self._pred)
        ]
        return [
            (t, a, row_a, b, row_b[via])
            for t, end in enumerate(self._succ)
            for a, row_a, via in steps
            for b, row_b, to in steps
            if max(a, b) < t and np.array_equal(to[via], end)
        ]

    def decode(self, syndromes: Words, erased: Words) -> tuple[Words, NDArray[np.int64]]:
        """抹除叢集內的修正 / the correction inside the erased clusters.

        Args:
            syndromes: uint64[n_nodes, W].
            erased: uint64[E, W].
        Returns:
            (修正在每個切面的奇偶 uint64[K, W], 還有奇數叢集、需要匹配的 shot) / the correction's parity across
            each cut, and the shots that hold an odd cluster and need matching; their parity is not valid.
        """
        n, w = syndromes.shape
        step = max(1, _BATCH_WORDS // n)
        parity = np.zeros((len(self.cuts), w), dtype=np.uint64)
        odd = []
        for k in range(0, w, step):
            s = syndromes[:, k : k + step].copy()
            e = erased[:, k : k + step].reshape(-1, n, s.shape[1]).copy()
            p = parity[:, k : k + step]
            self._break_triangles(e)
            self._peel(s, e, p)
            odd.append(64 * k + self._close_cycles(s, e.reshape(-1, s.shape[1]), p))
        return parity, np.concatenate(odd)

    def _break_triangles(self, e: Words) -> None:
        a, b = np.empty_like(e[0]), np.empty_like(e[0])
        for t, type_a, row_a, type_b, row_b in self._triangles:
            np.take(e[type_a], row_a, axis=0, out=a, mode="clip")
            a &= np.take(e[type_b], row_b, axis=0, out=b, mode="clip")
            a &= e[t]
            e[t] ^= a

    def _peel(self, s: Words, e: Words, parity: Words) -> None:
        one, two, leaf, out, into, use, x = (np.empty_like(s) for _ in range(7))
        row_parity = np.empty_like(s[0])
        while True:
            # one：至少一條抹除邊；two：至少兩條 / one: at least one erased edge; two: at least two
            one[:], two[:] = 0, 0
            for t, pred in enumerate(self._pred):
                for row in (e[t], np.take(e[t], pred, axis=0, out=x, mode="clip")):
                    two |= one & row
                    one |= row
            np.bitwise_and(one, ~two, out=leaf)
            for t, (succ, pred) in enumerate(zip(self._succ, self._pred, strict=True)):
                # 起點是葉的邊，與只有終點是葉的邊 / edges whose tail is a leaf, and those where only the head is
                np.bitwise_and(e[t], leaf, out=out)
                np.take(leaf, succ, axis=0, out=into, mode="clip")
                into &= e[t] & ~out
                np.bitwise_and(into, np.take(s, succ, axis=0, out=x, mode="clip"), out=use)
                use |= out & s
                e[t] ^= out | into
                s ^= use
                s ^= np.take(use, pred, axis=0, out=x, mode="clip")
                for k, seam in enumerate(self._seam):
                    parity[k] ^= np.bitwise_xor.reduce(use[seam[t]], axis=0, out=row_parity)
            if np.bitwise_count(leaf).sum() < _FEW_LEAVES * 64 * s.shape[1]:
                return

    def _close_cycles(self, s: Words, e: Words, parity: Words) -> NDArray[np.int64]:
        n, w = s.shape
        edge, shot = _set_bits(e)
        defect, at = _set_bits(s)
        tail, head = self.graph.edges.T
        u, v, d = shot * n + tail[edge], shot * n + head[edge], at * n + defect
        # 只留下用到的節點 / keep only the nodes that occur
        used = np.zeros(64 * w * n, dtype=bool)
        used[u] = used[v] = used[d] = True
        nodes = np.flatnonzero(used)
        new = np.empty(used.size, dtype=np.int64)
        new[nodes] = np.arange(nodes.size)
        cluster, crossed = _clusters(nodes.size, new[u], new[v], self.crossing[edge], len(self.cuts))
        cluster, crossed = cluster[new[d]], crossed[new[d]]
        for k in range(len(self.cuts)):
            hits = np.bincount(at[crossed >> k & 1 == 1], minlength=64 * w)
            parity[k] ^= np.packbits(hits & 1, bitorder="little").view(np.uint64)
        return np.unique(at[np.bincount(cluster)[cluster] % 2 == 1])


def pair_clusters(
    graph: SyndromeGraph,
    crossing: NDArray[np.int64],
    n_cuts: int,
    syndromes: NDArray[np.bool_],
    erased: NDArray[np.bool_],
    equal: bool,
) -> tuple[NDArray[np.int64], NDArray[np.bool_], NDArray[np.bool_]]:
    """把每個抹除叢集的 defect 併成至多一個，權重都相同時再把奇數叢集兩兩配對 / merge the defects of every erased
    cluster into at most one and, for equal weights, pair the odd clusters.

    k 個奇數叢集中有 i 個沒有相鄰的奇數叢集（孤立）時，修正至少用 k/2 + ⌈i/2⌉ 條未抹除的邊：路徑至少有 k/2 條，其中至少
    ⌈i/2⌉ 條以孤立叢集為端點，長度至少是 2。i = 0 時全部配成相鄰的對、i = 1 或 2 時只有一對相距 2，就達到這個下界，因此
    是最小權重。配對用貪婪法，配不完不代表沒有解，交給求解器。
    Of k odd clusters let i be isolated, without an adjacent odd cluster. A correction then uses at least
    k/2 + ⌈i/2⌉ edges that are not erased: it has at least k/2 paths, and at least ⌈i/2⌉ of them end at an isolated
    cluster and have length 2 or more. Adjacent pairs only (i = 0), or all but one pair at distance 2 (i = 1 or 2),
    reach this bound and are therefore of minimum weight. The pairing is greedy; a shot it cannot finish goes to the
    solver.

    Args:
        crossing: 每條邊跨過哪些切面（:attr:`ErasedClusters.crossing`）/ the cuts each edge crosses.
        n_cuts: 切面數 / the number of cuts.
        syndromes: bool[n_nodes, S].
        erased: bool[E, S].
        equal: 未抹除的邊權重是否都相同 / whether the edges that are not erased have equal weights.
    Returns:
        (修正跨過哪些切面 int64[S]（位元遮罩）, 剩下的 defect bool[n_nodes, S], 是否解完 bool[S])；沒解完的 shot 要再匹配
        剩下的 defect，兩個遮罩 XOR 才是結果 / the cuts the correction crosses, as a bit mask, the defects that are left
        and whether the shot is solved. In a shot that is not, the defects left still have to be matched; the XOR of
        both masks is the result.
    """
    n, shots = syndromes.shape
    tail, head = graph.edges.T
    edge, shot = _where(erased)
    cluster, crossed = _clusters(
        n * shots, tail[edge] * shots + shot, head[edge] * shots + shot, crossing[edge], n_cuts
    )
    defect = np.flatnonzero(syndromes)
    parity = np.zeros(shots, dtype=np.int64)
    np.bitwise_xor.at(parity, defect % shots, crossed[defect])
    # 每個奇數叢集在最小的節點留一個 defect / every odd cluster keeps one defect, at its lowest node
    left = (np.bincount(cluster[defect], minlength=n * shots) & 1).astype(bool).reshape(n, shots)
    k = left.sum(axis=0)
    done = k == 0
    # 奇數個 defect 沒有修正，由求解器報錯 / an odd number of defects has no correction; the solver reports it
    tried = equal & (n_cuts < 8) & (k % 2 == 0) & (k <= _MAX_PAIRED)
    s = np.flatnonzero(tried & ~done)
    if s.size:
        link = _links(graph, crossing, cluster, crossed, left, ~erased, np.where(tried, k, 0))[s]
        for way in (
            1,
            -1,
        ):  # 同分時先取編號小的；失敗再取編號大的 / ties go to the lowest number, then to the highest
            free = np.arange(link.shape[1]) < k[s, None]
            crosses, paired = _pair_off(link[:, ::way, ::way], free[:, ::way])
            parity[s[paired]] ^= crosses[paired]
            done[s[paired]] = True
            link, s = link[~paired], s[~paired]
    return parity, left, done


def _links(
    graph: SyndromeGraph,
    crossing: NDArray[np.int64],
    cluster: NDArray[np.int64],
    crossed: NDArray[np.int64],
    defects: NDArray[np.bool_],
    usable: NDArray[np.bool_],
    k: NDArray[np.int64],
) -> NDArray[np.uint8]:
    """link[s, i, j]：shot s 的奇數叢集 i、j 可配對時為 1 + 路徑跨過的切面，否則為 0 / 1 + the cuts the path crosses if
    the odd clusters i and j of shot s may be paired, else 0.

    相鄰的叢集可以配對。孤立叢集有一或兩個時，第一個可以和相距 2 的奇數叢集配對；有兩個時限定另一個孤立叢集。
    Adjacent clusters may be paired. With one or two isolated clusters the first may be paired with an odd cluster at
    distance 2, which must be the other isolated one if there are two."""
    n, shots = defects.shape
    tail, head = graph.edges.T
    size = int(np.max(k))
    # 每個節點：所屬叢集的編號、是否為奇數叢集 / at every node: the number of its cluster, and whether that is odd
    number = (np.cumsum(defects, axis=0) - 1).reshape(-1)[cluster]
    odd = (defects & (k > 0)).reshape(-1)[cluster].reshape(n, shots)
    link = np.zeros((shots, size, size), dtype=np.uint8)
    edge, s = _where(odd[tail] & odd[head] & usable)
    u, v = tail[edge] * shots + s, head[edge] * shots + s
    i, j = number[u], number[v]
    link[s, i, j] = link[s, j, i] = 1 + (crossed[u] ^ crossed[v] ^ crossing[edge])
    link[:, np.arange(size), np.arange(size)] = 0

    isolated = (_choices(link) == 0) & (np.arange(size) < k[:, None])
    count = np.count_nonzero(isolated, axis=1)
    few = np.flatnonzero((count == 1) | (count == 2))
    first, last = isolated[few].argmax(axis=1), size - 1 - isolated[few, ::-1].argmax(axis=1)
    cluster, crossed, number = (x.reshape(n, shots)[:, few] for x in (cluster // shots, crossed, number))
    usable, odd = usable[:, few], odd[:, few]
    start = odd & (number == first)
    goal = odd & ~start & ((first == last) | (number == last))
    # 每個節點：1 + 由第一個孤立叢集走一條邊到所屬叢集跨過的切面 / at every node: 1 + the cuts crossed from the first
    # isolated cluster to the node's cluster, one edge away
    near = np.zeros(cluster.shape, dtype=np.int64)
    for end, other in ((tail, head), (head, tail)):
        edge, s = _where(start[end] & ~start[other] & usable)
        a, b = end[edge], other[edge]
        near[cluster[b, s], s] = 1 + (crossed[a, s] ^ crossed[b, s] ^ crossing[edge])
    near = near[cluster, np.arange(few.size)]
    for end, other in ((tail, head), (head, tail)):
        edge, s = _where((near[end] > 0) & goal[other] & usable)
        a, b = end[edge], other[edge]
        i, j = first[s], number[b, s]
        cuts = (near[a, s] - 1) ^ crossed[a, s] ^ crossed[b, s] ^ crossing[edge]
        link[few[s], i, j] = link[few[s], j, i] = 1 + cuts
    return link


def _choices(link: NDArray[np.uint8]) -> NDArray[np.uint8]:
    """每個叢集的可選對象數 uint8[S, K] / how many partners every cluster may be paired with; faster than ``sum``."""
    count: NDArray[np.uint8] = np.einsum("sij->si", (link > 0).view(np.uint8))
    return count


def _pair_off(
    link: NDArray[np.uint8], free: NDArray[np.bool_]
) -> tuple[NDArray[np.int64], NDArray[np.bool_]]:
    """貪婪配對：每次取可選對象最少的叢集，配給可選對象最少的對象 / greedy pairing: the cluster with the fewest choices
    gets the partner with the fewest choices.

    Args:
        link: 見 :func:`_links` / see :func:`_links`.
        free: bool[S, K] 要配對的叢集 / the clusters to pair.
    Returns:
        (所有路徑跨過的切面 int64[S], 是否全部配完 bool[S]) / the cuts crossed by all paths, and whether all clusters
        are paired.
    """
    shots = len(free)
    pairs = np.count_nonzero(free, axis=1) // 2
    order = np.argsort(-pairs)  # 還沒配完的 shot 排在前面 / the unfinished shots come first
    # 配過的叢集從 255 起算，每步最多減 2，所以一直大於可選對象數 / a paired cluster starts at 255 and loses at most 2
    # per step, so it always stays above the number of choices
    cost = np.where(free, _choices(link), np.uint8(255))[order]
    crosses, paired = np.zeros(shots, dtype=np.int64), np.ones(shots, dtype=bool)
    for step in range(int(np.max(pairs, initial=0))):
        s = order[: np.count_nonzero(pairs > step)]
        at, c = np.arange(s.size), cost[: s.size]
        p = c.argmin(axis=1)
        path = link[s, p]
        q = np.where(path > 0, c, np.uint8(255)).argmin(axis=1)
        paired[s] &= (path[at, q] > 0) & (c[at, q] <= _MAX_PAIRED)
        crosses[s] ^= path[at, q].astype(np.int64) - 1
        c -= (path > 0).view(np.uint8)
        c -= (link[s, q] > 0).view(np.uint8)
        c[at, p] = c[at, q] = 255
    return crosses, paired

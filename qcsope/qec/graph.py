"""Syndrome 圖（spec §14.2）：節點 = 穩定子檢查，邊 = 一個 fusion 量測結果（或一個資料 qubit）。

Syndrome graphs (spec §14.2): nodes are stabilizer checks, edges are single fusion outcomes (or data
qubits). An edge flip toggles the parity of its two end nodes; an erased edge is a flip with
probability 1/2 whose location is known.

提供三種圖 / three families are provided:

* :func:`planar_code_graph` — 2D 未旋轉平面表面碼（一種錯誤類型），左右兩條邊界合併成一個邊界節點；
  純 erasure 閾值 = 正方晶格鍵滲流 0.5（Stace, Barrett & Doherty, PRL 102, 200501 (2009)，C15）。
  2D unrotated planar surface code (one error type); both rough boundaries merge into one boundary
  node. Pure-erasure threshold = square-lattice bond percolation 0.5 (C15).
* :func:`cubic_graph` — 週期 L³ 簡單立方晶格，RHG 叢集態的 syndrome 圖（每個節點 6 條邊）。
  Periodic simple-cubic lattice: the syndrome graph of the RHG cluster state (degree 6).
* :func:`ring6_graph` — 6-ring fusion 網路（Bartolucci et al., Nat. Commun. 14, 912 (2023)）的 syndrome
  圖：立方晶格加對角邊，每個節點 12 條邊，primal 與 dual 圖同構。我們以 Z³ 上的鄰居
  ±e_i 與 ±(e_i − e_j) 實作；這正是以原始基底表示的 FCC 晶格，其鍵滲流閾值 0.1202 與論文的
  6-ring 邊際 erasure 閾值 11.98 % 一致。這是模型選擇（不是論文中逐一列出的座標），記錄於 trace。
  The 6-ring fusion network's syndrome graph: a cubic lattice with diagonal edges, degree 12, with
  isomorphic primal and dual graphs. We realize it on Z³ with neighbours ±e_i and ±(e_i − e_j), which
  is the FCC lattice in a primitive basis; its bond-percolation threshold 0.1202 matches the paper's
  marginal erasure threshold 11.98 %. This is a modelling choice recorded in the trace.

邏輯判定 / logical check: 殘差 r = 錯誤 ⊕ 修正 沒有 syndrome，因此是一組閉鏈；r 與某個邏輯切面
（``logical_cuts[k]``）交集的奇偶 = 該方向的纏繞數 mod 2。週期圖每個維度一個切面；平面碼的切面是
左邊界的邊。The residual is a set of closed chains; its parity across cut k is its winding number
mod 2 in direction k. Periodic graphs have one cut per dimension; the planar code's cut is the set
of left-boundary edges.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_matrix

__all__ = [
    "CUBIC_OFFSETS",
    "RING6_OFFSETS",
    "SyndromeGraph",
    "cubic_graph",
    "periodic_graph",
    "planar_code_graph",
    "ring6_graph",
]

# 每種無向邊一個代表位移 / one representative displacement per undirected edge type
CUBIC_OFFSETS: tuple[tuple[int, int, int], ...] = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
RING6_OFFSETS: tuple[tuple[int, int, int], ...] = (
    (1, 0, 0),
    (0, 1, 0),
    (0, 0, 1),
    (1, -1, 0),
    (0, 1, -1),
    (-1, 0, 1),
)


class _GraphMemo:
    """關聯矩陣的備忘槽（明確型別，spec §23.5 規則 2）/ incidence-matrix memo slots (explicitly typed)."""

    __slots__ = ("inc", "inc_sparse")

    def __init__(self) -> None:
        self.inc: NDArray[np.int64] | None = None
        self.inc_sparse: csr_matrix | None = None


@dataclass(frozen=True, eq=False, slots=True)
class SyndromeGraph:
    """Syndrome 圖 / a syndrome graph.

    Attributes:
        n_nodes: 檢查節點數；若 ``has_boundary``，邊界節點的索引 = ``n_nodes`` / number of check
            nodes; the boundary node, when present, has index ``n_nodes``.
        edges: int64[E, 2] 端點 / end nodes.
        edge_fusion: int64[E] 每條邊對應的 fusion（或資料 qubit）編號 / fusion id per edge.
        logical_cuts: bool[K, E] 邏輯切面 / logical cuts.
        edge_type: int64[E] 邊的種類（位移索引）/ edge type (displacement index).
        shape: 週期晶格的形狀（平面碼為 (d, d−1)）/ lattice shape.
        has_boundary: 是否有邊界節點 / whether a boundary node exists.
        name: 說明 / description.
    """

    n_nodes: int
    edges: NDArray[np.int64]
    edge_fusion: NDArray[np.int64]
    logical_cuts: NDArray[np.bool_]
    edge_type: NDArray[np.int64]
    shape: tuple[int, ...]
    has_boundary: bool
    name: str = ""
    _memo: _GraphMemo = field(default_factory=lambda: _GraphMemo(), repr=False, compare=False)

    @property
    def n_edges(self) -> int:
        return int(self.edges.shape[0])

    @property
    def n_vertices(self) -> int:
        """含邊界節點的頂點數 / vertex count including the boundary node."""
        return self.n_nodes + (1 if self.has_boundary else 0)

    @property
    def logical_cut(self) -> NDArray[np.bool_]:
        """spec §14.2 的單一切面（第一個）/ the spec's single cut (the first one)."""
        return np.asarray(self.logical_cuts[0], dtype=bool)

    def syndrome(self, flips: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """bool[..., E] 翻轉 → bool[..., n_nodes] syndrome（邊界節點不量測）/ flips → syndrome."""
        f = np.asarray(flips, dtype=bool)
        inc = self._memo.inc_sparse
        if inc is None:
            e = np.arange(self.n_edges)
            inc = csr_matrix(
                (np.ones(2 * self.n_edges, dtype=np.int32), (np.concatenate([e, e]), self.edges.T.ravel())),
                shape=(self.n_edges, self.n_vertices),
            )
            self._memo.inc_sparse = inc
        flat = f.reshape(-1, self.n_edges).astype(np.int32)
        s = np.asarray(inc.T @ flat.T).T % 2
        return s.reshape(*f.shape[:-1], self.n_vertices)[..., : self.n_nodes].astype(bool)

    def incidence(self) -> NDArray[np.int64]:
        """int64[E, n_vertices] 關聯矩陣（平行邊各自一列）/ edge–vertex incidence matrix."""
        out = self._memo.inc
        if out is None:
            inc = np.zeros((self.n_edges, self.n_vertices), dtype=np.int64)
            np.add.at(inc, (np.arange(self.n_edges), self.edges[:, 0]), 1)
            np.add.at(inc, (np.arange(self.n_edges), self.edges[:, 1]), 1)
            out = inc % 2
            self._memo.inc = out
        return out

    def logical_flips(
        self, residual: NDArray[np.bool_], cuts: Sequence[int] | None = None
    ) -> NDArray[np.bool_]:
        """bool[..., E] 殘差 → bool[..., K] 每個切面的奇偶 / residual → parity per cut."""
        c = self.logical_cuts if cuts is None else self.logical_cuts[list(cuts)]
        r = np.asarray(residual, dtype=np.int64)
        return ((r @ c.T.astype(np.int64)) % 2).astype(bool)

    def distance(self) -> int:
        """最短的非平凡閉鏈長度（以 BFS 對每個切面計算）/ length of the shortest nontrivial cycle.

        只用於測試與報告 / used in tests and reports only.
        """
        best = np.iinfo(np.int64).max
        for k in range(self.logical_cuts.shape[0]):
            best = min(best, _shortest_odd_cycle(self, self.logical_cuts[k]))
        return int(best)


def _shortest_odd_cycle(g: SyndromeGraph, cut: NDArray[np.bool_]) -> int:
    """在雙層覆蓋圖上 BFS：(v, 0) → (v, 1) 的最短路 = 與切面交奇數次的最短閉鏈。
    BFS on the two-sheeted cover: the shortest (v,0)→(v,1) path is the shortest cycle crossing the cut
    an odd number of times."""
    from collections import deque

    nv = g.n_vertices
    adj: list[list[tuple[int, int]]] = [[] for _ in range(nv)]
    for e, (a, b) in enumerate(g.edges):
        adj[int(a)].append((int(b), int(cut[e])))
        adj[int(b)].append((int(a), int(cut[e])))
    best = np.iinfo(np.int64).max
    starts = range(nv) if nv <= 512 else range(0, nv, max(1, nv // 64))
    for s in starts:
        dist = {(s, 0): 0}
        q = deque([(s, 0)])
        while q:
            v, sh = q.popleft()
            dv = dist[(v, sh)]
            if dv >= best:
                break
            for w, c in adj[v]:
                key = (w, sh ^ c)
                if key not in dist:
                    dist[key] = dv + 1
                    if key == (s, 1):
                        best = min(best, dv + 1)
                    q.append(key)
    return int(best)


def periodic_graph(
    shape: Sequence[int],
    offsets: Sequence[Sequence[int]],
    name: str = "",
) -> SyndromeGraph:
    """週期晶格：每個節點、每個位移一條邊（平行邊保留）/ periodic lattice, one edge per node and offset.

    L = 2 時 +e 與 −e 指向同一鄰居，產生平行邊；這些邊仍是不同的 fusion，解碼器以多重圖處理。
    For L = 2 the ±e neighbours coincide and parallel edges appear; they are distinct fusions and the
    decoders handle the multigraph.
    """
    shp = tuple(int(s) for s in shape)
    if any(s < 2 for s in shp):
        raise ValueError("每個維度 ≥ 2 / each dimension must be ≥ 2")
    offs = np.asarray(offsets, dtype=np.int64)
    n = int(np.prod(shp))
    coords = np.stack(np.unravel_index(np.arange(n), shp), axis=1)  # [n, D]
    src, dst, typ, cuts = [], [], [], []
    for t, off in enumerate(offs):
        raw = coords + off
        wrapped = raw % np.asarray(shp)
        src.append(np.arange(n))
        dst.append(np.ravel_multi_index(tuple(wrapped.T), shp))
        typ.append(np.full(n, t))
        cuts.append((raw < 0) | (raw >= np.asarray(shp)))  # [n, D] 是否跨越該維度的接縫 / seam crossing
    edges = np.stack([np.concatenate(src), np.concatenate(dst)], axis=1).astype(np.int64)
    cut = np.concatenate(cuts, axis=0).T.copy()  # [D, E]
    e = edges.shape[0]
    return SyndromeGraph(
        n_nodes=n,
        edges=edges,
        edge_fusion=np.arange(e, dtype=np.int64),
        logical_cuts=cut.astype(bool),
        edge_type=np.concatenate(typ).astype(np.int64),
        shape=shp,
        has_boundary=False,
        name=name or f"periodic{shp}",
    )


def cubic_graph(l: int, t: int | None = None) -> SyndromeGraph:  # noqa: E741
    """RHG 叢集態的週期立方 syndrome 圖（L × L × T）/ periodic cubic (RHG) syndrome graph."""
    return periodic_graph((l, l, t if t is not None else l), CUBIC_OFFSETS, name=f"rhg_cubic(L={l})")


def ring6_graph(l: int, t: int | None = None) -> SyndromeGraph:  # noqa: E741
    """6-ring fusion 網路的 syndrome 圖（FCC，週期 L × L × T）/ 6-ring network syndrome graph."""
    return periodic_graph((l, l, t if t is not None else l), RING6_OFFSETS, name=f"ring6_fcc(L={l})")


def planar_code_graph(d: int) -> SyndromeGraph:
    """距離 d 的未旋轉平面表面碼（一種錯誤類型的 syndrome 圖）/ distance-d planar code graph.

    檢查節點 (i, j)：i ∈ [0, d) 列、j ∈ [0, d−1) 行。水平邊 d 列 × d 條（含左右兩條邊界邊），垂直邊
    (d−1) × (d−1)；共 d² + (d−1)² 個資料 qubit。邏輯切面 = 左邊界邊（左右相連的鏈 = 邏輯錯誤）。
    Check (i, j) with rows i ∈ [0, d) and columns j ∈ [0, d−1); d rows of d horizontal edges (two of
    them boundary edges) and (d−1)² vertical edges: d² + (d−1)² data qubits. Cut = left boundary edges.
    """
    if d < 2:
        raise ValueError("d ≥ 2")
    w = d - 1
    n = d * w
    bnd = n

    def node(i: int, j: int) -> int:
        return i * w + j

    edges: list[tuple[int, int]] = []
    typ: list[int] = []
    cut: list[bool] = []
    for i in range(d):
        for j in range(d):  # 水平邊 j：節點 (i, j−1) – (i, j) / horizontal edge j between columns j−1, j
            a = node(i, j - 1) if j > 0 else bnd
            b = node(i, j) if j < w else bnd
            edges.append((a, b))
            typ.append(0)
            cut.append(j == 0)
    for i in range(d - 1):
        for j in range(w):
            edges.append((node(i, j), node(i + 1, j)))
            typ.append(1)
            cut.append(False)
    e = np.asarray(edges, dtype=np.int64)
    return SyndromeGraph(
        n_nodes=n,
        edges=e,
        edge_fusion=np.arange(len(edges), dtype=np.int64),
        logical_cuts=np.asarray([cut], dtype=bool),
        edge_type=np.asarray(typ, dtype=np.int64),
        shape=(d, w),
        has_boundary=True,
        name=f"planar(d={d})",
    )

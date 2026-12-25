"""Union-find 解碼 kernel（spec §8.6 ``uf_decode``；Delfosse–Nickerson 2021，erasure 優先）。

Union-find decoding kernel (spec §8.6 ``uf_decode``; Delfosse–Nickerson 2021, erasure first).

演算法（每一步都是確定性的，C++／Mojo 版本可逐位元重現）/ algorithm (fully deterministic so other
languages reproduce it bit for bit):

1. 支撐度 support[e] ∈ {0, 1, 2}：erasure 邊為 2（滿）。滿邊連成叢集。
2. 叢集的缺陷數為奇數、且不含邊界頂點者為「奇叢集」。每一輪，每條未滿的邊加上其端點中屬於奇叢集的
   個數（0、1、2），上限 2；直到沒有奇叢集。
3. Peeling：在滿邊子圖的每個連通分量上建 BFS 生成樹（含邊界頂點時以最小編號的邊界頂點為根，否則以
   最小編號的頂點為根；鄰邊依邊編號排序），由葉往根：頂點有缺陷就翻轉往父節點的邊並把缺陷移到父節點。

Steps: support starts at 2 on erased edges; odd clusters (odd defect count, no boundary vertex) grow
every non-full incident edge by the number of odd endpoints (capped at 2) until none is odd; then each
component of the full subgraph is peeled along a BFS tree (rooted at its lowest boundary vertex, else its
lowest vertex; neighbours by edge index), leaves first.
"""

from __future__ import annotations

from collections import deque

import numpy as np
from numpy.typing import NDArray

__all__ = ["uf_decode"]


def _labels(nv: int, edges: NDArray[np.int64], full: NDArray[np.bool_]) -> NDArray[np.int64]:
    """每個頂點所在連通分量的最小頂點編號（向量化的標籤傳播加指標跳躍）/ the smallest vertex id of
    each vertex's component (vectorized label propagation with pointer jumping)."""
    lab = np.arange(nv, dtype=np.int64)
    sel = np.flatnonzero(full)
    a, b = edges[sel, 0], edges[sel, 1]
    if sel.size == 0:
        return lab
    while True:
        m = np.minimum(lab[a], lab[b])
        new = lab.copy()
        np.minimum.at(new, a, m)
        np.minimum.at(new, b, m)
        new = new[new]  # 指標跳躍 / pointer jumping
        if np.array_equal(new, lab):
            return lab
        lab = new


def uf_decode(
    edges: NDArray[np.int64],
    erased: NDArray[np.bool_],
    syndrome: NDArray[np.bool_],
    boundary: NDArray[np.bool_],
) -> NDArray[np.bool_]:
    """回傳修正 bool[e]：其邊界（端點奇偶）在非邊界頂點上等於 syndrome / the correction bool[e].

    Args:
        edges: i64[e, 2] 頂點對 / vertex pairs.
        erased: bool[e]。
        syndrome: bool[v] 缺陷頂點（邊界頂點上的值被忽略）/ defects (ignored on boundary vertices).
        boundary: bool[v] 邊界頂點 / boundary vertices.

    Raises:
        ValueError: 形狀不符、頂點超出範圍，或有無法中和的奇叢集 / inconsistent shapes, a vertex out of
            range, or an odd cluster that cannot be neutralised.
    """
    edges = np.asarray(edges, dtype=np.int64)
    if edges.size % 2:
        raise ValueError("edges must be i64[e, 2] / edges 須為 i64[e, 2]")
    edges = edges.reshape(-1, 2)
    er = np.asarray(erased, dtype=bool)
    bnd = np.asarray(boundary, dtype=bool)
    syn = np.asarray(syndrome, dtype=bool)
    nv = int(bnd.size)
    ne = edges.shape[0]
    if er.size != ne:
        raise ValueError("erased must be bool[e] / erased 須為 bool[e]")
    if syn.size != nv:
        raise ValueError("syndrome must be bool[v] / syndrome 須為 bool[v]")
    if np.any((edges < 0) | (edges >= nv)):
        raise ValueError("edge vertex out of range / 邊的頂點超出範圍")
    er, bnd, syn = er.reshape(-1), bnd.reshape(-1), syn.reshape(-1)
    defect = syn & ~bnd
    support = np.where(er, 2, 0).astype(np.int64)
    full = support >= 2
    a, b = edges[:, 0], edges[:, 1]
    for _ in range(4 * nv + 4):
        lab = _labels(nv, edges, full)
        par = np.bincount(lab, weights=defect.astype(np.float64), minlength=nv).astype(np.int64) % 2
        has_b = np.bincount(lab, weights=bnd.astype(np.float64), minlength=nv) > 0
        odd_root = (par == 1) & ~has_b
        odd = odd_root[lab]
        if not odd.any():
            break
        grow = (odd[a].astype(np.int64) + odd[b].astype(np.int64)) * (~full)
        support = np.minimum(support + grow, 2)
        full = support >= 2
    else:  # 圖不連通到邊界時才會發生 / only when an odd cluster can never be neutralised
        raise ValueError("uf_decode: an odd cluster cannot reach a boundary or partner / 無法中和奇叢集")
    # peeling
    adj: list[list[tuple[int, int]]] = [[] for _ in range(nv)]
    for k in np.flatnonzero(full):
        u, v = int(a[k]), int(b[k])
        adj[u].append((int(k), v))
        adj[v].append((int(k), u))
    order_roots: list[int] = [v for v in range(nv) if bnd[v]] + [v for v in range(nv) if not bnd[v]]
    seen = np.zeros(nv, dtype=bool)
    parent_edge = np.full(nv, -1, dtype=np.int64)
    parent_vtx = np.full(nv, -1, dtype=np.int64)
    corr = np.zeros(ne, dtype=bool)
    d = defect.copy()
    for root in order_roots:
        if seen[root] or not adj[root]:
            continue
        seen[root] = True
        order = [root]
        queue: deque[int] = deque([root])
        while queue:
            u = int(queue.popleft())
            for ke, v in adj[u]:
                if not seen[v]:
                    seen[v] = True
                    parent_edge[v] = ke
                    parent_vtx[v] = u
                    order.append(v)
                    queue.append(v)
        for v in reversed(order[1:]):
            if d[v] and not bnd[v]:
                corr[parent_edge[v]] = ~corr[parent_edge[v]]
                d[v] = False
                pv = int(parent_vtx[v])
                d[pv] = ~d[pv]
    return corr

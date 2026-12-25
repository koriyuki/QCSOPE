"""FBQC 晶格（spec §14.1–14.2）/ FBQC lattices (spec §14.1–14.2).

* ``ring6`` — 6-ring 資源態的 fusion 網路（Bartolucci et al. 2023）：每個單位晶胞 2 個 6-ring、6 個
  fusion；每個 fusion 的兩個結果分別是 primal 與 dual 圖（:func:`~qcsope.qec.graph.ring6_graph`）
  的一條邊（邊位置的 fusion：XX → primal 軸向邊、ZZ → dual 對角邊；面位置的 fusion：ZZ → primal
  對角邊、XX → dual 軸向邊）。配對依 fusion 的幾何位置（``_DUAL_TO_PRIMAL``），由電路層模擬驗證。
  6-ring network: 2 six-rings and 6 fusions per unit cell; each fusion's two outcomes are one primal
  and one dual edge (edge-site fusions: XX → primal axis, ZZ → dual diagonal; face-site fusions:
  ZZ → primal diagonal, XX → dual axis). The pairing follows the fusion sites (``_DUAL_TO_PRIMAL``)
  and is verified by the circuit-level simulation.
* ``ring6_encoded22`` — 同一網路，每個資源態 qubit 以 (2,2) Shor 碼編碼（每個編碼 fusion = 4 個物理
  fusion）/ the same network with (2,2)-Shor encoded qubits.
* ``rhg`` — RHG 叢集態（Raussendorf–Harrington–Goyal）：qubit 在 primal 立方晶格的邊與面上，以單一
  qubit X 量測；primal 與 dual 圖都是簡單立方，兩者的邊是不同的 qubit。用於電路層交叉驗證（§14.3）。
  RHG cluster state: qubits on the edges and faces of the primal cubic lattice, measured in X; both
  graphs are simple cubic with distinct qubits. Used for the circuit-level cross-check.

邊界：空間與時間都是週期（Bartolucci 2023 的模擬設定）；記憶實驗的邏輯失敗 = 空間方向（維度 0、1）的
非平凡閉鏈出現在 primal 或 dual。Boundaries are periodic in space and time (the paper's simulation
setup); a memory failure is a nontrivial chain in a spatial direction (dims 0, 1) in either graph.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from qcsope.qec.graph import SyndromeGraph, _GraphMemo, cubic_graph, ring6_graph

__all__ = ["FBQCLattice", "Resource", "build_fbqc_lattice"]

Resource = Literal["ring6", "ring6_encoded22", "rhg"]

# 6-ring 網路（加倍座標 Z_{2L}³）：primal 節點 v 的 ring 中心在 2v、dual 節點 w 在 2w + (1,1,1)；
# primal 邊 (t, v) 的 fusion 位置 = 2v + o_t，dual 邊 (t', w) 的位置 = 2w + (1,1,1) + o_t'
# （o = RING6_OFFSETS）。同一位置的 primal 與 dual 邊屬於同一 fusion：dual 型 t' 在 w ↔ primal
# 型 t 在 w + shift。由 qcsope.qec.circuit.ring6_network 的電路層模擬驗證（SPEC-QEC-001）。
# 6-ring network in doubled coordinates: primal ring centres at 2v, dual at 2w + (1,1,1); the
# primal edge (t, v) sits at fusion site 2v + o_t and the dual edge (t', w) at 2w + (1,1,1) + o_t'.
# Edges at the same site share a fusion: dual type t' at w ↔ primal type t at w + shift.
_DUAL_TO_PRIMAL: dict[int, tuple[int, tuple[int, int, int]]] = {
    0: (4, (1, 0, 1)),
    1: (5, (1, 1, 0)),
    2: (3, (0, 1, 1)),
    3: (2, (1, 0, 0)),
    4: (0, (0, 1, 0)),
    5: (1, (0, 0, 1)),
}


@dataclass(frozen=True, eq=False, slots=True)
class FBQCLattice:
    """FBQC 晶格 / an FBQC lattice.

    Attributes:
        d: 碼距 = 空間邊長 L / code distance = spatial size L.
        rounds: 時間方向層數 / layers along time.
        resource: 資源態種類 / resource kind.
        primal, dual: syndrome 圖 / syndrome graphs.
        n_fusions: fusion（或 RHG 的單 qubit 量測）數 / number of fusions (RHG: measured qubits).
        primal_fusion, dual_fusion: 每條邊的 fusion 編號 / fusion id per edge.
        photons_per_fusion: 每個（編碼）fusion 的光子數 / photons per (encoded) fusion.
        n_resource_states: 資源態數 / number of resource states.
        spatial_cuts: 記憶實驗使用的邏輯切面 / logical cuts used by the memory experiment.
    """

    d: int
    rounds: int
    resource: Resource
    primal: SyndromeGraph
    dual: SyndromeGraph
    n_fusions: int
    primal_fusion: NDArray[np.int64]
    dual_fusion: NDArray[np.int64]
    photons_per_fusion: int
    n_resource_states: int
    spatial_cuts: tuple[int, ...] = (0, 1)

    @property
    def n_edges(self) -> int:
        return self.primal.n_edges + self.dual.n_edges

    @property
    def n_photons(self) -> int:
        """晶格本身量測的光子數（編碼時含碼內的光子）/ photons the lattice itself measures (all photons of the
        code when encoded)."""
        return self.n_fusions * self.photons_per_fusion

    @property
    def n_ghz3(self) -> int:
        """組裝資源態需要的 GHZ-3 數 / GHZ-3 states needed to assemble the resource states.

        與編譯器的建構規則相同（:mod:`qcsope.compiler.fusion`）：度數 d 的節點用 max(1, d − 1) 個 GHZ-3。k 個 GHZ-3
        以 f 個 type-II fusion（各消耗 2 個光子）連成 n 個光子的資源態：3k − 2f = n，且 f = k − 1 + c（c = 閉合的環數），
        所以 k = n − 2 + 2c。環形資源態 c = 1，編碼的碼樹不增加環，因此 k = f = n：每個光子 1 個 GHZ-3、1 個組裝
        fusion。RHG 叢集的節點度數為 4：每個光子 3 個 GHZ-3、4 個 fusion。
        The compiler's construction rule (:mod:`qcsope.compiler.fusion`): a node of degree d takes
        max(1, d − 1) GHZ-3 states. Joining k of them by f type-II fusions (two photons each) into a resource
        state of n photons needs 3k − 2f = n with f = k − 1 + c (c = closed loops), so k = n − 2 + 2c. A ring
        has c = 1 and the code trees of the encoded ring add no loop, hence k = f = n: one GHZ-3 and one
        assembly fusion per photon. Nodes of the RHG cluster have degree 4: three GHZ-3 and four fusions each.
        """
        return self.n_photons * (3 if self.resource == "rhg" else 1)

    @property
    def n_assembly_fusions(self) -> int:
        """組裝資源態的 type-II fusion 數（每個都成功時；見 :attr:`n_ghz3`）/ type-II fusions that assemble the
        resource states, if every one succeeds (see :attr:`n_ghz3`)."""
        return self.n_photons * (4 if self.resource == "rhg" else 1)

    def fusion_layer(self) -> NDArray[np.int64]:
        """每個 fusion 所在的時間層（由 syndrome 圖節點的時間座標）/ the time layer of each fusion
        (from the time coordinate of its syndrome-graph node).

        Returns:
            int64[n_fusions]，值在 [0, rounds) / values in [0, rounds).
        """
        out = np.zeros(self.n_fusions, dtype=np.int64)
        for g, fus in ((self.dual, self.dual_fusion), (self.primal, self.primal_fusion)):
            shp = tuple(int(x) for x in g.shape)
            node = np.asarray(g.edges[:, 0], dtype=np.int64)
            ok = node < int(np.prod(shp))
            t = np.unravel_index(node[ok], shp)[-1]
            out[np.asarray(fus)[ok]] = np.asarray(t, dtype=np.int64)
        return out

    def summary(self) -> dict[str, object]:
        return {
            "d": self.d,
            "rounds": self.rounds,
            "resource": self.resource,
            "primal_nodes": self.primal.n_nodes,
            "primal_edges": self.primal.n_edges,
            "dual_edges": self.dual.n_edges,
            "fusions": self.n_fusions,
            "photons_per_fusion": self.photons_per_fusion,
            "resource_states": self.n_resource_states,
        }


def build_fbqc_lattice(d: int, rounds: int, resource: Resource = "ring6") -> FBQCLattice:
    """建立 d × d × rounds 的週期 FBQC 晶格 / build a periodic d × d × rounds FBQC lattice."""
    if d < 2 or rounds < 2:
        raise ValueError("d ≥ 2 and rounds ≥ 2 / 需要 d ≥ 2、rounds ≥ 2")
    if resource in ("ring6", "ring6_encoded22"):
        g = ring6_graph(d, rounds)
        n = g.n_nodes
        # 邊索引 = type · n + node；primal 邊的索引即 fusion 編號；dual 邊 (t', w) 的 fusion = 與它
        # 共用同一 fusion 位置的 primal 邊（見 _DUAL_TO_PRIMAL）/ the fusion of dual edge (t', w) is the
        # primal edge at the same fusion site (see _DUAL_TO_PRIMAL)
        t = g.edge_type
        node = g.edges[:, 0]
        shp = np.asarray(g.shape, dtype=np.int64)
        coords = np.stack(np.unravel_index(node, g.shape), axis=1)
        p_type = np.asarray([_DUAL_TO_PRIMAL[int(k)][0] for k in range(6)], dtype=np.int64)[t]
        shift = np.asarray([_DUAL_TO_PRIMAL[int(k)][1] for k in range(6)], dtype=np.int64)[t]
        p_node = np.ravel_multi_index(tuple(((coords + shift) % shp).T), g.shape)
        fusion_of_dual = p_type * n + p_node
        primal = replace(
            g, edge_fusion=np.arange(g.n_edges, dtype=np.int64), name=f"{g.name}.primal", _memo=_GraphMemo()
        )
        dual = replace(
            g, edge_fusion=fusion_of_dual.astype(np.int64), name=f"{g.name}.dual", _memo=_GraphMemo()
        )
        per = 8 if resource == "ring6_encoded22" else 2
        return FBQCLattice(
            d,
            rounds,
            resource,
            primal,
            dual,
            g.n_edges,
            primal.edge_fusion,
            dual.edge_fusion,
            per,
            2 * n,
        )
    if resource == "rhg":
        g = cubic_graph(d, rounds)
        primal = replace(g, name=f"{g.name}.primal", _memo=_GraphMemo())
        dual = replace(g, edge_fusion=g.edge_fusion + g.n_edges, name=f"{g.name}.dual", _memo=_GraphMemo())
        return FBQCLattice(
            d,
            rounds,
            "rhg",
            primal,
            dual,
            2 * g.n_edges,
            primal.edge_fusion,
            dual.edge_fusion,
            1,
            0,
        )
    raise ValueError(f"unknown resource {resource!r}")

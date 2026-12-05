"""FBQC 晶格（spec §14.1–14.2）/ FBQC lattices (spec §14.1–14.2).

* ``ring6`` — 6-ring 資源態的 fusion 網路（Bartolucci et al. 2023）：每個單位晶胞 2 個 6-ring、6 個
  fusion；每個 fusion 的 XX 與 ZZ 結果分別是 primal 與 dual 圖（:func:`~qcsope.qec.graph.ring6_graph`）
  的一條邊。配對規則：primal 的軸向邊 k ↔ dual 的對角邊 k，primal 的對角邊 k ↔ dual 的軸向邊 k
  （同一節點座標）。6-ring network: 2 six-rings and 6 fusions per unit cell; each fusion's XX and ZZ
  outcomes are one primal and one dual edge. Pairing: primal axis edge k ↔ dual diagonal edge k and
  vice versa (same node coordinate).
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

from qcsope.qec.graph import SyndromeGraph, cubic_graph, ring6_graph

__all__ = ["FBQCLattice", "Resource", "build_fbqc_lattice"]

Resource = Literal["ring6", "ring6_encoded22", "rhg"]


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
        # 邊索引 = type · n + node；dual 的邊 (type t) 對應 fusion (type (t+3) mod 6) / pairing
        t = g.edge_type
        node = g.edges[:, 0]
        fusion_of_dual = ((t + 3) % 6) * n + node
        primal = replace(
            g, edge_fusion=np.arange(g.n_edges, dtype=np.int64), name=f"{g.name}.primal", _cache={}
        )
        dual = replace(g, edge_fusion=fusion_of_dual.astype(np.int64), name=f"{g.name}.dual", _cache={})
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
        primal = replace(g, name=f"{g.name}.primal", _cache={})
        dual = replace(g, edge_fusion=g.edge_fusion + g.n_edges, name=f"{g.name}.dual", _cache={})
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

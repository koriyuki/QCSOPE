"""電路層交叉驗證（spec §14.3）：以 T2 完整模擬 RHG 叢集態的製備與量測。

Circuit-level cross-check (spec §14.3): the RHG cluster state is prepared and measured explicitly
with the T2 engines (tableau for full shots, Pauli frame for many shots), and the logical error rate
is compared with the syndrome-graph model of :mod:`qcsope.qec.errors`.

限制（記錄於報告）：交叉驗證使用 RHG 叢集（單 qubit X 量測），而不是 6-ring fusion 網路；6-ring
的 syndrome 圖以 FCC 抽象（:mod:`qcsope.qec.graph`），其電路層對應未建立。RHG 驗證的是同一條鏈：
電路雜訊 → 量測翻轉 → syndrome 圖邊（含相關群組）→ 解碼 → 邏輯切面。
Limitation: the cross-check uses the RHG cluster with single-qubit X measurements rather than the
6-ring fusion network, whose syndrome graph is abstracted as FCC. It validates the same chain:
circuit noise → measurement flips → syndrome-graph edges (with correlated groups) → decoding →
logical cut.

座標（2L 週期的加倍座標）/ doubled coordinates on Z_{2L}³:

* primal 邊 qubit：恰一個奇座標；面 qubit：恰兩個奇座標 / edge qubits have one odd coordinate,
  face qubits two.
* primal 立方體中心 = 全奇；面 2i+1+e_k ↔ primal 圖節點 i 的第 k 類邊 / face ↔ primal edge.
* primal 頂點 = 全偶；邊 qubit 2v+e_k ↔ dual 圖節點 v 的第 k 類邊 / edge qubit ↔ dual edge.
* 每個面 qubit 與其 4 個邊界邊 qubit 之間一個 CZ / one CZ per face and boundary edge.

雜訊（電路層）：|+⟩ 製備後每個 qubit 以 (p_x, p_y, p_z) 抽 Pauli，量測前以 p_e 抹除、以 p_m 翻轉
結果。X 錯誤經 CZ 傳成鄰居上的 Z，因此在 syndrome 模型中是「翻轉 4 條相鄰邊」的相關群組。
Noise: a Pauli after |+⟩ preparation, erasure and outcome flips before measurement. An X error
propagates through the CZs into Z on the 4 neighbours, i.e. a correlated group flipping 4 edges.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t2 import FrameSimulator, PauliString, Tableau
from qcsope.qec.errors import ERASE, FLIP, OK, CorrelatedErrorGroup, LatticeErrorModel
from qcsope.qec.lattice import FBQCLattice, build_fbqc_lattice

__all__ = ["RHGCluster", "rhg_cluster", "rhg_frame_samples", "rhg_syndrome_model", "rhg_tableau_samples"]


@dataclass(frozen=True, slots=True)
class RHGCluster:
    """週期 RHG 叢集態 / a periodic RHG cluster.

    Attributes:
        lattice: 對應的 :class:`FBQCLattice`（resource ``rhg``）/ matching lattice.
        coords: int64[n, 3] 加倍座標 / doubled coordinates.
        cz: int64[m, 2] (面, 邊) qubit 對 / (face, edge) qubit pairs.
        qubit_edge: int64[n] 每個 qubit 在串接邊空間中的索引（primal 邊 = 面 qubit）/ the
            concatenated-edge index of each qubit.
        neighbours: int64[n, 4] 每個 qubit 的 4 個 CZ 鄰居 / the 4 CZ neighbours of each qubit.
    """

    lattice: FBQCLattice
    coords: NDArray[np.int64]
    cz: NDArray[np.int64]
    qubit_edge: NDArray[np.int64]
    neighbours: NDArray[np.int64]

    @property
    def n_qubits(self) -> int:
        return int(self.coords.shape[0])


def rhg_cluster(l: int) -> RHGCluster:  # noqa: E741
    """L × L × L 週期 RHG 叢集（6L³ 個 qubit）/ the periodic RHG cluster with 6L³ qubits."""
    lat = build_fbqc_lattice(l, l, "rhg")
    m = 2 * l
    grid = np.stack(np.meshgrid(*(np.arange(m),) * 3, indexing="ij"), axis=-1).reshape(-1, 3)
    odd = (grid % 2).sum(axis=1)
    coords = grid[(odd == 1) | (odd == 2)].astype(np.int64)
    index = {tuple(c): k for k, c in enumerate(coords.tolist())}
    n_nodes = l**3
    e_primal = lat.primal.n_edges
    qubit_edge = np.zeros(len(coords), dtype=np.int64)
    for k, c in enumerate(coords):
        c_odd = c % 2
        if c_odd.sum() == 2:  # 面 qubit：法向量 = 偶座標的維度 / face, normal = the even coordinate
            t = int(np.flatnonzero(c_odd == 0)[0])
            cube = (c - np.eye(3, dtype=np.int64)[t]) % m  # 全奇 / all odd
            node = np.ravel_multi_index(tuple((cube - 1) // 2), (l, l, l))
            qubit_edge[k] = t * n_nodes + int(node)
        else:  # 邊 qubit：方向 = 奇座標的維度 / edge qubit along the odd coordinate
            t = int(np.flatnonzero(c_odd == 1)[0])
            v = (c - np.eye(3, dtype=np.int64)[t]) % m  # 全偶 / all even
            node = np.ravel_multi_index(tuple(v // 2), (l, l, l))
            qubit_edge[k] = e_primal + t * n_nodes + int(node)
    cz: list[tuple[int, int]] = []
    nbrs = np.zeros((len(coords), 4), dtype=np.int64)
    for k, c in enumerate(coords):
        c_odd = c % 2
        dims = np.flatnonzero(c_odd == 1) if c_odd.sum() == 2 else np.flatnonzero(c_odd == 0)
        out = []
        for dim in dims:
            for s in (1, -1):
                nb = c.copy()
                nb[dim] = (nb[dim] + s) % m
                out.append(index[tuple(nb.tolist())])
        nbrs[k] = out
        if c_odd.sum() == 2:
            cz.extend((k, j) for j in out)
    return RHGCluster(lat, coords, np.asarray(cz, dtype=np.int64), qubit_edge, nbrs)


def _split(
    cl: RHGCluster, erased_q: NDArray[np.bool_], flips_q: NDArray[np.bool_]
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """qubit 順序 → (erased_p, flips_p, erased_d, flips_d) / reorder qubits into graph edges."""
    e_tot = cl.lattice.n_edges
    shots = erased_q.shape[0]
    er = np.zeros((shots, e_tot), dtype=bool)
    fl = np.zeros((shots, e_tot), dtype=bool)
    er[:, cl.qubit_edge] = erased_q
    fl[:, cl.qubit_edge] = flips_q
    ep = cl.lattice.primal.n_edges
    return er[:, :ep], fl[:, :ep], er[:, ep:], fl[:, ep:]


def rhg_frame_samples(
    cl: RHGCluster,
    p_xyz: tuple[float, float, float],
    p_erase: float,
    p_meas: float,
    shots: int,
    rng: np.random.Generator,
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """Pauli-frame 模擬：回傳每條邊的 erasure 與「相對無雜訊參考」的翻轉 / frame-simulated edges."""
    n = cl.n_qubits
    sim = FrameSimulator(n, shots)
    q = np.arange(n)
    px, py, pz = (np.full(n, p) for p in p_xyz)
    sim.inject_pauli(q, px, py, pz, rng)
    for a, b in cl.cz:
        sim.apply("cz", (int(a), int(b)))
    sim.inject_erasure(q, np.full(n, p_erase), rng)
    sim.inject_pauli(q, np.zeros(n), np.zeros(n), np.full(n, p_meas), rng)  # 結果翻轉 / outcome flip
    flips = sim.measure(q, "X", rng).T
    erased = sim.erased_mask(q).T
    return _split(cl, erased, flips)


def rhg_tableau_samples(
    cl: RHGCluster,
    p_xyz: tuple[float, float, float],
    p_erase: float,
    p_meas: float,
    shots: int,
    rng: np.random.Generator,
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """完整 tableau 模擬每個 shot（隨機量測結果）；邊的「翻轉」= 結果 ⊕ 無雜訊時的確定值。
    Full tableau shots with random outcomes. Because single outcomes are random, an edge's flip is
    defined through the stabilizers: the outcome bits are returned in a gauge where every cube
    parity of the noiseless state is 0, which is exactly what the decoder consumes.

    做法：每個 shot 在同一個隨機數種子下各跑一次無雜訊與有雜訊的 tableau（共用量測隨機位元），
    兩者結果的 XOR 即為相對參考的翻轉（Gidney 2021 的參考取樣想法，這裡以 tableau 直接實現）。
    Each shot runs a noiseless and a noisy tableau sharing the measurement coin flips; their XOR is
    the flip relative to the reference.
    """
    n = cl.n_qubits
    erased = np.zeros((shots, n), dtype=bool)
    flips = np.zeros((shots, n), dtype=bool)
    xs = [PauliString.of(n, [(int(k), "X")]) for k in range(n)]
    base = Tableau(n)
    for k in range(n):
        base.h(k)
    for a, b in cl.cz:
        base.cz(int(a), int(b))
    for s in range(shots):
        u = rng.random(n)
        px, py, pz = p_xyz
        kind = np.where(u < px, 1, np.where(u < px + py, 2, np.where(u < px + py + pz, 3, 0)))
        er = rng.random(n) < p_erase
        er_pauli = rng.integers(0, 4, n)
        mflip = rng.random(n) < p_meas
        coins = rng.integers(0, 2**62)
        ref = base.copy()
        noisy = Tableau(n)
        for k in range(n):
            noisy.h(k)
        for k in np.flatnonzero(kind).tolist():
            {1: noisy.x_gate, 2: noisy.y_gate, 3: noisy.z_gate}[int(kind[k])](int(k))
        for a, b in cl.cz:
            noisy.cz(int(a), int(b))
        for k in np.flatnonzero(er).tolist():
            if er_pauli[k] & 1:
                noisy.x_gate(int(k))
            if er_pauli[k] & 2:
                noisy.z_gate(int(k))
        r1 = np.random.default_rng(coins)
        r2 = np.random.default_rng(coins)
        for k in range(n):
            b0 = ref.measure_pauli(xs[k], r1)
            b1 = noisy.measure_pauli(xs[k], r2)
            flips[s, k] = bool(b0 ^ b1 ^ int(mflip[k]))
        erased[s] = er
    return _split(cl, erased, flips)


def rhg_syndrome_model(
    cl: RHGCluster, p_xyz: tuple[float, float, float], p_erase: float, p_meas: float
) -> LatticeErrorModel:
    """同一雜訊的 syndrome 圖模型：自身翻轉（Z、Y、量測翻轉）為每邊的基礎分佈，X/Y 經 CZ 傳到 4 個
    鄰居的翻轉為相關群組（每個 qubit 一個群組）/ the syndrome-graph model of the same noise.

    近似：同一 qubit 的 X 事件與 Z 事件視為獨立（電路中互斥），差異為 O(p_x p_z) / the X and Z
    events of one qubit are treated as independent (exclusive in the circuit), an O(p_x p_z) effect.
    """
    px, py, pz = p_xyz
    lat = cl.lattice
    f_own = pz + py  # 讓 X 量測翻轉的成分 / components flipping the X outcome
    f = f_own + p_meas - 2 * f_own * p_meas
    joint1 = np.zeros((3, 3))
    joint1[OK, OK] = (1 - p_erase) * (1 - f)
    joint1[FLIP, FLIP] = (1 - p_erase) * f
    joint1[ERASE, ERASE] = p_erase
    joint = np.broadcast_to(joint1, (lat.n_fusions, 3, 3)).copy()
    groups = []
    p_spread = px + py
    if p_spread > 0:
        for k in range(cl.n_qubits):
            groups.append(
                CorrelatedErrorGroup(
                    cl.qubit_edge[cl.neighbours[k]], p_spread, "flip", f"circuit:x_on_qubit{k}"
                )
            )
    return LatticeErrorModel(lat, joint, tuple(groups))

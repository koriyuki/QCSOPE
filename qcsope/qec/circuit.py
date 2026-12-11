"""電路層交叉驗證（spec §14.3）：以 T2 完整模擬 6-ring 資源態製備 + fusion 網路（及 RHG 叢集）。

Circuit-level cross-check (spec §14.3): the 6-ring resource states and their fusion network are
prepared and measured explicitly with the T2 engines (tableau for full shots, Pauli frame for many
shots), and the logical error rate is compared with the syndrome-graph model of
:mod:`qcsope.qec.errors` on :func:`~qcsope.qec.lattice.build_fbqc_lattice` (``ring6``).

6-ring 網路（Bartolucci et al. 2023, arXiv:2101.09310）在加倍座標 Z_{2L}×Z_{2L}×Z_{2T} 上：
6-ring network in doubled coordinates:

* 每個晶胞 2 個 ring，中心在 2v（primal 節點 v）與 2w + (1,1,1)（dual 節點 w）；ring 的 6 個 qubit
  依序位於中心 + (1,0,0), (1,1,0), (0,1,0), (0,1,1), (0,0,1), (1,0,1)（六角環），ring 為 6-cycle
  graph state（|+⟩ 後 6 個 CZ；穩定子 Z_{i−1} X_i Z_{i+1}）/ two rings per cell; the six qubits sit at
  the listed offsets around the centre; each ring is a 6-cycle graph state.
* 每個位置恰有 2 個 qubit（來自不同 ring），以 type-II fusion 量測 XX 與 ZZ / each site holds two
  qubits, fused by measuring XX and ZZ.
* 每個 ring 中心的 12 個 fusion 結果之積屬於 ring 穩定子群（檢查算子），即 FCC syndrome 圖的節點；
  邊位置的 fusion：XX → primal 軸向邊、ZZ → dual 對角邊；面位置：ZZ → primal 對角邊、XX → dual
  軸向邊 / the product of the 12 outcomes around each ring centre is a stabilizer (a check node of
  the FCC syndrome graph); edge-site fusions give XX → primal axis and ZZ → dual diagonal edges,
  face-site fusions ZZ → primal diagonal and XX → dual axis edges.

雜訊（電路層）：|+⟩ 製備後、CZ 之前每個 qubit 以 (p_x, p_y, p_z) 抽 Pauli（X 經 ring 的 CZ 傳成兩個
鄰居上的 Z）；每個光子在 fusion 前以 p_loss 遺失（該 fusion 兩個結果都 erasure）；兩個 fusion 結果
各以 p_meas 翻轉 / Noise: a Pauli after |+⟩ before the ring CZs (an X spreads into Z on both ring
neighbours), photon loss before the fusion (both outcomes erased), outcome flips.

RHG 叢集（單 qubit X 量測）保留為第二個交叉驗證 / the RHG cluster is kept as a second cross-check.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t2 import FrameSimulator, PauliString, Tableau
from qcsope.qec.errors import ERASE, FLIP, OK, CorrelatedErrorGroup, LatticeErrorModel
from qcsope.qec.graph import RING6_OFFSETS
from qcsope.qec.lattice import FBQCLattice, build_fbqc_lattice
from qcsope.rng import make_generator

__all__ = [
    "RHGCluster",
    "Ring6Network",
    "rhg_circuit_noise_samples",
    "rhg_cluster",
    "rhg_frame_samples",
    "rhg_syndrome_model",
    "rhg_tableau_samples",
    "ring6_frame_samples",
    "ring6_network",
    "ring6_syndrome_model",
    "ring6_tableau_samples",
]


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


def rhg_circuit_noise_samples(
    cl: RHGCluster, p: float, shots: int, rng: np.random.Generator
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """標準電路層去極化雜訊（強度 p）下的 RHG 叢集（spec §22 C16，Fowler et al. 2012 的雜訊模型）：
    |+⟩ 製備後單 qubit 去極化 p、每個 CZ 後雙 qubit 去極化 p（15 個非單位 Pauli 均分）、X 量測結果
    以 p 翻轉。CZ 依叢集定義的順序逐一執行，錯誤在其後的 CZ 中傳播（含 hook 錯誤）。
    The RHG cluster under standard circuit-level depolarizing noise of strength p (spec §22 C16, the
    Fowler et al. 2012 noise model): single-qubit depolarizing p after |+⟩ preparation, two-qubit
    depolarizing p after every CZ (the 15 non-identity Paulis equally likely), and X-outcome flips with
    probability p. CZs run one by one in the cluster's order, so errors propagate through later CZs
    (hook errors included). Idle errors are not modelled.
    """
    n = cl.n_qubits
    sim = FrameSimulator(n, shots)
    q = np.arange(n)
    third = np.full(n, p / 3.0)
    sim.inject_pauli(q, third, third, third, rng)
    for a, b in cl.cz:
        pair = (int(a), int(b))
        sim.apply("cz", pair)
        hit = rng.random(shots) < p
        k = np.where(hit, rng.integers(1, 16, shots), 0)  # 4 位元：x_a z_a x_b z_b / Pauli bits
        sim.inject_pauli_mask(
            np.asarray(pair),
            np.stack([(k & 1) > 0, (k & 4) > 0]),
            np.stack([(k & 2) > 0, (k & 8) > 0]),
        )
    sim.inject_pauli(q, np.zeros(n), np.zeros(n), np.full(n, p), rng)  # 結果翻轉 / outcome flip
    flips = sim.measure(q, "X", rng).T
    erased = np.zeros_like(flips)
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
        r1 = make_generator(int(coins))
        r2 = make_generator(int(coins))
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


# ------------------------------------------------------------------------------------- 6-ring network
_RING_SITES: tuple[tuple[int, int, int], ...] = (
    (1, 0, 0),
    (1, 1, 0),
    (0, 1, 0),
    (0, 1, 1),
    (0, 0, 1),
    (1, 0, 1),
)

Noise = tuple[tuple[float, float, float], float, float]


@dataclass(frozen=True, slots=True)
class Ring6Network:
    """週期 6-ring fusion 網路 / a periodic 6-ring fusion network.

    Attributes:
        lattice: 對應的 :class:`FBQCLattice`（resource ``ring6``）/ matching lattice.
        rings: int64[R, 6] 每個 ring 依環序的 qubit / qubits of each ring in ring order.
        fusions: int64[F, 2] 第 f 個 fusion 的兩個 qubit（f = primal 邊索引）/ the two qubits of
            fusion f (f = primal edge index).
        xx_edge, zz_edge: int64[F] XX、ZZ 結果在串接邊空間的邊索引 / concatenated edge index of the
            XX and ZZ outcome.
        qubit_fusion: int64[n] 每個 qubit 所屬的 fusion / fusion of each qubit.
    """

    lattice: FBQCLattice
    rings: NDArray[np.int64]
    fusions: NDArray[np.int64]
    xx_edge: NDArray[np.int64]
    zz_edge: NDArray[np.int64]
    qubit_fusion: NDArray[np.int64]

    @property
    def n_qubits(self) -> int:
        return int(self.rings.size)

    @property
    def ring_cz(self) -> NDArray[np.int64]:
        """int64[6R, 2] 每個 ring 的 6 個 CZ / the six CZs of every ring."""
        return np.stack([self.rings, np.roll(self.rings, -1, axis=1)], axis=-1).reshape(-1, 2)


def ring6_network(d: int, rounds: int | None = None) -> Ring6Network:
    """d × d × rounds 週期 6-ring 網路（12 d² rounds 個 qubit）/ periodic network, 12 d² T qubits."""
    t = d if rounds is None else rounds
    lat = build_fbqc_lattice(d, t, "ring6")
    shp = (d, d, t)
    per = 2 * np.asarray(shp, dtype=np.int64)
    n_nodes = int(np.prod(shp))
    ep = lat.primal.n_edges
    # 每個 fusion 位置 → primal 與 dual 邊 / fusion site → primal and dual edge
    site_primal: dict[tuple[int, ...], int] = {}
    site_dual: dict[tuple[int, ...], int] = {}
    grid = np.stack(np.unravel_index(np.arange(n_nodes), shp), axis=1).astype(np.int64)
    for k, off in enumerate(np.asarray(RING6_OFFSETS, dtype=np.int64)):
        for v, c in enumerate(grid):
            site_primal[tuple(((2 * c + off) % per).tolist())] = k * n_nodes + v
            site_dual[tuple(((2 * c + 1 + off) % per).tolist())] = k * n_nodes + v
    dual_index = np.empty(lat.n_fusions, dtype=np.int64)
    dual_index[lat.dual_fusion] = np.arange(lat.dual.n_edges)
    rings = np.zeros((2 * n_nodes, 6), dtype=np.int64)
    members: dict[int, list[int]] = {}
    q = 0
    for v, c in enumerate(grid):
        for b in (0, 1):
            for i, o in enumerate(_RING_SITES):
                site = tuple(((2 * c + b + np.asarray(o)) % per).tolist())
                f = site_primal[site]
                if lat.dual_fusion[dual_index[f]] != f or site_dual[site] != dual_index[f]:
                    raise AssertionError("lattice pairing differs from the network geometry")
                members.setdefault(f, []).append(q)
                rings[2 * v + b, i] = q
                q += 1
    if len(members) != lat.n_fusions or any(len(m) != 2 for m in members.values()):
        raise AssertionError("each fusion site must hold exactly two qubits")
    fusions = np.asarray([members[f] for f in range(lat.n_fusions)], dtype=np.int64)
    axis = lat.primal.edge_type < 3  # 邊位置 / edge sites
    primal_e = np.arange(lat.n_fusions, dtype=np.int64)
    dual_e = ep + dual_index
    xx_edge = np.where(axis, primal_e, dual_e)
    zz_edge = np.where(axis, dual_e, primal_e)
    qubit_fusion = np.zeros(q, dtype=np.int64)
    qubit_fusion[fusions.ravel()] = np.repeat(np.arange(lat.n_fusions), 2)
    return Ring6Network(lat, rings, fusions, xx_edge, zz_edge, qubit_fusion)


def _ring6_edges(
    net: Ring6Network, erased_f: NDArray[np.bool_], xx: NDArray[np.bool_], zz: NDArray[np.bool_]
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """fusion 順序的 (erasure, XX, ZZ) → (erased_p, flips_p, erased_d, flips_d)."""
    lat = net.lattice
    shots = erased_f.shape[0]
    er = np.zeros((shots, lat.n_edges), dtype=bool)
    fl = np.zeros((shots, lat.n_edges), dtype=bool)
    er[:, net.xx_edge] = erased_f
    er[:, net.zz_edge] = erased_f
    fl[:, net.xx_edge] = xx
    fl[:, net.zz_edge] = zz
    ep = lat.primal.n_edges
    return er[:, :ep], fl[:, :ep], er[:, ep:], fl[:, ep:]


def ring6_frame_samples(
    net: Ring6Network,
    p_xyz: tuple[float, float, float],
    p_loss: float,
    p_meas: float,
    shots: int,
    rng: np.random.Generator,
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """Pauli-frame 模擬：ring 製備 → 光子遺失 → fusion（CX(a,b)，a 量 X = XX、b 量 Z = ZZ）。
    Frame simulation: ring preparation, photon loss, then each fusion as CX(a, b) with a measured in
    X (the XX outcome) and b in Z (the ZZ outcome); returns per-edge erasures and flips."""
    n = net.n_qubits
    sim = FrameSimulator(n, shots)
    q = np.arange(n)
    px, py, pz = (np.full(n, p) for p in p_xyz)
    sim.inject_pauli(q, px, py, pz, rng)
    for a, b in net.ring_cz:
        sim.apply("cz", (int(a), int(b)))
    sim.inject_erasure(q, np.full(n, p_loss), rng)
    a_q, b_q = net.fusions[:, 0], net.fusions[:, 1]
    for a, b in net.fusions:
        sim.apply("cx", (int(a), int(b)))
    f = len(a_q)
    zeros = np.zeros(f)
    pm = np.full(f, p_meas)
    sim.inject_pauli(a_q, zeros, zeros, pm, rng)  # XX 結果翻轉 / XX outcome flip
    sim.inject_pauli(b_q, pm, zeros, zeros, rng)  # ZZ 結果翻轉 / ZZ outcome flip
    xx = sim.measure(a_q, "X", rng).T
    zz = sim.measure(b_q, "Z", rng).T
    erased = (sim.erased_mask(a_q) | sim.erased_mask(b_q)).T
    return _ring6_edges(net, erased, xx, zz)


def ring6_tableau_samples(
    net: Ring6Network,
    p_xyz: tuple[float, float, float],
    p_loss: float,
    p_meas: float,
    shots: int,
    rng: np.random.Generator,
    *,
    raw: bool = False,
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """完整 tableau：每個 shot 製備所有 ring，並直接量測每個 fusion 的 XX 與 ZZ（兩者對易）。
    Full tableau shots: every ring is prepared and each fusion measures XX and ZZ directly.

    ``raw=False``：回傳相對無雜訊參考的翻轉（參考與有雜訊 tableau 共用量測隨機位元，同
    :func:`rhg_tableau_samples`）。``raw=True``：回傳實際結果位元（無雜訊時每個檢查節點的奇偶為定值，
    用來驗證網路 → FCC 圖的對應）/ flips relative to a noiseless reference sharing the measurement
    coins, or (``raw=True``) the actual outcome bits, whose check parities are deterministic.
    """
    n = net.n_qubits
    nf = net.fusions.shape[0]
    xx_ops = [PauliString.of(n, [(int(a), "X"), (int(b), "X")]) for a, b in net.fusions]
    zz_ops = [PauliString.of(n, [(int(a), "Z"), (int(b), "Z")]) for a, b in net.fusions]
    base = Tableau(n)
    for k in range(n):
        base.h(k)
    for a, b in net.ring_cz:
        base.cz(int(a), int(b))
    erased_f = np.zeros((shots, nf), dtype=bool)
    xx = np.zeros((shots, nf), dtype=bool)
    zz = np.zeros((shots, nf), dtype=bool)
    px, py, pz = p_xyz
    for s in range(shots):
        u = rng.random(n)
        kind = np.where(u < px, 1, np.where(u < px + py, 2, np.where(u < px + py + pz, 3, 0)))
        lost = rng.random(n) < p_loss
        lost_pauli = rng.integers(0, 4, n)
        mflip = rng.random((nf, 2)) < p_meas
        coins = int(rng.integers(0, 2**62))
        noisy = Tableau(n)
        for k in range(n):
            noisy.h(k)
        for k in np.flatnonzero(kind).tolist():
            {1: noisy.x_gate, 2: noisy.y_gate, 3: noisy.z_gate}[int(kind[k])](int(k))
        for a, b in net.ring_cz:
            noisy.cz(int(a), int(b))
        for k in np.flatnonzero(lost).tolist():
            if lost_pauli[k] & 1:
                noisy.x_gate(int(k))
            if lost_pauli[k] & 2:
                noisy.z_gate(int(k))
        ref = base.copy()
        r1 = make_generator(int(coins))
        r2 = make_generator(int(coins))
        for f in range(nf):
            bx = noisy.measure_pauli(xx_ops[f], r2)
            bz = noisy.measure_pauli(zz_ops[f], r2)
            if raw:
                xx[s, f], zz[s, f] = bool(bx ^ mflip[f, 0]), bool(bz ^ mflip[f, 1])
            else:
                rx = ref.measure_pauli(xx_ops[f], r1)
                rz = ref.measure_pauli(zz_ops[f], r1)
                xx[s, f] = bool(rx ^ bx ^ mflip[f, 0])
                zz[s, f] = bool(rz ^ bz ^ mflip[f, 1])
        a_q, b_q = net.fusions[:, 0], net.fusions[:, 1]
        erased_f[s] = lost[a_q] | lost[b_q]
    return _ring6_edges(net, erased_f, xx, zz)


def ring6_syndrome_model(
    net: Ring6Network, p_xyz: tuple[float, float, float], p_loss: float, p_meas: float
) -> LatticeErrorModel:
    """同一電路雜訊在 ``build_fbqc_lattice(d, T, "ring6")`` 上的 syndrome 圖模型 / the syndrome model.

    * fusion 的聯合分佈：任一光子遺失 → 兩個結果 erasure（1 − (1 − p_loss)²）；否則兩個結果各以
      p_meas 獨立翻轉 / per-fusion joint: either photon lost erases both outcomes, else independent
      outcome flips.
    * 每個 qubit 的製備 Pauli 為相關翻轉群組：Z → 自身 fusion 的 XX；X（CZ 前）→ 自身 ZZ 與兩個 ring
      鄰居 fusion 的 XX；Y → 兩者之和 / one flip group per qubit and Pauli: Z flips its own XX; X
      (before the CZs) flips its own ZZ and the XX of both ring neighbours; Y both.

    近似：同一 qubit 的 X、Y、Z 事件視為獨立（電路中互斥），差異為 O(p²) / the exclusive X, Y, Z
    events of one qubit are sampled independently, an O(p²) difference.
    """
    lat = net.lattice
    pe = 1.0 - (1.0 - p_loss) ** 2
    keep, pm = 1.0 - pe, p_meas
    joint1 = np.zeros((3, 3))
    joint1[OK, OK] = keep * (1 - pm) ** 2
    joint1[OK, FLIP] = joint1[FLIP, OK] = keep * pm * (1 - pm)
    joint1[FLIP, FLIP] = keep * pm**2
    joint1[ERASE, ERASE] = pe
    joint = np.broadcast_to(joint1, (lat.n_fusions, 3, 3)).copy()
    px, py, pz = p_xyz
    groups: list[CorrelatedErrorGroup] = []
    for ring in net.rings:
        for i, q in enumerate(ring):
            own = net.qubit_fusion[q]
            nb = net.qubit_fusion[[ring[i - 1], ring[(i + 1) % 6]]]
            z_edges = np.asarray([net.xx_edge[own]], dtype=np.int64)
            x_edges = np.asarray([net.zz_edge[own], *net.xx_edge[nb]], dtype=np.int64)
            for p, edges, kind in (
                (pz, z_edges, "z"),
                (px, x_edges, "x"),
                (py, np.concatenate([z_edges, x_edges]), "y"),
            ):
                if p > 0:
                    groups.append(CorrelatedErrorGroup(edges, p, "flip", f"circuit:{kind}_on_qubit{int(q)}"))
    return LatticeErrorModel(lat, joint, tuple(groups))

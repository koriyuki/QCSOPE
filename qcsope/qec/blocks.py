"""FBQC 邏輯區塊（spec §15）：由 6-ring fusion 網路的明確圖樣推導 syndrome 圖與邏輯 membrane，再以 T2
抽樣與解碼求邏輯操作的 Pauli 通道。

FBQC logical blocks (spec §15): the syndrome graph and the logical membranes of an explicit 6-ring
fusion pattern are derived exactly, then sampled and decoded at T2 to obtain the Pauli channel of a
logical operation (Bombin et al. 2023, arXiv:2112.12160, "logical blocks").

網路（模板座標）/ the network in template coordinates:

* 每個整數點 v ∈ Z³ 一個 6-ring；qubit i 依序指向 +x, +y, +z, −x, −y, −z；ring 為 6-cycle graph
  state（穩定子 Z_{i−1} X_i Z_{i+1}）。這與 :func:`qcsope.qec.circuit.ring6_network` 的網路相同
  （加倍座標的基底 (1,−1,−1), (1,1,−1), (−1,1,−1)）/ one 6-ring per integer point, qubit i points
  along +x, +y, +z, −x, −y, −z; the same network as ``ring6_network`` in another basis.
* 相鄰 ring 沿對應方向的 qubit 做 type-II fusion（量 XX 與 ZZ）；沒有鄰居的 qubit 以單 qubit 量測
  （X、Z 或 Y）形成邊界，或留作 port（區塊的輸入／輸出）/ neighbouring rings fuse their facing
  qubits; a dangling qubit is measured singly (forming boundaries) or left as a port.

檢查算子與 membrane 由穩定子代數直接求得（不假設幾何規則）/ checks and membranes come straight from
the stabilizer algebra, with no geometric rules assumed:

* 一組結果的乘積屬於所有 ring 穩定子生成的群 ⟺ 它與每個 ring 的每個穩定子生成元對易（每個 ring 的
  穩定子群是 6 qubit 上的最大等向子空間）。這是稀疏的 GF(2) 線性條件 / a product of outcomes lies in
  the ring stabilizer group iff it commutes with every ring generator (each ring's group is maximal
  isotropic): a sparse GF(2) condition.
* 檢查算子 = 每個單位立方體（及沿各軸兩個立方體）視窗內的解，依權重貪婪地取一組基底；每個結果最多
  屬於兩個檢查算子時即為 syndrome 圖（屬於一個 = 接到邊界節點）/ checks are the solutions inside
  unit-cube (and two-cube) windows, a basis chosen greedily by weight; with every outcome in at most
  two checks this is a syndrome graph.
* port 以「完美讀出」的虛擬單 qubit 結果（X 與 Z，無錯誤）處理（Bombin 2023 §VII.A 的模擬設定）；
  全域解空間中不屬於檢查算子張成的部分 = 邏輯 membrane（correlator）/ ports use fictitious perfect
  single-qubit outcomes (the paper's simulation convention); solutions outside the span of the checks
  are the logical membranes.
* 每個 membrane 在每個 port 上的邏輯 Pauli 由它在該 port 的虛擬結果（依顏色）是否非平凡決定；顏色
  與 X̄／Z̄ 的對應由同長度的 identity 區塊校準（``_port_x_color``）/ the logical Pauli of a membrane
  at a port follows from which colour of its port part is nontrivial; the colour ↔ X̄ convention is
  calibrated on identity blocks.
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from qcsope.qec.errors import ERASE, FLIP
from qcsope.qec.graph import SyndromeGraph

__all__ = [
    "BlockErrorModel",
    "FusionNetwork",
    "LogicalBlock",
    "Outcome",
    "block_error_model",
    "build_block",
    "cnot_block",
    "fusion_network",
    "hadamard_block",
    "identity_block",
    "measure_block",
    "nearest_links",
    "phase_block",
    "sample_block_channel",
    "sample_block_readout",
]

Vertex = tuple[int, int, int]
_AXES: tuple[Vertex, ...] = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
_PAULIS = "IXYZ"

# 立方體檢查算子的形狀（由單位立方體的 GF(2) 解得到）：立方體最小角 c 的 12 條邊 (o, 軸) 各用 XX 或 ZZ
# The bulk cube check (solved once by GF(2) on a unit cube): which outcome each of the 12 edges uses.
_CUBE: dict[tuple[Vertex, int], str] = {
    ((0, 0, 0), 0): "Z",
    ((0, 0, 0), 1): "X",
    ((0, 0, 0), 2): "Z",
    ((0, 0, 1), 0): "X",
    ((0, 0, 1), 1): "Z",
    ((0, 1, 0), 0): "X",
    ((0, 1, 0), 2): "X",
    ((0, 1, 1), 0): "Z",
    ((1, 0, 0), 1): "Z",
    ((1, 0, 0), 2): "X",
    ((1, 0, 1), 1): "X",
    ((1, 1, 0), 2): "Z",
}


def _add(a: Vertex, b: Vertex, s: int = 1) -> Vertex:
    return (a[0] + s * b[0], a[1] + s * b[1], a[2] + s * b[2])


def edge_color(u: Vertex, axis: int, pauli: str) -> int:
    """邊 (u, axis) 上 XX 或 ZZ 結果所屬 syndrome 圖的顏色（立方體座標和的奇偶）/ the colour (cube parity)
    of the XX or ZZ outcome on the template edge from u along ``axis``."""
    others = [b for b in range(3) if b != axis]
    for s0 in (0, 1):
        for s1 in (0, 1):
            o = [0, 0, 0]
            o[others[0]], o[others[1]] = s0, s1
            if _CUBE[(o[0], o[1], o[2]), axis] == pauli:
                c = _add(u, (o[0], o[1], o[2]), -1)
                return (c[0] + c[1] + c[2]) % 2
    raise AssertionError("unreachable")


def basis_for_color(u: Vertex, axis: int, color: int) -> str:
    """邊界上的懸空 qubit：要保留顏色 ``color`` 的檢查算子時的量測基底 / the single-qubit basis of a
    dangling qubit that keeps the ``color`` checks complete (a boundary of the other colour)."""
    return "X" if edge_color(u, axis, "X") == color else "Z"


# --------------------------------------------------------------------------------------- network
@dataclass(frozen=True, slots=True)
class Outcome:
    """一個量測結果 / one measurement outcome.

    Attributes:
        qubits: 作用的 qubit / qubits it acts on.
        pauli: ``X``、``Y`` 或 ``Z``（fusion 為 XX／ZZ）/ the Pauli (two-qubit for fusions).
        kind: ``fusion``、``single`` 或 ``port``（port 的虛擬完美結果）/ kind.
        unit: fusion 編號或單 qubit 量測編號（抽樣單元）；port 為 −1 / sampling unit.
        color: 所屬 syndrome 圖的顏色（Y 結果為 −1）/ colour of its syndrome graph (−1 for Y).
        port: port 名稱 / port name.
        where: (ring 位置, qubit 方向) / location.
        long: 跨過 domain wall 的次近鄰 fusion（光子多延遲一層）/ a next-nearest fusion across a
            domain wall (one extra layer of delay).
    """

    qubits: tuple[int, ...]
    pauli: str
    kind: Literal["fusion", "single", "port"]
    unit: int
    color: int
    port: str = ""
    where: tuple[Vertex, int] = ((0, 0, 0), 0)
    long: bool = False


@dataclass(frozen=True, slots=True)
class FusionNetwork:
    """6-ring fusion 網路與其所有結果 / a 6-ring fusion network with all its outcomes."""

    verts: tuple[Vertex, ...]
    outcomes: tuple[Outcome, ...]
    n_fusions: int
    n_singles: int
    _vid: Mapping[Vertex, int] = field(default_factory=dict, repr=False, compare=False)

    @property
    def n_qubits(self) -> int:
        return 6 * len(self.verts)

    def ring_of(self, v: Vertex) -> int:
        return self._vid[v]


FaceRule = Callable[[Vertex, int], tuple[str, object]]


def nearest_links(
    verts: Sequence[Vertex], skip: Callable[[Vertex, int], bool] | None = None
) -> dict[tuple[Vertex, int], tuple[Vertex, int]]:
    """最近鄰 fusion（雙向字典）；``skip(v, axis)`` 為 True 時不連 / nearest-neighbour fusions."""
    vs = set(verts)
    links: dict[tuple[Vertex, int], tuple[Vertex, int]] = {}
    for v in verts:
        for a in range(3):
            w = _add(v, _AXES[a])
            if w in vs and not (skip is not None and skip(v, a)):
                links[(v, a)] = (w, a + 3)
                links[(w, a + 3)] = (v, a)
    return links


def fusion_network(
    verts: Sequence[Vertex],
    links: Mapping[tuple[Vertex, int], tuple[Vertex, int]],
    face_rule: FaceRule,
) -> FusionNetwork:
    """由 ring 位置、fusion 與懸空 qubit 規則建立網路 / build a network.

    ``face_rule(v, i)`` 對每個懸空 qubit 回傳 ``("port", 名稱)``、``("keep", 顏色)``（以
    :func:`basis_for_color` 選基底）或 ``("basis", "X"|"Y"|"Z")`` / for every dangling qubit returns a
    port, a boundary keeping one colour, or an explicit basis.
    """
    vs = tuple(sorted(verts))
    vid = {v: k for k, v in enumerate(vs)}
    outs: list[Outcome] = []
    nf = ns = 0
    seen: set[tuple[Vertex, int]] = set()
    for v in vs:
        for i in range(6):
            if (v, i) in links:
                w, j = links[(v, i)]
                if (w, j) in seen:
                    continue
                seen.add((v, i))
                qa, qb = 6 * vid[v] + i, 6 * vid[w] + j
                u, a = (v, i) if i < 3 else (w, j)
                long = a >= 3 or _add(u, _AXES[a]) != (w if i < 3 else v)
                if long:  # 非最近鄰（domain wall）：名義顏色 XX → 0、ZZ → 1 / nominal colours
                    cx, cz = 0, 1
                else:
                    cx, cz = edge_color(u, a, "X"), edge_color(u, a, "Z")
                outs.append(Outcome((qa, qb), "X", "fusion", nf, cx, where=(v, i), long=long))
                outs.append(Outcome((qa, qb), "Z", "fusion", nf, cz, where=(v, i), long=long))
                nf += 1
                continue
            rule, arg = face_rule(v, i)
            a = i % 3
            u = v if i < 3 else _add(v, _AXES[a], -1)
            q = 6 * vid[v] + i
            if rule == "port":
                for b in "XZ":
                    outs.append(Outcome((q,), b, "port", -1, edge_color(u, a, b), str(arg), (v, i)))
            elif rule == "keep":
                b = basis_for_color(u, a, int(arg))  # type: ignore[call-overload]
                outs.append(Outcome((q,), b, "single", ns, int(arg), where=(v, i)))  # type: ignore[call-overload]
                ns += 1
            elif rule == "basis":
                b = str(arg)
                c = edge_color(u, a, b) if b in "XZ" else -1
                outs.append(Outcome((q,), b, "single", ns, c, where=(v, i)))
                ns += 1
            else:
                raise ValueError(f"unknown face rule {rule!r}")
    return FusionNetwork(vs, tuple(outs), nf, ns, vid)


# ------------------------------------------------------------------------------------ GF(2) core
def _ring_constraint_columns(net: FusionNetwork) -> list[int]:
    """每個結果一欄：與每個 ring 穩定子生成元的辛內積（列 = 6·ring + 生成元）/ one column per outcome:
    its symplectic products with every ring generator."""
    cols: list[int] = []
    for o in net.outcomes:
        c = 0
        for q in o.qubits:
            r, i = divmod(q, 6)
            # 生成元 g_k = Z_{k−1} X_k Z_{k+1}；單 qubit Pauli P_i 與 g_k 的對易性 / commutation per qubit
            for k in (i - 1, i, i + 1):
                kk = k % 6
                gx = kk == i  # g_k 在 qubit i 上是 X（k = i）或 Z（k = i ± 1）
                px, pz = o.pauli in "XY", o.pauli in "ZY"
                anti = (px and not gx) or (pz and gx)
                if anti:
                    c ^= 1 << (6 * r + kk)
        cols.append(c)
    return cols


def _nullspace(cols: Sequence[int]) -> list[int]:
    """GF(2) 零空間：回傳欄的組合（以欄索引為位元的整數）/ combinations of columns summing to zero."""
    piv: dict[int, tuple[int, int]] = {}
    null: list[int] = []
    for j, c in enumerate(cols):
        comb = 1 << j
        while c:
            hb = c.bit_length() - 1
            if hb in piv:
                pv, pc = piv[hb]
                c ^= pv
                comb ^= pc
            else:
                piv[hb] = (c, comb)
                break
        else:
            null.append(comb)
    return null


class _Span:
    """GF(2) 子空間（最高位元消去）/ a GF(2) span with highest-bit pivots."""

    def __init__(self) -> None:
        self.piv: dict[int, int] = {}

    def reduce(self, x: int) -> int:
        while x:
            hb = x.bit_length() - 1
            p = self.piv.get(hb)
            if p is None:
                return x
            x ^= p
        return 0

    def add(self, x: int) -> bool:
        r = self.reduce(x)
        if r:
            self.piv[r.bit_length() - 1] = r
            return True
        return False


def _local_solutions(net: FusionNetwork, cols: Sequence[int], window: Sequence[Vertex]) -> set[int]:
    rings = {net.ring_of(v) for v in window if v in net._vid}
    if not rings:
        return set()
    idx = [k for k, o in enumerate(net.outcomes) if all(q // 6 in rings for q in o.qubits)]
    sols = _nullspace([cols[k] for k in idx])
    basis: list[int] = []
    for s in sols:
        x = 0
        for t, k in enumerate(idx):
            if s >> t & 1:
                x |= 1 << k
        basis.append(x)
    out: set[int] = set()
    for m in range(1, 1 << len(basis)):
        x = 0
        for t, b in enumerate(basis):
            if m >> t & 1:
                x ^= b
        out.add(x)
    return out


def derive_checks(net: FusionNetwork, sizes: Sequence[Vertex] = ((1, 1, 1),)) -> list[int]:
    """局部檢查算子（每個為結果索引的位元集合）；``sizes`` 為視窗的立方體數（跨 domain wall 的檢查算子
    需要沿牆法向兩個立方體）/ local check generators; ``sizes`` are the window sizes in cubes (checks
    across a domain wall need two cubes along its normal)."""
    cols = _ring_constraint_columns(net)
    arr = np.asarray(net.verts)
    lo, hi = arr.min(axis=0) - 1, arr.max(axis=0) + 1
    cand: set[int] = set()
    for c in itertools.product(*(range(int(lo[k]), int(hi[k]) + 1) for k in range(3))):
        cv: Vertex = (c[0], c[1], c[2])
        for sz in sizes:
            win = [
                _add(cv, (a, b, e))
                for a in range(sz[0] + 1)
                for b in range(sz[1] + 1)
                for e in range(sz[2] + 1)
            ]
            cand |= _local_solutions(net, cols, win)
    span = _Span()
    chosen: list[int] = []
    for x in sorted(cand, key=lambda b: (bin(b).count("1"), b)):
        if span.add(x):
            chosen.append(x)
    return chosen


def logical_membranes(net: FusionNetwork, checks: Sequence[int]) -> list[int]:
    """全域解空間中不在檢查算子張成內的部分（邏輯 membrane 的代表）/ membrane representatives."""
    span = _Span()
    for c in checks:
        span.add(c)
    out: list[int] = []
    for g in _nullspace(_ring_constraint_columns(net)):
        r = span.reduce(g)
        if r:
            span.piv[r.bit_length() - 1] = r
            out.append(g)
    return out


# ---------------------------------------------------------------------------------------- blocks
@dataclass(frozen=True, slots=True)
class LogicalBlock:
    """一個邏輯區塊的 syndrome 圖與 correlator / the syndrome graph and correlators of a logical block.

    Attributes:
        name, d: 名稱與碼距 / name and distance.
        net: fusion 網路 / the fusion network.
        graph: syndrome 圖（``logical_cuts`` = 每個 membrane 在實際結果上的遮罩）/ syndrome graph; the
            logical cuts are the membrane masks on real outcomes.
        edge_outcome: int64[E] 每條邊對應的結果索引 / outcome index of every edge.
        correlators: 每個 membrane 在各 port 的邏輯 Pauli / the logical Pauli of each membrane per port.
        inputs, outputs: port 名稱（輸出順序 = 輸出 Pauli 字串的 qubit 順序）/ port names.
        layers: 時間方向的層數（區塊持續時間 = layers × 層週期）/ layers along time.
        undetected: 不屬於任何檢查算子、也不在任何 membrane 中的結果數 / outcomes in no check and no
            membrane (irrelevant to decoding).
    """

    name: str
    d: int
    net: FusionNetwork
    graph: SyndromeGraph
    edge_outcome: NDArray[np.int64]
    correlators: tuple[Mapping[str, str], ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    layers: int
    undetected: int

    def distance(self) -> int:
        return self.graph.distance()

    def stabilizer_strings(self) -> list[str]:
        """每個 correlator 為 "輸入 → 輸出" 字串（例如 ``XI -> XX``）/ correlators as strings."""
        out = []
        for c in self.correlators:
            a = "".join(c.get(p, "I") for p in self.inputs)
            b = "".join(c.get(p, "I") for p in self.outputs)
            out.append(f"{a} -> {b}")
        return out

    def output_error(self, flipped: NDArray[np.bool_]) -> NDArray[np.int64]:
        """bool[S, K] 被翻轉的 membrane → 輸出上的 Pauli 錯誤（每個 qubit 0..3 = I, X, Y, Z）。
        Flipped membranes → the Pauli error on the outputs (per qubit 0..3 = I, X, Y, Z)."""
        table = self._decode_table()
        key = np.asarray(flipped, dtype=np.int64) @ (1 << np.arange(flipped.shape[1], dtype=np.int64))
        return table[key]

    def _decode_table(self) -> NDArray[np.int64]:
        n = len(self.outputs)
        k = len(self.correlators)
        table = np.full((1 << k, n), -1, dtype=np.int64)
        for labels in itertools.product(range(4), repeat=n):
            bits = 0
            for j, c in enumerate(self.correlators):
                anti = 0
                for q, p in enumerate(self.outputs):
                    anti ^= _anticommute(labels[q], _PAULIS.index(c.get(p, "I")))
                bits |= anti << j
            if table[bits, 0] >= 0:
                raise ValueError("correlators do not determine the output Pauli uniquely")
            table[bits] = labels
        if (table < 0).any():
            raise ValueError("membrane flips not all reachable by an output Pauli")
        return table


def _anticommute(a: int, b: int) -> int:
    return int(a != 0 and b != 0 and a != b)


def _port_x_color(net: FusionNetwork, port: str) -> int:
    """標準 port（±y 面保留顏色 0）的 X̄ 顏色 = 0：X̄ membrane 在所有 port 上都由顏色 0 的虛擬結果構成，
    與 port 所在層的奇偶無關（以 d = 2、3 與長度 2–5 的 identity 區塊驗證）。
    The X̄ colour of a standard port (±y faces keep colour 0) is 0 at every port, independent of the
    layer parity (verified on identity blocks)."""
    if not any(o.kind == "port" and o.port == port for o in net.outcomes):
        raise KeyError(port)
    return 0


def build_block(
    name: str,
    d: int,
    net: FusionNetwork,
    inputs: Sequence[str],
    outputs: Sequence[str],
    layers: int,
    x_color: Mapping[str, int] | None = None,
    windows: Sequence[Vertex] = ((1, 1, 1),),
) -> LogicalBlock:
    """推導檢查算子、membrane 與 correlator，建立區塊 / derive checks, membranes and correlators."""
    checks = derive_checks(net, windows)
    membranes = logical_membranes(net, checks)
    real = [k for k, o in enumerate(net.outcomes) if o.kind != "port"]
    member: dict[int, list[int]] = {k: [] for k in real}
    for ci, chk in enumerate(checks):
        x = chk
        while x:
            k = (x & -x).bit_length() - 1
            x &= x - 1
            if k in member:
                member[k].append(ci)
    nb = len(checks)
    edges: list[tuple[int, int]] = []
    ek: list[int] = []
    undetected = 0
    for k in real:
        m = member[k]
        if len(m) > 2:
            raise ValueError(f"{name}: outcome {k} in {len(m)} checks (not a graph)")
        if not m:
            if any(g >> k & 1 for g in membranes):
                raise ValueError(f"{name}: undetectable outcome {k} lies on a membrane (distance 1)")
            undetected += 1
            continue
        edges.append((m[0], m[1] if len(m) == 2 else nb))
        ek.append(k)
    # port 上每個顏色的虛擬結果：membrane 在該處是否非平凡 / nontrivial port parts per colour
    groups: dict[tuple[str, int], int] = {}
    for k, o in enumerate(net.outcomes):
        if o.kind == "port":
            groups[(o.port, o.color)] = groups.get((o.port, o.color), 0) | (1 << k)
    spans: dict[tuple[str, int], _Span] = {}
    for key, mask in groups.items():
        sp = _Span()
        for chk in checks:
            sp.add(chk & mask)
        spans[key] = sp
    xc = {p: (x_color or {}).get(p, _port_x_color(net, p)) for p in (*inputs, *outputs)}
    corr: list[dict[str, str]] = []
    for g in membranes:
        c: dict[str, str] = {}
        for p in (*inputs, *outputs):
            hx = bool(spans[(p, xc[p])].reduce(g & groups[(p, xc[p])])) if (p, xc[p]) in groups else False
            hz = (
                bool(spans[(p, 1 - xc[p])].reduce(g & groups[(p, 1 - xc[p])]))
                if (p, 1 - xc[p]) in groups
                else False
            )
            # X̄ 顏色部分非平凡 = membrane 帶 X̄ / a nontrivial X̄-colour part carries X̄
            c[p] = {(False, False): "I", (True, False): "X", (False, True): "Z", (True, True): "Y"}[(hx, hz)]
        corr.append(c)
    masks = np.asarray([[bool(g >> k & 1) for k in ek] for g in membranes], dtype=bool).reshape(
        len(membranes), len(ek)
    )
    graph = SyndromeGraph(
        n_nodes=nb,
        edges=np.asarray(edges, dtype=np.int64).reshape(-1, 2),
        edge_fusion=np.asarray([max(net.outcomes[k].unit, 0) for k in ek], dtype=np.int64),
        logical_cuts=masks,
        edge_type=np.asarray([0 if net.outcomes[k].kind == "fusion" else 1 for k in ek], dtype=np.int64),
        shape=(nb,),
        has_boundary=True,
        name=f"block:{name}(d={d})",
    )
    return LogicalBlock(
        name,
        d,
        net,
        graph,
        np.asarray(ek, dtype=np.int64),
        tuple(corr),
        tuple(inputs),
        tuple(outputs),
        layers,
        undetected,
    )


def _standard_faces(v: Vertex, i: int) -> tuple[str, object]:
    """標準 patch：±y 面保留顏色 0，±z 面保留顏色 1 / standard patch boundaries."""
    return ("keep", 0) if i % 3 == 1 else ("keep", 1)


def identity_block(d: int, layers: int | None = None) -> LogicalBlock:
    """d × d patch 經過 ``layers`` 層（預設 d）/ a d × d patch carried through ``layers`` layers."""
    t = d if layers is None else layers
    if max(t, d) < 3:
        raise ValueError(
            "區塊需大於單位立方體視窗（d 或 layers ≥ 3）/ block must exceed the unit-cube window"
        )
    verts = [(x, y, z) for x in range(t) for y in range(d) for z in range(d)]

    def rule(v: Vertex, i: int) -> tuple[str, object]:
        if i % 3 == 0:
            return ("port", "in" if i == 3 else "out")
        return _standard_faces(v, i)

    net = fusion_network(verts, nearest_links(verts), rule)
    return build_block("identity", d, net, ("in",), ("out",), t)


def measure_block(d: int, basis: str = "Z", layers: int = 1) -> LogicalBlock:
    """邏輯量測：d × d patch 從輸入 port 走 ``layers`` 層後以時間方向的開放邊界結束（最後一層的 qubit
    逐一單 qubit 量測，保留 ``basis`` 對應的顏色）；唯一的 membrane 就是被量測的邏輯算符，其值由實際
    結果讀出，解碼後的翻轉就是讀出錯誤。d < 3 時層數至少 3（單位立方體視窗）。
    Logical measurement: a d × d patch from the input port through ``layers`` layers, ended by a
    time-like open boundary (the last layer's qubits measured one by one, keeping the colour of
    ``basis``); its single membrane is the measured logical operator, read from real outcomes, and a
    flip after decoding is a readout error. For d < 3 at least 3 layers (the unit-cube window).
    """
    if basis not in ("X", "Z"):
        raise ValueError("basis must be 'X' or 'Z'")
    t = max(1, layers) if d >= 3 else max(3, layers)
    color = 0 if basis == "X" else 1  # X̄ = 顏色 0 的 membrane / X̄ is the colour-0 membrane
    verts = [(x, y, z) for x in range(t) for y in range(d) for z in range(d)]

    def rule(v: Vertex, i: int) -> tuple[str, object]:
        if i == 3:
            return ("port", "in")
        if i == 0:
            return ("keep", color)
        return _standard_faces(v, i)

    net = fusion_network(verts, nearest_links(verts), rule)
    blk = build_block(f"measure_{basis.lower()}", d, net, ("in",), (), t)
    if [c.get("in") for c in blk.correlators] != [basis]:
        raise RuntimeError(f"measure block reads {blk.correlators}, expected {basis}")
    return blk


def cnot_block(d: int) -> LogicalBlock:
    """Lattice-surgery CNOT（控制 C、目標 T、輔助 A；2d 層）/ lattice-surgery CNOT over 2d layers.

    平面配置（y, z）：C = [0, d) × [0, d)、A = [d, 2d) × [0, d)、T = [d, 2d) × [d, 2d)。前 d 層 C 與 A
    沿 y 合併（Z̄_C Z̄_A 量測），後 d 層 A 與 T 沿 z 合併（X̄_A X̄_T 量測）；A 在開始時以時間邊界製備
    （|+⟩）、結束時量測（Z 基底）。correlator 由 membrane 推導並在測試中檢查為 CNOT。
    Layout C, A, T in the (y, z) plane; C–A merged for the first d layers (Z̄_C Z̄_A), A–T for the
    last d layers (X̄_A X̄_T); A is prepared and measured by time boundaries. The correlators come
    from the membranes and are checked to be a CNOT in the tests.
    """
    t = 2 * d

    def tile(y: int, z: int) -> str:
        if y < d and z < d:
            return "C"
        if d <= y < 2 * d and z < d:
            return "A"
        if d <= y < 2 * d and d <= z < 2 * d:
            return "T"
        return ""

    verts = [(x, y, z) for x in range(t) for y in range(2 * d) for z in range(2 * d) if tile(y, z)]

    def skip(v: Vertex, a: int) -> bool:
        w = _add(v, _AXES[a])
        pair = {tile(v[1], v[2]), tile(w[1], w[2])}
        if len(pair) == 1:
            return False
        if pair == {"C", "A"}:
            return v[0] >= d
        if pair == {"A", "T"}:
            return v[0] < d
        return True

    def rule(v: Vertex, i: int) -> tuple[str, object]:
        tl = tile(v[1], v[2])
        if i % 3 == 0:
            if tl == "A":
                return ("keep", 0 if i == 3 else 1)
            return ("port", tl + ("_in" if i == 3 else "_out"))
        return _standard_faces(v, i)

    net = fusion_network(verts, nearest_links(verts, skip), rule)
    return build_block("cnot", d, net, ("C_in", "T_in"), ("C_out", "T_out"), t)


def hadamard_block(d: int, layers: int | None = None) -> LogicalBlock:
    """橫向 H：時間方向的 domain wall（Bombin 2023 §VII.B）/ transversal H as a time-like domain wall.

    在第 1 層移除一整層 ring，兩側的 ring 沿 x 直接 fusion（次近鄰）；primal 與 dual 在牆兩側互換。
    邊界在牆後依新的奇偶延續（Bombin 2023 對 planar code 的 H 另以角線旋轉把 patch 轉回原方向；
    這裡依該文「可以在古典上記錄 patch 的旋轉並補償」只做牆本身）。port 的邏輯 Pauli 以顏色命名
    （X̄ = 顏色 0 的 membrane），與 patch 方向無關。
    One layer of rings is removed and its neighbours fuse directly across it; primal and dual swap
    across the wall. The boundaries continue in the new parity; the paper's corner rotation back to
    the input orientation is replaced by classically tracking the rotation, as the paper allows.
    """
    t = max(d, 3) if layers is None else layers
    if t < 3:
        raise ValueError("layers ≥ 3（視窗不可容納整個 membrane）/ layers must be ≥ 3")
    xw = 1
    verts = [(x, y, z) for x in range(t + 1) for y in range(d) for z in range(d) if x != xw]
    links = nearest_links(verts)
    for y in range(d):
        for z in range(d):
            a, b = (xw - 1, y, z), (xw + 1, y, z)
            links[(a, 0)] = (b, 3)
            links[(b, 3)] = (a, 0)

    def rule(v: Vertex, i: int) -> tuple[str, object]:
        if i % 3 == 0:
            return ("port", "in" if i == 3 else "out")
        kind, col = _standard_faces(v, i)
        return (kind, (int(col) ^ 1) if v[0] > xw else col)  # type: ignore[call-overload]

    net = fusion_network(verts, links, rule)
    return build_block("h", d, net, ("in",), ("out",), t, windows=((1, 1, 1), (2, 1, 1)))


def phase_block(d: int) -> LogicalBlock:
    """相位閘 S：輔助 patch 中的 domain wall 與 twist（Bombin 2023 Fig. 8、App. F）/ the phase gate.

    資料 patch P（y < d）帶著 port 走 2d 層；其下的輔助 patch Q（d ≤ y < 2d）與 P 合併。Q 在第 d 層
    有一道時間方向的 domain wall（移除該層 ring，兩側沿 x 次近鄰 fusion）；牆的上緣（P/Q 交界）是
    twist：P 中指向牆的 qubit 以 Y 量測。Q 的邊界顏色依論文 template：牆前前面與底面保留顏色 0、
    背面保留 1，牆後互換；Q 在兩端以顏色 0 初始化／量測。結果的 correlator 為 ⟨X→Y, Z→Z⟩
    （S 或 S†，差一個 Pauli，由 frame 吸收），體積 2d²×2d = 4d³。
    Data patch P (y < d) carries the ports through 2d layers; the ancilla patch Q below it merges
    with P. Q has a time-like domain wall at layer d (that ring layer removed, next-nearest x fusions
    across it); the wall's upper edge at the P/Q interface is a twist, where P's qubits pointing into
    the wall are measured in Y. Q's boundary colours follow the paper's template (front and bottom
    keep 0 and back keeps 1 before the wall, swapped after); Q is prepared and measured keeping colour
    0. The correlators are ⟨X→Y, Z→Z⟩ (S or S†, a Pauli apart, absorbed by the frame); volume 4d³.
    """
    if d < 2:
        raise ValueError("d ≥ 2")
    t, xw = 2 * d, d
    verts = [(x, y, z) for x in range(t) for y in range(2 * d) for z in range(d) if not (x == xw and y >= d)]
    links = nearest_links(verts)
    for y in range(d, 2 * d):
        for z in range(d):
            a, b = (xw - 1, y, z), (xw + 1, y, z)
            links[(a, 0)] = (b, 3)
            links[(b, 3)] = (a, 0)

    def rule(v: Vertex, i: int) -> tuple[str, object]:
        x, y, _ = v
        axis = i % 3
        if y < d:  # P
            if axis == 0:
                return ("port", "in" if i == 3 else "out")
            if i == 1:  # 指向牆（twist）；其他 +y qubit 都與 Q fusion / into the wall: the twist
                return ("basis", "Y")
            return _standard_faces(v, i)
        before = x < xw
        if axis == 0:  # Q 的時間端 / Q's time ends
            return ("keep", 0)
        if axis == 1:  # 底面 / bottom face
            return ("keep", 0 if before else 1)
        front = i == 5
        return ("keep", int(front != before))

    net = fusion_network(verts, links, rule)
    return build_block(
        "s", d, net, ("in",), ("out",), t, windows=((1, 1, 1), (2, 1, 1), (1, 2, 1), (2, 2, 1))
    )


# ------------------------------------------------------------------------------------- sampling
@dataclass(frozen=True, slots=True)
class BlockErrorModel:
    """區塊結果的錯誤模型 / the outcome error model of a block.

    Attributes:
        joint: float[3, 3] fusion 兩個結果（顏色 0, 顏色 1）的聯合分佈 / joint of a fusion's colour-0
            and colour-1 outcomes.
        single: (p_erase, p_flip | 未抹除) 單 qubit 量測 / single-qubit measurement rates.
        groups: 整個 shot 共用的群組 (p_event, effect, p_conditional, 顏色 或 −1 = 全部, 是否以 fusion
            為單元) / shot-wide groups.
        joint_long: float[3, 3] 跨 domain wall 的次近鄰 fusion（``Outcome.long``，依賴光子多緩衝一層）
            的聯合分佈；None = 與 ``joint`` 相同（SPEC-QEC-009）/ joint of the next-nearest fusions
            across a domain wall, whose dependent photon is buffered one extra layer.
    """

    joint: NDArray[np.float64]
    single: tuple[float, float]
    groups: tuple[tuple[float, str, float, int, bool], ...] = ()
    joint_long: NDArray[np.float64] | None = None
    #: 每個群組在 ``Outcome.long`` fusion 上的條件機率（依 ``long_lem`` 的群組；None = 與 ``groups``
    #: 相同）/ each group's conditional probability on the ``Outcome.long`` fusions (from the
    #: ``long_lem`` groups; None = as ``groups``).
    groups_long_conditional: tuple[float, ...] | None = None

    def edge_weights(self, block: LogicalBlock) -> NDArray[np.float64]:
        """非抹除邊的 log-likelihood 權重 log((1−p)/p)（p = 該結果未抹除時的翻轉率；長程 fusion 用
        ``joint_long``）/ log-likelihood weights of non-erased edges (``joint_long`` for long fusions)."""

        def flip_rate(j: NDArray[np.float64], color: int) -> float:
            m = j.sum(axis=1) if color != 1 else j.sum(axis=0)
            return float(m[FLIP] / max(1e-300, m[0] + m[FLIP]))

        jl = self.joint if self.joint_long is None else self.joint_long
        out = []
        for k in block.edge_outcome:
            o = block.net.outcomes[k]
            if o.kind == "fusion":
                p = flip_rate(jl if o.long else self.joint, o.color)
            elif o.kind == "single":
                p = self.single[1]
            else:
                p = 0.0  # port：虛擬的完美結果 / ports: virtual perfect outcomes
            p = min(max(p, 1e-12), 0.5 - 1e-12)
            out.append(math.log((1.0 - p) / p))
        return np.asarray(out, dtype=np.float64)


def block_error_model(lem: object, long_lem: object | None = None) -> BlockErrorModel:
    """由記憶實驗的 :class:`~qcsope.qec.errors.LatticeErrorModel` 取 fusion 聯合分佈（對 fusion 平均）、
    單 qubit 量測用該 fusion 結果的邊際，並轉移整片晶格共用的群組 / from a memory-experiment lattice
    model: the fusion joint averaged over fusions, single measurements given an outcome marginal,
    and the lattice-wide groups transferred.

    ``long_lem``：同一晶格、緩衝時間多一個層週期的模型，用於 ``Outcome.long`` 的 fusion（§14.2：延遲線
    損耗依光子實際延遲）/ the same lattice with one more layer period of buffering, used for the
    ``Outcome.long`` fusions (§14.2: delay-line loss follows the actual delay)."""
    from qcsope.qec.errors import LatticeErrorModel

    if not isinstance(lem, LatticeErrorModel):
        raise TypeError("lem must be a LatticeErrorModel")
    j = np.asarray(lem.joint, dtype=float).mean(axis=0)
    j_long = None
    if long_lem is not None:
        if not isinstance(long_lem, LatticeErrorModel):
            raise TypeError("long_lem must be a LatticeErrorModel")
        j_long = np.asarray(long_lem.joint, dtype=float).mean(axis=0)
    m = 0.5 * (j.sum(axis=1) + j.sum(axis=0))
    pe = float(m[ERASE])
    pf = float(m[FLIP] / max(1e-300, m[0] + m[FLIP]))
    lat = lem.lattice
    ep = lat.primal.n_edges
    groups = []
    for g in lem.groups:
        edges = np.asarray(g.edges)
        if len(edges) == lat.n_edges:
            col = -1
        elif len(edges) == ep and int(np.min(edges)) == 0:
            col = 0
        elif len(edges) == lat.dual.n_edges and int(np.min(edges)) == ep:
            col = 1
        else:
            raise ValueError(f"group {g.cause} is not lattice-wide; cannot transfer to a block")
        # 逐 fusion 的條件機率對 fusion 平均（與 joint 一致）/ per-fusion values averaged like the joint
        c = float(np.mean(g.unit_conditional()))
        groups.append((float(g.p_event), str(g.effect), c, col, g.units is not None))
    long_c: tuple[float, ...] | None = None
    if isinstance(long_lem, LatticeErrorModel):
        # 緩衝較久的光子：同一群組（依原因與效應配對）的條件機率取自 long_lem / photons buffered
        # longer: each group's conditional probability comes from long_lem (matched by cause/effect)
        by_key = {
            (str(g.cause), str(g.effect)): float(np.mean(g.unit_conditional())) for g in long_lem.groups
        }
        long_c = tuple(
            by_key.get((str(g.cause), str(g.effect)), c[2]) for g, c in zip(lem.groups, groups, strict=True)
        )
    return BlockErrorModel(j, (pe, pf), tuple(groups), j_long, long_c)


def _sample_outcomes(
    block: LogicalBlock, model: BlockErrorModel, shots: int, rng: np.random.Generator
) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
    net = block.net
    outs = [net.outcomes[k] for k in block.edge_outcome]
    e = len(outs)
    erased = np.zeros((shots, e), dtype=bool)
    flips = np.zeros((shots, e), dtype=bool)
    # fusion：依 (顏色 0, 顏色 1) 聯合分佈 / fusions from the joint
    fus = [t for t, o in enumerate(outs) if o.kind == "fusion"]
    unit_cols: dict[int, list[int]] = {}
    for t in fus:
        unit_cols.setdefault(outs[t].unit, []).append(t)
    units = sorted(unit_cols)
    if units:
        cdf = np.cumsum(model.joint.reshape(9))
        cdf[-1] = 1.0
        jl = model.joint if model.joint_long is None else model.joint_long
        cdf_long = np.cumsum(jl.reshape(9))
        cdf_long[-1] = 1.0
        is_long = np.array([any(outs[t].long for t in unit_cols[u]) for u in units])
        u01 = rng.random((shots, len(units)))
        cat = np.where(
            is_long[None, :],
            np.searchsorted(cdf_long, u01, side="right"),
            np.searchsorted(cdf, u01, side="right"),
        )
        st = (cat // 3, cat % 3)
        for ui, u in enumerate(units):
            for t in unit_cols[u]:
                c = outs[t].color
                s = st[0][:, ui] if c != 1 else st[1][:, ui]
                erased[:, t] = s == ERASE
                flips[:, t] = s == FLIP
    sg = [t for t, o in enumerate(outs) if o.kind == "single"]
    if sg:
        pe, pf = model.single
        er = rng.random((shots, len(sg))) < pe
        erased[:, sg] = er
        flips[:, sg] = (~er) & (rng.random((shots, len(sg))) < pf)
    colors = np.asarray([o.color for o in outs])
    unit_id = np.asarray([o.unit if o.kind == "fusion" else -1 - o.unit for o in outs])
    out_long = np.asarray([o.kind == "fusion" and bool(o.long) for o in outs], dtype=bool)
    long_c = model.groups_long_conditional
    for gi, (p_event, effect, p_cond, col, by_unit) in enumerate(model.groups):
        fire = rng.random(shots) < p_event
        if not fire.any():
            continue
        sel = np.flatnonzero((colors == col) | (col == -1))
        rows = np.flatnonzero(fire)
        pc = np.where(out_long[sel], p_cond if long_c is None else long_c[gi], p_cond)
        if by_unit:
            uu, inv = np.unique(unit_id[sel], return_inverse=True)
            pu = np.zeros(len(uu))
            np.maximum.at(pu, inv, pc)
            hit = (rng.random((len(rows), len(uu))) < pu[None, :])[:, inv]
        else:
            hit = rng.random((len(rows), len(sel))) < pc[None, :]
        if effect == "erase":
            erased[np.ix_(rows, sel)] |= hit
        elif effect == "flip":
            flips[np.ix_(rows, sel)] ^= hit
        else:
            which = rng.random(hit.shape) < 0.5
            erased[np.ix_(rows, sel)] |= hit & which
            flips[np.ix_(rows, sel)] ^= hit & ~which
    flips = np.where(erased, rng.random((shots, e)) < 0.5, flips)
    return erased, flips


def sample_block_readout(
    block: LogicalBlock,
    model: BlockErrorModel,
    decoder: object,
    shots: int,
    rng: np.random.Generator,
) -> tuple[float, int]:
    """量測區塊（無輸出 port）：抽樣、解碼，回傳被量測的邏輯值翻轉的機率與 shot 數 / for a measurement
    block (no outputs): sample, decode and return the probability that the measured logical value
    flips."""
    from qcsope.qec.decoders import Decoder, decode_batch

    if not isinstance(decoder, Decoder):
        raise TypeError("decoder must be a Decoder")
    if block.outputs or len(block.correlators) != 1:
        raise ValueError("a readout block has no outputs and one membrane / 讀出區塊須無輸出、一個 membrane")
    erased, flips = _sample_outcomes(block, model, shots, rng)
    flipped, _ = decode_batch(decoder, block.graph, flips, erased, model.edge_weights(block))
    return float(np.asarray(flipped)[:, 0].mean()), shots


def sample_block_channel(
    block: LogicalBlock,
    model: BlockErrorModel,
    decoder: object,
    shots: int,
    rng: np.random.Generator,
) -> tuple[dict[str, float], int]:
    """抽樣、解碼並回傳輸出上的邏輯 Pauli 錯誤分佈 {Pauli 字串: 機率} 與 shot 數 / sample, decode and
    return the distribution of the logical Pauli error on the outputs."""
    from qcsope.qec.decoders import Decoder, decode_batch

    if not isinstance(decoder, Decoder):
        raise TypeError("decoder must be a Decoder")
    erased, flips = _sample_outcomes(block, model, shots, rng)
    # log-likelihood 權重（MWPM 使用；UF 忽略）/ log-likelihood weights (used by MWPM, ignored by UF)
    flipped, _ = decode_batch(decoder, block.graph, flips, erased, model.edge_weights(block))
    err = block.output_error(flipped)
    labels = ["".join(_PAULIS[int(x)] for x in row) for row in err]
    cnt = Counter(labels)
    ident = "I" * len(block.outputs)
    return {k: v / shots for k, v in sorted(cnt.items()) if k != ident}, shots

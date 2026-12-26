"""P4：fusion 網路——以 GHZ-3 資源態與 type-II fusion 建構 MBQC 圖態（spec §10.5）。

P4: fusion network — building the MBQC graph state from GHZ-3 resource states and type-II fusions
(spec §10.5).

建構 / construction
-------------------
GHZ-n 是重複碼編碼的一個 |+⟩：所有 qubit 共享 Z 值，邏輯 X = X^{⊗n}。兩種資源態 / two resource states:

* ``ghz3``：GHZ-3，三個「G 葉」/ three G-leaves.
* ``ghz3h``：GHZ-3 且 qubit 0 經 Hadamard 型耦合器，qubit 0 是「S 葉」/ qubit 0 is an S-leaf.

圖節點 v（度數 d）由 k = max(1, d − 1) 個片段組成，相鄰片段以 G–G fusion 合併成 GHZ-(k+2)；剩下的 G 葉
一個作為節點 qubit，其餘用於邊或以 X 量測移除。邊 (u, v) 以 u 的 S 葉與 v 的 G 葉做 type-II fusion
（等效於 XZ/ZX 旋轉基底的 fusion）：成功時兩個 GHZ 的邏輯 qubit 之間形成一條 CZ 邊。每條邊的方向
（由哪一端提供 S 葉）以容量 max(1, d − 1) 的二分匹配決定，總是可行。
A graph node v of degree d uses k = max(1, d − 1) pieces merged by G–G fusions into a GHZ-(k+2);
of the remaining G-leaves one becomes the node qubit, the others serve edges or are removed by an X
measurement. An edge (u, v) fuses an S-leaf of u with a G-leaf of v (equivalent to a rotated XZ/ZX
fusion); success leaves a CZ edge between the two logical qubits. Edge orientation (which end supplies
the S-leaf) is a capacity-max(1, d − 1) bipartite matching, which always exists.

副產物 / byproducts
-------------------
以符號 stabilizer 表（:mod:`qcsope.compiler.stabilizer`）追蹤所有 fusion 與移除量測；最後的態為
∏_v Z_v^{s_v} |G⟩，s_v 是 fusion 結果位元的仿射函數，加入節點的 Z 依賴（只需古典重新標記）。
A symbolic stabilizer tableau tracks every fusion and removal; the final state is ∏ Z_v^{s_v}|G⟩ with
s_v affine in the fusion bits, added to the node's Z-dependencies (classical relabelling only).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from qcsope.compiler.pattern import MeasurementPattern, needs_feedforward
from qcsope.compiler.stabilizer import Pauli, SymbolicTableau
from qcsope.errors import CompileError

__all__ = [
    "FusionNetwork",
    "FusionSlot",
    "HardwareResourceReport",
    "MeasurementSlot",
    "ResourceStateSlot",
    "build_fusion_network",
    "check_resources",
    "orient_edges",
]

FusionKind = Literal["II", "II_boosted"]
MeasModule = Literal["mx_static", "mx_eo", "mz"]

#: 資源態種類 → QHDL 基元 / resource-state kind → QHDL primitive.
GENERATOR_PRIMITIVE = {"ghz3": "ghz3_heralded", "ghz3h": "ghz3h_heralded"}
FUSION_PRIMITIVE = {"II": "fusion_II", "II_boosted": "fusion_II_boosted"}
#: 每個基元的光子數與探測器數 / photons and detectors per primitive. boosted fusion 的輔助 Bell 對來自
#: ``bell_pair_heralded``（每次嘗試 4 個光子、4 個預告探測器）+ fusion 本身的 8 個探測器 / the boosted
#: fusion's ancilla Bell pair comes from ``bell_pair_heralded`` (4 photons and 4 herald detectors per
#: attempt) plus the fusion's own 8 detectors.
PHOTONS = {"ghz3_heralded": 6, "ghz3h_heralded": 6, "fusion_II": 0, "fusion_II_boosted": 4}
DETECTORS = {"ghz3_heralded": 6, "ghz3h_heralded": 6, "fusion_II": 4, "fusion_II_boosted": 12}


@dataclass(frozen=True, slots=True)
class ResourceStateSlot:
    """一個資源態位置（spec §10.5）/ one resource-state site.

    Attributes:
        qubits: 三個光子 qubit 的全域 id；``ghz3h`` 的 qubit 0 是 S 葉 / photonic qubit ids.
        multiplexing: 平行產生器數 M / parallel generators M.
        generator_ids: QHDL 基元名稱 / QHDL primitive names.
        node: 所屬的圖節點 / owning graph node.
    """

    id: int
    kind: Literal["ghz3", "ghz3h"]
    qubits: tuple[int, int, int]
    multiplexing: int
    generator_ids: tuple[str, ...]
    node: int


@dataclass(frozen=True, slots=True)
class FusionSlot:
    """一個 fusion 位置 / one fusion site.

    Attributes:
        basis_rotation: ``XX_ZZ``（G–G 合併）或 ``XZ_ZX``（S–G 邊，旋轉由 S 葉提供）/ merge or edge.
        purpose: ``merge``（同一節點的片段）或 ``edge`` / merge pieces of one node, or make an edge.
        nodes: 合併時為 (v,)，邊時為 (u, v)（u 提供 S 葉）/ (v,) for a merge, (u, v) for an edge.
    """

    id: int
    qubits: tuple[int, int]
    kind: FusionKind
    basis_rotation: Literal["XX_ZZ", "XZ_ZX"]
    retries: int
    module_id: str
    purpose: Literal["merge", "edge"]
    nodes: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class MeasurementSlot:
    """一個單光子量測 / one single-photon measurement.

    Attributes:
        role: ``node``（圖樣節點）、``output``（Z 或 X 量測的輸出）、``excess``（移除多餘的葉）。
        basis: ``XY``（角度 ``angle``）、``X`` 或 ``Z``。
        x_signals / z_signals: 角度與結果的依賴（signal 名稱）/ dependencies by signal name.
        z_const: 結果的常數翻轉 / constant outcome flip.
        feedforward: 是否需要 feed-forward（X 依賴且角度非 Pauli）/ whether feed-forward is needed.
        module: 量測模組種類 / measurement-module kind.
        signal: 本量測產生的 signal 名稱 / the signal this measurement defines.
    """

    id: int
    qubit: int
    role: Literal["node", "output", "excess"]
    basis: Literal["XY", "X", "Z"]
    angle: float
    x_signals: tuple[str, ...]
    z_signals: tuple[str, ...]
    z_const: int
    feedforward: bool
    module: MeasModule
    signal: str
    node: int | None = None
    clbit: int | None = None
    source: int = -1
    #: 古典項 (clbit, θ)：基底角加上 Σ θ·b_clbit（``rz_if`` 的 feed-forward）/ classical terms.
    c_terms: tuple[tuple[int, float], ...] = ()


@dataclass(frozen=True, slots=True)
class HardwareResourceReport:
    """硬體資源（spec §10.5）/ hardware resources."""

    sources: int
    generators: Mapping[str, int]
    switches: int
    detectors: int
    fusion_modules: Mapping[str, int]
    measurement_modules: Mapping[str, int]
    delay_lines: int = 0
    delay_length_m: float = 0.0
    ancilla_photons: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "sources": self.sources,
            "generators": dict(self.generators),
            "switches": self.switches,
            "detectors": self.detectors,
            "fusion_modules": dict(self.fusion_modules),
            "measurement_modules": dict(self.measurement_modules),
            "delay_lines": self.delay_lines,
            "delay_length_m": self.delay_length_m,
            "ancilla_photons": self.ancilla_photons,
        }


@dataclass(frozen=True, slots=True)
class FusionNetwork:
    """P4 的輸出 / output of P4.

    Attributes:
        steps: T1 的串流執行順序 ``("prep"|"fuse"|"meas", id)``，使活著的 qubit 數保持很小 /
            streaming execution order for T1 keeping the live-qubit count small.
        node_qubit: 圖節點 → 其最終光子 qubit / graph node → its final photonic qubit.
        byproducts: 圖節點 → (常數, signal 名稱)，最終態為 ∏ Z_v^{s_v}|G⟩ / node byproduct signs.
        output_x: 每個 clbit 的 X frame signal（Z 量測結果需翻轉；X 量測的輸出為空，翻轉在該量測的
            z_signals）/ X-frame signals per clbit (empty for X-measured outputs, whose flips are the
            measurement's z_signals).
    """

    resource_states: tuple[ResourceStateSlot, ...]
    fusions: tuple[FusionSlot, ...]
    measurements: tuple[MeasurementSlot, ...]
    pattern: MeasurementPattern
    predicted_shot_success: float
    resources: HardwareResourceReport
    steps: tuple[tuple[str, int], ...] = ()
    node_qubit: Mapping[int, int] = field(default_factory=dict)
    byproducts: Mapping[int, tuple[int, tuple[str, ...]]] = field(default_factory=dict)
    output_x: Mapping[int, tuple[str, ...]] = field(default_factory=dict)
    n_qubits_total: int = 0

    @property
    def n_photonic_qubits(self) -> int:
        return 3 * len(self.resource_states)

    @property
    def stream_width(self) -> int:
        """依 ``steps`` 串流時同時活著的光子 qubit 數上限（T1 的 max_live 需求，未計提早移除的 Z 量測）。
        Peak number of photonic qubits alive while streaming ``steps`` (the T1 max_live requirement;
        an upper bound)."""
        alive: set[int] = set()
        peak = 0
        for kind, i in self.steps:
            if kind == "prep":
                alive.update(self.resource_states[i].qubits)
                peak = max(peak, len(alive))
            elif kind == "fuse":
                alive.difference_update(self.fusions[i].qubits)
            else:
                alive.discard(self.measurements[i].qubit)
        return peak

    def with_prediction(self, success: float) -> FusionNetwork:
        return replace(self, predicted_shot_success=float(success))

    def summary(self) -> dict[str, Any]:
        return {
            "resource_states": len(self.resource_states),
            "ghz3h": sum(1 for r in self.resource_states if r.kind == "ghz3h"),
            "fusions": len(self.fusions),
            "merges": sum(1 for f in self.fusions if f.purpose == "merge"),
            "edges": sum(1 for f in self.fusions if f.purpose == "edge"),
            "measurements": len(self.measurements),
            "feedforward": sum(1 for m in self.measurements if m.feedforward),
            "multiplexing": max((r.multiplexing for r in self.resource_states), default=1),
            "predicted_shot_success": self.predicted_shot_success,
            "resources": self.resources.as_dict(),
        }


# ------------------------------------------------------------------------------------- orientation
def orient_edges(p: MeasurementPattern) -> dict[tuple[int, int], int]:
    """每條邊選擇提供 S 葉的端點（容量 max(1, d − 1)）/ pick the S-leaf end of every edge.

    Returns:
        邊 → 提供 S 葉的節點 / edge → node supplying the S-leaf.
    """
    cap = {v: max(1, p.degree(v) - 1) for v in p.nodes}
    owner: dict[tuple[int, int], int] = {}
    owned: dict[int, list[tuple[int, int]]] = {v: [] for v in p.nodes}

    def other(e: tuple[int, int], v: int) -> int:
        return e[0] if e[1] == v else e[1]

    def give(e: tuple[int, int], v: int) -> None:
        if e in owner:
            owned[owner[e]].remove(e)
        owner[e] = v
        owned[v].append(e)

    def try_move(e: tuple[int, int], to: int, seen: set[int]) -> bool:
        """把 e 交給 to，必要時遞迴騰出容量 / hand e to ``to``, freeing capacity recursively."""
        if len(owned[to]) < cap[to]:
            give(e, to)
            return True
        if to in seen:
            return False
        seen.add(to)
        for e2 in list(owned[to]):
            if try_move(e2, other(e2, to), seen):
                give(e, to)
                return True
        return False

    for e in sorted(p.edges):
        seen: set[int] = set()
        if not (try_move(e, e[0], seen) or try_move(e, e[1], seen)):
            raise AssertionError(f"edge orientation failed for {e} / 邊方向指派失敗")
    return owner


# ------------------------------------------------------------------------------------- build
def _node_signal(v: int) -> str:
    return f"m{v}"


def build_fusion_network(
    p: MeasurementPattern,
    *,
    multiplexing: int = 1,
    fusion_kind: Mapping[tuple[int, int], FusionKind] | None = None,
    merge_kind: FusionKind = "II",
    node_module: Mapping[int, MeasModule] | None = None,
    node_merge_kind: Mapping[int, FusionKind] | None = None,
    retries: Mapping[int, int] | None = None,
    byproducts: Mapping[int, tuple[int, tuple[str, ...]]] | None = None,
) -> FusionNetwork:
    """P4：圖樣 → fusion 網路 / pattern → fusion network.

    Args:
        multiplexing: 每個資源態位置的 M / M per resource-state site.
        fusion_kind: 每條邊的 fusion 種類（預設 ``II``）/ fusion kind per edge.
        merge_kind: 片段合併用的 fusion 種類 / fusion kind used for merges.
        node_merge_kind: 每個節點的合併 fusion 種類（覆寫 merge_kind）/ merge kind per node.
        node_module: 每個 XY 量測節點的模組（預設：需要 feed-forward 者 ``mx_eo``，其餘
            ``mx_static``）/ module per XY-measured node.
        retries: 每個節點組裝（其片段的製備與合併 fusion）的重試次數（§10.5「每個 fusion 位置以多工
            重試」）；只有新鮮片段之間的合併可以重試，連到其他節點的邊 fusion 為 1 / retries of each
            node assembly (its pieces and merge fusions); only merges between fresh pieces can be
            retried, edge fusions keep 1.
        byproducts: 同一圖樣先前網路的 ``byproducts``：它們只取決於圖樣，重複使用可省去 stabilizer 追蹤 /
            ``byproducts`` of an earlier network of the same pattern: they depend on the pattern only, so
            reusing them skips the stabilizer tracking.
    """
    if multiplexing < 1:
        raise CompileError(
            "COMP-E030",
            "多工度 M 必須 ≥ 1",
            "multiplexing M must be ≥ 1",
            f"目前為 {multiplexing}；1 表示不多工，'auto' 由編譯器選擇",
            f"got {multiplexing}; 1 means no multiplexing and 'auto' lets the compiler choose",
        )
    fusion_kind = dict(fusion_kind or {})
    node_module = dict(node_module or {})
    owner = orient_edges(p)
    out_edges: dict[int, list[tuple[int, int]]] = {v: [] for v in p.nodes}
    in_edges: dict[int, list[tuple[int, int]]] = {v: [] for v in p.nodes}
    for e, s in owner.items():
        out_edges[s].append(e)
        in_edges[e[0] if e[1] == s else e[1]].append(e)

    tab = SymbolicTableau()

    def prepared(*ops: tuple[int, str]) -> None:
        if byproducts is None:
            tab.add(Pauli.of(list(ops)))

    def observed(signal: str, *ops: tuple[int, str]) -> None:
        if byproducts is None:
            tab.measure(Pauli.of(list(ops)), signal)

    rs: list[ResourceStateSlot] = []
    fusions: list[FusionSlot] = []
    meas: list[MeasurementSlot] = []
    nq = 0
    node_qubit: dict[int, int] = {}
    s_leaf: dict[tuple[int, int], int] = {}
    g_leaf: dict[tuple[int, int], int] = {}
    build_steps: dict[int, list[tuple[str, int]]] = {}

    node_retries = dict(retries or {})

    def fuse(
        a: int, b: int, kind: FusionKind, rot: Literal["XX_ZZ", "XZ_ZX"], purpose: Any, nodes: tuple[int, ...]
    ) -> int:
        fid = len(fusions)
        # 只有同一節點兩塊新組件之間的 merge 能重試：edge fusion 的兩邊都已與晶格其他部分糾纏，失敗會
        # 破壞它們，無法換一塊重來（spec §10.5）/ only merges between fresh pieces of one node can
        # retry: both sides of an edge fusion are already entangled with the rest of the lattice, so a
        # failure destroys them and there is no fresh piece to retry with
        r = max(1, int(node_retries.get(nodes[0], 1))) if purpose == "merge" else 1
        fusions.append(FusionSlot(fid, (a, b), kind, rot, r, FUSION_PRIMITIVE[kind], purpose, nodes))
        observed(f"f{fid}z", (a, "Z"), (b, "Z"))
        observed(f"f{fid}x", (a, "X"), (b, "X"))
        return fid

    for v in sorted(p.nodes):
        d = p.degree(v)
        k = max(1, d - 1)
        h = len(out_edges[v])
        steps: list[tuple[str, int]] = []
        pieces: list[tuple[int, list[int], int | None]] = []  # (rs id, G-leaves, S-leaf)
        for i in range(k):
            kind: Literal["ghz3", "ghz3h"] = "ghz3h" if i < h else "ghz3"
            qs = (nq, nq + 1, nq + 2)
            nq += 3
            rid = len(rs)
            rs.append(ResourceStateSlot(rid, kind, qs, multiplexing, (GENERATOR_PRIMITIVE[kind],), v))
            a, b, c = qs
            if kind == "ghz3":
                prepared((a, "X"), (b, "X"), (c, "X"))
                prepared((a, "Z"), (b, "Z"))
                pieces.append((rid, [a, b, c], None))
            else:  # H on qubit a / qubit a 經 Hadamard
                prepared((a, "Z"), (b, "X"), (c, "X"))
                prepared((a, "X"), (b, "Z"))
                pieces.append((rid, [b, c], a))
            prepared((b, "Z"), (c, "Z"))
            steps.append(("prep", rid))
        # 合併相鄰片段 / merge neighbouring pieces
        for i in range(k - 1):
            left = pieces[i][1].pop()
            right = pieces[i + 1][1].pop(0)
            fid = fuse(left, right, (node_merge_kind or {}).get(v, merge_kind), "XX_ZZ", "merge", (v,))
            steps.append(("fuse", fid))
        gs = [q for _, g, _ in pieces for q in g]
        ss = [s for _, _, s in pieces if s is not None]
        node_qubit[v] = gs.pop(0)
        for e, sq in zip(out_edges[v], ss, strict=True):
            s_leaf[e] = sq
        for e in in_edges[v]:
            g_leaf[e] = gs.pop(0)
        for q in gs:  # 多餘的 G 葉：X 量測移除 / excess G-leaves: removed by an X measurement
            mid = len(meas)
            meas.append(
                MeasurementSlot(mid, q, "excess", "X", 0.0, (), (), 0, False, "mx_static", f"e{q}", v)
            )
            observed(f"e{q}", (q, "X"))
            steps.append(("meas", mid))
        build_steps[v] = steps

    edge_fusion: dict[tuple[int, int], int] = {}
    for e in sorted(p.edges):
        u = owner[e]
        edge_fusion[e] = fuse(
            s_leaf[e], g_leaf[e], fusion_kind.get(e, "II"), "XZ_ZX", "edge", (u, e[0] if e[1] == u else e[1])
        )

    # 副產物 / byproducts: K_v = X_v Z_N(v)
    if byproducts is None:
        signs: dict[int, tuple[int, tuple[str, ...]]] = {}
        for v in p.nodes:
            ops = [(node_qubit[v], "X")] + [(node_qubit[w], "Z") for w in p.neighbours(v)]
            const, mask = tab.sign_of(Pauli.of(ops))
            signs[v] = (const, tuple(tab.var_names[i] for i in range(tab.n_vars) if mask >> i & 1))
        byproducts = signs

    # 節點量測 / node measurements
    node_meas: dict[int, int] = {}
    output_x: dict[int, tuple[str, ...]] = {}
    for v in sorted(p.nodes):
        n = p.nodes[v]
        const, sigs = byproducts[v]
        xs = tuple(_node_signal(d) for d in sorted(n.x_deps))
        if n.is_output and n.plane == "Z":
            mid = len(meas)
            meas.append(
                MeasurementSlot(
                    mid,
                    node_qubit[v],
                    "output",
                    "Z",
                    0.0,
                    xs,
                    (),
                    0,
                    False,
                    "mz",
                    _node_signal(v),
                    v,
                    n.clbit,
                    n.source,
                )
            )
            node_meas[v] = mid
            assert n.clbit is not None
            output_x[n.clbit] = xs
        elif not n.is_output or n.plane == "X":
            # 非輸出節點與 X 量測的輸出（MX）：XY 平面量測；Z frame 與副產物翻轉結果，X frame 與 X
            # 量測對易 / non-output nodes and X-measured outputs (MX): XY-plane measurements; the Z frame
            # and byproducts flip the outcome, an X frame commutes with an X measurement
            is_mx = n.is_output
            zs = tuple(_node_signal(d) for d in sorted(n.z_deps)) + sigs
            ff = needs_feedforward(n)
            mod: MeasModule = "mx_static" if is_mx else node_module.get(v, "mx_eo" if ff else "mx_static")
            mid = len(meas)
            meas.append(
                MeasurementSlot(
                    mid,
                    node_qubit[v],
                    "output" if is_mx else "node",
                    "X" if is_mx else "XY",
                    0.0 if is_mx else n.angle,
                    () if is_mx else xs,
                    zs,
                    const,
                    ff,
                    mod,
                    _node_signal(v),
                    v,
                    n.clbit if is_mx else None,
                    n.source,
                    () if is_mx else n.c_terms,
                )
            )
            node_meas[v] = mid
            if is_mx:
                assert n.clbit is not None
                output_x[n.clbit] = ()

    steps = _stream_steps(p, build_steps, edge_fusion, node_meas, byproducts, fusions)
    res = _resources(rs, fusions, meas, multiplexing)
    return FusionNetwork(
        tuple(rs),
        tuple(fusions),
        tuple(meas),
        p,
        0.0,
        res,
        tuple(steps),
        node_qubit,
        byproducts,
        output_x,
        nq,
    )


def _stream_steps(
    p: MeasurementPattern,
    build_steps: Mapping[int, list[tuple[str, int]]],
    edge_fusion: Mapping[tuple[int, int], int],
    node_meas: Mapping[int, int],
    byproducts: Mapping[int, tuple[int, tuple[str, ...]]],
    fusions: Sequence[FusionSlot],
) -> list[tuple[str, int]]:
    """串流順序：量測一個節點前，建好它與鄰居、完成它的邊，並完成其 X 依賴的副產物 fusion。
    Streaming order: before measuring a node, build it and its neighbours, fuse its edges, and finish
    the byproduct fusions of its X-dependencies."""
    steps: list[tuple[str, int]] = []
    built: set[int] = set()
    fused: set[int] = set()
    fusion_nodes = {f.id: _fusion_endpoints(f) for f in fusions}

    def build(v: int) -> None:
        if v not in built:
            built.add(v)
            steps.extend(build_steps[v])
            fused.update(i for kind, i in build_steps[v] if kind == "fuse")

    def ensure_fusion(fid: int) -> None:
        if fid in fused:
            return
        for v in fusion_nodes[fid]:
            build(v)
        fused.add(fid)
        steps.append(("fuse", fid))

    def finish(v: int) -> None:
        build(v)
        for w in sorted(p.neighbours(v)):
            build(w)
            ensure_fusion(edge_fusion[(min(v, w), max(v, w))])

    out_of_clbit = {n.clbit: v for v, n in p.nodes.items() if n.is_output and n.clbit is not None}
    done: set[int] = set()

    def measure(v: int) -> None:
        if v in done:
            return
        done.add(v)
        # 古典項的 clbit 必須先量到（含其副產物）/ classical terms need their clbits first
        for c, _th in p.nodes[v].c_terms:
            measure(out_of_clbit[c])
        finish(v)
        for d in p.nodes[v].x_deps:
            for s in byproducts[d][1]:
                if s.startswith("f"):
                    ensure_fusion(int(s[1:-1]))
        if v in node_meas:
            steps.append(("meas", node_meas[v]))

    for v in [*p.measurement_order, *sorted(v for v, n in p.nodes.items() if n.is_output)]:
        measure(v)
    return steps


def _fusion_endpoints(f: FusionSlot) -> tuple[int, ...]:
    return f.nodes


def _resources(
    rs: Sequence[ResourceStateSlot],
    fusions: Sequence[FusionSlot],
    meas: Sequence[MeasurementSlot],
    m: int,
) -> HardwareResourceReport:
    gens: dict[str, int] = {}
    for r in rs:
        gens[r.kind] = gens.get(r.kind, 0) + r.multiplexing
    fmods: dict[str, int] = {}
    for f in fusions:
        fmods[f.kind] = fmods.get(f.kind, 0) + 1
    mmods: dict[str, int] = {}
    for x in meas:
        mmods[x.module] = mmods.get(x.module, 0) + 1
    n_gen = sum(gens.values())
    anc = sum(PHOTONS[FUSION_PRIMITIVE[f.kind]] for f in fusions)
    det = n_gen * 6 + sum(DETECTORS[FUSION_PRIMITIVE[f.kind]] for f in fusions) + 2 * len(meas)
    switches = len(rs) * (m - 1)
    return HardwareResourceReport(n_gen * 6 + anc, gens, switches, det, fmods, mmods, 0, 0.0, anc)


def check_resources(net: FusionNetwork, inventory: Mapping[str, Mapping[str, int]]) -> None:
    """與裝置清單比較；不足時 COMP-E030 並列出缺額 / compare with the device inventory.

    Args:
        inventory: ``{"generators": {...}, "fusion": {...}, "measurement": {...}, "switch": {"switch": n}}``.
    """
    short: list[str] = []
    r = net.resources
    for group, need in (
        ("generators", r.generators),
        ("fusion", r.fusion_modules),
        ("measurement", r.measurement_modules),
        ("switch", {"switch": r.switches}),
    ):
        have = inventory.get(group, {})
        for kind, n in need.items():
            if n > have.get(kind, 0):
                short.append(
                    f"{group}.{kind}: need {n}, have {have.get(kind, 0)} (short {n - have.get(kind, 0)})"
                )
    # 探測器（spec §10.5：產生器、fusion 模組或偵測器不足皆為 COMP-E030）/ detectors
    if "detectors" in inventory and r.detectors > sum(inventory["detectors"].values()):
        have_d = sum(inventory["detectors"].values())
        short.append(f"detectors: need {r.detectors}, have {have_d} (short {r.detectors - have_d})")
    if short:
        raise CompileError(
            "COMP-E030",
            "裝置資源不足：" + "；".join(short),
            "insufficient device resources: " + "; ".join(short),
            "降低多工度 M、選擇較少資源的路徑，或使用更大的裝置",
            "lower the multiplexing M, choose leaner paths, or use a larger device",
        )

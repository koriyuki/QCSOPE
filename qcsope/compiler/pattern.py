"""P3：MBQC 量測圖樣（Danos–Kashefi–Panangaden measurement calculus，spec §10.4）。

P3: MBQC measurement patterns (Danos–Kashefi–Panangaden measurement calculus, spec §10.4).

翻譯規則 / translation (J(α) = H·Rz(α))::

    J(α) on wire w (current node i, frame X^{x} Z^{z}):
        new node j, edge (i, j)
        measure i in the XY plane at base angle −α; adapted angle (−1)^{⊕x}(−α) + (⊕z)π
        frame of j: x_j = {i}, z_j = x            (H 把 X 換成 Z / H turns the X byproduct into Z)
    CZ(a, b): toggle edge (cur_a, cur_b); z_a ⊕= x_b, z_b ⊕= x_a   (CZ X_a CZ = X_a Z_b)
    MZ on wire w: output node measured in Z; bit = raw ⊕ (⊕x)
    MX on wire w: output node measured in X; bit = raw ⊕ (⊕z)      (MX = J(0)·MZ, one node fewer)

Z 依賴只翻轉結果（古典重新標記，不需 feed-forward）；X 依賴在 α ∉ {0, π} 時才需要 feed-forward。
Z-dependencies only flip outcomes (classical relabelling, no feed-forward); X-dependencies need
feed-forward only when α ∉ {0, π}.

圖樣以標準形式表示：所有 CZ 先作用，再依 ``measurement_order`` 量測 / patterns are in standard
form: all CZs first, then measurements in ``measurement_order``.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from qcsope.compiler.native import NativeLogicalIR, normalize_angle

__all__ = [
    "MeasurementPattern",
    "PatternNode",
    "build_pattern",
    "find_causal_flow",
    "find_gflow",
    "needs_feedforward",
    "pattern_has_gflow",
    "signal_shift",
]


@dataclass(frozen=True, slots=True)
class PatternNode:
    """圖樣節點（spec §10.4）/ pattern node.

    Attributes:
        plane: 量測平面（P3 只產生 XY；輸出節點以 Z／X 量測時為 ``"Z"``／``"X"``）/ measurement
            plane; ``"Z"`` or ``"X"`` for output nodes measured in Z or X.
        angle: XY 平面的基底角（rad）/ base angle in the XY plane.
        x_deps, z_deps: signal 依賴（節點 id）/ signal dependencies (node ids).
        clbit: 輸出節點的古典位元 / classical bit of an output node.
        source: 來源邏輯操作索引 / originating logical-op index.
    """

    id: int
    plane: Literal["XY", "YZ", "XZ", "Z", "X"]
    angle: float
    x_deps: frozenset[int]
    z_deps: frozenset[int]
    is_input: bool
    is_output: bool
    logical_wire: int
    clbit: int | None = None
    source: int = -1
    #: 古典項 (clbit, θ)：基底角加上 Σ θ·b_clbit（``rz_if``）/ classical terms added to the base angle.
    c_terms: tuple[tuple[int, float], ...] = ()

    def adapted_angle(self, signals: Mapping[int, int]) -> float:
        """(−1)^{⊕x} θ + (⊕z) π / the frame-adapted measurement angle."""
        sx = sum(signals[d] for d in self.x_deps) & 1
        sz = sum(signals[d] for d in self.z_deps) & 1
        return normalize_angle((-self.angle if sx else self.angle) + (math.pi if sz else 0.0))


class _AdjacencyMemo:
    """鄰接表的備忘槽：明確型別的單一欄位（spec §23.5 規則 2）/ the adjacency memo: one explicitly
    typed slot (spec §23.5 rule 2)."""

    __slots__ = ("adjacency",)

    def __init__(self) -> None:
        self.adjacency: Mapping[int, frozenset[int]] | None = None


@dataclass(frozen=True, slots=True)
class MeasurementPattern:
    """MBQC 量測圖樣（spec §10.4）/ MBQC measurement pattern.

    Attributes:
        output_frame: wire → (X signals, Z signals) of its output node.
        outputs: wire → 輸出節點 id / output node of each wire.
        prepare_zero: True 表示輸入節點以 |+⟩ 製備（沒有開放輸入）/ inputs are prepared in |+⟩.
    """

    nodes: Mapping[int, PatternNode]
    edges: frozenset[tuple[int, int]]
    measurement_order: tuple[int, ...]
    output_frame: Mapping[int, tuple[frozenset[int], frozenset[int]]]
    outputs: Mapping[int, int]
    n_qubits: int
    n_clbits: int
    prepare_zero: bool
    name: str = "pattern"
    native: NativeLogicalIR | None = field(default=None, compare=False, repr=False)
    edge_source: Mapping[tuple[int, int], int] = field(default_factory=dict, compare=False)
    #: 鄰接表的備忘槽（slots dataclass 不能用 cached_property）/ adjacency memo slot (no cached_property
    #: with slots)
    _adj_memo: _AdjacencyMemo = field(
        default_factory=lambda: _AdjacencyMemo(), init=False, compare=False, repr=False
    )

    @property
    def inputs(self) -> tuple[int, ...]:
        return tuple(sorted(i for i, n in self.nodes.items() if n.is_input))

    @property
    def _adjacency(self) -> Mapping[int, frozenset[int]]:
        hit = self._adj_memo.adjacency
        if hit is not None:
            return hit
        adj: dict[int, set[int]] = {v: set() for v in self.nodes}
        for a, b in self.edges:
            adj[a].add(b)
            adj[b].add(a)
        out = {v: frozenset(s) for v, s in adj.items()}
        self._adj_memo.adjacency = out
        return out

    def neighbours(self, v: int) -> frozenset[int]:
        return self._adjacency.get(v, frozenset())

    def degree(self, v: int) -> int:
        return len(self.neighbours(v))

    def draw(self, path: str | Path | None = None) -> str:
        """MBQC 圖（spec §19.1 ``prog.pattern.draw()``）：SVG 字串；給 ``path`` 時同時寫檔。
        MBQC graph as an SVG string; with ``path`` it is also written to that file.

        橫軸 = 量測次序（輸出節點在最右），縱軸 = 邏輯線；實線為 CZ 邊，虛線箭頭為 X signal 依賴。
        節點標籤為 id 與 XY 平面角（π 的倍數）；輸出節點為方形（Z 量測）。
        x = measurement order (outputs rightmost), y = logical wire; solid lines are CZ edges, dashed
        arrows are X-signal dependencies. Labels give the id and XY angle (in units of π); output
        nodes are squares (Z measurement).
        """
        order = [v for v in self.measurement_order if v in self.nodes]
        order += sorted(v for v in self.nodes if v not in set(order))
        col = {v: k for k, v in enumerate(order)}
        dx, dy, pad = 56.0, 64.0, 40.0
        pos = {v: (pad + dx * col[v], pad + dy * self.nodes[v].logical_wire) for v in self.nodes}
        wires = max((n.logical_wire for n in self.nodes.values()), default=0) + 1
        width = pad * 2 + dx * max(len(order) - 1, 0)
        height = pad * 2 + dy * max(wires - 1, 0)
        out = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
            f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="sans-serif" font-size="10">',
            f"<title>{_xml(self.name)}</title>",
            '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
            'markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#c05621"/></marker></defs>',
        ]
        for a, b in sorted(self.edges):
            (x1, y1), (x2, y2) = pos[a], pos[b]
            out.append(
                f'<line class="edge" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#4a5568"/>'
            )
        for v, n in sorted(self.nodes.items()):
            for d in sorted(n.x_deps):
                if d in pos:
                    (x1, y1), (x2, y2) = pos[d], pos[v]
                    out.append(
                        f'<path class="xdep" d="M{x1:.1f},{y1 - 14:.1f} Q{(x1 + x2) / 2:.1f},{min(y1, y2) - 34:.1f} '
                        f'{x2:.1f},{y2 - 14:.1f}" fill="none" stroke="#c05621" stroke-dasharray="3,2" '
                        'marker-end="url(#arrow)"/>'
                    )
        for v, n in sorted(self.nodes.items()):
            x, y = pos[v]
            fill = "#ebf8ff" if n.is_input else "#ffffff"
            if n.is_output:
                out.append(
                    f'<rect class="node" x="{x - 11:.1f}" y="{y - 11:.1f}" width="22" height="22" fill="{fill}" stroke="#2b6cb0"/>'
                )
                label: str = n.plane if n.plane in ("Z", "X") else "out"
            else:
                out.append(
                    f'<circle class="node" cx="{x:.1f}" cy="{y:.1f}" r="11" fill="{fill}" stroke="#2b6cb0"/>'
                )
                label = f"{n.angle / math.pi:.3g}π"
            out.append(f'<text x="{x:.1f}" y="{y + 3.5:.1f}" text-anchor="middle">{v}</text>')
            out.append(
                f'<text x="{x:.1f}" y="{y + 24:.1f}" text-anchor="middle" fill="#4a5568">{_xml(label)}</text>'
            )
        out.append("</svg>")
        svg = "\n".join(out)
        if path is not None:
            Path(path).write_text(svg, encoding="utf-8")
        return svg

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "qcsope.pattern/0.1",
            "name": self.name,
            "n_qubits": self.n_qubits,
            "prepare_zero": self.prepare_zero,
            "nodes": [
                {
                    "id": n.id,
                    "plane": n.plane,
                    "angle": n.angle,
                    "x_deps": sorted(n.x_deps),
                    "z_deps": sorted(n.z_deps),
                    "is_input": n.is_input,
                    "is_output": n.is_output,
                    "wire": n.logical_wire,
                    "clbit": n.clbit,
                    **({"c_terms": [[c, th] for c, th in n.c_terms]} if n.c_terms else {}),
                }
                for n in sorted(self.nodes.values(), key=lambda n: n.id)
            ],
            "edges": sorted([list(e) for e in self.edges]),
            "measurement_order": list(self.measurement_order),
            "outputs": {str(k): v for k, v in sorted(self.outputs.items())},
        }


def _toggle(s: frozenset[int], t: frozenset[int]) -> frozenset[int]:
    return s ^ t


def build_pattern(native: NativeLogicalIR, *, shift_signals: bool = True) -> MeasurementPattern:
    """P3：原生指令 → 標準形式的量測圖樣，預設再做 signal shifting / native ops → a standard-form
    measurement pattern, signal-shifted by default (spec §10.1 P3; see :func:`signal_shift`)."""
    n = native.n_qubits
    nodes: dict[int, dict[str, Any]] = {}
    cur: list[int] = []
    fx: list[frozenset[int]] = []
    fz: list[frozenset[int]] = []
    edges: set[tuple[int, int]] = set()
    edge_source: dict[tuple[int, int], int] = {}
    order: list[int] = []
    clbits: dict[int, int] = {}
    x_meas: set[int] = set()
    for w in range(n):
        nodes[w] = {"wire": w, "input": True, "source": -1}
        cur.append(w)
        fx.append(frozenset())
        fz.append(frozenset())
    nxt = n
    for op in native.ops:
        if op.kind == "J":
            (w,) = op.qubits
            i, j = cur[w], nxt
            nxt += 1
            nodes[i].update(
                angle=normalize_angle(-op.angle),
                x=fx[w],
                z=fz[w],
                source=op.source,
                c=tuple((c, -th) for c, th in op.cond),
            )
            order.append(i)
            nodes[j] = {"wire": w, "input": False, "source": op.source}
            edges.add((i, j))
            edge_source[(i, j)] = op.source
            fx[w], fz[w] = frozenset({i}), fx[w]
            cur[w] = j
        elif op.kind == "CZ":
            a, b = op.qubits
            e = (min(cur[a], cur[b]), max(cur[a], cur[b]))
            edges.symmetric_difference_update({e})
            edge_source[e] = op.source
            fz[a], fz[b] = _toggle(fz[a], fx[b]), _toggle(fz[b], fx[a])
        else:  # MZ / MX
            (w,) = op.qubits
            assert op.clbit is not None
            clbits[w] = op.clbit
            if op.kind == "MX":
                x_meas.add(w)
    outputs = {w: cur[w] for w in range(n)}
    out_ids = set(outputs.values())
    built: dict[int, PatternNode] = {}
    for nid, d in nodes.items():
        is_out = nid in out_ids
        w = int(d["wire"])
        built[nid] = PatternNode(
            nid,
            (("X" if w in x_meas else "Z") if w in clbits else "XY") if is_out else "XY",
            0.0 if is_out else float(d["angle"]),
            fx[w] if is_out else d["x"],
            fz[w] if is_out else d["z"],
            bool(d["input"]) and not native.prepare_zero,
            is_out,
            w,
            clbits.get(w) if is_out else None,
            int(d["source"]),
            () if is_out else tuple(d.get("c", ())),
        )
    frame = {w: (fx[w], fz[w]) for w in range(n)}
    pattern = MeasurementPattern(
        built,
        frozenset(edges),
        tuple(order),
        frame,
        outputs,
        n,
        native.n_clbits,
        native.prepare_zero,
        native.name,
        native,
        {e: edge_source[e] for e in edges},
    )
    return signal_shift(pattern) if shift_signals else pattern


def signal_shift(p: MeasurementPattern) -> MeasurementPattern:
    """Signal shifting（Danos–Kashefi–Panangaden）：把每個量測的 Z 依賴移出角度 / move every
    measurement's Z dependencies out of its angle.

    ^t[M_i^α]^s = S_i^t [M_i^α]^s：以 α（不加 tπ）量測得到 r_i = s_i ⊕ (⊕t)，所以之後所有含 s_i 的
    domain 改用 r_i 並併入 t（依量測順序處理，t 只含先量測的節點）。量測節點不再有 Z 依賴，X 依賴可能
    變大；輸出 frame 隨之更新。等價改寫：分支的修正後線性映射不變。
    ^t[M_i^α]^s = S_i^t [M_i^α]^s: measuring at α (without tπ) gives r_i = s_i ⊕ (⊕t), so every later
    domain containing s_i uses r_i with t toggled in (processed in measurement order; t holds only
    earlier nodes). Measured nodes lose their Z dependencies, X dependencies may grow, and the output
    frame follows. An equivalent rewrite: each branch's corrected linear map is unchanged.
    """
    xs = {v: set(n.x_deps) for v, n in p.nodes.items()}
    zs = {v: set(n.z_deps) for v, n in p.nodes.items()}
    out_frame = {w: (set(fx), set(fz)) for w, (fx, fz) in p.output_frame.items()}
    pos = {v: k for k, v in enumerate(p.measurement_order)}
    for i in p.measurement_order:
        t = zs[i]
        if not t:
            continue
        zs[i] = set()
        for j in p.measurement_order[pos[i] + 1 :]:
            if i in xs[j]:
                xs[j] ^= t
            if i in zs[j]:
                zs[j] ^= t
        for fx, fz in out_frame.values():
            if i in fx:
                fx ^= t
            if i in fz:
                fz ^= t
    out_ids = {v: w for w, v in p.outputs.items()}
    nodes = {}
    for v, n in p.nodes.items():
        if v in out_ids:
            fx, fz = out_frame[out_ids[v]]
            nodes[v] = replace(n, x_deps=frozenset(fx), z_deps=frozenset(fz))
        else:
            nodes[v] = replace(n, x_deps=frozenset(xs[v]), z_deps=frozenset(zs[v]))
    frame = {w: (frozenset(fx), frozenset(fz)) for w, (fx, fz) in out_frame.items()}
    return replace(p, nodes=nodes, output_frame=frame)


def needs_feedforward(node: PatternNode) -> bool:
    """X 依賴且角度不是 0 或 π、或有古典控制項時需要 feed-forward / X-deps on a non-Pauli angle, or
    classical terms, need feed-forward."""
    if node.plane != "XY":
        return False
    if any(normalize_angle(th) != 0.0 for _c, th in node.c_terms):
        return True  # 古典控制的角度 / classically controlled angle
    if not node.x_deps:
        return False
    return normalize_angle(2.0 * node.angle) != 0.0


# ------------------------------------------------------------------------------------- gflow
def _solve_gf2(rows: list[int], ncols: int, target: int) -> int | None:
    """解 A·x = b（GF(2)）；rows[r] 的 bit c = A[r, c]，target 的 bit r = b[r] / solve over GF(2)."""
    m = len(rows)
    aug = [(rows[r], (target >> r) & 1) for r in range(m)]
    pivots: list[tuple[int, int]] = []
    r = 0
    for c in range(ncols):
        p = next((k for k in range(r, m) if (aug[k][0] >> c) & 1), None)
        if p is None:
            continue
        aug[r], aug[p] = aug[p], aug[r]
        for k in range(m):
            if k != r and (aug[k][0] >> c) & 1:
                aug[k] = (aug[k][0] ^ aug[r][0], aug[k][1] ^ aug[r][1])
        pivots.append((r, c))
        r += 1
    if any(row == 0 and b for row, b in aug[r:]):
        return None
    x = 0
    for pr, pc in pivots:
        if aug[pr][1]:
            x |= 1 << pc
    return x


def find_gflow(p: MeasurementPattern) -> tuple[dict[int, frozenset[int]], dict[int, int]] | None:
    """Mhalla–Perdrix 最大延遲 gflow（XY 平面）/ maximally delayed gflow for XY measurements.

    Returns:
        (g, layer)：每個量測節點的修正集合與層號（輸出為 0）；不存在時 None / correction sets and
        layers (outputs are layer 0), or None if no gflow exists.
    """
    outputs = {n.id for n in p.nodes.values() if n.is_output}
    inputs = set(p.inputs)
    nb = {v: p.neighbours(v) for v in p.nodes}
    solved = set(outputs)
    g: dict[int, frozenset[int]] = {}
    layer = dict.fromkeys(outputs, 0)
    k = 1
    while len(solved) < len(p.nodes):
        cand = sorted(solved - inputs)
        unsolved = sorted(set(p.nodes) - solved)
        idx = {v: r for r, v in enumerate(unsolved)}
        rows = [0] * len(unsolved)
        for c, v in enumerate(cand):
            for u in nb[v]:
                if u in idx:
                    rows[idx[u]] |= 1 << c
        new = {}
        for u in unsolved:
            if p.nodes[u].plane != "XY":
                return None
            x = _solve_gf2(rows, len(cand), 1 << idx[u])
            if x is not None:
                new[u] = frozenset(cand[c] for c in range(len(cand)) if (x >> c) & 1)
        if not new:
            return None
        for u, s in new.items():
            g[u] = s
            layer[u] = k
        solved |= set(new)
        k += 1
    return g, layer


def find_causal_flow(p: MeasurementPattern) -> dict[int, int] | None:
    """以 P3 的線鏈驗證 causal flow（Danos–Kashefi），O(E) / certify the wire-chain causal flow.

    P3 在同一條邏輯線上依序建立節點，所以 f(v) = 同線上的下一個節點。依量測順序（輸出最後）檢查
    (i) v ~ f(v)、(ii) v ≺ f(v)、(iii) f(v) 的每個其他鄰居 w 都滿足 v ≺ w。causal flow 是 gflow 的特例，
    所以它成立時 gflow 必然存在。
    P3 creates nodes in order along each logical wire, so f(v) is the next node on the same wire.
    Checks, under the measurement order with outputs last: (i) v ~ f(v), (ii) v ≺ f(v), (iii) every
    other neighbour w of f(v) has v ≺ w. A causal flow is a gflow, so success proves existence.

    Returns:
        f（量測節點 → 修正節點），或檢查失敗時 None / the flow map, or None if the check fails.
    """
    big = len(p.nodes) + 1
    pos = {v: i for i, v in enumerate(p.measurement_order)}
    by_wire: dict[int, list[int]] = {}
    for v in sorted(p.nodes):
        by_wire.setdefault(p.nodes[v].logical_wire, []).append(v)
    f: dict[int, int] = {}
    for chain in by_wire.values():
        for a, b in itertools.pairwise(chain):
            f[a] = b
    for v, node in p.nodes.items():
        if node.is_output:
            continue
        fv = f.get(v)
        if fv is None or node.plane != "XY" or p.nodes[fv].is_input:
            return None
        here = pos.get(v, big)
        if fv not in p.neighbours(v) or pos.get(fv, big) <= here:
            return None
        if any(w != v and pos.get(w, big) <= here for w in p.neighbours(fv)):
            return None
    return f


def pattern_has_gflow(p: MeasurementPattern) -> bool:
    """圖樣是否有 gflow，且 ``measurement_order`` 與圖樣自己的 X/Z 依賴相容（每個依賴都先量測）。
    Whether a gflow exists and the measurement order is compatible with the pattern's own X/Z
    dependencies (every dependency is measured first).

    注意：最大延遲 gflow 只用來判定存在性；圖樣實際使用的修正（DKP 的 causal flow）可以與它不同，
    所以順序檢查針對圖樣的依賴，而不是針對找到的那個 gflow。
    Note: the maximally delayed gflow only decides existence; the corrections the pattern actually
    uses (the DKP causal flow) may differ, so the order is checked against the pattern's dependencies
    rather than against that particular gflow.
    """
    # 先試 O(E) 的 causal flow 憑證，失敗才跑 O(n^4) 的最大延遲 gflow 搜尋。
    # Try the O(E) causal-flow certificate first; fall back to the O(n^4) maximally delayed search.
    if find_causal_flow(p) is None and find_gflow(p) is None:
        return False
    pos = {v: i for i, v in enumerate(p.measurement_order)}
    for v, n in p.nodes.items():
        here = pos.get(v, len(pos))
        if any(pos.get(d, len(pos)) >= here for d in (*n.x_deps, *n.z_deps)):
            return False
    return True


def _xml(text: str) -> str:
    """SVG 文字跳脫 / escape text for SVG."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

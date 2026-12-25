"""P2 分解：LogicalIR → MBQC 原生指令集 {J(α), CZ, Z 量測}（spec §10.3）。

P2 decomposition: LogicalIR → the MBQC-native set {J(α), CZ, Z-measure} (spec §10.3).

規則以角度表示，不使用矩陣 / rules are angles, not matrices:

* 多 qubit 巨集展開為 {單 qubit 閘, CZ}：CX(c,t) = H_t CZ H_t；CCZ 為 7 個 T/T† + 6 個 CX 的標準分解；
  CCX = H_t CCZ H_t；SWAP = 3 CX；CSWAP = CX · CCX · CX。
  Multi-qubit macros expand to {single-qubit gates, CZ}.
* 同一 wire 上相鄰的單 qubit 閘以四元數合併為一個旋轉 W，再寫成最短的 J 序列（:func:`rotation_to_j`）：
  Rz(α) = J(0) J(α)、Rx(β) = J(β) J(0)，一般情況為 W = H · Rz(c) Rx(b) Rz(a) = J(c) J(b) J(a)。
  Adjacent single-qubit gates on a wire merge (quaternions) into one rotation W, written as the shortest
  run of J's: Rz(α) = J(0) J(α), Rx(β) = J(β) J(0), and W = J(c) J(b) J(a) in the general case.
* ``rules.yaml`` 的識別式（J(0)J(0) = I、合併 Rz）反覆套用至不動點 / the identities in
  ``rules.yaml`` are applied to a fixed point.

``prepare_zero=True`` 時每條 wire 由 |+⟩ 開始並先做 J(0)（|0⟩ = H|+⟩），這是 MBQC 圖樣的初始態；
化簡可把它與電路開頭的 H 消去。
With ``prepare_zero=True`` every wire starts in |+⟩ followed by J(0) (|0⟩ = H|+⟩), the MBQC initial
state; simplification may cancel it against a leading H.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml

from qcsope.compiler.angles import Rotation, rotation_of
from qcsope.errors import CompileError, choices
from qcsope.frontend import LogicalIR, QuantumCircuit, lower_conditions_with_origin
from qcsope.frontend.ir import GATE_ARITY, LogicalOp

__all__ = [
    "MAX_NODE_DEGREE",
    "NativeLogicalIR",
    "NativeOp",
    "SimplificationRule",
    "decompose",
    "expand_macros",
    "load_rules",
    "normalize_angle",
]

_SINGLE = {"h", "x", "y", "z", "s", "sdg", "t", "tdg", "rx", "ry", "rz", "u"}
_ANGLE_TOL = 1e-12
_TWO_PI = 2.0 * math.pi
_H = Rotation.axis_angle(2**-0.5, 0.0, 2**-0.5, math.pi)


def normalize_angle(a: float) -> float:
    """角度化到 (−π, π]，極小值化為 0 / wrap to (−π, π]; tiny values become 0."""
    x = math.remainder(float(a), _TWO_PI)
    if abs(x) < _ANGLE_TOL:
        return 0.0
    if abs(x + math.pi) < _ANGLE_TOL:
        return math.pi
    return x


# ------------------------------------------------------------------------------------- data
@dataclass(frozen=True, slots=True)
class NativeOp:
    """一個原生操作 / one native operation.

    Attributes:
        kind: ``J``（J(α) = H·Rz(α)）、``CZ``、``MZ``（Z 基底量測）或 ``MX``（X 基底量測 = J(0)·MZ，
            省去一個節點；spec §10.1 P2）/ ``J``, ``CZ``, ``MZ`` (Z-basis measurement) or ``MX``
            (X-basis measurement = J(0)·MZ, one node fewer).
        qubits: 作用的 wire / wires acted on.
        angle: J 的角度（rad）/ J angle.
        clbit: ``MZ``／``MX`` 的古典位元；同一 clbit 之後還會被改寫的量測用內部位元（≥ ``n_clbits``）/
            classical bit of an ``MZ`` or ``MX``; a measurement whose clbit is overwritten later writes an
            internal bit (≥ ``n_clbits``) instead.
        source: ``logical_ir`` 中來源操作的索引（-1 = 初始化）/ index of the originating op in
            ``logical_ir`` (-1 = init).
    """

    kind: Literal["J", "CZ", "MZ", "MX"]
    qubits: tuple[int, ...]
    angle: float = 0.0
    clbit: int | None = None
    source: int = -1
    #: 古典控制項 (clbit, θ)：實際角度 = angle + Σ θ·b_clbit（``rz_if``，feed-forward）/ classical
    #: terms (clbit, θ): the actual angle is angle + Σ θ·b_clbit (``rz_if``, feed-forward).
    cond: tuple[tuple[int, float], ...] = ()

    def to_json(self) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": self.kind, "qubits": list(self.qubits), "source": self.source}
        if self.kind == "J":
            d["angle"] = self.angle
            if self.cond:
                d["cond"] = [[c, th] for c, th in self.cond]
        if self.clbit is not None:
            d["clbit"] = self.clbit
        return d


@dataclass(frozen=True, slots=True)
class NativeLogicalIR:
    """P2 的輸出 / output of P2.

    Attributes:
        prepare_zero: True 表示 wire 由 |+⟩ 開始且已加入 J(0) 使初始態為 |0⟩ / wires start in |+⟩
            with the leading J(0) included, so the initial state is |0…0⟩.
        logical_ir: 原始（展開前）的 LogicalIR / the original LogicalIR.
        rules_applied: 每條規則的套用次數 / how often each rule fired.
    """

    n_qubits: int
    n_clbits: int
    ops: tuple[NativeOp, ...]
    name: str
    prepare_zero: bool
    logical_ir: LogicalIR
    rules_applied: Mapping[str, int] = field(default_factory=dict)

    def count(self, kind: str) -> int:
        return sum(1 for op in self.ops if op.kind == kind)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "qcsope.native_ir/0.1",
            "name": self.name,
            "n_qubits": self.n_qubits,
            "n_clbits": self.n_clbits,
            "prepare_zero": self.prepare_zero,
            "ops": [op.to_json() for op in self.ops],
            "rules_applied": dict(self.rules_applied),
        }


# ------------------------------------------------------------------------------------- rules
@dataclass(frozen=True, slots=True)
class SimplificationRule:
    """``rules.yaml`` 的一條規則 / one rule from ``rules.yaml``.

    ``match`` 的每個元素是 ``None``（固定角度 0）或變數名；``replace`` 的每個元素是變數名的元組（其和）。
    Each ``match`` element is ``None`` (fixed angle 0) or a variable name; each ``replace`` element is
    a tuple of variable names (summed).
    """

    name: str
    match: tuple[str | None, ...]
    replace: tuple[tuple[str, ...], ...]

    def apply(self, seq: list[float]) -> tuple[list[float], bool]:
        """在序列中套用一次（最左匹配）/ apply once at the leftmost match."""
        n = len(self.match)
        for i in range(len(seq) - n + 1):
            env: dict[str, float] = {}
            ok = True
            for tok, a in zip(self.match, seq[i : i + n], strict=True):
                if tok is None:
                    if a != 0.0:
                        ok = False
                        break
                elif tok in env:
                    if abs(normalize_angle(env[tok] - a)) > 0:
                        ok = False
                        break
                else:
                    env[tok] = a
            if ok:
                new = [normalize_angle(sum(env[v] for v in terms)) for terms in self.replace]
                return seq[:i] + new + seq[i + n :], True
        return seq, False


_TOKEN = re.compile(r"^J\((?P<arg>[^)]*)\)$")


def _parse_token(tok: str) -> str | tuple[str, ...] | None:
    m = _TOKEN.match(tok.replace(" ", ""))
    if m is None:
        raise ValueError(f"bad rule token {tok!r} / 規則記號錯誤")
    arg = m.group("arg")
    if arg == "0":
        return None
    parts = tuple(arg.split("+"))
    if not all(p.isidentifier() for p in parts):
        raise ValueError(f"bad rule token {tok!r} / 規則記號錯誤")
    return parts[0] if len(parts) == 1 else parts


@lru_cache(maxsize=4)
def load_rules(path: str | None = None) -> tuple[SimplificationRule, ...]:
    """讀取化簡規則（預設為套件內的 ``rules.yaml``）/ load simplification rules."""
    p = Path(path) if path is not None else Path(__file__).with_name("rules.yaml")
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    out = []
    for r in raw.get("rules", []):
        match = []
        for t in r["match"]:
            v = _parse_token(t)
            if isinstance(v, tuple):
                raise ValueError("match tokens take one variable / match 只能有一個變數")
            match.append(v)
        repl = []
        for t in r["replace"]:
            v = _parse_token(t)
            repl.append(() if v is None else (v,) if isinstance(v, str) else v)
        out.append(SimplificationRule(str(r["name"]), tuple(match), tuple(repl)))
    return tuple(out)


def simplify(
    seq: Sequence[float], rules: Sequence[SimplificationRule], counts: dict[str, int]
) -> list[float]:
    """反覆套用規則至不動點 / apply rules until nothing changes."""
    cur = [normalize_angle(a) for a in seq]
    changed = True
    while changed:
        changed = False
        for r in rules:
            cur, hit = r.apply(cur)
            if hit:
                counts[r.name] = counts.get(r.name, 0) + 1
                changed = True
                break
    return cur


# ------------------------------------------------------------------------------------- macros
def _op(name: str, *qubits: int, params: tuple[float, ...] = ()) -> LogicalOp:
    return LogicalOp(name, tuple(qubits), params)


def _ccz(a: int, b: int, c: int) -> list[LogicalOp]:
    """7 T/T† + 6 CX 的標準 CCZ / the standard 7-T, 6-CX CCZ (Nielsen & Chuang Fig. 4.9 without H)."""
    return [
        _op("cx", b, c), _op("tdg", c), _op("cx", a, c), _op("t", c), _op("cx", b, c), _op("tdg", c),
        _op("cx", a, c), _op("t", b), _op("t", c), _op("cx", a, b), _op("t", a), _op("tdg", b),
        _op("cx", a, b),
    ]  # fmt: skip


def expand_macros(op: LogicalOp) -> list[LogicalOp]:
    """把一個邏輯操作展開為 {單 qubit 閘, cz, measure} / expand to {1q gates, cz, measure}."""
    n = op.name
    q = op.qubits
    if n in _SINGLE or n in ("cz", "measure", "barrier", "rz_if"):
        return [op]
    if n == "cx":
        c, t = q
        return [_op("h", t), _op("cz", c, t), _op("h", t)]
    if n == "swap":
        a, b = q
        return [
            *expand_macros(_op("cx", a, b)),
            *expand_macros(_op("cx", b, a)),
            *expand_macros(_op("cx", a, b)),
        ]
    if n == "ccz":
        return [x for o in _ccz(*q) for x in expand_macros(o)]
    if n == "ccx":
        a, b, t = q
        return [_op("h", t), *expand_macros(_op("ccz", a, b, t)), _op("h", t)]
    if n == "cswap":
        c, a, b = q
        return [
            *expand_macros(_op("cx", b, a)),
            *expand_macros(_op("ccx", c, a, b)),
            *expand_macros(_op("cx", b, a)),
        ]
    raise CompileError(
        "COMP-E001",
        f"未知或不支援的邏輯閘 '{n}'",
        f"unknown or unsupported gate '{n}'",
        f"可用的操作：{choices(GATE_ARITY, n, 30)}",
        f"available operations: {choices(GATE_ARITY, n, 30)}",
    )


# ------------------------------------------------------------------------------------- rotations
def _is_identity(r: Rotation) -> bool:
    # 看向量部分：1 − |w| 是角度的二次項，會把 1e-7 rad 的旋轉當成 I / test the vector part: 1 − |w| is
    # second order in the angle and would take a 1e-7 rad rotation for I
    return math.hypot(r.x, r.y, r.z) < _ANGLE_TOL


def _after_j(r: Rotation, angle: float) -> Rotation:
    """r 之後再做 J(angle) = H·Rz(angle) / r followed by J(angle) = H·Rz(angle)."""
    return r.then(Rotation.axis_angle(0.0, 0.0, 1.0, angle)).then(_H)


def rotation_to_j(r: Rotation) -> list[float]:
    """W → 時間順序的最短 J 角度序列（至多 3 個）/ W → its shortest J angles in time order (at most three).

    J(a) = H·Rz(a)，所以依序檢查 / J(a) = H·Rz(a), so in turn (spec §10.3):

    * 0 個 / none: W = I。
    * 1 個 / one: W = J(a) ⇔ H·W = Rz(a)。
    * 2 個 / two: W = J(b)·J(a) = Rx(b)·Rz(a)；Rz(α) = J(0)·J(α) 與 Rx(β) = J(β)·J(0) 是 b = 0 與 a = 0 的
      特例。Rx(b)·Rz(a) 的四元數為 (cᵦcₐ, sᵦcₐ, −sᵦsₐ, cᵦsₐ)，條件是 w·y + x·z = 0 / the quaternion of
      Rx(b)·Rz(a) satisfies w·y + x·z = 0; Rz(α) and Rx(β) are the special cases b = 0 and a = 0.
    * 3 個 / three: J(c)·J(b)·J(a) = H·Rz(c)·Rx(b)·Rz(a)，由 H·W 的 ZXZ Euler 角 / from the ZXZ Euler angles
      of H·W.
    """
    if _is_identity(r):
        return []
    v = r.then(_H)  # 先 W 後 H：V = H·W / W then H
    alpha, beta, gamma = v.euler_zyz()  # V = Rz(α) Ry(β) Rz(γ)
    # Ry(β) = Rz(π/2) Rx(β) Rz(−π/2) ⇒ V = Rz(α + π/2) Rx(β) Rz(γ − π/2)
    b = normalize_angle(beta)
    if b == 0.0:
        return [normalize_angle(alpha + gamma)]
    if abs(2.0 * (r.w * r.y + r.x * r.z)) < _ANGLE_TOL:
        # 取較大的一對求 b/2，避免 0/0 / take b/2 from the larger pair, never from 0/0
        big = math.hypot(r.w, r.x) >= math.hypot(r.y, r.z)
        half_b = math.atan2(r.x, r.w) if big else math.atan2(-r.y, r.z)
        cb, sb = math.cos(half_b), math.sin(half_b)
        half_a = math.atan2(r.z * cb - r.y * sb, r.w * cb + r.x * sb)
        return [normalize_angle(2.0 * half_a), normalize_angle(2.0 * half_b)]
    return [normalize_angle(gamma - math.pi / 2), b, normalize_angle(alpha + math.pi / 2)]


# ------------------------------------------------------------------------------------- P2
def _measurement_bits(ir: LogicalIR) -> dict[int, int]:
    """每個量測操作（索引）寫入的位元：最後寫入某 clbit 的量測寫該 clbit，較早的各用一個內部位元
    （≥ ``n_clbits``），這樣條件讀到的是程式順序中當時的值。
    The bit each measure op (by index) writes: the last writer of a clbit writes that clbit, earlier
    writers get an internal bit each (≥ ``n_clbits``), so a condition reads the value its clbit has at
    that point of the program."""
    writes = [(i, op.clbits[0] if op.clbits else op.qubits[0]) for i, op in enumerate(ir.ops)
              if op.name == "measure"]  # fmt: skip
    last = {c: i for i, c in writes}
    out: dict[int, int] = {}
    hidden = ir.n_clbits
    for i, c in writes:
        if last[c] == i:
            out[i] = c
        else:
            out[i] = hidden
            hidden += 1
    return out


#: 預設的節點度上限（CZ 數）/ default cap on CZs per pattern node
MAX_NODE_DEGREE = 4


def decompose(
    circuit: QuantumCircuit | LogicalIR,
    *,
    prepare_zero: bool = True,
    rules: Sequence[SimplificationRule] | None = None,
    max_node_degree: int | None = MAX_NODE_DEGREE,
    x_measure: bool = True,
) -> NativeLogicalIR:
    """P2：分解為 MBQC 原生指令 / decompose into MBQC-native operations.

    Args:
        max_node_degree: 一個圖樣節點最多承受的 CZ 數；超過時在該線插入 J(0)·J(0)（= H·H = I）換成
            新節點，以限制 fusion 網路的寬度（同時活著的光子數）。None 表示不限制。
            Maximum CZs on one pattern node; beyond it J(0)·J(0) (= H·H = I) is inserted on that wire
            to start a fresh node, which bounds the width of the fusion network (photons alive at
            once). None disables the cap.
        x_measure: 量測前的最後一個 J(0)（無古典項）與 MZ 合併為 ``MX``（J(0)·MZ = H 後量 Z = 量 X）。
            A trailing J(0) (no classical terms) before a measurement merges with the MZ into ``MX``
            (J(0)·MZ = measure Z after H = measure X).

    Raises:
        CompileError: COMP-E001（未知閘）、COMP-E020（量測後還有操作、對尚未量測的 qubit reset）/ unknown
            gate; operations after a measurement, or a reset of a qubit that is still live.

    ``reset`` 接在量測之後時，該邏輯 qubit 換成一條新的 wire（一顆新的光子，|0⟩ 輸入），例如 iterative
    Shor 每輪重用同一個控制 qubit（spec §16.2）；尚未被使用的 qubit 上的 reset 不做事。
    A ``reset`` after a measurement maps the logical qubit to a fresh wire (a new photon entering in
    |0⟩), e.g. the single reused control qubit of iterative Shor (spec §16.2); a reset of a qubit that
    has not been used yet is a no-op.
    """
    source_ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
    # 古典條件降為 rz_if（feed-forward 相位）/ classical conditions become rz_if (feed-forward phases)
    ir, origin = lower_conditions_with_origin(source_ir)
    written = _measurement_bits(ir)
    holds: dict[int, int] = {}  # clbit → 目前存放其值的位元 / the bit holding a clbit's current value
    rule_set = tuple(rules) if rules is not None else load_rules()
    counts: dict[str, int] = {}
    n = ir.n_qubits
    pending: list[Rotation] = [Rotation() for _ in range(n)]
    prefix: list[list[float]] = [[0.0] if prepare_zero else [] for _ in range(n)]
    src: list[int] = [-1] * n
    measured: set[int] = set()
    ops: list[NativeOp] = []
    deg = [0] * n  # 目前節點上的 CZ 數 / CZs on the wire's current node

    def flush(w: int) -> None:
        seq = simplify([*prefix[w], *rotation_to_j(pending[w])], rule_set, counts)
        if prefix[w]:
            # 前置的 J 與 W 合起來仍是一個旋轉，至多 3 個 J / the prefix and W are one rotation together,
            # which never needs more than three J's
            whole = Rotation()
            for a in prefix[w]:
                whole = _after_j(whole, a)
            joint = rotation_to_j(whole.then(pending[w]))
            seq = joint if len(joint) < len(seq) else seq
        ops.extend(NativeOp("J", (w,), a, None, src[w]) for a in seq)
        if seq:
            deg[w] = 0
        pending[w] = Rotation()
        prefix[w] = []

    wire = list(range(n))  # 邏輯 qubit → wire / logical qubit → wire
    touched = [False] * n

    for k, lop in enumerate(ir.ops):
        idx = origin[k]
        if lop.name == "reset":
            q = lop.qubits[0]
            w = wire[q]
            if w in measured:
                wire[q] = len(pending)  # 新光子 / a fresh photon
                pending.append(Rotation())
                prefix.append([0.0] if prepare_zero else [])
                src.append(-1)
                deg.append(0)
                touched.append(False)
            elif touched[w]:
                raise CompileError(
                    "COMP-E020",
                    f"qubit {q} 尚未量測就 reset；MBQC 路線只支援量測後的 reset",
                    f"qubit {q} is reset while still live; the MBQC route supports reset only after "
                    "a measurement",
                    "先量測該 qubit 再 reset",
                    "measure the qubit before resetting it",
                )
            continue
        for op0 in expand_macros(lop):
            if op0.name == "barrier":
                continue
            op = LogicalOp(op0.name, tuple(wire[q] for q in op0.qubits), op0.params, op0.clbits)
            for w in op.qubits:
                touched[w] = True
            for w in op.qubits:
                if w in measured:
                    raise CompileError(
                        "COMP-E020",
                        f"qubit {w} 量測後仍有操作 '{op.name}'；MBQC 路線只支援電路末端的量測",
                        f"qubit {w} has '{op.name}' after its measurement; the MBQC route supports "
                        "terminal measurements only",
                        f"把量測移到 '{op.name}' 之後，或在兩者之間加入 reset 重用此 qubit",
                        f"move the measurement behind '{op.name}', or put a reset between them to reuse "
                        "the qubit",
                    )
            if op.name in _SINGLE:
                w = op.qubits[0]
                if src[w] < 0 or _is_identity(pending[w]):
                    src[w] = idx
                pending[w] = pending[w].then(rotation_of(op))
            elif op.name == "cz":
                a, b = op.qubits
                flush(a)
                flush(b)
                for w in (a, b):
                    if max_node_degree is not None and deg[w] >= max_node_degree:
                        ops.extend(NativeOp("J", (w,), 0.0, None, idx) for _ in range(2))
                        counts["degree_split"] = counts.get("degree_split", 0) + 1
                        deg[w] = 0
                    deg[w] += 1
                ops.append(NativeOp("CZ", (a, b), 0.0, None, idx))
                src[a] = src[b] = -1
            elif op.name == "rz_if":
                # Rz(θ·b) = J(0)·J(θ·b)：先發出帶古典項的 J，再把 J(0) 留給後續化簡 /
                # emit the J carrying the classical term, leave J(0) to the following simplification
                w = op.qubits[0]
                c = op.clbits[0]
                if c not in holds:
                    raise CompileError(
                        "COMP-E020",
                        f"rz_if 讀取的 clbit {c} 尚未量測",
                        f"rz_if reads clbit {c} before it is measured",
                        "先量測該 clbit，再使用古典控制",
                        "measure the clbit before using it as a classical control",
                    )
                flush(w)
                ops.append(NativeOp("J", (w,), 0.0, None, idx, ((holds[c], float(op.params[0])),)))
                deg[w] = 0
                prefix[w] = [0.0]
                src[w] = idx
            elif op.name == "measure":
                w = op.qubits[0]
                flush(w)
                measured.add(w)
                clbit = written[k]
                holds[lop.clbits[0] if lop.clbits else lop.qubits[0]] = clbit
                last = ops[-1] if ops else None
                if (
                    x_measure
                    and last is not None
                    and last.kind == "J"
                    and last.qubits == (w,)
                    and last.angle == 0.0
                    and not last.cond
                ):
                    ops.pop()
                    counts["x_measure"] = counts.get("x_measure", 0) + 1
                    ops.append(NativeOp("MX", (w,), 0.0, clbit, idx))
                else:
                    ops.append(NativeOp("MZ", (w,), 0.0, clbit, idx))
    for w in range(len(pending)):
        if w not in measured:
            flush(w)
    return NativeLogicalIR(len(pending), ir.n_clbits, tuple(ops), ir.name, prepare_zero, source_ir, counts)

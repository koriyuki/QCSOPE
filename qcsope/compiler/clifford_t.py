"""P2 的 Clifford+T 目標（spec §10.1「{J(α), CZ, Z-measure, X-measure} 或 {Clifford + T}」）。

P2's Clifford+T target (spec §10.1).

每條 wire 上相鄰的單 qubit 閘先合併成一個旋轉（單位四元數，不用理想閘矩陣），再合成為 {H, S, S†, T, T†,
Z} 的序列：
Adjacent single-qubit gates on a wire merge into one rotation (unit quaternion, no ideal gate
matrices), then become a word over {H, S, S†, T, T†, Z}:

* 精確可表示的旋轉（T 數 ≤ ``NET_T_COUNT`` 的 Clifford+T 元素）直接查表，誤差 0 /
  exactly representable rotations (Clifford+T elements with T count ≤ ``NET_T_COUNT``) come from the
  table with zero error.
* 其他旋轉以 Solovay–Kitaev（Dawson & Nielsen, QIC 6, 81 (2006)）遞迴到誤差 ≤ ε；基底網為
  Matsumoto–Amano 標準形的全部元素 / other rotations use Solovay–Kitaev recursion down to ε, over a
  base net holding every Matsumoto–Amano normal form up to the T-count cap.

誤差 ε 為差一個整體相位下的算子範數距離 min_φ ‖U − e^{iφ}V‖；電路的總誤差上界為各區塊誤差之和。
SK 的 T 數遠多於 Ross–Selinger（每個旋轉數千個，而非 ≈ 3 log₂(1/ε)），報告列出實際的 T 數。
ε is the operator-norm distance up to a global phase; the circuit bound is the sum of the block
errors. SK needs far more T gates than Ross–Selinger (thousands per rotation instead of
≈ 3 log₂(1/ε)); the report gives the actual count.

多 qubit 閘降為 CNOT：cz → H·CX·H、swap → 3 CX、ccx → 7 T + 6 CX（Nielsen & Chuang 圖 4.9）、
ccz → H·ccx·H、cswap → CX·ccx·CX。古典條件的單 qubit 閘：每個合成出的閘帶相同條件；``rz_if`` 變為帶
(clbit = 1) 條件的 Rz 合成。
Multi-qubit gates lower to CNOT. Conditioned single-qubit gates: every synthesized gate carries the
same condition; ``rz_if`` becomes an Rz synthesis conditioned on clbit = 1.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache

import numpy as np
from numpy.typing import NDArray

from qcsope.compiler.angles import Rotation, rotation_of
from qcsope.errors import CompileError, choices
from qcsope.frontend import QuantumCircuit
from qcsope.frontend.ir import GATE_ARITY, ClassicalCondition, LogicalIR, LogicalOp

__all__ = [
    "NET_T_COUNT",
    "CliffordTProgram",
    "SynthesizedRotation",
    "decompose_clifford_t",
    "synthesize_rotation",
]

#: 基底網的 T 數上限（24·(3·2^n − 2) 個元素）/ T-count cap of the base net (24·(3·2^n − 2) elements)
NET_T_COUNT = 10
#: SK 遞迴深度上限 / maximum SK recursion depth
MAX_DEPTH = 5
_EXACT = 1e-9
_R2 = 2**-0.5
_Q = NDArray[np.float64]

#: 閘 → 單位四元數 (w, x, y, z)；S ∝ Rz(π/2)、T ∝ Rz(π/4)、H 繞 (x+z)/√2 轉 π /
#: gate → unit quaternion
_GATE_Q: dict[str, tuple[float, float, float, float]] = {
    "h": (0.0, _R2, 0.0, _R2),
    "s": (math.cos(math.pi / 4), 0.0, 0.0, math.sin(math.pi / 4)),
    "t": (math.cos(math.pi / 8), 0.0, 0.0, math.sin(math.pi / 8)),
}
_INVERSE = {"h": "h", "s": "sdg", "sdg": "s", "t": "tdg", "tdg": "t", "z": "z", "x": "x", "y": "y"}
#: Z 軸上的閘 → T 的次方 / Z-axis gates as powers of T
_Z_POWER = {"t": 1, "s": 2, "z": 4, "sdg": 6, "tdg": 7}
_POWER_WORD: dict[int, tuple[str, ...]] = {
    0: (),
    1: ("t",),
    2: ("s",),
    3: ("s", "t"),
    4: ("z",),
    5: ("z", "t"),
    6: ("sdg",),
    7: ("tdg",),
}


# ------------------------------------------------------------------------------------- quaternions
def _qmul(a: _Q, b: _Q) -> _Q:
    """a ∘ b（先 b 後 a）；最後一軸為 (w, x, y, z) / Hamilton product, b applied first."""
    aw, ax, ay, az = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    bw, bx, by, bz = b[..., 0], b[..., 1], b[..., 2], b[..., 3]
    return np.stack(
        [
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        ],
        axis=-1,
    )


def _conj(q: _Q) -> _Q:
    return np.asarray(q * np.array([1.0, -1.0, -1.0, -1.0]), dtype=np.float64)


def _canon(q: _Q) -> _Q:
    """±q 取第一個非零分量為正者（SU(2) 的整體相位 −1）/ pick the sign with a positive first nonzero."""
    q = q / np.linalg.norm(q, axis=-1, keepdims=True)
    first = np.argmax(np.abs(q) > 1e-9, axis=-1)
    lead = np.take_along_axis(q, first[..., None], axis=-1)
    return np.asarray(np.where(lead < 0, -q, q), dtype=np.float64)


def _word_q(word: tuple[str, ...]) -> _Q:
    q = np.array([1.0, 0.0, 0.0, 0.0])
    for g in word:
        q = _qmul(_gate(g), q)
    return q


def _gate(g: str) -> _Q:
    if g in _GATE_Q:
        return np.array(_GATE_Q[g])
    k = _Z_POWER.get(g)
    if k is not None:
        a = k * math.pi / 8
        return np.array([math.cos(a), 0.0, 0.0, math.sin(a)])
    axis = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0)}[g]
    return np.array([0.0, *axis])


def _distance(p: _Q, q: _Q) -> float:
    """差一個整體相位的算子範數距離 = 2 sin(α/4)，α 為相對旋轉角 / operator-norm distance up to phase."""
    # ‖p ∓ q‖² = 2(1 ∓ p·q)，數值穩定 / numerically stable form of √2·√(1 − |p·q|)
    return float(min(np.linalg.norm(p - q), np.linalg.norm(p + q)))


def _axis_angle(q: _Q) -> tuple[_Q, float]:
    if q[0] < 0:
        q = -q
    v = q[1:]
    s = float(np.linalg.norm(v))
    if s < 1e-15:
        return np.array([0.0, 0.0, 1.0]), 0.0
    return v / s, 2.0 * math.atan2(s, float(q[0]))


def _rot(n: _Q, angle: float) -> _Q:
    return np.array([math.cos(angle / 2), *(math.sin(angle / 2) * n)])


# ------------------------------------------------------------------------------------- base net
@cache
def _net() -> tuple[_Q, tuple[tuple[str, ...], ...]]:
    """Matsumoto–Amano 標準形 C·T·…：T 數 ≤ NET_T_COUNT 的全部 Clifford+T 元素（差相位）/ every
    Clifford+T element up to the T-count cap (up to phase)."""
    cliffords: list[_Q] = [np.array([1.0, 0.0, 0.0, 0.0])]
    words: list[tuple[str, ...]] = [()]
    seen = {_key(cliffords[0])}
    frontier = [0]
    while frontier:
        nxt = []
        for i in frontier:
            for g in ("h", "s"):
                q = _canon(_qmul(_gate(g), cliffords[i]))
                k = _key(q)
                if k not in seen:
                    seen.add(k)
                    cliffords.append(q)
                    words.append((*words[i], g))
                    nxt.append(len(cliffords) - 1)
        frontier = nxt
    c_q = np.array(cliffords)
    all_q = [c_q]
    all_w: list[tuple[str, ...]] = list(words)
    seen = {_key(q) for q in c_q}
    f_q, f_w = c_q, list(words)
    t_q = _gate("t")
    for _ in range(NET_T_COUNT):
        m = _canon(_qmul(c_q[None, :, :], _qmul(t_q, f_q)[:, None, :]).reshape(-1, 4))
        keys = np.round(m * 1e7).astype(np.int64)
        new_i = []
        for i, k in enumerate(map(tuple, keys)):
            if k not in seen:
                seen.add(k)
                new_i.append(i)
        n_c = len(words)
        f_w = [(*f_w[i // n_c], "t", *words[i % n_c]) for i in new_i]
        f_q = m[new_i]
        all_q.append(f_q)
        all_w.extend(f_w)
    return np.concatenate(all_q), tuple(all_w)


def _key(q: _Q) -> tuple[int, ...]:
    return tuple(int(x) for x in np.round(_canon(q) * 1e7))


def _basic(q: _Q) -> tuple[_Q, tuple[str, ...]]:
    table, words = _net()
    i = int(np.argmax(np.abs(table @ q)))
    return table[i], words[i]


# ------------------------------------------------------------------------------------- SK
def _group_commutator(d: _Q) -> tuple[_Q, _Q]:
    """平衡的群交換子 Δ = V W V† W†（Dawson–Nielsen）/ balanced group commutator."""
    n, theta = _axis_angle(d)
    s = math.sin(theta / 2)
    x = ((1.0 - math.sqrt(max(0.0, 1.0 - s * s))) / 2.0) ** 0.25
    phi = 2.0 * math.asin(min(1.0, x))
    v = _rot(np.array([1.0, 0.0, 0.0]), phi)
    w = _rot(np.array([0.0, 1.0, 0.0]), phi)
    comm = _qmul(v, _qmul(w, _qmul(_conj(v), _conj(w))))
    m, _ = _axis_angle(comm)
    c = np.cross(m, n)
    cn = float(np.linalg.norm(c))
    if cn > 1e-12:
        s_q = _rot(c / cn, math.atan2(cn, float(np.dot(m, n))))
    elif float(np.dot(m, n)) > 0:
        s_q = np.array([1.0, 0.0, 0.0, 0.0])
    else:
        perp = np.array([1.0, 0.0, 0.0]) if abs(m[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        s_q = _rot(np.cross(m, perp) / np.linalg.norm(np.cross(m, perp)), math.pi)
    return _qmul(s_q, _qmul(v, _conj(s_q))), _qmul(s_q, _qmul(w, _conj(s_q)))


def _invert(word: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_INVERSE[g] for g in reversed(word))


def _sk(q: _Q, depth: int) -> tuple[_Q, tuple[str, ...]]:
    if depth == 0:
        return _basic(q)
    u_q, u_w = _sk(q, depth - 1)
    v, w = _group_commutator(_qmul(q, _conj(u_q)))
    v_q, v_w = _sk(v, depth - 1)
    w_q, w_w = _sk(w, depth - 1)
    out = _qmul(v_q, _qmul(w_q, _qmul(_conj(v_q), _qmul(_conj(w_q), u_q))))
    # 時間順序：先 U_{n−1}，再 W†、V†、W、V / time order: U_{n−1}, then W†, V†, W, V
    return out, (*u_w, *_invert(w_w), *_invert(v_w), *w_w, *v_w)


def _simplify(word: tuple[str, ...]) -> tuple[str, ...]:
    """合併 Z 軸上的連續閘（T 的次方 mod 8）並消去 H·H / merge Z-axis runs, cancel H·H."""
    out: list[str] = []
    power = 0
    for g in (*word, "|"):
        if g in _Z_POWER:
            power = (power + _Z_POWER[g]) % 8
            continue
        out.extend(_POWER_WORD[power])
        power = 0
        if g == "|":
            break
        if g == "h" and out and out[-1] == "h":
            out.pop()
            # H·H 消去後，兩側的 Z 軸閘可再合併 / after H·H cancels, neighbouring Z runs may merge
            while out and out[-1] in _Z_POWER:
                power = (power + _Z_POWER[out.pop()]) % 8
            continue
        out.append(g)
    return tuple(out)


# ------------------------------------------------------------------------------------- public
@dataclass(frozen=True, slots=True)
class SynthesizedRotation:
    """一個旋轉的 Clifford+T 合成 / the Clifford+T synthesis of one rotation.

    Attributes:
        gates: 時間順序的閘（h、s、sdg、t、tdg、z）/ gates in time order.
        error: 差整體相位的算子範數誤差 / operator-norm error up to a global phase.
        depth: SK 深度（0 = 查表）/ SK depth (0 = table lookup).
    """

    gates: tuple[str, ...]
    error: float
    depth: int

    @property
    def t_count(self) -> int:
        return sum(1 for g in self.gates if g in ("t", "tdg"))


def synthesize_rotation(r: Rotation, epsilon: float = 1e-3) -> SynthesizedRotation:
    """把一個單 qubit 旋轉合成為 Clifford+T，誤差 ≤ ε / synthesize a rotation to within ε.

    Raises:
        ValueError: ε 不在 [1e-6, 1) / ε outside [1e-6, 1).
    """
    if not 1e-6 <= epsilon < 1.0:
        raise ValueError(f"epsilon must be in [1e-6, 1), got {epsilon} / ε 必須在 [1e-6, 1)")
    # 同一角度常重複出現（例如 Shor 的 π/8、π/16）：以四元數取到 1e-12 為鍵快取 /
    # the same angles recur (e.g. Shor's π/8, π/16): cache on the quaternion rounded to 1e-12
    key = tuple(round(float(v), 12) + 0.0 for v in _canon(np.array([r.w, r.x, r.y, r.z])))
    return _synthesize(key, float(epsilon))


@cache
def _synthesize(key: tuple[float, ...], epsilon: float) -> SynthesizedRotation:
    target = np.array(key, dtype=np.float64)
    best: SynthesizedRotation | None = None
    for depth in range(MAX_DEPTH + 1):
        q, word = _sk(target, depth)
        err = _distance(q, target)
        # 查表命中（誤差只剩浮點捨入）視為精確 / a table hit (only round-off left) is exact
        cand = SynthesizedRotation(_simplify(word), 0.0 if err <= _EXACT else err, depth)
        if best is None or err < best.error:
            best = cand
        if err <= epsilon or (depth == 0 and err <= _EXACT):
            break
    assert best is not None
    if best.error > epsilon:  # pragma: no cover - SK 收斂到 1e-6 只需深度 4 / depth 4 reaches 1e-6
        raise ValueError(f"synthesis reached only {best.error:.2e} > ε / 合成誤差未達 ε")
    # 回寫驗證：序列本身就是報告的旋轉 / the word itself realizes the reported rotation
    assert _distance(_canon(_word_q(best.gates)), target) <= best.error + 1e-8
    return best


@dataclass(frozen=True, slots=True)
class CliffordTProgram:
    """P2 的 Clifford+T 輸出 / P2's Clifford+T output.

    Attributes:
        ir: 只含 {h, s, sdg, t, tdg, x, y, z, cx, measure, reset, barrier} 的 LogicalIR / the circuit
            over the Clifford+T set.
        epsilon: 每個合成區塊的誤差上限 / per-block error bound.
        synthesis_error: 總誤差上界（各區塊誤差之和）/ total bound (sum of block errors).
        n_synthesized: 需要 SK 的區塊數 / blocks that needed SK.
        n_exact: 查表即精確的區塊數 / blocks that were exact.
        origin: 每個輸出操作來自的原始操作索引（合併的單 qubit 旋轉歸給最後併入的那個）/ per output
            op, the index of the source op it came from (a merged 1q rotation belongs to the last op
            merged into it).
    """

    ir: LogicalIR
    epsilon: float
    synthesis_error: float
    n_synthesized: int
    n_exact: int
    origin: tuple[int, ...] = ()

    @property
    def t_count(self) -> int:
        return sum(1 for op in self.ir.ops if op.name in ("t", "tdg"))


def _op(name: str, *qubits: int) -> LogicalOp:
    return LogicalOp(name, tuple(qubits))


def _ccx(c1: int, c2: int, t: int) -> list[LogicalOp]:
    seq = [
        ("h", (t,)), ("cx", (c2, t)), ("tdg", (t,)), ("cx", (c1, t)), ("t", (t,)), ("cx", (c2, t)),
        ("tdg", (t,)), ("cx", (c1, t)), ("t", (c2,)), ("t", (t,)), ("h", (t,)), ("cx", (c1, c2)),
        ("t", (c1,)), ("tdg", (c2,)), ("cx", (c1, c2)),
    ]  # fmt: skip
    return [_op(n, *q) for n, q in seq]


def _to_cx(op: LogicalOp) -> list[LogicalOp]:
    name, q = op.name, op.qubits
    if name == "cz":
        return [_op("h", q[1]), _op("cx", *q), _op("h", q[1])]
    if name == "swap":
        a, b = q
        return [_op("cx", a, b), _op("cx", b, a), _op("cx", a, b)]
    if name == "ccx":
        return _ccx(*q)
    if name == "ccz":
        return [_op("h", q[2]), *_ccx(*q), _op("h", q[2])]
    if name == "cswap":
        c, a, b = q
        return [_op("cx", b, a), *_ccx(c, a, b), _op("cx", b, a)]
    return [op]


_SINGLE = {"h", "x", "y", "z", "s", "sdg", "t", "tdg", "rx", "ry", "rz", "u"}


def decompose_clifford_t(circuit: QuantumCircuit | LogicalIR, epsilon: float = 1e-3) -> CliffordTProgram:
    """P2：分解為 Clifford+T / decompose to Clifford+T (spec §10.1).

    Raises:
        CompileError: COMP-E001（未知閘）、COMP-E020（帶古典條件的多 qubit 閘）/ unknown gate;
            a conditioned multi-qubit gate.
    """
    ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
    n = ir.n_qubits
    pending = [Rotation() for _ in range(n)]
    src = [0] * n
    out: list[LogicalOp] = []
    origin: list[int] = []
    cur = 0
    stats = {"error": 0.0, "sk": 0, "exact": 0}

    def emit(w: int, r: Rotation, condition: ClassicalCondition | None = None) -> None:
        if abs(abs(r.w) - 1.0) < 1e-12:
            return
        syn = synthesize_rotation(r, epsilon)
        stats["error"] += syn.error
        stats["sk" if syn.depth > 0 else "exact"] += 1
        out.extend(LogicalOp(g, (w,), condition=condition) for g in syn.gates)
        origin.extend([cur if condition is not None else src[w]] * len(syn.gates))

    def flush(w: int) -> None:
        emit(w, pending[w])
        pending[w] = Rotation()

    for cur, op in enumerate(ir.ops):
        if op.name == "barrier":
            for w in op.qubits:
                flush(w)
            out.append(op)
            origin.append(cur)
            continue
        if op.name == "rz_if":
            w = op.qubits[0]
            flush(w)
            emit(w, Rotation.axis_angle(0.0, 0.0, 1.0, op.params[0]), ClassicalCondition(op.clbits[0], 1))
            continue
        if op.condition is not None:
            if op.name not in _SINGLE:
                raise CompileError(
                    "COMP-E020",
                    f"帶古典條件的 '{op.name}' 無法降為 Clifford+T（只支援單 qubit 閘）",
                    f"a conditioned '{op.name}' cannot be lowered to Clifford+T (single-qubit gates only)",
                    f"先把 {op.name} 分解為 cx 與單 qubit 閘，只把條件放在單 qubit 閘上",
                    f"decompose {op.name} into cx and single-qubit gates first, and condition only the "
                    "single-qubit gates",
                )
            w = op.qubits[0]
            flush(w)
            emit(w, rotation_of(op), op.condition)
            continue
        if op.name in _SINGLE:
            w = op.qubits[0]
            pending[w] = pending[w].then(rotation_of(op))
            src[w] = cur
            continue
        if op.name in ("measure", "reset"):
            flush(op.qubits[0])
            out.append(op)
            origin.append(cur)
            continue
        if op.name in ("cx", "cz", "swap", "ccx", "ccz", "cswap"):
            for low in _to_cx(op):
                if low.name == "cx":
                    for w in low.qubits:
                        flush(w)
                    out.append(low)
                    origin.append(cur)
                else:
                    w = low.qubits[0]
                    pending[w] = pending[w].then(rotation_of(low))
                    src[w] = cur
            continue
        raise CompileError(
            "COMP-E001",
            f"未知或不支援的邏輯閘 '{op.name}'",
            f"unknown or unsupported gate '{op.name}'",
            f"可用的操作：{choices(GATE_ARITY, op.name, 30)}",
            f"available operations: {choices(GATE_ARITY, op.name, 30)}",
        )
    for w in range(n):
        flush(w)
    meta = {**dict(ir.metadata), "lowered_to": "clifford+t"}
    return CliffordTProgram(
        LogicalIR(n, ir.n_clbits, tuple(out), ir.name, meta),
        epsilon,
        float(stats["error"]),
        int(stats["sk"]),
        int(stats["exact"]),
        tuple(origin),
    )

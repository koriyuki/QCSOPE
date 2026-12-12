"""邏輯電路 → 容錯閘集合 {Pauli, H, S, T, CNOT, 量測}（spec §15）/ lowering to the fault-tolerant set.

表面碼的邏輯操作只有 Pauli（frame 更新，無代價）、H、S（晶格變形）、CNOT（lattice surgery）、T
（magic state 注入）與量測。其他閘先分解（只改變整體相位）：
The surface code's logical operations are Pauli (frame updates, free), H, S (lattice deformation),
CNOT (lattice surgery), T (magic-state injection) and measurement. Other gates are decomposed first
(up to a global phase):

* ``rz(kπ/4)`` → Clifford（k 偶數）或 T·S^m（k 奇數）；其他角度以 Ross–Selinger 合成，T 數
  ≈ 3 log₂(1/ε) + O(1)（ε = ``synthesis_epsilon``）/ other angles: Ross–Selinger synthesis.
* ``rx``、``ry``、``u`` → H、S、rz；``cz`` → H·CNOT·H；``swap`` → 3 CNOT；``ccx`` → 7 T + 6 CNOT
  （Nielsen & Chuang 圖 4.9）；``ccz`` → H·ccx·H；``cswap`` → CNOT·ccx·CNOT.

降階後的 IR 仍帶原本的角度（例如 ``rz``），T3 引擎以理想矩陣作用；錯誤通道由 :func:`op_cost`
決定。The lowered IR keeps the original angles (e.g. ``rz``) for the ideal action; the error channel
comes from :func:`op_cost`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from qcsope.frontend.conditions import lower_conditions
from qcsope.frontend.ir import LogicalIR, LogicalOp

__all__ = ["OpCost", "lower_ir", "op_cost", "synthesis_t_count"]

_TOL = 1e-9


@dataclass(frozen=True, slots=True)
class OpCost:
    """一個降階後操作的錯誤來源 / what a lowered op costs.

    Attributes:
        key: ``LogicalErrorModel.per_op`` 的鍵（``"pauli"`` 表示 frame 更新，沒有錯誤也不花時間）/
            channel key (``"pauli"`` = frame update, free).
        t_count: 需要的 T 閘（magic state）數 / T gates (magic states) needed.
        s_count: 額外的 S 閘數 / extra S gates.
        synthesis_error: 角度合成誤差 ε（以 Z 錯誤計）/ synthesis error ε (as a Z error).
    """

    key: str
    t_count: int = 0
    s_count: int = 0
    synthesis_error: float = 0.0


def synthesis_t_count(epsilon: float) -> int:
    """Ross–Selinger 單 qubit 合成的 T 數 ≈ 3 log₂(1/ε)（Ross & Selinger, QIC 16, 901 (2016)）。
    T count of Ross–Selinger single-qubit synthesis."""
    return max(1, math.ceil(3.0 * math.log2(1.0 / epsilon)))


def _pi4(theta: float) -> int | None:
    k = theta / (math.pi / 4)
    r = round(k)
    return int(r) % 8 if abs(k - r) < _TOL else None


def op_cost(op: LogicalOp, synthesis_epsilon: float = 1e-4) -> OpCost:
    """降階後操作的錯誤來源 / the error source of a lowered op."""
    name = op.name
    if name in ("x", "y", "z", "barrier"):
        return OpCost("pauli")
    if name == "h":
        return OpCost("h")
    if name in ("s", "sdg"):
        return OpCost("s")
    if name in ("t", "tdg"):
        return OpCost("t", t_count=1)
    if name == "cx":
        return OpCost("cnot")
    if name in ("measure", "reset"):
        return OpCost("measure")
    if name in ("rz", "rz_if"):
        k = _pi4(float(op.params[0]))
        if k is None and synthesis_epsilon <= 0.0:
            # 理想模型：精確旋轉，無合成誤差、不計 T 數 / ideal model: exact rotation, no synthesis
            # error and no T count (DEF-PHYS-008).
            return OpCost("rz_synth", t_count=0, synthesis_error=0.0)
        if k is None:
            return OpCost(
                "rz_synth", t_count=synthesis_t_count(synthesis_epsilon), synthesis_error=synthesis_epsilon
            )
        if k == 0:
            return OpCost("pauli")
        if k == 4:
            return OpCost("pauli")  # Z
        if k % 2 == 0:
            return OpCost("s")
        return OpCost("t", t_count=1, s_count=0 if k in (1, 7) else 1)
    raise ValueError(f"op {name!r} is not lowered / 尚未降階的操作 {name!r}")


def _op(
    name: str, qubits: Iterable[int], params: Iterable[float] = (), clbits: Iterable[int] = ()
) -> LogicalOp:
    return LogicalOp(name, tuple(qubits), tuple(float(p) for p in params), tuple(clbits))


def _ccx(c1: int, c2: int, t: int) -> list[LogicalOp]:
    """Toffoli = 7 T + 6 CNOT + 2 H（Nielsen & Chuang 圖 4.9）/ the standard Clifford+T Toffoli."""
    seq = [
        ("h", (t,)), ("cx", (c2, t)), ("tdg", (t,)), ("cx", (c1, t)), ("t", (t,)), ("cx", (c2, t)),
        ("tdg", (t,)), ("cx", (c1, t)), ("t", (c2,)), ("t", (t,)), ("h", (t,)), ("cx", (c1, c2)),
        ("t", (c1,)), ("tdg", (c2,)), ("cx", (c1, c2)),
    ]  # fmt: skip
    return [_op(n, q) for n, q in seq]


def _lower(op: LogicalOp) -> list[LogicalOp]:
    name, q, p = op.name, op.qubits, op.params
    if name == "rx":
        return [_op("h", q), _op("rz", q, p), _op("h", q)]
    if name == "ry":
        return [_op("sdg", q), _op("h", q), _op("rz", q, p), _op("h", q), _op("s", q)]
    if name == "u":
        th, ph, la = p
        return [_op("rz", q, (la,)), *_lower(_op("ry", q, (th,))), _op("rz", q, (ph,))]
    if name == "cz":
        a, b = q
        return [_op("h", (b,)), _op("cx", (a, b)), _op("h", (b,))]
    if name == "swap":
        a, b = q
        return [_op("cx", (a, b)), _op("cx", (b, a)), _op("cx", (a, b))]
    if name == "ccx":
        return _ccx(*q)
    if name == "ccz":
        a, b, c = q
        return [_op("h", (c,)), *_ccx(a, b, c), _op("h", (c,))]
    if name == "cswap":
        c, a, b = q
        return [_op("cx", (b, a)), *_ccx(c, a, b), _op("cx", (b, a))]
    return [op]


def lower_ir(ir: LogicalIR) -> tuple[LogicalIR, tuple[int, ...]]:
    """降階 / lower a circuit.

    Returns:
        (降階後的 IR, 每個降階操作對應的原始 op 索引) / the lowered IR and, per lowered op, the index
        of the original op it came from.
    """
    ops: list[LogicalOp] = []
    origin: list[int] = []
    for i, op0 in enumerate(ir.ops):
        # 古典條件先降為 rz_if / classical conditions become rz_if first
        parts = lower_conditions(LogicalIR(ir.n_qubits, ir.n_clbits, (op0,))).ops if op0.condition else (op0,)
        low = [x for op in parts for x in _lower(op)]
        ops.extend(low)
        origin.extend([i] * len(low))
    meta = {**dict(ir.metadata), "lowered_to": "clifford+t"}
    return LogicalIR(ir.n_qubits, ir.n_clbits, tuple(ops), ir.name, meta), tuple(origin)

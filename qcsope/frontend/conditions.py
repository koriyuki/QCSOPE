"""古典條件的降階（spec §10.2 ``ClassicalCondition``）：帶條件的單 qubit 閘 → 無條件的 H、S、S† 與
``rz_if``（feed-forward 相位），只用角度，不用矩陣。

Lowering of classical conditions: a conditioned single-qubit gate becomes unconditional H, S, S† and
``rz_if`` (feed-forward phases), using angles only, never matrices.

規則（作用順序由左到右，全域相位在每個古典分支內不可觀測）/ rules (applied left to right; a global
phase within one classical branch is unobservable):

* Z^b、S^b、T^b、Rz(θ)^b → ``rz_if``；X^b = H·Rz(π)^b·H；Y^b ∝ Z^b 之後 X^b。
* Rx(θ)^b = H·Rz(θ)^b·H；Ry(θ)^b = S·Rx(θ)^b·S†；H^b ∝ Rz(π/2)^b·Rx(π/2)^b·Rz(π/2)^b；
  U(θ,φ,λ)^b ∝ Rz(φ)^b·Ry(θ)^b·Rz(λ)^b。
* ``value = 0``：U^{1−b} = U·(U†)^b，先無條件執行 U，再接條件化的 U†。
* 多 qubit 閘、量測、reset 與 ``rz_if`` 不能只靠相位 feed-forward 條件化 → COMP-E020（無可行物理路徑）。
  Multi-qubit gates, measurements, resets and ``rz_if`` cannot be conditioned this way → COMP-E020
  (no feasible physical path).
"""

from __future__ import annotations

import math
from dataclasses import replace

from qcsope.errors import CircuitError, CompileError
from qcsope.frontend.ir import ClassicalCondition, LogicalIR, LogicalOp

__all__ = ["has_conditions", "lower_conditions", "lower_conditions_with_origin"]

_PI = math.pi

# 條件化閘 → 步驟；("rz", θ) 是條件化的 Rz(θ)，其他名稱為無條件閘 / conditioned gate → steps; ("rz", θ)
# is a conditioned Rz(θ), other names are unconditional gates
_Step = tuple[str, float]


def _steps(op: LogicalOp) -> list[_Step]:
    n, p = op.name, op.params
    if n == "z":
        return [("rz", _PI)]
    if n == "s":
        return [("rz", _PI / 2)]
    if n == "sdg":
        return [("rz", -_PI / 2)]
    if n == "t":
        return [("rz", _PI / 4)]
    if n == "tdg":
        return [("rz", -_PI / 4)]
    if n == "rz":
        return [("rz", float(p[0]))]
    if n == "x":
        return [("h", 0.0), ("rz", _PI), ("h", 0.0)]
    if n == "y":
        return [("rz", _PI), ("h", 0.0), ("rz", _PI), ("h", 0.0)]
    if n == "rx":
        return [("h", 0.0), ("rz", float(p[0])), ("h", 0.0)]
    if n == "ry":
        return [("sdg", 0.0), ("h", 0.0), ("rz", float(p[0])), ("h", 0.0), ("s", 0.0)]
    if n == "h":
        return [("rz", _PI / 2), ("h", 0.0), ("rz", _PI / 2), ("h", 0.0), ("rz", _PI / 2)]
    if n == "u":
        th, ph, la = (float(x) for x in p)
        return [("rz", la), ("sdg", 0.0), ("h", 0.0), ("rz", th), ("h", 0.0), ("s", 0.0), ("rz", ph)]
    raise CompileError(
        "COMP-E020",
        f"'{n}' 不能加古典條件（只支援單 qubit 閘，以相位 feed-forward 實作）",
        f"'{n}' cannot carry a classical condition (single-qubit gates only, realized by phase feed-forward)",
        f"把 '{n}' 分解為 cx 與單 qubit 閘，只把條件放在單 qubit 閘上",
        f"decompose '{n}' into cx and single-qubit gates, and condition only the single-qubit gates",
    )


def _inverse(steps: list[_Step]) -> list[_Step]:
    inv = {"s": "sdg", "sdg": "s", "h": "h"}
    return [("rz", -a) if k == "rz" else (inv[k], 0.0) for k, a in reversed(steps)]


def _lower(op: LogicalOp, cond: ClassicalCondition) -> list[LogicalOp]:
    (q,) = op.qubits
    steps = _steps(op)
    out: list[LogicalOp] = []
    if cond.value == 0:
        out.append(replace(op, condition=None))
        steps = _inverse(steps)
    for k, a in steps:
        if k == "rz":
            out.append(LogicalOp("rz_if", (q,), (a,), (cond.clbit,)))
        else:
            out.append(LogicalOp(k, (q,)))
    return out


def has_conditions(ir: LogicalIR) -> bool:
    return any(op.condition is not None for op in ir.ops)


def lower_conditions(ir: LogicalIR) -> LogicalIR:
    """把帶 ``condition`` 的操作降為無條件閘 + ``rz_if`` / lower conditioned ops to unconditional gates
    plus ``rz_if``.

    Raises:
        CircuitError: CIRC-E002（條件的 clbit 或值無效 / invalid clbit or value）。
        CompileError: COMP-E020（多 qubit 閘、量測、reset 或 ``rz_if`` 帶條件 / such an op is
            conditioned）。
    """
    return lower_conditions_with_origin(ir)[0]


def lower_conditions_with_origin(ir: LogicalIR) -> tuple[LogicalIR, tuple[int, ...]]:
    """同 :func:`lower_conditions`，並回傳每個降階操作來自第幾個原始操作（一個條件閘會展開成數個）。
    As :func:`lower_conditions`, plus the index of the original op each lowered op came from (one
    conditioned gate expands into several ops)."""
    if not has_conditions(ir):
        return ir, tuple(range(len(ir.ops)))
    ops: list[LogicalOp] = []
    origin: list[int] = []
    for i, op in enumerate(ir.ops):
        c = op.condition
        if c is None:
            ops.append(op)
            origin.append(i)
            continue
        if c.value not in (0, 1) or not (0 <= c.clbit < ir.n_clbits):
            raise CircuitError(
                "CIRC-E002",
                f"古典條件必須是 clbit ∈ [0, {ir.n_clbits}) 且值為 0 或 1",
                f"a classical condition needs a clbit in [0, {ir.n_clbits}) and a value of 0 or 1",
                f"目前為 clbit {c.clbit}、值 {c.value}；改正條件，或加大 LogicalIR 的 n_clbits",
                f"got clbit {c.clbit} and value {c.value}; correct the condition or raise n_clbits of the "
                "LogicalIR",
            )
        if len(op.qubits) != 1 or op.name in ("measure", "reset", "barrier", "rz_if"):
            raise CompileError(
                "COMP-E020",
                f"'{op.name}' 不能加古典條件",
                f"'{op.name}' cannot carry a classical condition",
                f"{'把它移到條件區塊之外' if len(op.qubits) == 1 else '分解為 cx 與單 qubit 閘，只把條件放在單 qubit 閘上'}",
                f"{'move it out of the conditional block' if len(op.qubits) == 1 else 'decompose it into cx and single-qubit gates, and condition only the single-qubit gates'}",
            )
        ops.extend(_lower(op, c))
        origin.extend([i] * (len(ops) - len(origin)))
    return replace(ir, ops=tuple(ops)), tuple(origin)

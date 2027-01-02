"""``QuantumCircuit``：Qiskit 風格的流暢 API，不依賴 Qiskit（spec §19.1）。

``QuantumCircuit``: a Qiskit-style fluent API without depending on Qiskit (spec §19.1).

::

    qc = QuantumCircuit(1)
    qc.h(0).measure(0)
"""

from __future__ import annotations

import math
import operator
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from qcsope.errors import CircuitError
from qcsope.frontend.ir import GATE_ARITY, ClassicalCondition, LogicalIR, LogicalOp

__all__ = ["QuantumCircuit"]


#: 每個操作的 clbit 數；未列出者為 0 / clbits per operation; 0 when not listed
_CLBITS = {"measure": 1, "rz_if": 1}


def _index(value: Any, what: str) -> int:
    """整數索引（接受 NumPy 整數，拒絕 0.9 這類浮點數）/ an integer index (NumPy integers too, no floats)."""
    try:
        return operator.index(value)
    except TypeError as exc:
        raise CircuitError(
            "CIRC-E001",
            f"{what} 必須是整數：{value!r}",
            f"{what} must be an integer, got {value!r}",
            "給整數（Python 或 NumPy 的），例如 1；浮點數先以 int() 轉換",
            "give an integer (Python or NumPy), e.g. 1; convert a float with int()",
        ) from exc


def _sequence(values: Any, code: str, what: str, example: str) -> tuple[Any, ...]:
    """``values`` 的 tuple；單一數字不是序列 / ``values`` as a tuple; a bare number is not a sequence."""
    try:
        return tuple(values)
    except TypeError as exc:
        raise CircuitError(
            code,
            f"{what} 必須是序列：{values!r}",
            f"{what} must be a sequence, got {values!r}",
            f"只有一個時也寫成 tuple，例如 {example}",
            f"write a tuple even for a single one, e.g. {example}",
        ) from exc


def _angle(name: str, value: Any) -> float:
    """有限的實數參數 / a finite real parameter."""
    try:
        finite = math.isfinite(value)
    except OverflowError as exc:
        raise CircuitError(
            "CIRC-E002",
            f"{name} 的參數超出 float 的範圍",
            f"a parameter of {name} is beyond the float range",
            "先以整數運算取 2π 的餘數，再以 rad 給角度",
            "reduce the angle modulo 2π in exact arithmetic first, then give it in rad",
        ) from exc
    except TypeError as exc:
        raise CircuitError(
            "CIRC-E002",
            f"{name} 的參數不是實數：{value!r}",
            f"a parameter of {name} is not a real number: {value!r}",
            "以 rad 給 Python 或 NumPy 的實數，例如 math.pi，而不是 'pi'",
            "give a real Python or NumPy number in rad, e.g. math.pi and not 'pi'",
        ) from exc
    if not finite:
        raise CircuitError(
            "CIRC-E002",
            "角度必須是有限實數",
            "angles must be finite reals",
            f"{name} 的參數為 {value}；確認算出角度（rad）的式子沒有除以零或溢位",
            f"a parameter of {name} is {value}; look for a division by zero or an overflow where the angle "
            "(rad) is computed",
        )
    return float(value)


class QuantumCircuit:
    """量子電路 / quantum circuit.

    Args:
        n_qubits: qubit 數 / number of qubits.
        n_clbits: 古典位元數；預設等於 qubit 數 / classical bits (default: same as qubits).
        name: 名稱 / name.
    """

    def __init__(self, n_qubits: int, n_clbits: int | None = None, name: str = "circuit") -> None:
        self.n_qubits = _index(n_qubits, "n_qubits")
        self.n_clbits = self.n_qubits if n_clbits is None else _index(n_clbits, "n_clbits")
        if self.n_qubits < 1:
            raise CircuitError(
                "CIRC-E001",
                "qubit 數必須 ≥ 1",
                "need at least one qubit",
                f"給 n_qubits ≥ 1（目前為 {self.n_qubits}）",
                f"give n_qubits ≥ 1 (now {self.n_qubits})",
            )
        if self.n_clbits < 0:
            raise CircuitError(
                "CIRC-E001",
                "clbit 數不得為負",
                "the number of clbits cannot be negative",
                f"給 n_clbits ≥ 0（目前為 {self.n_clbits}），或省略它，讓 clbit 數等於 qubit 數",
                f"give n_clbits ≥ 0 (now {self.n_clbits}), or omit it to get as many clbits as qubits",
            )
        self.name = name
        self._ops: list[LogicalOp] = []
        self._condition: ClassicalCondition | None = None
        #: 中繼資料，隨 ``to_ir()`` 帶入 LogicalIR / metadata carried into the LogicalIR.
        self.metadata: dict[str, Any] = {}

    # -- generic -------------------------------------------------------------------------------
    def append(
        self,
        name: str,
        qubits: tuple[int, ...],
        params: tuple[float, ...] = (),
        clbits: tuple[int, ...] = (),
        condition: ClassicalCondition | None = None,
        *,
        line: int | None = None,
    ) -> QuantumCircuit:
        """加入一個操作 / append one operation.

        ``line`` 是原始碼行號，只供診斷 / ``line`` is the source line, for diagnostics only.

        ``condition`` 未給時，使用 :meth:`if_bit` 區塊的條件 / without ``condition`` the enclosing
        :meth:`if_bit` block's condition applies.

        Raises:
            CircuitError: CIRC-E001 索引超出範圍或不是整數、clbit 數目錯誤；CIRC-E002 參數數目或數值錯誤 /
                invalid index or clbit count (E001); wrong parameter count or value (E002).
        """
        qubits = tuple(_index(q, "qubit") for q in _sequence(qubits, "CIRC-E001", "qubits", "(0,)"))
        clbits = tuple(_index(c, "clbit") for c in _sequence(clbits, "CIRC-E001", "clbits", "(0,)"))
        params = _sequence(params, "CIRC-E002", "params", "(math.pi / 2,)")
        arity = GATE_ARITY.get(name) if isinstance(name, str) else None
        if name != "barrier" and arity is None:
            raise CircuitError(
                "CIRC-E002",
                f"未知操作 '{name}'",
                f"unknown operation '{name}'",
                f"可用的操作：{', '.join(sorted(GATE_ARITY))}、barrier",
                f"available operations: {', '.join(sorted(GATE_ARITY))}, barrier",
            )
        if arity is not None:
            n_q, n_p = arity
            if len(qubits) != n_q or len(params) != n_p:
                raise CircuitError(
                    "CIRC-E002",
                    f"{name} 需要 {n_q} 個 qubit 與 {n_p} 個參數",
                    f"{name} takes {n_q} qubit(s) and {n_p} parameter(s)",
                    f"目前給了 {len(qubits)} 個 qubit 與 {len(params)} 個參數；append 的順序是 (名稱, "
                    "qubits, params, clbits)",
                    f"{len(qubits)} qubit(s) and {len(params)} parameter(s) were given; the order of "
                    "append is (name, qubits, params, clbits)",
                )
        for q in qubits:
            if not (0 <= q < self.n_qubits):
                raise CircuitError(
                    "CIRC-E001",
                    f"qubit {q} 超出範圍",
                    f"qubit {q} out of range",
                    f"此電路有 {self.n_qubits} 個 qubit，編號從 0 起；使用其中之一，或加大 n_qubits",
                    f"the circuit has {self.n_qubits} qubit(s), numbered from 0; use one of them or build "
                    "the circuit with a larger n_qubits",
                )
        if len(set(qubits)) != len(qubits):
            raise CircuitError(
                "CIRC-E001",
                "同一操作的 qubit 不可重複",
                "qubits of one operation must differ",
                f"目前為 {qubits}；{name} 的每個 qubit 要是不同的編號",
                f"got {qubits}; give {name} a different index for each of its qubits",
            )
        if len(clbits) != _CLBITS.get(name, 0):
            n_c = _CLBITS.get(name, 0)
            raise CircuitError(
                "CIRC-E001",
                f"{name} 需要剛好 {n_c} 個 clbit",
                f"{name} takes {'exactly one clbit' if n_c == 1 else 'no clbit'}",
                f"目前給了 {len(clbits)} 個；只有 measure 與 rz_if 使用 clbit，古典條件請用 if_bit()",
                f"{len(clbits)} given; only measure and rz_if take a clbit, and if_bit() makes a classical "
                "condition",
            )
        for c in clbits:
            if not (0 <= c < self.n_clbits):
                raise CircuitError(
                    "CIRC-E001",
                    f"clbit {c} 超出範圍",
                    f"clbit {c} out of range",
                    f"此電路有 {self.n_clbits} 個 clbit，編號從 0 起；使用其中之一，或加大 n_clbits",
                    f"the circuit has {self.n_clbits} clbit(s), numbered from 0; use one of them or build "
                    "the circuit with a larger n_clbits",
                )
        params = tuple(_angle(name, p) for p in params)
        cond = condition if condition is not None else self._condition
        if name == "barrier":
            cond = None  # 只排序，沒有條件可言 / ordering only: nothing to condition
        elif cond is not None:
            if not isinstance(cond, ClassicalCondition):
                raise CircuitError(
                    "CIRC-E002",
                    f"condition 必須是 ClassicalCondition（得到 {cond!r}）",
                    f"condition must be a ClassicalCondition (got {cond!r})",
                    "寫成 condition=ClassicalCondition(clbit=0, value=1)，或把操作放進 with qc.if_bit(0, 1): 區塊",
                    "write condition=ClassicalCondition(clbit=0, value=1), or put the operation in a "
                    "with qc.if_bit(0, 1): block",
                )
            cond = ClassicalCondition(_index(cond.clbit, "clbit"), _index(cond.value, "value"))
        if cond is not None and not (0 <= cond.clbit < self.n_clbits and cond.value in (0, 1)):
            raise CircuitError(
                "CIRC-E002",
                "古典條件需要有效的 clbit 與值 0/1",
                "a classical condition needs a valid clbit and a value of 0 or 1",
                f"目前為 clbit {cond.clbit}、值 {cond.value}；此電路有 {self.n_clbits} 個 clbit，編號從 0 起",
                f"got clbit {cond.clbit} and value {cond.value}; the circuit has {self.n_clbits} clbit(s), "
                "numbered from 0",
            )
        self._ops.append(LogicalOp(name, qubits, params, clbits, cond, line))
        return self

    @contextmanager
    def if_bit(self, clbit: int, value: int = 1) -> Iterator[QuantumCircuit]:
        """古典條件區塊（spec §10.2 ``ClassicalCondition``）：區塊內加入的操作只在 clbit == value 時執行。
        A classically conditioned block: ops appended inside run only when the clbit equals ``value``.

        例 / example::

            qc.measure(0, 0)
            with qc.if_bit(0):
                qc.x(1)
        """
        if self._condition is not None:
            raise CircuitError(
                "CIRC-E002",
                "if_bit 區塊不可巢狀",
                "if_bit blocks cannot be nested",
                "先結束外層的區塊；要兩個位元都成立時，在量測前以 ccx 把兩個 qubit 的 AND 算到第三個 "
                "qubit，再以它為條件",
                "close the outer block first; to require two bits, compute the AND of their qubits onto a "
                "third qubit with ccx before measuring, and condition on that one",
            )
        self._condition = ClassicalCondition(_index(clbit, "clbit"), _index(value, "value"))
        try:
            yield self
        finally:
            self._condition = None

    # -- gates (Qiskit names) --------------------------------------------------------------------
    def h(self, q: int) -> QuantumCircuit:
        """Hadamard."""
        return self.append("h", (q,))

    def x(self, q: int) -> QuantumCircuit:
        """Pauli X."""
        return self.append("x", (q,))

    def y(self, q: int) -> QuantumCircuit:
        """Pauli Y."""
        return self.append("y", (q,))

    def z(self, q: int) -> QuantumCircuit:
        """Pauli Z."""
        return self.append("z", (q,))

    def s(self, q: int) -> QuantumCircuit:
        """S = √Z."""
        return self.append("s", (q,))

    def sdg(self, q: int) -> QuantumCircuit:
        """S†."""
        return self.append("sdg", (q,))

    def t(self, q: int) -> QuantumCircuit:
        """T = Z^{1/4}."""
        return self.append("t", (q,))

    def tdg(self, q: int) -> QuantumCircuit:
        """T†."""
        return self.append("tdg", (q,))

    def rx(self, theta: float, q: int) -> QuantumCircuit:
        """Rx(θ)."""
        return self.append("rx", (q,), (theta,))

    def ry(self, theta: float, q: int) -> QuantumCircuit:
        """Ry(θ)."""
        return self.append("ry", (q,), (theta,))

    def rz(self, theta: float, q: int) -> QuantumCircuit:
        """Rz(θ)."""
        return self.append("rz", (q,), (theta,))

    def u(self, theta: float, phi: float, lam: float, q: int) -> QuantumCircuit:
        """U3(θ, φ, λ)（OpenQASM 慣例）/ U3 in the OpenQASM convention."""
        return self.append("u", (q,), (theta, phi, lam))

    u3 = u

    def cx(self, c: int, t: int) -> QuantumCircuit:
        """CNOT."""
        return self.append("cx", (c, t))

    def cz(self, a: int, b: int) -> QuantumCircuit:
        """CZ."""
        return self.append("cz", (a, b))

    def swap(self, a: int, b: int) -> QuantumCircuit:
        """SWAP."""
        return self.append("swap", (a, b))

    def ccx(self, a: int, b: int, t: int) -> QuantumCircuit:
        """Toffoli."""
        return self.append("ccx", (a, b, t))

    def ccz(self, a: int, b: int, c: int) -> QuantumCircuit:
        """CCZ."""
        return self.append("ccz", (a, b, c))

    def cswap(self, c: int, a: int, b: int) -> QuantumCircuit:
        """Fredkin（受控 SWAP）/ controlled SWAP."""
        return self.append("cswap", (c, a, b))

    def rz_if(self, theta: float, q: int, clbit: int) -> QuantumCircuit:
        """古典控制的 Rz(θ·b)，b 為已量測的 clbit（feed-forward）/ classically controlled Rz(θ·b)."""
        return self.append("rz_if", (q,), (theta,), (clbit,))

    def barrier(self, *qubits: int) -> QuantumCircuit:
        """Barrier（無作用，僅排序）/ ordering only."""
        return self.append("barrier", tuple(qubits) or tuple(range(self.n_qubits)))

    def measure(self, q: int, c: int | None = None) -> QuantumCircuit:
        """Z 基底量測 qubit q 到 clbit c（預設 c = q）/ Z measurement of q into clbit c."""
        return self.append("measure", (q,), (), (q if c is None else c,))

    def reset(self, q: int) -> QuantumCircuit:
        """把 qubit q 重設為 |0⟩（光量子硬體上即換一顆新光子）/ reset q to |0⟩ (a fresh photon)."""
        return self.append("reset", (q,))

    def measure_all(self) -> QuantumCircuit:
        """量測所有 qubit / measure every qubit."""
        for q in range(self.n_qubits):
            self.measure(q, q)
        return self

    # -- views ---------------------------------------------------------------------------------
    @property
    def ops(self) -> tuple[LogicalOp, ...]:
        """操作序列 / operations."""
        return tuple(self._ops)

    def copy(self, name: str | None = None) -> QuantumCircuit:
        """複本 / copy."""
        qc = QuantumCircuit(self.n_qubits, self.n_clbits, name or self.name)
        qc._ops = list(self._ops)
        qc.metadata = dict(self.metadata)
        return qc

    def compose(self, other: QuantumCircuit) -> QuantumCircuit:
        """回傳 self 之後接 other 的新電路 / new circuit: self followed by other.

        clbit 數取兩者較大者（編號不變）；metadata 合併，同名時以 self 為準 / the result has the larger
        clbit count (indices unchanged) and both metadata; self wins on equal keys.
        """
        if other.n_qubits != self.n_qubits:
            raise CircuitError(
                "CIRC-E001",
                "qubit 數不同",
                "qubit counts differ",
                f"self 有 {self.n_qubits} 個、other 有 {other.n_qubits} 個；以相同的 n_qubits 建立兩個電路",
                f"self has {self.n_qubits} and other has {other.n_qubits}; build both circuits with the "
                "same n_qubits",
            )
        qc = self.copy()
        qc.n_clbits = max(self.n_clbits, other.n_clbits)
        qc.metadata = {**other.metadata, **self.metadata}
        qc._ops.extend(other._ops)
        return qc

    @classmethod
    def from_ir(cls, ir: LogicalIR) -> QuantumCircuit:
        """由 LogicalIR 重建電路（例如 run bundle 的 ``circuit.json``）/ rebuild from a LogicalIR.

        Raises:
            CircuitError: IR 含無效操作 / the IR holds an invalid operation.
        """
        qc = cls(ir.n_qubits, ir.n_clbits, ir.name)
        for op in ir.ops:
            if op.name == "barrier":
                qc.barrier(*op.qubits)
            else:
                qc.append(op.name, op.qubits, op.params, op.clbits, op.condition)
        qc.metadata = dict(ir.metadata)
        return qc

    def to_ir(self) -> LogicalIR:
        """轉為 LogicalIR / convert to LogicalIR."""
        return LogicalIR(self.n_qubits, self.n_clbits, tuple(self._ops), self.name, dict(self.metadata))

    def __len__(self) -> int:
        return len(self._ops)

    def __repr__(self) -> str:
        return f"QuantumCircuit({self.n_qubits}, name={self.name!r}, ops={len(self._ops)})"

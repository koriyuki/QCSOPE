"""編譯前端 P1 的共用步驟（spec §10.1）：所有路線都先經過這裡，行為才會一致。

The common P1 front-end step (spec §10.1): every route goes through it, so they all agree on which
circuits are valid and on what a circuit without measurements means.
"""

from __future__ import annotations

from dataclasses import replace

from qcsope.errors import CompileError, choices
from qcsope.frontend.circuit import QuantumCircuit
from qcsope.frontend.ir import GATE_ARITY, LogicalIR, LogicalOp

__all__ = ["prepare_circuit", "with_measurements"]


def with_measurements(ir: LogicalIR) -> LogicalIR:
    """沒有任何量測的電路在末端量測每個 qubit（qubit q → clbit q）；其他電路原樣回傳。
    A circuit without any measurement gets one per qubit at the end (qubit q → clbit q); any other
    circuit is returned unchanged."""
    if any(op.name == "measure" for op in ir.ops):
        return ir
    ends = tuple(LogicalOp("measure", (q,), (), (q,)) for q in range(ir.n_qubits))
    return replace(ir, n_clbits=max(ir.n_clbits, ir.n_qubits), ops=(*ir.ops, *ends))


def prepare_circuit(circuit: QuantumCircuit | LogicalIR) -> LogicalIR:
    """P1：轉為 :class:`LogicalIR`、驗證每個操作，並補上缺少的量測 / to a :class:`LogicalIR`, every op
    validated, missing measurements added.

    直接給的 ``LogicalIR``（或 ``from_json``）與 ``QuantumCircuit`` 受相同的檢查 / a ``LogicalIR`` given
    directly (or from ``from_json``) gets the same checks as a ``QuantumCircuit``.

    Raises:
        CompileError: COMP-E001，未知閘 / unknown gate.
        CircuitError: CIRC-E001（索引超出範圍）、CIRC-E002（參數錯誤）/ index out of range, bad parameters.
    """
    if isinstance(circuit, QuantumCircuit):
        return with_measurements(circuit.to_ir())  # append() 已逐一驗證 / validated by append()
    for op in circuit.ops:
        if op.name != "barrier" and op.name not in GATE_ARITY:
            raise CompileError(
                "COMP-E001",
                f"未知或不支援的邏輯閘 '{op.name}'",
                f"unknown or unsupported gate '{op.name}'",
                f"可用的操作：{choices(GATE_ARITY, op.name, 30)}、barrier",
                f"available operations: {choices(GATE_ARITY, op.name, 30)}, barrier",
            )
    QuantumCircuit.from_ir(circuit)
    return with_measurements(circuit)

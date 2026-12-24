"""閘模型降階（架構中立）：旋轉段 + CZ 序列 + 末端量測。

Architecture-neutral gate-model lowering: rotation segments, a CZ sequence and terminal
measurements. 光量子的 postselected CZ 路線與 plugin 架構（超導 flux-pulse CZ、離子 Mølmer–Sørensen）
都從這裡開始，各自再把旋轉與 CZ 對應到原生操作（spec §5.5、§10.6）。
The photonic post-selected CZ route and the plug-in architectures (superconducting flux-pulse CZ,
trapped-ion Mølmer–Sørensen) all start here and map the rotations and CZs to their native ops.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from qcsope.compiler.angles import Rotation, rotation_of
from qcsope.compiler.native import expand_macros
from qcsope.errors import CompileError
from qcsope.frontend import LogicalIR, QuantumCircuit, lower_conditions

__all__ = ["GateModelProgram", "lower_rotation_cz"]


@dataclass(frozen=True, slots=True)
class GateModelProgram:
    """降階結果 / the lowered program.

    Attributes:
        ir: 條件已降階的邏輯 IR / logical IR with conditions lowered.
        segments: 旋轉段（長度 = CZ 數 + 1），每段每個 qubit 一個旋轉 / rotation segments, one rotation
            per qubit per segment.
        czs: 每個 CZ 的 (較小, 較大) qubit / each CZ as (lower, higher) qubit.
        measured: qubit → clbit，依程式順序 / measurement map, in program order.
    """

    ir: LogicalIR
    segments: tuple[tuple[Rotation, ...], ...]
    czs: tuple[tuple[int, int], ...]
    measured: Mapping[int, int]


def lower_rotation_cz(circuit: QuantumCircuit | LogicalIR, route: str = "gate-model") -> GateModelProgram:
    """P1–P2：把電路分成旋轉段與 CZ / split a circuit into rotation segments and CZs.

    Args:
        route: 錯誤訊息中的路線名稱 / route name used in error messages.

    Raises:
        CompileError: COMP-E001（未知閘）、COMP-E020（量測後還有操作、reset、古典控制）/ unknown gate;
            operations after measurement, reset or classical control.
    """
    ir = lower_conditions(circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit)
    n = ir.n_qubits
    pending = [Rotation() for _ in range(n)]
    segments: list[tuple[Rotation, ...]] = []
    czs: list[tuple[int, int]] = []
    measured: dict[int, int] = {}
    touched: set[int] = set()
    for lop in ir.ops:
        if lop.name == "reset" and lop.qubits[0] not in touched:
            continue  # 尚未使用的 qubit 本來就是 |0⟩ / an unused qubit is in |0⟩ already
        if lop.name in ("reset", "rz_if"):
            raise CompileError(
                "COMP-E020",
                f"{route} 路線不支援 '{lop.name}'（沒有 feed-forward）",
                f"the {route} route does not support '{lop.name}' (no feed-forward)",
            )
        for op in expand_macros(lop):
            if op.name == "barrier":
                continue
            touched.update(op.qubits)
            if any(w in measured for w in op.qubits):
                raise CompileError(
                    "COMP-E020",
                    f"'{op.name}' 在量測之後；{route} 路線只支援末端量測",
                    f"'{op.name}' follows a measurement; the {route} route supports terminal measurements only",
                )
            if op.name == "cz":
                segments.append(tuple(pending))
                pending = [Rotation() for _ in range(n)]
                a, b = op.qubits
                czs.append((min(a, b), max(a, b)))  # CZ 對稱 / CZ is symmetric
            elif op.name == "measure":
                measured[op.qubits[0]] = op.clbits[0] if op.clbits else op.qubits[0]
            else:
                w = op.qubits[0]
                pending[w] = pending[w].then(rotation_of(op))
    segments.append(tuple(pending))
    return GateModelProgram(ir, tuple(segments), tuple(czs), measured)

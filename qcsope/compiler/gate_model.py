"""閘模型降階（架構中立）：旋轉段 + CZ 序列 + 末端量測。

Architecture-neutral gate-model lowering: rotation segments, a CZ sequence and terminal
measurements. 光量子的 postselected CZ 路線與 plugin 架構（超導 flux-pulse CZ、離子 Mølmer–Sørensen）
都從這裡開始，各自再把旋轉與 CZ 對應到原生操作（spec §5.5、§10.6）。
The photonic post-selected CZ route and the plug-in architectures (superconducting flux-pulse CZ,
trapped-ion Mølmer–Sørensen) all start here and map the rotations and CZs to their native ops.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from qcsope.compiler.angles import Rotation, rotation_of
from qcsope.compiler.native import expand_macros
from qcsope.compiler.paths import CandidatePath, OpPath
from qcsope.errors import CompileError
from qcsope.frontend import LogicalIR, QuantumCircuit, lower_conditions

__all__ = ["GateModelProgram", "NativePart", "lower_rotation_cz"]


@dataclass(frozen=True, slots=True)
class NativePart:
    """一個邏輯操作展開後的一部分 / one part of an expanded logical op.

    Attributes:
        kind: ``rotation``（併入某段的旋轉）、``cz`` 或 ``measure`` / a rotation merged into a segment, a CZ
            or a measurement.
        qubits: 作用的 qubit / the qubits it acts on.
        index: 第幾段旋轉或第幾個 CZ（量測為 -1）/ which segment or CZ (-1 for a measurement).
    """

    kind: Literal["rotation", "cz", "measure"]
    qubits: tuple[int, ...]
    index: int


@dataclass(frozen=True, slots=True)
class GateModelProgram:
    """降階結果 / the lowered program.

    Attributes:
        ir: 條件已降階的邏輯 IR / logical IR with conditions lowered.
        segments: 旋轉段（長度 = CZ 數 + 1），每段每個 qubit 一個旋轉 / rotation segments, one rotation
            per qubit per segment.
        czs: 每個 CZ 的 (較小, 較大) qubit / each CZ as (lower, higher) qubit.
        measured: qubit → clbit，依程式順序 / measurement map, in program order.
        parts: ``ir`` 的每個操作展開成哪些部分（barrier 沒有）/ the parts each op of ``ir`` expands to (none
            for a barrier).
    """

    ir: LogicalIR
    segments: tuple[tuple[Rotation, ...], ...]
    czs: tuple[tuple[int, int], ...]
    measured: Mapping[int, int]
    parts: tuple[tuple[NativePart, ...], ...]

    def op_paths(
        self,
        rotations: Mapping[tuple[int, int], CandidatePath],
        czs: Mapping[int, CandidatePath],
        measure: Callable[[int], OpPath],
    ) -> tuple[OpPath, ...]:
        """每個邏輯操作由哪些已選路徑實作（§9.5）/ which chosen paths implement each logical op (§9.5).

        同一段的旋轉融合成一個脈衝，所以那一段的每個操作都由該脈衝實作 / the rotations of one segment are
        merged into one pulse, so that pulse implements every op of the segment.

        Args:
            rotations: (段, qubit) → 選中的路徑 / (segment, qubit) → the chosen path.
            czs: CZ 序號 → 選中的路徑 / CZ number → the chosen path.
            measure: qubit → 讀出路徑 / qubit → its readout path.
        """
        out = []
        for parts in self.parts:
            ids: list[str] = []
            comps: list[str] = []
            for p in parts:
                if p.kind == "measure":
                    path = measure(p.qubits[0])
                    ids.append(path.path_id)
                    comps.extend(path.components)
                else:
                    c = czs[p.index] if p.kind == "cz" else rotations[p.index, p.qubits[0]]
                    ids.append(c.id)
                    comps.extend(c.components)
            out.append(OpPath("+".join(dict.fromkeys(ids)) or "no_operation", tuple(dict.fromkeys(comps))))
        return tuple(out)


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
    parts: list[tuple[NativePart, ...]] = []
    for lop in ir.ops:
        mine: list[NativePart] = []
        if lop.name == "reset" and lop.qubits[0] not in touched:
            parts.append(())
            continue  # 尚未使用的 qubit 本來就是 |0⟩ / an unused qubit is in |0⟩ already
        if lop.name in ("reset", "rz_if"):
            raise CompileError(
                "COMP-E020",
                f"{route} 路線不支援 '{lop.name}'（沒有 feed-forward）",
                f"the {route} route does not support '{lop.name}' (no feed-forward)",
                f"移除 '{lop.name}'，或改用有 fbqc 區塊的裝置與 MBQC 路線（route='mbqc'）",
                f"remove '{lop.name}', or use a device with an fbqc block and the MBQC route (route='mbqc')",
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
                    "把所有量測移到電路最後；中途量測需要 MBQC 路線的 feed-forward（route='mbqc'）",
                    "move every measurement to the end; mid-circuit measurements need the feed-forward of "
                    "the MBQC route (route='mbqc')",
                )
            if op.name == "cz":
                mine.append(NativePart("cz", op.qubits, len(czs)))
                segments.append(tuple(pending))
                pending = [Rotation() for _ in range(n)]
                a, b = op.qubits
                czs.append((min(a, b), max(a, b)))  # CZ 對稱 / CZ is symmetric
            elif op.name == "measure":
                mine.append(NativePart("measure", op.qubits, -1))
                measured[op.qubits[0]] = op.clbits[0] if op.clbits else op.qubits[0]
            else:
                w = op.qubits[0]
                mine.append(NativePart("rotation", op.qubits, len(czs)))
                pending[w] = pending[w].then(rotation_of(op))
        parts.append(tuple(mine))
    segments.append(tuple(pending))
    return GateModelProgram(ir, tuple(segments), tuple(czs), measured, tuple(parts))

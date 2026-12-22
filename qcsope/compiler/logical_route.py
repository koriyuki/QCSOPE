"""``CompileOptions.qec`` 路線：邏輯程式（spec §10.1、§15）。

The ``CompileOptions.qec`` route: a logical program for QEC execution (spec §10.1, §15).

設定 ``qec`` 時編譯器不產生物理脈衝程式：邏輯電路經 P1／P2（Clifford+T，Solovay–Kitaev 合成到
``qec.synthesis_epsilon``）成為 :class:`LogicalProgram`，由後端以 §15 的邏輯錯誤模型在 T3 執行。
With ``qec`` set the compiler emits no physical program: the logical circuit goes through P1/P2
(Clifford+T, Solovay–Kitaev synthesis to ``qec.synthesis_epsilon``) into a :class:`LogicalProgram`,
which the backend runs at T3 with §15's logical error model.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from qcsope.compiler.clifford_t import CliffordTProgram, decompose_clifford_t
from qcsope.compiler.compile import CompileOptions, QECOptions
from qcsope.errors import CompileError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import RealizedDevice
from qcsope.provenance.trace import ProvenanceTrace

__all__ = ["LogicalProgram", "compile_logical", "register_logical_tracer"]

#: :meth:`LogicalProgram.trace` 的實作；邏輯錯誤模型在 compiler 之上的層，由 :mod:`qcsope.backends.t3`
#: 匯入時登錄 / the implementation of :meth:`LogicalProgram.trace`; the logical error model lives above
#: the compiler, so :mod:`qcsope.backends.t3` registers it on import
_TRACER: list[Callable[[LogicalProgram, int], ProvenanceTrace]] = []


def register_logical_tracer(fn: Callable[[LogicalProgram, int], ProvenanceTrace]) -> None:
    """登錄 :meth:`LogicalProgram.trace` 的實作 / register the implementation of ``trace``."""
    _TRACER[:] = [fn]


@dataclass(frozen=True, slots=True)
class LogicalProgram:
    """有 QEC 執行的編譯結果 / the compiled program of a run with QEC.

    Attributes:
        ir: 原始邏輯電路（T3 依 §8.5 在執行時降階）/ the source logical circuit (T3 lowers it at run time).
        qec: QEC 選項（碼距、解碼器、蒸餾…）/ QEC options.
        clifford_t: P2 的 Clifford+T 電路（Solovay–Kitaev）/ P2's Clifford+T circuit.
        options: 使用的編譯選項 / the compile options used.
        diagnostics: 編譯註記 / compile notes.
        model: 編譯時使用的控制系統模型（:meth:`trace` 用）/ the control model the program was
            compiled against (used by :meth:`trace`).
    """

    ir: LogicalIR
    qec: QECOptions
    clifford_t: CliffordTProgram
    options: CompileOptions
    diagnostics: tuple[str, ...] = ()
    model: RealizedDevice | None = field(default=None, repr=False, compare=False)

    def trace(self, op_index: int) -> ProvenanceTrace:
        """第 ``op_index`` 個邏輯操作的 provenance trace（spec §9.5）：由編譯模型推導 §15 的邏輯錯誤
        模型，trace 從 T3 一路展開到 T0。Provenance trace of logical op ``op_index``: §15's logical
        error model is derived from the compile model, and the trace expands from T3 down to T0.

        Raises:
            LookupError: 沒有該操作、程式沒有編譯模型，或沒有登錄實作 / no such op, no compile model,
                or no registered implementation.
        """
        if not _TRACER:
            raise LookupError("no logical tracer registered (import qcsope) / 未登錄 trace 實作")
        return _TRACER[0](self, op_index)

    def summary(self) -> dict[str, Any]:
        """摘要 / summary."""
        return {
            "route": "qec",
            "d": self.qec.d,
            "decoder": self.qec.decoder,
            "n_qubits": self.ir.n_qubits,
            "synthesis_epsilon": self.clifford_t.epsilon,
            "synthesis_error": self.clifford_t.synthesis_error,
            "n_synthesized": self.clifford_t.n_synthesized,
            "t_count": self.clifford_t.t_count,
        }


def compile_logical(
    circuit: QuantumCircuit | LogicalIR, device: RealizedDevice, options: CompileOptions
) -> LogicalProgram:
    """``options.qec`` 路線 / the ``options.qec`` route.

    Raises:
        CompileError: COMP-E020（裝置沒有 fbqc 區塊，無法推導邏輯錯誤模型）/ the device has no fbqc
            block, so no logical error model can be derived.
        ValueError: ``options.qec`` 未設定 / ``options.qec`` is unset.
    """
    qec = options.qec
    if qec is None:
        raise ValueError("compile_logical needs CompileOptions.qec / 需要 CompileOptions.qec")
    if not isinstance(device.device.raw.get("fbqc"), Mapping):
        raise CompileError(
            "COMP-E020",
            "CompileOptions.qec 需要有 fbqc 區塊的裝置（§15 的邏輯錯誤模型由 FBQC 晶格推導）",
            "CompileOptions.qec needs a device with an fbqc block (§15's logical error model is derived "
            "from the FBQC lattice)",
            "改用 FBQC 裝置，或移除 qec 選項",
            "use an FBQC device, or drop the qec option",
        )
    ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
    ct = decompose_clifford_t(ir, qec.synthesis_epsilon)
    note = (
        f"qec route: d={qec.d}, Clifford+T with {ct.t_count} T gates "
        f"({ct.n_synthesized} Solovay–Kitaev blocks, total synthesis error ≤ {ct.synthesis_error:.3g})"
    )
    return LogicalProgram(ir, qec, ct, options, (note,), device)

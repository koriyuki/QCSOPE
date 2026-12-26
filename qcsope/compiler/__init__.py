"""編譯器（spec §10）：電路 → Physical IR。單 qubit 電路走直接路線（CP3）；多 qubit 電路走 MBQC/FBQC
路線（CP8：P2 原生分解 → P3 量測圖樣 → P4 fusion 網路 → 路徑選擇 → P6 排程）。

Compiler (spec §10): circuit → Physical IR. Single-qubit circuits take the direct route (CP3);
multi-qubit circuits take the MBQC/FBQC route (CP8: P2 native decomposition → P3 measurement
pattern → P4 fusion network → path selection → P6 scheduling).
物理層合約：不得匯入理想閘 / must not import ideal gates.
"""

from qcsope.compiler.clifford_t import CliffordTProgram, decompose_clifford_t
from qcsope.compiler.compile import (
    COMPILER_VERSION,
    CompiledProgram,
    CompileOptions,
    QECOptions,
    compile_circuit,
    compile_measurement,
    compile_readout,
)
from qcsope.compiler.entry import compile, predicted_success, route_cost, select_single_qubit_route
from qcsope.compiler.linear_optics import PostselectedProgram, compile_postselected
from qcsope.compiler.logical_route import LogicalProgram, compile_logical
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.compiler.passes import CompileContext, CompilerPass, run_passes
from qcsope.compiler.pir import PhysicalIR, validate_pir_against_device

__all__ = [
    "COMPILER_VERSION",
    "CliffordTProgram",
    "CompileContext",
    "CompileOptions",
    "CompiledProgram",
    "CompilerPass",
    "LogicalProgram",
    "MBQCProgram",
    "PhysicalIR",
    "PostselectedProgram",
    "QECOptions",
    "compile",
    "compile_circuit",
    "compile_logical",
    "compile_mbqc",
    "compile_measurement",
    "compile_postselected",
    "compile_readout",
    "decompose_clifford_t",
    "predicted_success",
    "route_cost",
    "run_passes",
    "select_single_qubit_route",
    "validate_pir_against_device",
]

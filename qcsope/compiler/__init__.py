"""編譯器（spec §10）：電路 → Physical IR。CP3 支援單 qubit 電路；MBQC 與 fusion 網路於 CP8 加入。

Compiler (spec §10): circuit → Physical IR. CP3 supports single-qubit circuits; MBQC and fusion
networks arrive in CP8. 物理層合約：不得匯入理想閘 / must not import ideal gates.
"""

from qcsope.compiler.compile import (
    COMPILER_VERSION,
    CompiledProgram,
    CompileOptions,
    compile_circuit,
    compile_measurement,
)
from qcsope.compiler.pir import PhysicalIR, validate_pir_against_device

__all__ = [
    "COMPILER_VERSION",
    "CompileOptions",
    "CompiledProgram",
    "PhysicalIR",
    "compile_circuit",
    "compile_measurement",
    "validate_pir_against_device",
]

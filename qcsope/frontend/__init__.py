"""使用者電路介面 QuantumCircuit 與 Logical IR（spec §10.2、§19）。

User circuit front end, ``QuantumCircuit``, and the Logical IR (spec §10.2, §19).
"""

from qcsope.frontend.circuit import QuantumCircuit
from qcsope.frontend.conditions import has_conditions, lower_conditions, lower_conditions_with_origin
from qcsope.frontend.ir import ClassicalCondition, LogicalIR, LogicalOp
from qcsope.frontend.prepare import prepare_circuit, with_measurements
from qcsope.frontend.qasm3 import QASMUnsupported, from_qasm3

__all__ = [
    "ClassicalCondition",
    "LogicalIR",
    "LogicalOp",
    "QASMUnsupported",
    "QuantumCircuit",
    "from_qasm3",
    "has_conditions",
    "lower_conditions",
    "lower_conditions_with_origin",
    "prepare_circuit",
    "with_measurements",
]

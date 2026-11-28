"""驗證層：可使用理想閘矩陣，僅供測試比對（spec §3 P1）。

Validation layer: may use ideal gate matrices, for comparison only (spec §3 P1).
"""

from qcsope.validation.ideal import (
    basis_state,
    circuit_unitary,
    ideal_distribution,
    ideal_measurement_effects,
    ideal_output_state,
)

__all__ = [
    "basis_state",
    "circuit_unitary",
    "ideal_distribution",
    "ideal_measurement_effects",
    "ideal_output_state",
]

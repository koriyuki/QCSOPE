"""Grover 與 Shor-15（spec §16，CP9–CP10）。

Grover and Shor-15 (spec §16, CP9-CP10).
"""

from qcsope.algorithms.grover import grover, grover_circuit, optimal_iterations, theoretical_success
from qcsope.algorithms.revsynth import MCT, append_mct, append_mcz, apply_mcts, modmul_permutation, tbs
from qcsope.algorithms.shor import (
    SUPPORTED_A,
    FactorReport,
    ShorOutcome,
    bits_to_int,
    shor_circuit,
    shor_factor,
    shor_postprocess,
    shor_success_keys,
)

__all__ = [
    "MCT",
    "SUPPORTED_A",
    "FactorReport",
    "ShorOutcome",
    "append_mct",
    "append_mcz",
    "apply_mcts",
    "bits_to_int",
    "grover",
    "grover_circuit",
    "modmul_permutation",
    "optimal_iterations",
    "shor_circuit",
    "shor_factor",
    "shor_postprocess",
    "shor_success_keys",
    "tbs",
    "theoretical_success",
]

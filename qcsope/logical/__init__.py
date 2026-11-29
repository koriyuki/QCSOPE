"""邏輯錯誤模型與 magic state（spec §15，CP12）。

Logical error models and magic states (spec §15, CP12).
"""

from qcsope.engines.t3.pauli import PauliChannel
from qcsope.logical.lowering import OpCost, lower_ir, op_cost, synthesis_t_count
from qcsope.logical.model import (
    FACTORY_15TO1_CYCLES,
    FACTORY_15TO1_PATCHES,
    OP_KEYS,
    LogicalErrorModel,
    LogicalResourceReport,
    PatchCost,
    build_logical_error_model,
    distill_15to1,
)

__all__ = [
    "FACTORY_15TO1_CYCLES",
    "FACTORY_15TO1_PATCHES",
    "OP_KEYS",
    "LogicalErrorModel",
    "LogicalResourceReport",
    "OpCost",
    "PatchCost",
    "PauliChannel",
    "build_logical_error_model",
    "distill_15to1",
    "lower_ir",
    "op_cost",
    "synthesis_t_count",
]

"""EDR DEF-PHYS-008.1：``LogicalErrorModel.ideal()`` 不得注入任何錯誤（包含任意角度的合成誤差）。

DEF-PHYS-008.1: ``LogicalErrorModel.ideal()`` must inject no error at all, including the synthesis
error of arbitrary-angle rotations.
"""

from __future__ import annotations

import math

from qcsope.algorithms.shor import shor_circuit
from qcsope.frontend.ir import LogicalOp
from qcsope.logical.lowering import lower_ir
from qcsope.logical.model import LogicalErrorModel


def test_edr_ideal_model_has_zero_synthesis_error() -> None:
    m = LogicalErrorModel.ideal()
    assert m.synthesis_epsilon == 0.0
    op = LogicalOp("rz", (0,), (0.123,))
    for _, ch in m.op_channels(op, 2):
        assert ch.error_probability == 0.0


def test_edr_ideal_model_shor15_injects_nothing() -> None:
    """理想模型下 Shor-15 降階後每個操作的通道錯誤率都是 0 / every channel is error-free."""
    m = LogicalErrorModel.ideal()
    low, _ = lower_ir(shor_circuit(15, 7, "textbook").to_ir())
    total = 0.0
    for op in low.ops:
        for _, ch in m.op_channels(op, low.n_qubits):
            total += ch.error_probability
    assert total == 0.0
    assert not math.isnan(m.cycle_s)

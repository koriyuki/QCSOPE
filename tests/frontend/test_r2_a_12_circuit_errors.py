"""R2-A-12：電路 API 對錯誤型別的引數給有代碼與修正建議的錯誤，不是原始的 TypeError 等（spec §19.1 要求 2）。

R2-A-12: arguments of the wrong type get a coded error with a fix hint from the circuit API, not a raw
TypeError, OverflowError or AttributeError (spec §19.1, requirement 2).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from fractions import Fraction
from typing import Any

import numpy as np
import pytest

from qcsope.errors import CircuitError
from qcsope.frontend import ClassicalCondition, QuantumCircuit

Build = Callable[[QuantumCircuit], Any]


@pytest.mark.parametrize(
    ("build", "code", "hint"),
    [
        (lambda c: c.rx("pi", 0), "CIRC-E002", "math.pi"),
        (lambda c: c.rx(1j, 0), "CIRC-E002", "math.pi"),
        (lambda c: c.rx(None, 0), "CIRC-E002", "math.pi"),
        (lambda c: c.rx(10**400, 0), "CIRC-E002", "2π"),
        (lambda c: c.rx(math.nan, 0), "CIRC-E002", "nan"),
        (lambda c: c.append("h", 0), "CIRC-E001", "(0,)"),
        (lambda c: c.append("measure", (0,), (), 0), "CIRC-E001", "(0,)"),
        (lambda c: c.append("rx", (0,), 1.0), "CIRC-E002", "(math.pi / 2,)"),
        (lambda c: c.append(["h"], (0,)), "CIRC-E002", "measure"),
        (lambda c: c.append("x", (0,), condition=0), "CIRC-E002", "if_bit"),
    ],
)
def test_r2_a_12_a_wrong_type_is_a_coded_error_with_a_hint(build: Build, code: str, hint: str) -> None:
    qc = QuantumCircuit(2)
    with pytest.raises(CircuitError) as err:
        build(qc)
    assert err.value.code == code
    assert hint in err.value.hint_zh
    assert hint in err.value.hint_en
    assert len(qc.ops) == 0  # 失敗的操作沒有留下來 / the failed operation is not kept


def test_r2_a_12_valid_arguments_are_still_accepted() -> None:
    qc = QuantumCircuit(2)
    qc.rx(np.float32(0.5), np.int64(0)).rx(Fraction(1, 2), 1).rx(3, 0)
    qc.append("measure", [0], [], np.array([1]))
    qc.append("x", (1,), condition=ClassicalCondition(1, 1))
    assert [op.params for op in qc.ops[:3]] == [(0.5,), (0.5,), (3.0,)]
    assert qc.ops[3].clbits == (1,)
    assert qc.ops[4].condition == ClassicalCondition(1, 1)


def test_r2_a_12_the_hint_names_the_range_at_hand() -> None:
    with pytest.raises(CircuitError) as err:
        QuantumCircuit(3).h(7)
    assert "3 qubit" in err.value.hint_en
    assert "3 個 qubit" in err.value.hint_zh

"""EDR DEF-PHYS-010.4：重要性抽樣結果的 ``probabilities(include_rejected=True)`` 必須依權重與接受率。

``probabilities(include_rejected=True)`` on an importance-sampled result must use the weights and the
accepted fraction.
"""

from __future__ import annotations

import math

import numpy as np

from qcsope.results.decode import DecodedShots
from qcsope.results.result import Result


def _weighted() -> Result:
    # 4 個條件化 shot：計數 3:1，但權重讓 "1" 佔 3/4 / 4 conditioned shots, counts 3:1, weights 1:3
    dec = DecodedShots(np.zeros(4, dtype=np.int8), np.array([[0], [0], [0], [1]], dtype=np.int8))
    return Result(dec, {"accepted_fraction": 1e-6}, weights={"0": (1.0, 1.0), "1": (3.0, 9.0)})


def test_edr_include_rejected_uses_weights_and_acceptance() -> None:
    p = _weighted().probabilities(include_rejected=True)
    assert math.isclose(p["0"], 0.25e-6, rel_tol=1e-12)
    assert math.isclose(p["1"], 0.75e-6, rel_tol=1e-12)
    assert math.isclose(p["aborted_herald"], 1 - 1e-6, rel_tol=1e-12)
    assert math.isclose(sum(p.values()), 1.0, rel_tol=1e-12)


def test_edr_conditional_probabilities_unchanged() -> None:
    p = _weighted().probabilities()
    assert math.isclose(p["1"], 0.75, rel_tol=1e-12)

"""MWPM 解碼器對替換前的自寫 blossom（spec §23.6 規則 2、3）/ MWPM against the in-house blossom it replaced.

``mwpm_be0f5ff.json`` 由 main@be0f5ff 的解碼器產生：相同種子的樣本、每個 shot 的匹配總權重與邏輯失敗數。
The file was made with the decoder of main@be0f5ff: samples from the same seeds, the total matching weight of
every shot, and the number of logical failures.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.qec import MWPMDecoder, SyndromeGraph, decode_batch, ring6_graph

OLD = json.loads((Path(__file__).parent / "mwpm_be0f5ff.json").read_text(encoding="utf-8"))


def _sample(c: dict[str, Any]) -> tuple[SyndromeGraph, np.ndarray, np.ndarray]:
    g = ring6_graph(c["L"])
    rng = np.random.default_rng(c["seed"])
    shape = (c["shots"], g.n_edges)
    er = rng.random(shape) < c["p_erase"]
    fl = np.where(er, rng.random(shape) < 0.5, rng.random(shape) < c["p_flip"])
    return g, er, fl


@pytest.mark.parametrize("case", OLD["weights"], ids=lambda c: f"d{c['L']}")
def test_spec_23_6_total_weight_equals_the_old_decoder(case: dict[str, Any]) -> None:
    g, er, fl = _sample(case)
    w = np.array([2.3, 5.1])[g.edge_type % 2]
    syn = g.syndrome(fl)
    dec = MWPMDecoder()
    for s, old in enumerate(case["total"]):
        corr = dec.decode(g, syn[s], er[s], w)
        assert np.array_equal(g.syndrome(corr[None])[0], syn[s])
        assert float(w[corr & ~er[s]].sum()) == pytest.approx(
            old, abs=2e-12
        )  # 檔案存 12 位小數 / 12 decimals


@pytest.mark.parametrize("d", [3, 5])
def test_spec_23_6_logical_error_rate_equals_the_old_decoder(d: int) -> None:
    """20,000 shots 的兩比例 z 檢定 / two-proportion z test on 20,000 shots."""
    cases = [c for c in OLD["failures"] if c["L"] == d]
    n = sum(c["shots"] for c in cases)
    assert n == 20_000
    old = sum(c["failures"] for c in cases)
    new = 0
    for c in cases:
        g, er, fl = _sample(c)
        new += int(decode_batch(MWPMDecoder(), g, fl, er)[0].any(axis=1).sum())
    p = (old + new) / (2 * n)
    assert abs(new - old) / n / np.sqrt(2 * p * (1 - p) / n) < 3.0, (old, new)

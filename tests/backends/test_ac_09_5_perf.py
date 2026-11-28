"""AC-09.5：效能預算（spec §24.6）。Grover-2 10⁴ shots（T1）≤ 10 min；Grover-3 10⁴ shots ≤ 1 h。

AC-09.5: performance budgets (spec §24.6). Grover-2, 10⁴ shots (T1) ≤ 10 min; Grover-3 ≤ 1 h.

``perf``：CI 在獨立步驟中序列執行、不計覆蓋率。Grover-3 需要約 40 分鐘，另標 ``slow``（nightly）。
``perf``: CI runs these serially without coverage. Grover-3 takes ~40 minutes and is also ``slow``
(nightly). 時間包含編譯（含 instrument 萃取）/ times include compilation (with instrument extraction).
"""

from __future__ import annotations

import time

import pytest
from fbqc_helpers import p2_backend

from qcsope.algorithms import grover
from qcsope.compiler.compile import CompileOptions

SHOTS = 10_000


def _timed(n: int, marked: str, preset: str) -> tuple[float, dict[str, float], str]:
    t0 = time.perf_counter()
    vb = p2_backend(preset, seed=3)
    prog = vb.compile(grover(n, marked), CompileOptions(multiplexing=64))
    res = vb.run(prog, SHOTS, 1).result()
    return time.perf_counter() - t0, res.probabilities(), str(res.manifest["sampling"])


@pytest.mark.perf
def test_ac_09_5_grover2_literature_within_10_min() -> None:
    elapsed, probs, mode = _timed(2, "11", "literature_2026")
    assert elapsed <= 600.0
    assert mode == "fusions"
    assert probs["11"] > 0.6


@pytest.mark.perf
@pytest.mark.slow
def test_ac_09_5_grover3_within_1_h() -> None:
    elapsed, probs, _mode = _timed(3, "101", "ideal")
    assert elapsed <= 3600.0
    assert probs["101"] > 0.9

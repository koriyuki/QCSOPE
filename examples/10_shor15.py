"""10 — Shor 分解 15（無 QEC，T1，iterative 相位估計）。

10 — Factoring 15 with Shor's algorithm without QEC (T1, iterative phase estimation).

**[中]** 沒有 QEC 時每個 fusion 都必須成功，計數是在「所有 fusion 成功」條件下的重要性抽樣；報告的
``conditioned`` 會標示。完整的 10³ shot 執行需要數小時，可用 ``run_resumable`` 中斷與續跑。
**[EN]** Without QEC every fusion must succeed, so counts are importance-sampled conditional on fusion
success (``conditioned`` says so). A full 10³-shot run takes hours; ``run_resumable`` can be resumed.
"""

from __future__ import annotations

from _common import DEVICES, SMOKE

from qcsope.algorithms import shor_factor
from qcsope.backends import VirtualBackend
from qcsope.compiler.compile import CompileOptions

vb = VirtualBackend(DEVICES / "photonic/p2_fbqc_small.qhdl.yaml", preset="ideal", tier="T1", seed=3)
rep = shor_factor(
    vb,
    N=15,
    a=7,
    variant="compiled" if SMOKE else "iterative",
    max_runs=1 if SMOKE else 6,
    shots_per_run=2 if SMOKE else 64,
    options=CompileOptions(multiplexing=64),
)
print(
    "factors:", rep.factors, " p_success_per_shot:", rep.p_success_per_shot, " conditioned:", rep.conditioned
)

"""SPEC-ENG-016：``FusionSlot.retries``（spec §10.5「每個 fusion 位置以多工重試，緩衝損耗計入」）。

只有新鮮片段之間的合併可以重試：節點的片段製備與合併 fusion 是一個組裝單位，失敗時丟棄重來；連到其他節點
的邊 fusion 仍為 1。重試次數在 1..M 中使 成功率 × 緩衝透射 最大，成本模型與 T1 一致。

SPEC-ENG-016: ``FusionSlot.retries``. Only merges between fresh pieces can be retried: a node's
pieces and merge fusions form one assembly, discarded and redone on failure; edge fusions keep 1. The
retry count maximizes success × buffer transmission over 1..M, and the cost model agrees with T1.
"""

from __future__ import annotations

import math
from functools import cache
from typing import Any

import pytest
from fbqc_helpers import grover2, p2_backend

from qcsope.backends.fbqc import executable_pattern
from qcsope.channels.primitives import fusion_quality
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.plan import assembly_success
from qcsope.engines.t1 import AssemblyStep
from qcsope.engines.t1.engine import assembly_probability

OPTS = CompileOptions(multiplexing=64)


@cache
def _setup(preset: str) -> tuple[Any, Any]:
    vb = p2_backend(preset, seed=3)
    return vb, vb.compile(grover2(), OPTS)


def test_spec_eng_016_assembly_success_formula() -> None:
    assert assembly_success(0.5, 1) == pytest.approx(0.5)
    assert assembly_success(0.5, 3) == pytest.approx(1 - 0.125)
    assert assembly_success(1e-9, 10) == pytest.approx(1e-8, rel=1e-6)
    assert assembly_success(0.0, 5) == 0.0
    assert assembly_probability(0.3, 4) == pytest.approx(assembly_success(0.3, 4))


@pytest.mark.parametrize("preset", ["ideal", "literature_2026"])
def test_spec_eng_016_retries_on_merges_only(preset: str) -> None:
    vb, prog = _setup(preset)
    net = prog.network
    merges = [f for f in net.fusions if f.purpose == "merge"]
    edges = [f for f in net.fusions if f.purpose == "edge"]
    assert merges
    assert all(f.retries == 1 for f in edges)
    assert all(1 < f.retries <= OPTS.multiplexing for f in merges)
    exe, _ = executable_pattern(prog, vb.realized, vb.module_instruments())
    groups = [s for s in exe.steps if isinstance(s, AssemblyStep)]
    assert len(groups) == len({f.nodes[0] for f in merges})
    for g in groups:
        assert len(g.preps) == len(g.fusions) + 1
        assert g.fused_qubits <= {q for p in g.preps for q in p.qubits}


def test_spec_eng_016_retry_count_balances_buffer_loss() -> None:
    """重試次數在 1..M 中使 成功率 × 緩衝透射 最大 / retry count maximizes success × buffer transmission."""
    lit, _ = _setup("literature_2026")
    lmods = lit.module_instruments()
    # 有損延遲線：緩衝透射隨時間嚴格下降 / lossy delay lines: transmission strictly falls with time
    t1, t2 = lmods.buffer_transmission(1e-7), lmods.buffer_transmission(1e-6)
    assert 1.0 > t1 > t2 > 0.0
    assert lmods.buffer_transmission(0.0) == 1.0
    vb, prog = _setup("ideal")
    r_ideal = max(f.retries for f in prog.network.fusions)
    mods = vb.module_instruments()
    # 理想延遲線無損 / ideal delay lines are lossless
    assert mods.buffer_transmission(1e-6) == pytest.approx(1.0)
    slot = prog.schedule.slot_s
    k_surv = 4  # 兩片段：6 個光子 − 2 個被 fusion / two pieces: 6 photons − 2 fused
    merge = next(f for f in prog.network.fusions if f.purpose == "merge")
    q = fusion_quality(mods.fusion(merge.kind))[0]  # 合併 fusion 的成功率 / merge success
    herald = 1.0 - (1.0 - mods.preparation("ghz3").herald_prob) ** OPTS.multiplexing
    vals = [
        assembly_success(herald**2 * q, r) * mods.buffer_transmission((r - 1) * slot) ** k_surv
        for r in range(1, OPTS.multiplexing + 1)
    ]
    # 取最小的 R：之後的增益低於數值精度 / smallest R past which gains are below float precision
    best = 0
    for i, v in enumerate(vals):
        if v > vals[best] * (1 + 1e-12):
            best = i
    assert r_ideal == 1 + best
    assert vals[best] > 0.999


def test_spec_eng_016_t1_matches_prediction() -> None:
    vb, prog = _setup("ideal")
    cond = vb.run_t1(prog, 100, 1, condition_on_fusions=True)
    # 條件化抽樣：組裝的權重 = 1 − (1 − q)^R，與成本模型的預測相同 / conditioned weights equal the cost model
    assert cond.accepted_fraction == pytest.approx(prog.predicted_shot_success, rel=1e-6)
    unc = vb.run_t1(prog, 3000, 2)
    sigma = math.sqrt(prog.predicted_shot_success * (1 - prog.predicted_shot_success) / 3000)
    assert abs(unc.accepted_fraction - prog.predicted_shot_success) < 5 * sigma
    assert unc.probabilities() == {"11": 1.0}
    # 沒有重試時預估成功率較低 / without retries the predicted success is lower
    mods = vb.module_instruments()
    herald = 1.0 - (1.0 - mods.preparation("ghz3").herald_prob) ** OPTS.multiplexing
    merges = [f for f in prog.network.fusions if f.purpose == "merge"]
    gain = 1.0
    for f in merges:
        q = herald**2 * fusion_quality(mods.fusion(f.kind))[0]  # 兩片段 / two pieces
        gain *= assembly_success(q, f.retries) / q
    assert gain > 1.5

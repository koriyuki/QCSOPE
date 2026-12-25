"""AC-10.1～10.5、10.7：FBQC 上的 Shor-15（無 QEC）。

AC-10.1 to 10.5 and 10.7: Shor-15 on FBQC (no QEC).

* textbook 與 iterative 都是約 580 個邏輯閘；編譯器把圖樣節點度限制到 1（``max_node_degree="auto"``），
  T1 同時只需約 21 個光子 qubit，每條軌跡約 10 秒，所以完整的 L0 統計測試標為 ``slow``（nightly）。
  textbook and iterative are ~580 logical gates; the compiler caps node degree at 1, so T1 needs ~21
  live photonic qubits and ~10 s per trajectory; the full L0 statistics are ``slow`` (nightly).
* 理想分布由 ``qcsope.validation`` 計算，因此此檔放在 tests/analysis。
  The ideal distribution comes from ``qcsope.validation``, hence tests/analysis.
"""

from __future__ import annotations

import math
from functools import cache

import pytest
from fbqc_helpers import p2_backend

from qcsope.algorithms import (
    MCT,
    SUPPORTED_A,
    apply_mcts,
    bits_to_int,
    modmul_permutation,
    shor_circuit,
    shor_factor,
    shor_postprocess,
    shor_success_keys,
    tbs,
)
from qcsope.algorithms.shor import _controlled_modmul
from qcsope.analysis import fbqc_noise_budget, fbqc_report
from qcsope.backends import VirtualBackend
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram
from qcsope.frontend import QuantumCircuit
from qcsope.validation.ideal import ideal_distribution

OPTS = CompileOptions(multiplexing=64)
IDEAL_KEYS = {"000": 0.25, "001": 0.25, "010": 0.25, "011": 0.25}  # x = 0, 4, 2, 6


@cache
def _backend(preset: str) -> VirtualBackend:
    return p2_backend(preset, seed=3)  # type: ignore[no-any-return]


@cache
def _program(preset: str, variant: str) -> MBQCProgram:
    prog = _backend(preset).compile(shor_circuit(15, 7, variant), OPTS)  # type: ignore[arg-type]
    assert isinstance(prog, MBQCProgram)
    return prog


# ------------------------------------------------------------------------------------- AC-10.1
@pytest.mark.parametrize("a", SUPPORTED_A)
@pytest.mark.parametrize("k", [0, 1, 2])
def test_ac_10_1_tbs_classical(a: int, k: int) -> None:
    """TBS 產生的 MCT 網路在每個基底態上等於排列 / the MCT network equals the permutation."""
    factor = pow(a, 2**k, 15)
    perm = modmul_permutation(factor, 15, 4)
    gates = tbs(perm)
    assert all(isinstance(g, MCT) for g in gates)
    assert [apply_mcts(gates, y) for y in range(16)] == perm
    assert perm[:15] == [(factor * y) % 15 for y in range(15)]
    assert perm[15] == 15  # y ≥ N 不動 / y ≥ N is fixed


@pytest.mark.parametrize("a", SUPPORTED_A)
@pytest.mark.parametrize("k", [0, 1, 2])
def test_ac_10_1_synthesized_circuit_is_the_permutation(a: int, k: int) -> None:
    """加上控制、分解為 Clifford + T 後，validation 模擬的電路仍是 y ↦ a^{2^k} y mod 15（控制為 0 時不動）。
    With the control added and Clifford + T decomposition, the validated circuit is y ↦ a^{2^k} y mod 15
    (identity when the control is 0)."""
    factor = pow(a, 2**k, 15)
    for ctrl in (0, 1):
        for y in range(16):
            qc = QuantumCircuit(5, 4)
            if ctrl:
                qc.x(0)
            for j in range(4):
                if (y >> j) & 1:
                    qc.x(1 + j)
            _controlled_modmul(qc, 0, [1, 2, 3, 4], factor, 15)
            for j in range(4):
                qc.measure(1 + j, j)
            dist = ideal_distribution(qc.to_ir())
            (key,) = [kk for kk, p in dist.items() if p > 1e-9]
            assert dist[key] == pytest.approx(1.0, abs=1e-9)
            want = (factor * y) % 15 if ctrl and y < 15 else y
            assert bits_to_int(key) == want, (a, k, ctrl, y)


def test_ac_10_1_circuit_sizes_and_labels() -> None:
    tb = shor_circuit(15, 7, "textbook")
    it = shor_circuit(15, 7, "iterative")
    cp = shor_circuit(15, 7, "compiled")
    assert (tb.n_qubits, it.n_qubits, cp.n_qubits) == (7, 5, 5)  # iterative 重用控制 qubit / reused control
    assert tb.metadata["compiled_with_known_answer"] is False
    assert it.metadata["compiled_with_known_answer"] is False
    assert cp.metadata["compiled_with_known_answer"] is True
    assert cp.metadata["period_used"] == 4
    assert any(op.name == "rz_if" for op in it.to_ir().ops)  # 半古典 QFT / semiclassical QFT
    assert not any(op.name == "rz_if" for op in tb.to_ir().ops)
    with pytest.raises(ValueError, match="a"):
        shor_circuit(15, 5)
    with pytest.raises(ValueError, match="N = 15"):
        shor_circuit(21, 2)


@pytest.mark.parametrize("variant", ["textbook", "iterative", "compiled"])
@pytest.mark.parametrize("a", SUPPORTED_A)
def test_ac_10_1_ideal_counts(variant: str, a: int) -> None:
    """理想分布：r = 4 → x ∈ {0, 2, 4, 6}；r = 2 → x ∈ {0, 4}，各自均勻 / ideal distributions."""
    dist = ideal_distribution(shor_circuit(15, a, variant).to_ir())  # type: ignore[arg-type]
    r = 4 if a in (2, 7, 8, 13) else 2
    want = {x: 1.0 / r for x in range(0, 8, 8 // r)}
    got = {bits_to_int(k): p for k, p in dist.items() if p > 1e-9}
    assert got.keys() == want.keys()
    for x, p in got.items():
        assert p == pytest.approx(want[x], abs=1e-9)


# ------------------------------------------------------------------------------------- AC-10.2
def _l0_check(variant: str, shots: int, seed: int) -> None:
    vb = _backend("ideal")
    prog = _program("ideal", variant)
    res = vb.run(prog, shots, seed).result()
    assert res.manifest["sampling"] == "fusions"
    assert res.manifest["max_live_qubits"] <= 24
    assert res.manifest["compiled_with_known_answer"] is False
    probs = res.probabilities()
    # L0：除了理想的四個鍵，其他鍵不得出現 / at L0 no key outside the ideal support may appear
    assert set(probs) <= set(IDEAL_KEYS), probs
    n = int(res.manifest["effective_samples"])
    for k, p0 in IDEAL_KEYS.items():
        assert abs(probs.get(k, 0.0) - p0) < 5 * math.sqrt(p0 * (1 - p0) / n), (k, probs)
    ok = set(shor_success_keys())
    p = sum(v for k, v in probs.items() if k in ok)
    assert abs(p - 0.5) < 5 * math.sqrt(0.25 / n), p


@pytest.mark.slow
@pytest.mark.parametrize("variant", ["textbook", "iterative"])
def test_ac_10_2_l0_matches_ideal(variant: str) -> None:
    _l0_check(variant, 60, seed=11)


def test_ac_10_2_l0_compiled_matches_ideal() -> None:
    """compiled 變體很小（5 qubit），作為快速層的同一檢查 / the small compiled variant, fast tier."""
    vb = _backend("ideal")
    prog = _program("ideal", "compiled")
    res = vb.run(prog, 200, 5).result()
    probs = res.probabilities()
    assert set(probs) <= set(IDEAL_KEYS), probs
    n = int(res.manifest["effective_samples"])
    for k, p0 in IDEAL_KEYS.items():
        assert abs(probs.get(k, 0.0) - p0) < 5 * math.sqrt(p0 * (1 - p0) / n)


def test_ac_10_2_iterative_compiles_within_t1_limits() -> None:
    prog = _program("ideal", "iterative")
    assert prog.network.stream_width <= 24
    assert prog.native.rules_applied.get("degree_split", 0) > 0  # 節點度上限生效 / the degree cap acted
    assert prog.cost.log_success < 0


# ------------------------------------------------------------------------------------- AC-10.3
@pytest.mark.parametrize("a", SUPPORTED_A)
def test_ac_10_3_postprocess_all_a(a: int) -> None:
    r = 4 if a in (2, 7, 8, 13) else 2
    for x in range(8):
        out = shor_postprocess([x], 3, 15, a)
        if out.success:
            assert out.factors == (3, 5)
            assert out.period == r
            assert pow(a, out.period, 15) == 1
        else:
            assert out.period is None
            assert out.reason
    # 理想分布中成功的機率 / success probability under the ideal distribution
    dist = ideal_distribution(shor_circuit(15, a, "textbook").to_ir())
    p_ok = sum(p for k, p in dist.items() if shor_postprocess([bits_to_int(k)], 3, 15, a).success)
    assert p_ok == pytest.approx(0.5, abs=1e-9)  # r = 4：x ∈ {2, 6}；r = 2：x = 4
    # 多個量測值：只要有一個可用就成功 / several measurements: success if any one works
    good = 2 if r == 4 else 4
    assert shor_postprocess([0, 0, good], 3, 15, a).success
    assert not shor_postprocess([0, 0], 3, 15, a).success
    assert not shor_postprocess([], 3, 15, a).success


def test_ac_10_3_shor_factor_reports_conditioning() -> None:
    rep = shor_factor(_backend("ideal"), 15, 7, max_runs=6, shots_per_run=4, variant="compiled", options=OPTS)
    # 條件化樣本只能宣告條件後驗成功（EDR DEF-PHYS-002）/ conditioned samples only give a posterior
    assert not rep.success
    assert rep.conditional_success
    assert rep.factors == (3, 5)
    assert rep.compiled_with_known_answer
    assert rep.conditioned  # 重要性抽樣，必須標示 / importance sampled, must be labelled
    assert rep.p_success_per_shot is not None
    # 接受率 × P(成功 | 接受)，接受率與成本模型預估一致且極小（含 fusion 重試，§10.5）/ acceptance ×
    # P(success | acc.); the acceptance matches the cost model and is tiny (fusion retries included)
    pred = _program("ideal", "compiled").cost.log_success / math.log(10.0)
    assert pred < -10
    assert rep.log10_accepted_fraction == pytest.approx(pred, abs=0.5)
    assert rep.p_success_given_accepted is not None
    assert rep.p_success_per_shot == pytest.approx(
        10.0**rep.log10_accepted_fraction * rep.p_success_given_accepted, rel=1e-9
    )
    assert 0 < rep.p_success_per_shot < 1e-10
    doc = rep.to_json()
    assert doc["factors"] == [3, 5]
    assert doc["conditioned"] is True


# ------------------------------------------------------------------------------------- AC-10.4
def test_ac_10_4_compiled_label_in_manifest() -> None:
    vb = _backend("ideal")
    res = vb.run(_program("ideal", "compiled"), 4, 1).result()
    assert res.manifest["compiled_with_known_answer"] is True
    res2 = vb.run(vb.compile(shor_circuit(15, 7, "compiled", n_count=1), OPTS), 2, 1).result()
    assert res2.manifest["compiled_with_known_answer"] is True


# ------------------------------------------------------------------------------------- AC-10.5
def _report(preset: str, variant: str, shots: int, budget_shots: int | None) -> None:
    vb = _backend(preset)
    prog = _program(preset, variant)
    keys = shor_success_keys()
    rep = fbqc_report(vb, prog.logical_ir, shots, success_keys=keys, options=OPTS, seed=7, program=prog)
    assert rep.success_keys == keys
    assert rep.sampling == "fusions"
    # 接受率小到可能下溢，以對數比較量測值與成本模型 / compare in log10 (the fraction may underflow)
    log10_measured = rep.result.manifest["log10_accepted_fraction"]
    assert log10_measured < -20
    assert abs(log10_measured - rep.log10_accepted) < 0.5
    s = rep.success  # P(r 正確 | accepted)
    assert 0.0 <= s.low <= s.value <= s.high <= 1.0
    for k in ("resource_states", "fusions", "multiplexing", "delay_length_m"):
        assert k in rep.resources
    text = rep.show()
    assert "P(success | accepted)" in text
    if budget_shots is None:
        return
    nb = fbqc_noise_budget(
        vb, prog.logical_ir, budget_shots, success_keys=keys, options=OPTS, seed=9, program=prog
    )
    # 全部群組理想時回到理想分布的值（5σ）/ with every group ideal the metric is that of the ideal distribution (5σ)
    exact = sum(p for k, p in ideal_distribution(prog.logical_ir).items() if k in keys)
    assert abs(nb.ideal.value - exact) <= 5 * math.sqrt(exact * (1 - exact) / nb.ideal.n)
    doc = nb.to_json()
    assert doc["contributions"]


@pytest.mark.parametrize("preset", ["literature_2026", "projected_10x"])
def test_ac_10_5_compiled_reports(preset: str) -> None:
    _report(preset, "compiled", 60, None)


@pytest.mark.slow
@pytest.mark.parametrize("preset", ["literature_2026", "projected_10x"])
def test_ac_10_5_compiled_noise_budget(preset: str) -> None:
    _report(preset, "compiled", 200, 120)


@pytest.mark.slow
@pytest.mark.parametrize("preset", ["literature_2026", "projected_10x"])
def test_ac_10_5_iterative_reports(preset: str) -> None:
    """iterative 的完整報告；它的 ablation noise budget 每個群組都要重跑 T1（約 10 秒/軌跡），超過
    nightly 的時間預算，所以 noise budget 由上面的 compiled 測試涵蓋。
    Full iterative report; its ablation budget would re-run T1 per group (~10 s per trajectory) beyond
    the nightly budget, so the budget is covered by the compiled test above."""
    _report(preset, "iterative", 20, None)


@pytest.mark.parametrize("preset", ["literature_2026", "projected_10x"])
def test_ac_10_5_report_noise_budget_includes_fusion_failure(preset: str) -> None:
    """AC-10.5 報告的 noise budget 走一般的 ``Result.noise_budget()``：FBQC 路線上 ``fusion_failure``
    （固有群組）有計算、不被排除（SPEC-EXP-001）。只取這一組以控制時間；完整預設群組見 nightly。
    The AC-10.5 report's noise budget goes through ``Result.noise_budget()``: on the FBQC route the
    intrinsic ``fusion_failure`` group is computed, not excluded (SPEC-EXP-001). One group bounds the
    time; the full default set runs nightly."""
    vb = _backend(preset)
    prog = _program(preset, "compiled")
    keys = shor_success_keys()
    res = vb.run(prog, 12, 7).result()
    nb = res.noise_budget(
        metric=lambda r: sum(p for k, p in r.probabilities(include_rejected=True).items() if k in keys),
        metric_name="P(r correct)",
        groups=("fusion_failure",),
    )
    assert "fusion_failure" not in nb.excluded
    assert set(nb.contributions) == {"fusion_failure"}
    assert nb.ideal.value >= nb.total.value
    # 固有的 fusion 失敗是 Shor 每次嘗試失敗的主因之一：理想化後指標上升 / idealizing the intrinsic
    # fusion failure raises the per-attempt metric
    assert nb.contributions["fusion_failure"].value > 0.0
    assert "P(r correct)" in nb.summary()


@pytest.mark.slow
@pytest.mark.parametrize("preset", ["literature_2026", "projected_10x"])
def test_ac_10_5_report_full_default_noise_budget(preset: str) -> None:
    """（nightly）AC-10.5 報告的完整預設群組 noise budget（含 fusion_failure）/ the full default-group
    noise budget of the AC-10.5 report, fusion_failure included."""
    keys = shor_success_keys()
    res = _backend(preset).run(_program(preset, "compiled"), 24, 7).result()
    nb = res.noise_budget(
        metric=lambda r: sum(p for k, p in r.probabilities(include_rejected=True).items() if k in keys),
        metric_name="P(r correct)",
    )
    assert "fusion_failure" in nb.contributions
    assert nb.ideal.value >= nb.total.value


def test_ac_10_5_projected_10x_improves_loss() -> None:
    """projected_10x 的預估接受率高於 literature_2026（假設的元件改善）/ projected_10x predicts a higher
    accepted fraction than literature_2026."""
    lit = _program("literature_2026", "compiled").cost.log_success
    proj = _program("projected_10x", "compiled").cost.log_success
    assert proj > lit


# ------------------------------------------------------------------------------------- AC-10.7
def test_ac_10_7_feedforward_rules_in_pir() -> None:
    """iterative 的半古典相位修正是 PIR 的 feed-forward 規則（classical_terms），不是後處理。
    The semiclassical phase corrections of the iterative variant are PIR feed-forward rules."""
    vb = _backend("ideal")
    prog = vb.compile(shor_circuit(15, 7, "iterative", n_count=2), OPTS)
    assert isinstance(prog, MBQCProgram)
    rules = [r.to_json() for r in prog.schedule.ff_rules]
    cls = [r for r in rules if r.get("logic", {}).get("classical_terms")]
    assert cls, "沒有古典控制的 feed-forward 規則 / no classically controlled feed-forward rules"
    pir = prog.physical_ir.to_json()
    text = str(pir)
    assert "classical_terms" in text
    # 被讀取的 clbit 必須是較早量測的輸出 / the clbits read are outputs measured earlier
    out_clbits = {m.clbit for m in prog.network.measurements if m.role == "output"}
    for r in cls:
        for c, _theta in r["logic"]["classical_terms"]:
            assert c in out_clbits

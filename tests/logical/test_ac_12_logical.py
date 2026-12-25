"""AC-12.1～12.6：邏輯錯誤模型、T3 與有 QEC 的演算法 / logical error model, T3 and algorithms with QEC.

* 低於閾值的裝置 = P2 理想裝置 + boosted fusion 的 SNSPD 效率 0.995（L1）；高於閾值 = 0.97。
  Below threshold: the ideal P2 device with 99.5 % boosted-fusion SNSPDs (L1); above: 97 %.
* 理想分布由 ``qcsope.validation`` 計算 / ideal distributions come from ``qcsope.validation``.
"""

from __future__ import annotations

import json
import math
from functools import cache
from pathlib import Path

import pytest
from fbqc_helpers import p2_backend
from logical_helpers import SHOTS, device, model, run_dir, t3_backend

from qcsope.algorithms import grover_circuit, shor_circuit, shor_success_keys
from qcsope.backends import VirtualBackend
from qcsope.compiler import CompileOptions, MBQCProgram, QECOptions
from qcsope.logical import FACTORY_15TO1_PATCHES, OP_KEYS, LogicalErrorModel, distill_15to1
from qcsope.results import Result
from qcsope.validation.ideal import ideal_distribution

SHOR_KEYS = frozenset(shor_success_keys(3, 15, 7))


@cache
def _shor_qec(kind: str = "below", distillation: str = "none") -> Result:
    return t3_backend(kind, distillation).run(shor_circuit(15, 7, "iterative"), 2000).result()


# ------------------------------------------------------------------------------------- AC-12.1
def test_ac_12_1_every_channel_traces_to_a_run_bundle() -> None:
    m = model()
    assert m.derived_from, "derived_from must not be empty"
    root = Path(m.bundle_root)
    for bid in m.derived_from:
        d = root / bid
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["id"] == bid
        # 記憶實驗或邏輯區塊模擬（SPEC-QEC-005）/ a memory experiment or a logical-block simulation
        if manifest["experiment"] == "fbqc_memory":
            memory = json.loads((d / "qec" / "memory.json").read_text(encoding="utf-8"))
        else:
            assert manifest["experiment"].startswith("fbqc_logical_block:")
            memory = json.loads((d / "qec" / "block.json").read_text(encoding="utf-8"))
            assert memory["distance"] == manifest["d"]
        assert manifest["device_hash"] == device().realize(1).device.hash()
        assert manifest["shots_completed"] == SHOTS
        assert 0.0 <= memory["p_logical"]["value"] <= 1.0
        assert (d / "provenance.jsonl").read_text(encoding="utf-8").strip()
    assert set(m.op_sources) == set(OP_KEYS)
    for key in OP_KEYS:
        assert m.op_sources[key], key
        assert set(m.op_sources[key]) <= set(m.derived_from)
    # SPEC-QEC-005：H、S、CNOT 來自各自邏輯區塊的 T2 模擬 / each from its own logical-block simulation
    for key in ("h", "s", "cnot"):
        (bid,) = m.op_sources[key]
        manifest = json.loads((root / bid / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["experiment"] == f"fbqc_logical_block:{key}"
        assert manifest["rounds"] * m.cycle_s / m.d == pytest.approx(m.time_per_op_s[key])
    # T3 結果的 manifest 也帶 derived_from / the T3 manifest carries derived_from too
    res = _shor_qec()
    assert res.manifest["derived_from"] == list(m.derived_from)
    assert res.manifest["abstraction_level"] == "logical"
    assert res.manifest["tier"] == "T3"


def test_ac_12_1_bundles_are_reproducible() -> None:
    """同一裝置、seed 與 shot 數 → 同一個 bundle id 與同樣的通道 / same inputs → same ids and channels."""
    a = model()
    from qcsope.logical import build_logical_error_model

    b = build_logical_error_model(device().realize(1), 3, shots=SHOTS, run_dir=run_dir())
    assert a.derived_from == b.derived_from
    assert a.per_op["idle"].probs.tolist() == b.per_op["idle"].probs.tolist()


# ------------------------------------------------------------------------------------- AC-12.2
@pytest.mark.parametrize(
    "circuit",
    [
        pytest.param(lambda: shor_circuit(15, 7, "iterative"), id="shor-iterative"),
        pytest.param(lambda: shor_circuit(15, 7, "textbook"), id="shor-textbook"),
        pytest.param(lambda: grover_circuit(2, 3), id="grover2"),
        pytest.param(lambda: grover_circuit(3, 5), id="grover3"),
    ],
)
def test_ac_12_2_zero_logical_error_equals_ideal(circuit: object) -> None:
    qc = circuit()  # type: ignore[operator]
    n = 4000
    res = t3_backend(ideal=True).run(qc, n).result()
    ideal = ideal_distribution(qc.to_ir())
    probs = res.probabilities()
    for k in set(probs) | set(ideal):
        p = ideal.get(k, 0.0)
        sigma = math.sqrt(max(p * (1 - p), 1.0 / n) / n)
        assert abs(probs.get(k, 0.0) - p) <= 5 * sigma, (k, probs.get(k, 0.0), p)
    # 沒有模型警告（QEC-W001 等）；只剩裝置的文獻列舉：§0 [verify] 未查證常數與 §22 已知偏差 /
    # no model warnings; only the device's literature lists ([verify] constants, §22 known deviations)
    man = res.manifest
    assert [w for w in man["warnings"] if not w.startswith(("[verify] ", "[calibration] "))] == []
    assert len(man["warnings"]) == len(man["unverified_constants"]) + len(man["calibration_deviations"])
    assert res.accepted_fraction == 1.0


# ------------------------------------------------------------------------------------- AC-12.3
def _no_qec_program(multiplexing: int) -> MBQCProgram:
    b = p2_backend("ideal", overrides={"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}, seed=1)
    prog = b.compile(shor_circuit(15, 7, "iterative"), CompileOptions(multiplexing=multiplexing))
    assert isinstance(prog, MBQCProgram)
    return prog


def test_ac_12_3_qec_beats_no_qec_below_threshold() -> None:
    """每次嘗試的整體成功率：無 QEC = P(r | accepted) × accepted_fraction ≤ accepted_fraction（以編譯器的
    預測值為上界，相同多工 M）；有 QEC 的 P(r 正確) 的 95 % 下界必須更高。
    Per-attempt success without QEC is at most the accepted fraction (the compiler's prediction, same
    multiplexing M); the lower 95 % bound of P(correct r) with QEC must exceed it."""
    m = model()
    assert m.verdict == "below"
    res = _shor_qec()
    p_qec = res.success_probability(lambda k: k in SHOR_KEYS)
    prog = _no_qec_program(m.patch.multiplexing)
    # 預測與 T1 量到的接受率相差不到 0.5 個十的次方（AC-10.3、AC-10.5），所以上界再放寬 0.5；以對數比較，因為
    # 機率本身接近下溢 / the prediction is within half a decade of the acceptance T1 measures (AC-10.3,
    # AC-10.5), so the bound is raised by that much; in logarithms, since the probability is close to underflow
    log10_no_qec = prog.cost.log_success / math.log(10.0) + 0.5
    assert math.log10(p_qec.low) > log10_no_qec
    assert p_qec.low > 0.25  # 高於均勻亂猜（8 個結果中 2 個）/ above uniform guessing (2 of 8)


@pytest.mark.slow
def test_ac_12_3_measured_no_qec_success() -> None:
    """（nightly）以 T1 實際量測無 QEC 的接受率與 P(r | accepted)（fusion 條件化重要性抽樣）。
    Measures the no-QEC accepted fraction and P(r | accepted) on T1 (fusion-conditioned sampling)."""
    m = model()
    b = p2_backend("ideal", overrides={"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}, seed=1)
    prog = _no_qec_program(m.patch.multiplexing)
    t1 = b.run_t1(prog, 4, 1, condition_on_fusions=True)
    per_attempt_upper = math.exp(t1.log_accepted_fraction())  # × P(r | accepted) ≤ 1
    p_qec = _shor_qec().success_probability(lambda k: k in SHOR_KEYS)
    assert p_qec.low > per_attempt_upper
    # 實測的每次嘗試成功率 = P(r 正確 | accepted) × accepted_fraction（spec AC-12.3 的原文定義）
    # the measured per-attempt success = P(r correct | accepted) × accepted_fraction (AC-12.3's wording)
    res = b.run(prog, 4, 1).result()
    p_given = sum(v for k, v in res.probabilities().items() if k in SHOR_KEYS)
    per_attempt = p_given * res.accepted_fraction
    assert p_qec.low > per_attempt


# ------------------------------------------------------------------------------------- AC-12.4
def test_ac_12_4_above_threshold_warning() -> None:
    above = model("above")
    assert above.verdict == "above"
    res = t3_backend("above").run(grover_circuit(2, 3), 200).result()
    assert any(w.startswith("QEC-W001") for w in res.manifest["warnings"])
    below = _shor_qec()
    assert not any(w.startswith("QEC-W001") for w in below.manifest["warnings"])


@pytest.mark.slow
def test_ac_12_4_literature_parameters_warn() -> None:
    """（nightly）literature_2026 的 P2：fusion erasure ≈ 89 %，遠高於閾值 / far above threshold."""
    b = VirtualBackend(
        p2_backend("literature_2026").device,
        tier="T3",
        seed=1,
        qec=QECOptions(d=3, shots=400, run_dir=run_dir()),
    )
    res = b.run(grover_circuit(2, 3), 200).result()
    assert any(w.startswith("QEC-W001") for w in res.manifest["warnings"])


# ------------------------------------------------------------------------------------- AC-12.5
def test_ac_12_5_resource_report_with_and_without_distillation() -> None:
    plain = _shor_qec("below", "none").manifest["resources"]
    dist = _shor_qec("below", "15to1").manifest["resources"]
    for r in (plain, dist):
        for key in (
            "photons",
            "photons_generated",
            "sources",
            "fusions",
            "machine_time_s",
            "resource_states",
        ):
            assert r[key] > 0, key
        assert r["logical_qubits"] == 5  # iterative：1 控制 + 4 工作（spec §16.2、R3）/ 1 control + 4 work
        assert r["t_count"] > 0
    assert plain["distillation"] == "none"
    assert dist["distillation"] == "15to1"
    assert plain["machine_time_s"] == pytest.approx(
        dist["machine_time_s"]
    )  # 工廠預先運作 / factories run ahead
    assert dist["magic_states"] >= 15 * dist["t_count"]
    assert dist["peak_patches"] == plain["peak_patches"] + FACTORY_15TO1_PATCHES
    assert dist["photons"] > plain["photons"]
    assert dist["sources"] > plain["sources"]
    # 光子數 = patch·週期 × 每個 patch·週期的光子 / photons = patch-cycles × photons per patch-cycle
    m = model()
    assert plain["photons"] / m.patch.photons == pytest.approx(plain["fusions"] / m.patch.fusions)


def test_ac_12_5_distillation_formula_and_scaling() -> None:
    p_out, acc = distill_15to1(1e-2)
    assert p_out == pytest.approx(35e-6)
    assert acc == pytest.approx(0.85)
    m3, m5 = LogicalErrorModel.ideal(d=3), LogicalErrorModel.ideal(d=5)
    # 每個 patch·週期的 fusion 數 ∝ d³，週期長度 ∝ d / fusions per patch-cycle ∝ d³, cycle ∝ d
    assert m5.patch.fusions / m3.patch.fusions == pytest.approx((5 / 3) ** 3, rel=1e-12)
    assert m5.cycle_s / m3.cycle_s == pytest.approx(5 / 3, rel=1e-12)
    a = m3.logical_resources(grover_circuit(2, 3).to_ir())
    b = m5.logical_resources(grover_circuit(2, 3).to_ir())
    assert b.fusions > a.fusions * (5 / 3) ** 3 * 0.9
    assert b.machine_time_s > a.machine_time_s


# ------------------------------------------------------------------------------------- AC-12.6
def test_ac_12_6_t3_trace_reaches_t0() -> None:
    res = _shor_qec()
    ir = shor_circuit(15, 7, "iterative").to_ir()
    i_cx = next(i for i, op in enumerate(ir.ops) if op.name == "cx")
    i_ccx = next(i for i, op in enumerate(ir.ops) if op.name == "ccx")
    for i in (i_cx, i_ccx):
        tr = res.trace(i)
        tiers = tr.tiers()
        dedup = [t for k, t in enumerate(tiers) if k == 0 or t != tiers[k - 1]]
        assert dedup == ["T0", "T1", "T2", "T3"], tiers
        assert tr.approximations[-1].method == "logical_channel"
        assert any(c.startswith("bf_") for c in tr.components)  # boosted fusion 模組 / fusion module
        assert any(c.startswith("qd") or "gen" in c for c in tr.components), tr.components
        assert tr.params
        layers = {"design", "fabrication_sampled", "instance_measured", "calibration", "runtime"}
        assert {p.source_layer for p in tr.params} <= layers
        assert all(h.startswith("sha256:") for h in tr.instrument_hashes)
        assert "switch_loss" in tr.effects_included
    t_op = res.trace(i_ccx)
    assert len(t_op.instrument_hashes) == 3  # fusion、GHZ-3、π/4 量測 / fusion, GHZ-3, π/4 measurement
    summary = res.trace_summary()
    assert "T2→T3" in summary.discarded
    assert "syndrome_history" in summary.discarded["T2→T3"]
    with pytest.raises(LookupError):
        res.trace(10_000)


def test_ac_12_6_result_bundle_has_provenance(tmp_path: Path) -> None:
    res = t3_backend().run(grover_circuit(2, 3), 100).result()
    d = res.save(tmp_path / "run")
    lines = (d / "provenance.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(res.op_traces) > 0
    first = json.loads(lines[0])
    assert first["approximations"][-1]["to_tier"] == "T3"

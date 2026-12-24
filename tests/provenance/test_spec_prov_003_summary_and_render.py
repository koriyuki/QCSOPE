"""SPEC-PROV-003：``ProvenanceSummary``、``effects_excluded``、``render()`` 的 tier / feed-forward / 誤差貢獻
三欄，以及 T2 記憶實驗與 QEC bundle 的完整 ``ProvenanceTrace``（spec §9.5）。

SPEC-PROV-003: ``ProvenanceSummary``, ``effects_excluded``, the tier / feed-forward / error-contribution
lines of ``render()``, and full ``ProvenanceTrace`` objects for T2 memory experiments and QEC bundles.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

import pytest
from cp3_helpers import backend, h_circuit
from fbqc_helpers import p2_backend, p2_cached

from qcsope.backends import VirtualBackend
from qcsope.compiler import CompileOptions
from qcsope.frontend import QuantumCircuit
from qcsope.logical import build_logical_error_model
from qcsope.provenance.trace import TIER_ORDER, ProvenanceSummary, ProvenanceTrace
from qcsope.provenance.vocabulary import PHYSICAL_EFFECTS
from qcsope.qec.experiment import device_qec_model, memory_experiment
from qcsope.results import Result


@cache
def _t0() -> tuple[VirtualBackend, Result]:
    b = backend("p1", seed=1)
    return b, b.run(b.compile(h_circuit()), 400, seed=2).result()


def test_spec_prov_003_effects_excluded_are_filled() -> None:
    _, res = _t0()
    t = res.trace(0)
    assert t.effects_excluded, "effects_excluded is still empty"
    assert set(t.effects_excluded) <= set(PHYSICAL_EFFECTS)
    assert not set(t.effects_excluded) & set(t.effects_included)
    # L1 MZI 不含熱串擾（L2 才有）/ an L1 MZI leaves thermal crosstalk out (L2 has it)
    if any(lvl == "L1" for c, lvl in t.fidelity_levels.items() if c.startswith("mzi")):
        assert "thermal_crosstalk" in t.effects_excluded
    assert "Physical effects NOT included" in t.render("en")
    assert " · ".join(t.effects_excluded) in t.render("en")


def test_spec_prov_003_trace_summary_is_a_provenance_summary() -> None:
    _, res = _t0()
    s = res.trace_summary()
    assert isinstance(s, ProvenanceSummary)
    assert s.n_traces == len(res.op_traces)
    assert s.tiers == tuple(x for x in TIER_ORDER if x in s.tiers)
    assert s.tiers[0] == "physics"
    assert s.components
    assert s.effects_excluded
    assert not set(s.effects_excluded) & set(s.effects_included)
    assert "physics→T0" in s.discarded
    js = json.loads(json.dumps(s.to_json()))
    assert js["components"] == list(s.components)
    text = s.render("both")
    assert "Discarded per tier step" in text
    assert "physics→T0" in text


def test_spec_prov_003_render_has_tier_feedforward_and_error_contribution() -> None:
    _, res = _t0()
    t = res.trace(0)
    text = t.render("en")
    assert f"tier: {t.tier}" in text
    assert t.tier == "T0"
    assert "feed-forward: none" in text  # T0 單 qubit 路線沒有 feed-forward / no feed-forward on this route
    assert "Error contribution (sensitivity, §17): not computed" in text
    nb = res.noise_budget(shots=None)
    tb = res.trace(0, budget=nb)
    assert tb.error_contributions
    assert set(tb.error_contributions) == set(nb.contributions)
    pos = [v for v in tb.error_contributions.values() if v > 0]
    assert sum(pos) == pytest.approx(1.0)
    line = next(ln for ln in tb.render("en").splitlines() if ln.startswith("Error contribution"))
    top = max(tb.error_contributions, key=lambda k: tb.error_contributions[k])
    assert top in line
    assert "%" in line
    # 新欄位的 JSON 往返 / the new fields round-trip through JSON
    back = ProvenanceTrace.from_json(json.loads(json.dumps(tb.to_json())))
    assert back == tb
    assert back.render("en") == tb.render("en")


def test_spec_prov_003_mbqc_trace_names_the_feedforward_chain() -> None:
    b = p2_backend("ideal", seed=3)
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.t(1)
    qc.h(1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    prog = b.compile(qc, CompileOptions(multiplexing=64))
    res = b.run(prog, 4, seed=1).result()
    # T 的非 Clifford 角度併入 CX 的路徑，才需要前饋（Clifford 電路只要 Pauli frame）/ the T's non-Clifford
    # angle is absorbed into the CX's path, which then feeds forward (a Clifford circuit needs only frames)
    cx = res.trace(1)
    assert cx.feedforward
    assert "latency" in cx.feedforward[0]
    assert "ns" in cx.feedforward[0]
    assert "readout → tagger → controller → DAC → EO" in cx.render("en")
    assert cx.effects_excluded


def test_spec_prov_003_memory_experiment_has_full_trace() -> None:
    rd = p2_cached("ideal")
    r = memory_experiment(rd, 3, 3, 100, model=device_qec_model(rd), pilot_shots=20)
    t = r.provenance
    assert isinstance(t, ProvenanceTrace)
    assert t.components
    assert t.params
    assert t.instrument_hashes
    assert all(h.startswith("sha256:") for h in t.instrument_hashes)
    assert t.effects_included
    assert t.effects_excluded
    assert t.tiers()[:3] == ("physics", "T0", "T1")
    assert t.tier == "T2"
    assert r.to_json()["provenance"]["instrument_hashes"] == list(t.instrument_hashes)


def test_spec_prov_003_qec_bundles_carry_full_traces(tmp_path: Path) -> None:
    rd = p2_cached("ideal")
    build_logical_error_model(rd, 3, shots=100, run_dir=str(tmp_path))
    lines = [
        json.loads(ln)
        for p in tmp_path.rglob("provenance.jsonl")
        for ln in p.read_text(encoding="utf-8").splitlines()
    ]
    assert len(lines) >= 5  # d、d+2 記憶實驗與 H、S、CNOT 區塊 / two memories and three blocks
    for js in lines:
        t = ProvenanceTrace.from_json(js)
        assert t.components
        assert t.instrument_hashes
        assert t.params
        assert t.tiers()[:3] == ("physics", "T0", "T1")
        assert t.tier == "T2"

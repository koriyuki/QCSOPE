"""SPEC-ENG-006（spec §13.3、§3 P8）：``Result`` 的 ``tomography()``、``noise_budget()``、``resources``、
``timing``，以及加權結果的 ``weights`` 存讀。

SPEC-ENG-006 (spec §13.3, §3 P8): ``Result.tomography()``, ``noise_budget()``, ``resources`` and
``timing``; the importance weights of a weighted result survive save/load.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from cp3_helpers import backend, h_circuit
from fbqc_helpers import p2_backend

from qcsope.analysis import NoiseBudget, ProcessTomographyResult, StateTomographyResult
from qcsope.compiler import CompileOptions
from qcsope.compiler.fusion import HardwareResourceReport
from qcsope.frontend import QuantumCircuit
from qcsope.results import Result
from qcsope.results.decode import DecodedShots
from qcsope.results.result import RunOrigin, TimingReport


@cache
def _t0() -> Result:
    return backend("p1", seed=1).run(h_circuit(), shots=400, seed=5).result()


def _bell() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


@cache
def _fbqc() -> Result:
    b = p2_backend("ideal", seed=3)
    return b.run(b.compile(_bell(), CompileOptions(multiplexing=64)), shots=40).result()


def test_spec_eng_006_timing_report() -> None:
    t = _t0().timing
    assert isinstance(t, TimingReport)
    assert t.wall_time_s > 0
    assert t.simulated_machine_time_s == pytest.approx(400 * _t0().manifest["shot_period_s"])
    assert t.feed_forward_latency_s is None  # 單 qubit T0 沒有 feed-forward / no feed-forward
    # H·Rz(0.4)·H·Rz(0.7)·H|0⟩ = J(0.4)·J(0.7)|+⟩：兩次量測，第二次的角度依第一次的結果而定，最後的 Z 讀出不需
    # 調整，所以恰有一條規則；只有一次 Rz 時沒有（D-03 之前的分解多用了節點）。
    # H·Rz(0.4)·H·Rz(0.7)·H|0⟩ = J(0.4)·J(0.7)|+⟩: two measurements, the angle of the second depends on the
    # first outcome, and the final Z readout needs none: exactly one rule. A single Rz has none (the
    # decomposition before D-03 used extra nodes, hence the earlier circuit's three rules).
    qc = QuantumCircuit(1, 1, name="ff")
    qc.h(0)
    qc.rz(0.7, 0)
    qc.h(0)
    qc.rz(0.4, 0)
    qc.h(0)
    qc.measure(0, 0)
    b = p2_backend("ideal", seed=3)
    prog = b.compile(qc, CompileOptions(multiplexing=64))
    tf = b.run(prog, shots=10).result().timing
    assert tf.feed_forward_latencies_s == {r.id: r.latency_s for r in prog.schedule.ff_rules}
    assert len(tf.feed_forward_latencies_s) == 1
    assert tf.feed_forward_latency_s == prog.schedule.latency_s
    assert tf.feed_forward_latency_s >= max(tf.feed_forward_latencies_s.values())


def test_spec_eng_006_resources() -> None:
    r = _t0().resources
    assert isinstance(r, HardwareResourceReport)
    assert (r.sources, r.detectors) == (1, 2)
    rf = _fbqc().resources
    flat = _fbqc().manifest["resources"]
    assert rf.sources == flat["sources"]
    assert rf.detectors == flat["detectors"]
    assert rf.generators == {k.split(".", 1)[1]: v for k, v in flat.items() if k.startswith("generators.")}
    assert rf.fusion_modules["II_boosted"] == flat["fusion.II_boosted"]


def test_spec_eng_006_state_tomography_from_the_result() -> None:
    tomo = _t0().tomography("state", shots=None)
    assert isinstance(tomo, StateTomographyResult)
    # H|0⟩ = |+⟩：Bloch x 接近 1 / Bloch x near 1
    assert tomo.bloch[0] > 0.9
    sampled = _t0().tomography()  # 沿用原本的 shots 與 seed / the original shots and seed
    assert sampled.shots == 400


def test_spec_eng_006_process_tomography_from_the_result() -> None:
    tomo = _t0().tomography("process", shots=None)
    assert isinstance(tomo, ProcessTomographyResult)
    assert np.trace(tomo.choi).real == pytest.approx(2.0, abs=1e-9)
    with pytest.raises(ValueError, match="kind"):
        _t0().tomography("bogus")


def test_spec_eng_006_noise_budget_from_the_result() -> None:
    nb = _t0().noise_budget(shots=None)
    assert isinstance(nb, NoiseBudget)
    assert nb.metric.startswith("P(")
    assert nb.contributions


def test_spec_eng_006_methods_need_an_origin() -> None:
    bare = Result(DecodedShots(np.zeros(3, dtype=np.int8), np.zeros((3, 1), dtype=np.int8)), {})
    with pytest.raises(ValueError, match="backend"):
        bare.tomography()
    with pytest.raises(ValueError, match="backend"):
        bare.noise_budget()
    assert isinstance(_t0().origin, RunOrigin)


def test_spec_eng_006_weights_survive_save_and_load(tmp_path: Path) -> None:
    dec = DecodedShots(np.zeros(4, dtype=np.int8), np.array([[0], [1], [1], [0]], dtype=np.int8))
    w = {"0": (0.3, 0.05), "1": (1.7, 1.45)}
    res = Result(dec, {"accepted_fraction": 1e-3}, weights=w)
    back = Result.load(res.save(tmp_path / "run"))
    assert back.weights == w
    assert back.probabilities() == res.probabilities()
    rej = back.probabilities(include_rejected=True)
    assert rej["aborted_herald"] == pytest.approx(1 - 1e-3)
    assert math.fsum(rej.values()) == pytest.approx(1.0)

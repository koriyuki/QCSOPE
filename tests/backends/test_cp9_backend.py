"""CP9 後端：自動重要性抽樣、串流排程與重跑函式。

CP9 backend: automatic importance sampling, the streaming schedule and the re-run hook.
"""

from __future__ import annotations

import math

import pytest
from fbqc_helpers import bell, binomial_sigma, p2_backend, p2_cached

from qcsope.algorithms import grover
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.errors import QHDLError

OPTS = CompileOptions(multiplexing=64)


def test_auto_sampling_switches_to_importance_sampling() -> None:
    vb = p2_backend("ideal")
    b = vb.compile(bell(), OPTS)
    g = vb.compile(grover(2, "10"), OPTS)
    assert isinstance(b, MBQCProgram)
    assert isinstance(g, MBQCProgram)
    rb = vb.run(b, 400, 1).result()
    assert rb.manifest["sampling"] == "direct"
    assert rb.weights is None
    shots = 1000
    assert g.predicted_shot_success * shots < 50
    rg = vb.run(g, shots, 2).result()
    man = rg.manifest
    assert man["sampling"] == "fusions"
    assert rg.weights is not None
    assert man["presurvival"] < 1.0
    assert man["effective_samples"] > 0.5 * shots
    p = g.predicted_shot_success
    assert abs(rg.accepted_fraction - p) < 5 * man["accepted_fraction_sigma"] + 1e-12
    assert rg.probabilities() == {"10": pytest.approx(1.0)}
    assert rg.success_probability(lambda k: k == "10").value == pytest.approx(1.0)
    # 強制直接抽樣仍可用 / direct sampling can still be forced
    direct = p2_backend("ideal", sampling="direct").run(b, 3000, 3).result()
    acc = direct.accepted_fraction
    assert abs(acc - b.predicted_shot_success) < 5 * binomial_sigma(b.predicted_shot_success, 3000)


def test_streaming_schedule_is_lazy_and_within_device() -> None:
    rd = p2_cached("ideal")
    prog = compile_mbqc(grover(3, "111"), rd, OPTS)
    sched = prog.schedule
    births = sorted(sched.birth_s.values())
    assert births[0] == 0.0
    assert births[-1] > 0.0  # 資源態在第一次使用時才產生 / states are born at first use
    counts = {d["component"]: d["count"] for d in rd.device.raw["fbqc"]["delay_lines"]}
    for comp, n in sched.lines_used.items():
        assert n <= counts[comp]
    assert {c for chain in sched.wait_line.values() for c in chain} <= set(counts)
    assert set(sched.wait_line) == set(sched.wait_transmission)
    end = max([*sched.time_s.values(), *sched.birth_s.values()])
    assert sched.duration_s >= end
    assert math.isfinite(prog.cost.log_success)
    assert prog.cost.log_success < 0


def test_rerun_hook_uses_other_instances() -> None:
    vb = p2_backend("ideal", overrides={"mx*_mzi.fidelity": "L1"}, seed=4)
    res = vb.run(vb.compile(bell(), OPTS), 200, 1).result()
    assert res.rerun is not None
    a, b = res.rerun(10), res.rerun(10)
    assert a.probabilities() == b.probabilities()
    assert a.manifest["seed"] == res.manifest["seed"]
    other = vb._instance(10)
    assert other.realized.hash() != vb.realized.hash()
    # 控制模型不變（只知道設計值）；真實實體不同 / same control model (design values); different truth
    path = "mxt0_mzi.arm_length_mismatch"
    with pytest.raises(QHDLError):
        vb.model.resolve(path)  # 模型不知道製程抽樣值 / the model does not know the sampled value
    assert vb.realized.resolve(path).value_si != other.realized.resolve(path).value_si

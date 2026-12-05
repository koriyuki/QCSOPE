"""SPEC-EXP-001（spec §17）：``sensitivity`` 方法、``fusion_failure`` 群組、dead-time 與 ``metric(Result)``。

SPEC-EXP-001 (spec §17): the ``sensitivity`` method, the ``fusion_failure`` group, dead time and
``metric(Result)``.
"""

from __future__ import annotations

import math

import pytest
from cp3_helpers import backend, h_circuit
from fbqc_helpers import p2_backend

from qcsope.algorithms import grover
from qcsope.analysis import (
    DEFAULT_GROUPS,
    METHODS,
    applicable_groups,
    excluded_groups,
    fbqc_noise_budget,
    group_overrides,
    noise_budget,
    sensitivity_parameters,
)
from qcsope.compiler.compile import CompileOptions
from qcsope.results import Result


def _accepted(r: Result) -> float:
    return r.accepted_fraction


@pytest.mark.platform_p1
def test_spec_exp_001_sensitivity_is_dlnparam_central_difference() -> None:
    """∂metric/∂ln(param)：accepted ∝ η 時導數等於 metric 本身；損耗的導數為負；2P 次模擬。
    ∂metric/∂ln(param): for accepted ∝ η the derivative equals the metric; loss derivatives are negative."""
    assert METHODS == ("ablation", "inclusion", "sensitivity")
    b = backend("p1", seed=3)
    ps = ("qd_single_photon_source.fiber_coupling_efficiency", "waveguide.loss", "snspd.system_efficiency")
    nb = noise_budget(b, h_circuit(), _accepted, "sensitivity", shots=None, params=ps, metric_name="acc")
    assert nb.method == "sensitivity"
    assert set(nb.contributions) == set(ps)
    fc = nb.contributions["qd_single_photon_source.fiber_coupling_efficiency"]
    assert fc.method == "central_difference"
    assert fc.value == pytest.approx(nb.total.value, rel=0.02)
    assert nb.contributions["waveguide.loss"].value < 0
    assert nb.contributions["snspd.system_efficiency"].value > 0
    # 與獨立的有限差分一致 / agrees with an independent finite difference
    h = 0.01
    rd = b.realized
    from qcsope.backends import ExecutionSettings

    def acc_at(scale: float) -> float:
        ov = {
            cid: {"loss": rd.resolve(f"{cid}.loss").value_si * scale}
            for cid, c in rd.device.components.items()
            if c.type == "waveguide"
        }
        p = b.exact(h_circuit(), ExecutionSettings(overrides=ov, env_batches=b.env_batches))
        return Result.from_probabilities(p).accepted_fraction

    fd = (acc_at(math.exp(h)) - acc_at(math.exp(-h))) / (2 * h)
    assert nb.contributions["waveguide.loss"].value == pytest.approx(fd, rel=1e-9)
    assert "∂/∂ln" in nb.show()


@pytest.mark.platform_p1
def test_spec_exp_001_sensitivity_default_params_and_bounded_efficiency() -> None:
    """預設參數取群組內非零者；效率 η = 1 時 +h 超出 [0, 1]，改用後向差分 / default parameters are
    the non-zero ones; an efficiency at 1 uses a backward difference."""
    b = backend(
        "p1",
        seed=3,
        overrides={"det_r0.design.system_efficiency": 1.0, "det_r1.design.system_efficiency": 1.0},
    )
    ps = sensitivity_parameters(b.realized)
    assert "snspd.system_efficiency" in ps
    assert "snspd.reset_time" in ps  # dead time（spec §17 jitter_and_deadtime）
    nb = noise_budget(
        b, h_circuit(), _accepted, "sensitivity", shots=None, params=["snspd.system_efficiency"]
    )
    e = nb.contributions["snspd.system_efficiency"]
    assert e.method == "backward_difference"
    assert e.value > 0
    with pytest.raises(ValueError, match="no non-zero"):
        noise_budget(b, h_circuit(), _accepted, "sensitivity", shots=None, params=["snspd.no_such_param"])
    with pytest.raises(ValueError, match="unknown method"):
        noise_budget(b, h_circuit(), _accepted, "shapley", shots=None)


@pytest.mark.platform_p1
def test_spec_exp_001_deadtime_in_jitter_group_and_no_silent_exclusion() -> None:
    b = backend("p1", seed=3)
    rd = b.realized
    ov = group_overrides(rd, "jitter_and_deadtime")
    assert ov
    assert all(pv["reset_time"] == 0.0 and pv["timing_jitter_fwhm"] == 0.0 for pv in ov.values())
    # fusion_failure 在 DEFAULT_GROUPS 中，T0 路線沒有 fusion：明確列在 excluded / listed, not dropped
    assert "fusion_failure" in DEFAULT_GROUPS
    ex = excluded_groups(rd)
    assert "fusion_failure" in ex
    assert "fusion_failure" not in applicable_groups(rd)
    assert "fusion_failure" in applicable_groups(rd, fusions=True)
    nb = noise_budget(b, h_circuit(), _accepted, shots=None, groups=["detector_efficiency", "fusion_failure"])
    assert set(nb.contributions) == {"detector_efficiency"}
    assert "fusion_failure" in nb.excluded
    assert nb.to_json()["excluded"] == nb.excluded
    with pytest.raises(ValueError, match="unknown error group"):
        noise_budget(b, h_circuit(), _accepted, shots=None, groups=["no_such_group"])


@pytest.mark.platform_p1
def test_spec_exp_001_metric_receives_result() -> None:
    """``metric: Callable[[Result], float]``：抽樣時是實際的 Result，精確時是只含機率的 Result。"""
    seen: list[Result] = []

    def metric(r: Result) -> float:
        assert isinstance(r, Result)
        seen.append(r)
        return r.accepted_fraction

    b = backend("p1", seed=3)
    noise_budget(b, h_circuit(), metric, shots=None, groups=["detector_efficiency"])
    assert seen
    assert all(r.exact_only for r in seen)
    seen.clear()
    nb = noise_budget(b, h_circuit(), metric, shots=400, groups=["detector_efficiency"])
    assert any(r.n_shots == 400 for r in seen)  # 實際執行的 Result / the real run's Result
    assert nb.total.method == "bootstrap"
    assert nb.total.std_error > 0
    # Result.noise_budget 的預設指標也以 Result 計算 / the default metric of Result.noise_budget
    res = b.run(h_circuit(), 300, seed=1).result()
    nb2 = res.noise_budget(shots=None, groups=["detector_efficiency"])
    assert nb2.metric.startswith("P(")


def test_spec_exp_001_fbqc_fusion_failure_is_a_counterfactual_group() -> None:
    """FBQC 路線：fusion_failure 理想化（固有失敗當作成功）提高 accepted fraction，條件指標不變。
    FBQC route: idealizing fusion_failure raises the accepted fraction; the conditional metric stays."""
    vb = p2_backend("literature_2026", seed=3)
    gs = ("fusion_failure", "detector_efficiency")
    nb = fbqc_noise_budget(vb, grover(2, "11"), 200, groups=gs, options=CompileOptions(multiplexing=64))
    assert set(nb.contributions) == set(gs)
    assert not nb.excluded
    e = nb.contributions["fusion_failure"]
    assert abs(e.value) <= max(3 * e.std_error, 1e-9)  # 有預告的失敗不改變條件分布 / heralded
    assert nb.accepted["fusion_failure"] > nb.accepted["full"]
    assert nb.accepted["ideal"] > nb.accepted["detector_efficiency"]


def test_spec_exp_001_ideal_fusion_needs_conditioning() -> None:
    from qcsope.engines.t1 import T1Engine

    with pytest.raises(ValueError, match="ideal_fusion"):
        T1Engine().run_pattern(None, 1, ideal_fusion=True)  # type: ignore[arg-type]

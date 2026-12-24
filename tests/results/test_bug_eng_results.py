"""ENG-04/09/10/15：精確結果的統計、run bundle 覆寫 / exact statistics and bundle overwrites (bug.md)."""

from __future__ import annotations

from pathlib import Path

import pytest

from qcsope.analysis import noise_budget
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.results import Result

SMALL = "devices/photonic/p1_small.qhdl.yaml"
H = QuantumCircuit(1).h(0).measure(0)


def test_bug_eng_04_exact_results_have_exact_statistics() -> None:
    r = Result.from_probabilities({"00": 0.4, "11": 0.4, "erased": 0.2})
    ref = {"00": 0.5, "11": 0.5}
    for est, want in (
        (r.success_probability("00".__eq__), 0.5),
        (r.fidelity_to(ref), 1.0),
        (r.tvd_to(ref), 0.0),
        (r.class_fraction("erased"), 0.2),
        (r.class_fraction("accepted"), 0.8),
        (r.class_fraction("invalid"), 0.0),
    ):
        assert est.value == pytest.approx(want, abs=1e-12)
        assert (est.low, est.high, est.std_error, est.method) == (est.value, est.value, 0.0, "exact")
    none = Result.from_probabilities({"erased": 1.0}).success_probability("0".__eq__)
    assert (none.low, none.high) == (0.0, 1.0)


def test_bug_eng_04_noise_budget_through_success_probability() -> None:
    b = VirtualBackend("devices/photonic/p1_single_qubit.qhdl.yaml", preset="literature_2026", seed=1)
    prog = b.compile(QuantumCircuit(1).ry(0.6, 0).measure(0))
    kw = {"shots": None, "groups": ["dark_counts", "coupler_error"]}
    a = noise_budget(b, prog, lambda r: r.success_probability("0".__eq__).value, **kw)  # type: ignore[arg-type]
    c = noise_budget(b, prog, lambda r: r.probabilities()["0"], **kw)  # type: ignore[arg-type]
    assert float(a.total) == pytest.approx(float(c.total))
    assert float(a.total) > 0.5


def test_bug_eng_15_model_uncertainty_needs_an_ensemble() -> None:
    b = VirtualBackend(SMALL, seed=1)
    res = b.run(H, 20, seed=1).result()
    with pytest.raises(ValueError, match="n_ensemble"):
        res.model_uncertainty(n_ensemble=0)


def test_bug_eng_09_saving_into_the_bundle_the_device_came_from(tmp_path: Path) -> None:
    out = tmp_path / "o"
    VirtualBackend(SMALL, seed=1).run(H, 20, seed=1).result().save(out)
    again = VirtualBackend(out / "device.qhdl.yaml", preset=None, seed=2).run(H, 30, seed=2).result()
    again.save(out)
    assert Result.load(out).counts == again.counts
    VirtualBackend(out / "device.qhdl.yaml", preset=None, seed=3)  # overlay 仍在 / overlays still there


def test_bug_eng_10_overwriting_a_bundle_leaves_nothing_stale(tmp_path: Path) -> None:
    b = VirtualBackend(SMALL, seed=1)
    b.run(H, 50, seed=1).result().save(tmp_path)
    b.keep_events = False
    b.run(H, 20, seed=1).result().save(tmp_path)
    back = Result.load(tmp_path)
    assert back.n_shots == 20
    assert back.events is None
    # 讀回後存回同一處是同一次執行：沒有的部分保留 / re-saving a loaded result is the same run
    back.save(tmp_path)
    assert (tmp_path / "device.qhdl.yaml").exists()
    assert (tmp_path / "circuit.json").exists()
    Result.from_probabilities({"0": 1.0}).save(tmp_path)
    assert not (tmp_path / "circuit.json").exists()

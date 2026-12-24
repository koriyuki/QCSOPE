"""QEC-02、03、05、13、15：記憶實驗的閾值交點、緩衝損耗、掃描與引數檢查。

QEC-02, 03, 05, 13, 15: threshold crossing, buffering loss, sweeps and argument checks of the memory
experiment.
"""

from __future__ import annotations

import math
from functools import cache
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import p2_device

from qcsope.hardware import RealizedDevice
from qcsope.qec import UnionFindDecoder, build_fbqc_lattice
from qcsope.qec.errors import CorrelatedErrorGroup, FusionOutcomeModel, lattice_error_model
from qcsope.qec.experiment import (
    DeviceQECModel,
    crossing_threshold,
    device_qec_model,
    erasure_only_threshold,
    logical_failure_samples,
    memory_experiment,
)
from qcsope.qec.graph import planar_code_graph
from qcsope.rng import make_generator

OVERRIDES: dict[str, Any] = {
    "bf_d*.fidelity": "L1",
    "bf_d*.system_efficiency": 0.995,
    "dl*.fidelity": "L1",
    "fpga0.fidelity": "L1",
    "dec0.fidelity": "L1",
}


@cache
def _device() -> RealizedDevice:
    return p2_device("ideal", overrides=OVERRIDES)


@cache
def _model() -> DeviceQECModel:
    return device_qec_model(_device())


# ------------------------------------------------------------------------------------- QEC-02
def test_bug_qec_02_equal_points_are_no_crossing() -> None:
    x = np.array([0.1, 0.2, 0.5])
    # 大碼距一路較差，最後兩者都飽和 / the larger distance is worse throughout, then both saturate
    assert crossing_threshold(x, np.array([0.01, 0.2, 1.0]), np.array([0.02, 0.3, 1.0]), 1000, 1000) is None
    # 只有零計數 / zero counts only
    assert crossing_threshold(x, np.zeros(3), np.zeros(3), 1000, 1000) is None
    assert crossing_threshold(x[:0], x[:0], x[:0], 10, 10) is None


def test_bug_qec_02_zero_count_points_before_a_real_crossing() -> None:
    x = np.array([0.01, 0.02, 0.05, 0.1, 0.15])
    small, large = np.array([0, 0, 0.01, 0.1, 0.2]), np.array([0, 0, 0.001, 0.12, 0.4])
    full = crossing_threshold(x, small, large, 1000, 1000)
    cut = crossing_threshold(x[2:], small[2:], large[2:], 1000, 1000)
    assert full is not None
    assert cut is not None
    assert full.value == pytest.approx(cut.value)
    assert 0.05 < full.value < 0.1
    assert full.std_error > 1e-4


def test_bug_qec_02_bond_percolation_scan_starting_far_below_threshold() -> None:
    """平方晶格鍵滲流的閾值是 0.5；d = 5、9 的交點有有限尺寸偏移 / square-lattice bond percolation has
    its threshold at 0.5; the 5/9 crossing has a finite-size shift."""
    est, curves = erasure_only_threshold(
        planar_code_graph, (5, 9), (0.05, 0.1, 0.3, 0.4, 0.5, 0.6, 0.7), 600, seed=1
    )
    assert curves[5][0].value == curves[9][0].value == 0.0
    assert est is not None
    assert est.std_error > 0.005
    assert abs(est.value - 0.5) < 0.05 + 5 * est.std_error


# ------------------------------------------------------------------------------------- QEC-03
@pytest.mark.parametrize("edit", ["single", "equal"])
def test_bug_qec_03_one_delay_line_length_still_has_buffering_loss(edit: str) -> None:
    gone = {str(d["component"]) for d in _delay_lines(_device())} - {"dl_5m"}

    def single(doc: dict[str, Any]) -> None:
        def prune(x: Any) -> Any:
            def drop(v: Any) -> bool:
                return isinstance(v, str) and v.split(".")[0] in gone

            if isinstance(x, dict):
                return {k: prune(v) for k, v in x.items()}
            if isinstance(x, list):
                return [prune(v) for v in x if not drop(v)]
            return x

        doc["components"] = [c for c in doc["components"] if c["id"] not in gone]
        doc["fbqc"]["delay_lines"] = [d for d in doc["fbqc"]["delay_lines"] if d["component"] not in gone]
        doc["connections"] = [c for c in doc["connections"] if not any(g in str(c) for g in gone)]
        doc.update(prune(dict(doc)))

    assert gone
    if edit == "single":
        rd = p2_device("ideal", edit=single, overrides=OVERRIDES)
    else:
        rd = p2_device("ideal", overrides={**OVERRIDES, "dl*.length": {"value": 2.55, "unit": "m"}})
    ref, one = _model(), device_qec_model(rd)
    assert ref.alpha_db_per_m == pytest.approx(2e-3, rel=1e-6)  # 2 dB/km
    assert one.alpha_db_per_m == pytest.approx(ref.alpha_db_per_m, rel=1e-6)
    assert one.eta_pair(1e-6) == pytest.approx(ref.eta_pair(1e-6), rel=1e-6)


def _delay_lines(rd: RealizedDevice) -> list[dict[str, Any]]:
    return list(rd.device.raw["fbqc"]["delay_lines"])


# ------------------------------------------------------------------------------------- QEC-05
def _erasures(sweep: dict[str, list[float]], **kw: Any) -> list[float]:
    res = memory_experiment(
        _device(), 2, 2, 60, model=_model(), seed=1, sweep=sweep, sweep_distances=(2, 3), **kw
    )
    return [p.p_erase for p in res.sweep]


def test_bug_qec_05_sweeping_the_feedforward_chain_changes_the_latency() -> None:
    slow, fast = _erasures({"fpga0.clock_frequency": [1e6, 250e6]})
    assert slow > fast + 0.05
    short, long = _erasures({"fpga0.io_latency": [1e-9, 1e-5]})
    assert long > short + 0.05


@pytest.mark.parametrize(
    ("sweep", "match"),
    [
        ({"nosuch.system_efficiency": [0.5]}, "no such component"),
        ({"bf_d10.nosuch": [0.5]}, "no such parameter"),
        ({"bf_d10.system_efficiency": [0.5, 1.5]}, "must be"),
        ({"dec0.clock_frequency": [1e6, 250e6]}, "not on the simulated"),
        ({"bf_d10.system_efficiency": []}, "no values"),
        ({"decoder.f_clk_scale": [1.0, 0.0]}, "> 0"),
        ({"decoder.f_clk_scale": [math.nan]}, "> 0"),
    ],
)
def test_bug_qec_05_a_sweep_without_effect_is_refused(sweep: dict[str, list[float]], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _erasures(sweep)


def test_bug_qec_05_a_swept_clock_conflicts_with_a_given_timing_model() -> None:
    slow = _model().latency.scaled_clock(0.5)
    with pytest.raises(ValueError, match="another timing model"):
        _erasures({"fpga0.clock_frequency": [1e6]}, latency=slow)
    # 不影響解碼器的掃描保留給定的時序 / a sweep that leaves the decoder alone keeps the given timing
    assert _erasures({"bf_d10.system_efficiency": [0.9]}, latency=slow)


# ------------------------------------------------------------------------------------- QEC-13
@pytest.mark.parametrize("p_conditional", [0.9, 1.0])
def test_bug_qec_13_erase_or_flip_marginals_match_the_samples(p_conditional: float) -> None:
    lat = build_fbqc_lattice(3, 3, "ring6")
    j = np.zeros((3, 3))
    j[0, 0], j[1, 0], j[0, 1], j[2, 2], j[2, 0], j[0, 2] = 0.6, 0.05, 0.05, 0.2, 0.05, 0.05
    # 每條邊自成一個事件，樣本彼此獨立 / one event per edge, so the samples are independent
    groups = tuple(
        CorrelatedErrorGroup(np.array([e]), 0.6, "erase_or_flip", "x", p_conditional=p_conditional)
        for e in range(lat.n_edges)
    )
    lem = lattice_error_model(lat, FusionOutcomeModel(j), groups=groups)
    pe, pf = lem.marginals()
    for m in (lem, lem.iid_model()):
        ep, fp, ed, fd = m.sample(1000, make_generator(5))
        e, f = np.hstack([ep, ed]), np.hstack([fp, fd])
        n, kept = e.size, int((~e).sum())
        # 同一 fusion 的兩個結果相關：變異數至多加倍 / the two outcomes of a fusion are correlated: at
        # most twice the variance
        assert abs(e.mean() - pe.mean()) < 5 * math.sqrt(2 * 0.25 / n)
        assert abs((f & ~e).sum() / kept - pf.mean()) < 5 * math.sqrt(2 * 0.25 / kept)


# ------------------------------------------------------------------------------------- QEC-15
@pytest.mark.parametrize("shots", [0, -5])
def test_bug_qec_15_shots_below_one_are_refused(shots: int) -> None:
    with pytest.raises(ValueError, match="shots must be a positive integer"):
        memory_experiment(_device(), 2, 2, shots, model=_model())
    lat = build_fbqc_lattice(2, 2, "ring6")
    with pytest.raises(ValueError, match="shots must be a positive integer"):
        logical_failure_samples(lat, _model(), UnionFindDecoder(), shots, make_generator(0))
    with pytest.raises(ValueError, match="shots must be a positive integer"):
        erasure_only_threshold(planar_code_graph, (3, 5), (0.4, 0.6), shots)


@pytest.mark.parametrize("factor", [0.0, -1.0, math.nan, math.inf])
def test_bug_qec_15_decoder_clock_factor_must_be_positive(factor: float) -> None:
    with pytest.raises(ValueError, match="clock factor must be positive"):
        _model().latency.scaled_clock(factor)

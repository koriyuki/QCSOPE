"""R2-F-10：閾值報告區分「高於閾值」與「無法判定」/ the threshold report tells "above" from "undecided"."""

from __future__ import annotations

import pytest
from fbqc_helpers import p2_device

from qcsope.analysis import qec_threshold_report
from qcsope.analysis.qec_report import improved_model
from qcsope.qec import device_qec_model
from qcsope.qec.errors import ASSEMBLY_ASSUMED_IDEAL
from qcsope.qec.experiment import ERASURE_THRESHOLDS


def test_r2_f_10_undecided_is_not_no() -> None:
    """理想裝置、極少 shots：兩個碼距都沒有失敗，以前寫「no」與「near threshold」/ the ideal device with very few
    shots has no failure at either distance; the report used to say "no" and "near threshold"."""
    rd = p2_device("ideal")
    rep = qec_threshold_report(rd, groups=["detector_efficiency"], fractions=(0.0, 1.0), shots=10, seed=5)
    assert all(e.value == 0.0 for e in rep.nominal.values())  # 前提 / the premise
    assert rep.physical["mean_p_erase"] < ERASURE_THRESHOLDS["ring6_encoded22"]
    assert rep.verdict == "inconclusive"
    (scan,) = rep.scans
    assert scan.outcome == "undecided"
    assert not scan.reachable
    assert scan.to_json()["outcome"] == "undecided"
    md = rep.to_markdown()
    assert "undecided, use more shots" in md
    assert "否 · no" not in md
    assert "near threshold" not in md
    assert "cannot decide" in rep.notes[0]
    assert "no single group" not in rep.notes[0]
    assert "groups left undecided by the shots: detector_efficiency" in rep.notes[0]
    assert ASSEMBLY_ASSUMED_IDEAL in rep.notes


def test_r2_f_10_rhg_report_names_its_lattice_and_threshold() -> None:
    rd = p2_device("ideal", overrides={"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.80})
    rep = qec_threshold_report(
        rd, groups=["detector_efficiency"], fractions=(0.0,), resource="rhg", shots=100
    )
    assert rep.verdict == "above"
    assert "0.2488" in rep.notes[0]
    assert "RHG (cubic)" in rep.notes[1]


def test_r2_h_15_improved_model_end_points() -> None:
    rd = p2_device("ideal", overrides={"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.97})
    base = device_qec_model(rd)
    assert improved_model(rd, base, 0.0) is base
    pe = [improved_model(rd, base, x).fusion.p_erase(0) for x in (0.0, 0.5, 1.0)]
    # x = 1：無損耗的 boosted fusion（Bell 對輔助）只剩 25 % 的 XX 擦除一半 / x = 1: only the intrinsic failure
    # of a boosted fusion (1/4) is left, which erases one of the two outcomes in half of the cases
    assert pe[2] == pytest.approx(0.125, abs=1e-9)
    assert pe[0] > pe[1] > pe[2]
    for bad in (-0.1, 1.1, float("nan")):
        with pytest.raises(ValueError, match="between 0 and 1"):
            improved_model(rd, base, bad)

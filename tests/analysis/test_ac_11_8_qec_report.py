"""AC-11.8：FBQC 閾值報告——明確指出是否低於閾值，並對每個主要參數做一維掃描求交點。

AC-11.8: the threshold report states whether the device is below threshold and scans each main
parameter in one dimension for the crossing.
"""

from __future__ import annotations

import json

import pytest
from fbqc_helpers import p2_cached, p2_device

from qcsope.analysis import qec_threshold_report


def test_ac_11_8_scan_finds_crossing() -> None:
    """SNSPD 效率 0.97：(2,2) 編碼仍高於閾值（邊 erasure 0.125）；把偵測效率往理想值改善可跨過閾值
    （交點在 (0, 1)）。With 97 % SNSPDs the encoded network is above threshold; improving detection
    crosses it. （Bell 對輔助的 boosted fusion 只有 4 個光子、編碼 fusion 保留區塊內關聯後，98 % 已低於
    閾值 / with the 4-photon Bell-pair-boosted fusion and the block correlations kept, 98 % is already
    below.)"""
    rd = p2_device("ideal", overrides={"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.97})
    rep = qec_threshold_report(
        rd, name="snspd97", groups=["detector_efficiency"], fractions=(0.0, 0.5, 1.0), shots=1200
    )
    assert rep.verdict == "above"
    assert not rep.below_threshold
    (scan,) = rep.scans
    assert scan.reachable
    assert scan.crossing is not None
    assert 0.0 < scan.crossing.value < 1.0
    assert scan.p_erase[0] > scan.p_erase[-1]
    md = rep.to_markdown()
    assert "above" in md
    assert "detector_efficiency" in md
    json.dumps(rep.to_json())


def test_ac_11_8_unencoded_boosted_fusion_never_reaches_threshold() -> None:
    """未編碼 boosted fusion 即使偵測器完美，邊際 erasure 仍為 12.5 % > 11.98 %：報告必須說不可達。
    Unencoded boosted fusion stays at 12.5 % marginal erasure even with perfect detectors."""
    rd = p2_device("ideal", overrides={"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.98})
    rep = qec_threshold_report(
        rd, groups=["detector_efficiency"], fractions=(0.0, 1.0), resource="ring6", shots=400
    )
    assert rep.verdict == "above"
    assert not rep.scans[0].reachable
    assert rep.scans[0].crossing is None
    assert "no single group" in rep.notes[0]


@pytest.mark.slow
def test_ac_11_8_literature_2026_report(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """``literature_2026``：如實回報高於閾值，並列出每個群組單獨改善的結果 / honest literature report."""
    rd = p2_cached("literature_2026")
    rep = qec_threshold_report(rd, name="literature_2026", fractions=(0.0, 0.5, 1.0), shots=300)
    assert rep.verdict == "above"
    assert rep.physical["mean_p_erase"] > 0.5
    assert {s.group for s in rep.scans} >= {
        "source_efficiency",
        "detector_efficiency",
        "waveguide_loss",
        "all_groups",
    }
    assert "above threshold" in rep.notes[0]
    (tmp_path / "qec_literature_2026.md").write_text(rep.to_markdown(), encoding="utf-8")
    (tmp_path / "qec_literature_2026.json").write_text(json.dumps(rep.to_json()), encoding="utf-8")

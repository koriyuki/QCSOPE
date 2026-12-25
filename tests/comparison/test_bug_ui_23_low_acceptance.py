"""接受率很低時，精確機率仍包含決定結果的光源組態（bug.md UI-23）。

Exact probabilities keep the source configurations that decide the result when the acceptance is small
(bug.md UI-23).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fbqc_helpers import bell

from qcsope.analysis.comparison import postselected_exact
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.errors import BackendError

ROOT = Path(__file__).resolve().parents[2]
SPDC = ROOT / "devices/photonic/p1_postselected_cz_spdc.qhdl.yaml"


def test_bug_ui_23_dim_heralded_sources_keep_their_multiphoton_error() -> None:
    be = VirtualBackend(SPDC, preset="literature_2026", tier="T0", fabrication="known")
    prog = be.compile(bell())
    sources = prog.layout.sources
    accepted, error = {}, {}
    for power in (2e-4, 1e-3, 5e-3):  # μ = 2e-4, 1e-3, 5e-3
        ov = {s: {"pump_power": power} for s in sources}
        r = postselected_exact(be, prog, ExecutionSettings(overrides=ov))
        accepted[power] = r.accepted_fraction
        error[power] = 1.0 - r.distribution["00"] - r.distribution["11"]
    # 兩個光源各一對：接受率 ∝ μ²；錯誤主要來自多一對光子：∝ μ（另有約 1e-5 的色差）/ one pair from each source:
    # acceptance ∝ μ²; the error comes mostly from one extra pair: ∝ μ (plus about 1e-5 of dispersion)
    for power in (2e-4, 1e-3):
        x = power / 5e-3
        assert accepted[power] / accepted[5e-3] == pytest.approx(x**2, rel=0.05)
        assert error[power] / error[5e-3] == pytest.approx(x, rel=0.1)


def test_bug_ui_23_w_min_is_a_setting() -> None:
    be = VirtualBackend(SPDC, preset="literature_2026", tier="T0", fabrication="known")
    prog = be.compile(bell())
    coarse = be.physics(prog, ExecutionSettings(w_min=1e-3, spectral_bins=0))
    fine = be.physics(prog, ExecutionSettings(w_min=0.0, spectral_bins=0))
    assert coarse.below_w_min > 0.0
    assert coarse.truncated_weight > fine.truncated_weight
    assert fine.below_w_min == 0.0
    for bad in (-1e-9, 1.0, float("nan")):
        with pytest.raises(BackendError, match="w_min"):
            be.physics(prog, ExecutionSettings(w_min=bad))

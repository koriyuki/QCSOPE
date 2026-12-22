"""AC-14.1：把量子點換成 SPDC，比較多光子事件造成的差異。

AC-14.1: replace the QD with SPDC sources and report the differences caused by multi-pair events.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

import pytest
from fbqc_helpers import bell, grover2

from qcsope.analysis import compare_sources
from qcsope.analysis.comparison import postselected_exact, source_multiphoton
from qcsope.backends import VirtualBackend
from qcsope.backends.executor import ExecutionSettings
from qcsope.compiler.linear_optics import gate_model_layout

ROOT = Path(__file__).resolve().parents[2]
QD = ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml"
SPDC = ROOT / "devices/photonic/p1_postselected_cz_spdc.qhdl.yaml"


@cache
def _be(path: Path, preset: str) -> VirtualBackend:
    return VirtualBackend(path, preset=preset, tier="T0", fabrication="known")


def test_ac_14_1_spdc_device_layout() -> None:
    lay = gate_model_layout(_be(SPDC, "literature_2026").model.known())
    assert len(lay.sources) == 2
    assert all(h is not None for h in lay.heralds)


def test_ac_14_1_ideal_spdc_bell_is_exact() -> None:
    """單色時理想 SPDC 的 Bell 態是精確的；100 GHz 頻寬下只剩加熱器相位 φ ∝ 1/λ 的色差（L0 也有，
    spec §7.8），造成 ~1e-5 的錯誤。
    Monochromatic, the ideal SPDC Bell state is exact; over the 100 GHz band only the heaters'
    φ ∝ 1/λ chromatic phase remains (present at L0 too), giving a ~1e-5 error."""
    be = _be(SPDC, "ideal")
    prog = be.compile(bell())
    mono = postselected_exact(be, prog, ExecutionSettings(spectral_bins=0))
    assert mono.distribution.get("00", 0.0) + mono.distribution.get("11", 0.0) == pytest.approx(
        1.0, abs=1e-12
    )
    r = postselected_exact(be, prog)
    err = 1.0 - (r.distribution.get("00", 0.0) + r.distribution.get("11", 0.0))
    assert 1e-7 < err < 1e-4


def test_ac_14_1_spdc_has_more_multiphoton_than_qd() -> None:
    qd = source_multiphoton(_be(QD, "literature_2026"), "qd_c")
    lay = gate_model_layout(_be(SPDC, "literature_2026").model.known())
    sp = source_multiphoton(_be(SPDC, "literature_2026"), lay.sources[0], lay.heralds[0])
    assert sp["p_multi"] > qd["p_multi"]


def test_ac_14_1_compare_sources_bell() -> None:
    comp = compare_sources({"bell": bell()}, _be(QD, "literature_2026"), _be(SPDC, "literature_2026"))
    qd, sp = comp.get("qd", "bell"), comp.get("spdc", "bell")
    # 多光子事件只會降低成功率；SPDC 的影響較大 / multi-photon events lower the success, more for SPDC
    assert sp.multiphoton_effect < 0
    assert sp.multiphoton_effect < qd.multiphoton_effect
    assert sp.p_multi > qd.p_multi
    # SPDC 需要兩個預告同時成功，接受率遠低於量子點 / SPDC needs both heralds: far lower acceptance
    assert sp.accepted_fraction < qd.accepted_fraction
    json.dumps(comp.to_json())
    assert "spdc" in comp.show()


@pytest.mark.slow
def test_ac_14_1_pump_sweep_and_grover() -> None:
    comp = compare_sources(
        {"bell": bell(), "grover2": grover2()},
        _be(QD, "literature_2026"),
        _be(SPDC, "literature_2026"),
        pump_powers_w=(5e-3, 20e-3, 80e-3),
    )
    pts = comp.pump_sweep["bell"]
    mus = [p["mean_pairs"] for p in pts]
    eff = [p["multiphoton_effect"] for p in pts]
    assert mus == sorted(mus)
    # 泵浦越強，多光子造成的成功率損失越大 / stronger pump → larger multi-photon loss
    assert eff[0] > eff[1] > eff[2]
    # Grover-2 的串接 CZ 本身已洩漏（COMP-W062），多光子事件的符號不固定，只要求可量測的差異
    # Grover-2 already leaks through the cascaded CZs (COMP-W062); only a measurable difference is required
    g = comp.get("spdc", "grover2")
    assert abs(g.multiphoton_effect) > 1e-4
    assert abs(g.multiphoton_effect) > abs(comp.get("qd", "grover2").multiphoton_effect)

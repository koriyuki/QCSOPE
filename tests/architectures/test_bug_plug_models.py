"""PLUG-07、09、10、11：一致性測試看得到相位錯誤、T2 > 2·T1 有警告、override 值要合乎物理、零耦合的耦合器。

PLUG-07, 09, 10, 11: the conformance suite sees phase errors, T2 > 2·T1 warns, override values must be
physical, and a coupler without coupling.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import Any

import pytest
from fbqc_helpers import bell

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.engines.t0.network import FIBER_CONNECTIONS
from qcsope.errors import BackendError, CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.physics.models import model_validity_warnings
from qcsope.testing import check_plugin

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "devices/superconducting/sc_minimal.qhdl.yaml"
ION = ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml"
P1 = ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml"


def test_bug_plug_07_suite_catches_a_cz_phase_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """可調 qubit 的 CZ 相位錯 1.5 rad：Z 基底的 Bell 仍然理想，套件以干涉電路抓到。
    A 1.5 rad CZ phase error on the tunable qubit leaves the Z-basis Bell result ideal; the suite's
    interference circuits catch it."""
    pytest.importorskip("qcsope_superconducting")
    import qcsope_superconducting.compiler as sc

    real = sc.calibrate_cz

    def wrong(*a: Any, **k: Any) -> Any:
        cal = real(*a, **k)
        return dataclasses.replace(cal, z_tunable=cal.z_tunable + 1.5)

    monkeypatch.setattr(sc, "calibrate_cz", wrong)
    monkeypatch.setattr(sc, "_CACHE", {})
    rep = check_plugin("superconducting", SC)
    assert not rep.ok
    assert set(rep.failures) == {"ideal"}
    text = " ".join(rep.failures["ideal"])
    assert "bell_x" in text
    assert "cz_cz" in text
    assert "L0 Bell not ideal" not in text


def test_bug_plug_07_checks_that_did_not_run_are_not_passed() -> None:
    pytest.importorskip("qcsope_trapped_ion")
    rep = check_plugin("superconducting", ION)
    assert set(rep.skipped) == {"probabilities", "ideal", "imperfect", "overrides"}
    assert not set(rep.skipped) & set(rep.passed)
    assert "not run" in rep.summary()


def test_bug_plug_09_t2_above_twice_t1_is_reported() -> None:
    pytest.importorskip("qcsope_superconducting")

    def codes(t2_us: float, preset: str = "literature_2026") -> list[str]:
        dev = load_device(SC, preset=preset, overrides={"q0.t2": {"value": t2_us, "unit": "us"}})
        found = model_validity_warnings(dev.realize(0).known(), None)
        return [w["code"] for w in found if w["component"] == "q0" and "T1" in w["message_en"]]

    assert codes(120.0) == ["QHDL-W004"]  # T1 = 50 µs
    assert codes(80.0) == []
    assert codes(120.0, "ideal") == []  # L0 不用 T1、T2 / L0 does not use them


@pytest.mark.parametrize(("path", "qubit"), [(SC, "q0"), (ION, "ion0")])
def test_bug_plug_10_plugin_overrides_must_be_physical(path: Path, qubit: str) -> None:
    pytest.importorskip("qcsope_superconducting")
    pytest.importorskip("qcsope_trapped_ion")
    be = VirtualBackend(path, preset="literature_2026", fabrication="known")
    qc = QuantumCircuit(1, 1)
    qc.x(0)
    qc.measure(0, 0)
    for bad in ({"no_such_param": 1.0}, {"t2": math.nan}, {"t2": -1e-6}, {"t2": 0.0}):
        with pytest.raises(BackendError) as ei:
            be.exact(qc, settings=ExecutionSettings(overrides={qubit: bad}))
        assert ei.value.code == "BACK-E003"
        assert next(iter(bad)) in str(ei.value)
    be.exact(qc, settings=ExecutionSettings(overrides={qubit: {"t2": math.inf}}))  # 理想極限 / ideal limit


def test_bug_plug_10_photonic_overrides_must_be_physical() -> None:
    """同一個檢查也用於光量子架構，含 template 的欄位 / the same check serves photonics, template fields too."""
    be = VirtualBackend(P1, preset="literature_2026")
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    comps = be.realized.device.components
    det = next(c for c in comps if comps[c].type == "snspd")
    mzi = next(c for c in comps if comps[c].type == "mzi")
    for cid, bad in (
        (det, {"system_efficiency": 1.2}),
        (det, {"dark_count_rate": -1.0}),
        (mzi, {"coupler_a.waveguide.loss": -1.0}),
        (FIBER_CONNECTIONS, {"loss": math.nan}),
    ):
        with pytest.raises(BackendError) as ei:
            be.exact(qc, settings=ExecutionSettings(overrides={cid: bad}))
        assert ei.value.code == "BACK-E003"


def test_bug_plug_11_zero_coupling_is_a_compile_error() -> None:
    pytest.importorskip("qcsope_superconducting")
    dev = load_device(SC, preset="ideal", overrides={"c01.max_coupling": {"value": 0, "unit": "MHz"}})
    with pytest.raises(CompileError) as ei:
        VirtualBackend(dev, fabrication="known").compile(bell())
    assert ei.value.code == "COMP-E020"
    assert "max_coupling" in str(ei.value)

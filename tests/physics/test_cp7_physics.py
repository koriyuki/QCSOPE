"""CP7 物理補充：熱串擾、Stark 調諧、延遲台與校正值取代物理推導（spec §6.3、§7.4、§7.10）。

CP7 physics additions: thermal crosstalk, Stark tuning, delay stages and calibration values that replace
physics derivations (spec §6.3, §7.4, §7.10).
"""

from __future__ import annotations

import math

import pytest

from qcsope.backends import SimulatedLab
from qcsope.backends.executor import with_crosstalk
from qcsope.calibration import overlay_from_entries
from qcsope.calibration import routines as cr
from qcsope.calibration.routines import Parameter
from qcsope.calibration.session import LabSession
from qcsope.hardware import load_device
from qcsope.hardware.thermal import CrosstalkLink, crosstalk_environment
from qcsope.physics.base import C_LIGHT
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import build_component, component_params

BENCH = "devices/photonic/p1_calibration_bench.qhdl.yaml"


@pytest.fixture(scope="module")
def bench() -> object:
    return load_device(BENCH, preset="literature_2026").realize(0).known()


def _session(rd: object) -> LabSession:
    return LabSession(SimulatedLab(rd).drivers, rd)  # type: ignore[arg-type]


def test_crosstalk_environment_is_linear_in_power() -> None:
    links = [CrosstalkLink("a.h", "b.h", 600.0), CrosstalkLink("c.h", "b.h", 100.0)]
    out = crosstalk_environment(links, {"a.h": 0.01, "c.h": 0.02})
    assert out == {"b.h.crosstalk_delta_T": pytest.approx(600 * 0.01 + 100 * 0.02)}


def test_thermal_crosstalk_shifts_the_neighbour_phase(bench: object) -> None:
    """加熱 mzi_a 使 mzi_b 的相位改變 R_th·P·dφ/dT / heating mzi_a shifts mzi_b by R_th·P·dφ/dT."""
    rd = bench
    env0 = EnvironmentModel.from_device(rd).nominal()  # type: ignore[arg-type]
    lam = _session(rd).wavelength("qd_b")
    m = build_component(rd, "mzi_b")  # type: ignore[arg-type]
    prm = component_params(rd, "mzi_b")  # type: ignore[arg-type]
    phases = []
    for p in (0.0, 0.01):
        rt = rd.device.runtime_state()  # type: ignore[attr-defined]
        rt.set("mzi_a.internal_phase.power", p, 0.0)
        env = with_crosstalk(rd, rt, env0)  # type: ignore[arg-type]
        phases.append(m.phases(prm, env, lam)[0])  # type: ignore[attr-defined]
    expected = 160.0 * 0.01 * cr._heater_dphi_dt(rd, "mzi_b", lam)  # type: ignore[arg-type]
    assert phases[1] - phases[0] == pytest.approx(expected, rel=1e-9)
    assert abs(expected) > 0.05  # 效應不可忽略 / the effect is not negligible


def test_stark_voltage_shifts_centre_frequency(bench: object) -> None:
    rd = bench
    m = build_component(rd, "qd_h2")  # type: ignore[arg-type]
    prm = dict(component_params(rd, "qd_h2"))  # type: ignore[arg-type]
    lam = rd.resolve("qd_h2.wavelength").value_si  # type: ignore[attr-defined]
    nu0 = m.center_frequency(prm, lam)  # type: ignore[attr-defined]
    assert nu0 == pytest.approx(C_LIGHT / lam)
    s = _session(rd)
    nb = s.builder({"qd_h2.stark_voltage": 0.25}, "qd_h2")
    nu1 = m.center_frequency(nb.params("qd_h2"), lam)  # type: ignore[attr-defined]
    assert nu1 - nu0 == pytest.approx(20e9 * 0.25, rel=1e-9)


def test_delay_stage_changes_arrival_time(bench: object) -> None:
    """平移台 Δx 使到達時間改變 n_g Δx / c（約 1/c）/ a stage move Δx delays by n_g Δx / c."""
    s = _session(bench)
    path = cr._hom_paths(bench)[0]  # type: ignore[arg-type]
    a0 = cr._arrivals(s, path, {"path_h1.delay_stage": 0.0})
    a1 = cr._arrivals(s, path, {"path_h1.delay_stage": 0.01})
    k = path.stage_input
    assert (a1[k] - a0[k]) == pytest.approx(0.01 / C_LIGHT, rel=1e-3)
    assert a1[1 - k] == pytest.approx(a0[1 - k])


def test_calibration_values_replace_physics(bench: object) -> None:
    """校正的耦合角與路徑長度取代 CMT / 設計值（calibration ≻ design）。"""
    rd = bench
    entries = {
        "mzi_a.coupler_a.coupling_angle": Parameter(0.70, 0.01, "rad"),
        "mzi_a.coupler_b.coupling_angle": Parameter(0.80, 0.01, "rad"),
        "path_h1.length": Parameter(0.1234, 1e-4, "m"),
    }
    cal = rd.with_calibration(overlay_from_entries(rd, entries, (), "test"), rd.device.reference_time)  # type: ignore[attr-defined]
    env = EnvironmentModel.from_device(cal).nominal()
    m = build_component(cal, "mzi_a")
    lam = _session(cal).wavelength("qd_a")
    assert m.coupler_thetas(component_params(cal, "mzi_a"), env, lam) == (0.70, 0.80)  # type: ignore[attr-defined]
    assert cal.resolve("path_h1.length").value_si == 0.1234
    # 路徑長度的改變反映在到達時間 / the new length shows up in the arrival time
    s0, s1 = _session(rd), _session(cal)
    path = cr._hom_paths(rd)[0]  # type: ignore[arg-type]
    d = cr._arrivals(s1, path, {})[path.stage_input] - cr._arrivals(s0, path, {})[path.stage_input]
    base = rd.resolve("path_h1.length").value_si  # type: ignore[attr-defined]
    assert d == pytest.approx((0.1234 - base) / C_LIGHT, rel=1e-3)
    assert math.isfinite(d)

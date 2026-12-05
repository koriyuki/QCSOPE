"""SPEC-ENV-005：EO 元件 L2 的相位依 erf 開關邊緣跟隨驅動電壓（spec §7.6）。

SPEC-ENV-005 (spec §7.6): at L2 the EO phase follows the drive voltage through an erf edge with a
10–90 % rise time; L0 / L1 use the settled voltage.
"""

from __future__ import annotations

import math
from functools import cache

import numpy as np
import pytest

from qcsope.backends.executor import pir_runtime
from qcsope.compiler.pir import Instruction, PhysicalIR
from qcsope.experiment.presets import device_path
from qcsope.hardware import RealizedDevice, ResolvedParam, load_device
from qcsope.physics.components.eo import (
    EOPhaseModulator,
    EOSwitch,
    edge_fraction,
    effective_voltage,
)
from qcsope.physics.environment import NOMINAL_ENVIRONMENT
from qcsope.physics.models import build_component, component_params

EO = "eo_e"


def _p(name: str, v: float) -> ResolvedParam:
    return ResolvedParam(name, v, None, "runtime", "test")


@cache
def _rd(level: str) -> RealizedDevice:
    dev = load_device(
        device_path("p1_calibration_bench"),
        preset="literature_2026",
        overrides={f"{EO}.fidelity": level, f"{EO}.design.rise_time": {"value": 100, "unit": "ps"}},
    )
    return dev.realize(seed=0)


def _eo_id(rd: RealizedDevice) -> str:
    return next(c for c, comp in rd.device.components.items() if comp.type == "eo_phase_modulator")


def test_edge_fraction_10_90_and_midpoint() -> None:
    tr = 100e-12
    assert edge_fraction(0.0, tr) == pytest.approx(0.5)
    # 10 % 與 90 % 相隔 t_r / 10 % and 90 % are t_r apart
    assert edge_fraction(-tr / 2, tr) == pytest.approx(0.1, abs=1e-6)
    assert edge_fraction(tr / 2, tr) == pytest.approx(0.9, abs=1e-6)
    assert effective_voltage(2.0, None, 0.0, tr) == 2.0  # 無切換 / no transition
    assert effective_voltage(2.0, 0.0, None, tr) == pytest.approx(2.0 * edge_fraction(tr, tr))


@pytest.mark.parametrize("elapsed", [-50e-12, 0.0, 30e-12, 100e-12, 1e-9])
def test_spec_env_005_l2_phase_follows_the_edge(elapsed: float) -> None:
    rd = _rd("L2")
    cid = _eo_id(rd)
    m = build_component(rd, cid)
    assert isinstance(m, EOPhaseModulator)
    params = component_params(rd, cid)
    v_pi = params["v_pi"].value_si
    tr = params["rise_time"].value_si
    params.update(
        voltage=_p("voltage", v_pi),
        voltage_previous=_p("voltage_previous", 0.0),
        switch_elapsed=_p("switch_elapsed", elapsed),
    )
    off = params["offset"].value_si if "offset" in params else 0.0
    expected = math.pi * edge_fraction(elapsed, tr) + off
    assert m.phase(params) == pytest.approx(expected, rel=1e-12, abs=1e-12)
    act = m.derive_dynamics(params, NOMINAL_ENVIRONMENT, 925e-9)
    assert np.angle(act.matrix[0, 0]) == pytest.approx(math.remainder(expected, 2 * math.pi), abs=1e-9)


def test_spec_env_005_l1_uses_the_settled_voltage() -> None:
    rd = _rd("L1")
    cid = _eo_id(rd)
    m = build_component(rd, cid)
    params = component_params(rd, cid)
    v_pi = params["v_pi"].value_si
    params.update(
        voltage=_p("voltage", v_pi),
        voltage_previous=_p("voltage_previous", 0.0),
        switch_elapsed=_p("switch_elapsed", 0.0),
    )
    assert m.drive_voltage(params) == v_pi  # type: ignore[attr-defined]


def test_spec_env_005_switch_l2_edge_changes_the_routing() -> None:
    rd = load_device(device_path("p2_fbqc_small"), preset="literature_2026").realize(seed=0)
    cid = next(c for c, comp in rd.device.components.items() if comp.type == "eo_switch")
    rd2 = load_device(
        device_path("p2_fbqc_small"),
        preset="literature_2026",
        overrides={f"{cid}.fidelity": "L2", f"{cid}.design.switching_time": {"value": 200, "unit": "ps"}},
    ).realize(seed=0)
    m = build_component(rd2, cid)
    assert isinstance(m, EOSwitch)
    params = component_params(rd2, cid)
    v_pi = params["v_pi"].value_si if "v_pi" in params else 1.0
    params.update(voltage=_p("voltage", v_pi), voltage_previous=_p("voltage_previous", 0.0))
    cross = []
    for t in (-1e-9, 0.0, 1e-9):
        params["switch_elapsed"] = _p("switch_elapsed", t)
        s = m.derive_dynamics(params, NOMINAL_ENVIRONMENT, 925e-9).matrix
        cross.append(abs(s[1, 0]) ** 2)
    assert cross[0] < cross[1] < cross[2]  # bar → 中點 → cross / bar → midway → cross
    assert cross[1] == pytest.approx(0.5 * (cross[0] + cross[2]), abs=0.05)


def test_spec_env_005_pir_records_the_previous_voltage() -> None:
    rd = _rd("L2")
    cid = _eo_id(rd)
    pir = PhysicalIR(
        rd.device.hash(),
        "pump_laser",
        12.5e-9,
        (),
        (
            Instruction(0, 0.0, "set_eo_phase", cid, 1.0, "V"),
            Instruction(1, 0.0, "set_eo_phase", cid, 2.0, "V"),
        ),
        (),
    )
    rt = pir_runtime(rd, pir)
    assert rt.get(f"{cid}.voltage") == 2.0
    assert rt.get(f"{cid}.voltage_previous") == 1.0

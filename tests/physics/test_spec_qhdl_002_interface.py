"""SPEC-QHDL-002：``PhysicalComponent`` 具備 spec §6.5 的完整介面（``spec``、幾何、材料、控制、校正），
``ComponentAction`` 含 ``DetectorPOVM`` 與 ``ClassicalTiming``。SPEC-QHDL-004：``pulsed_laser`` 有模型。

SPEC-QHDL-002 (spec §6.5): ``PhysicalComponent`` has the full interface (``spec``, geometry, material
and control parameters, ``set_control_parameters``, ``calibrate``) and ``ComponentAction`` includes
``DetectorPOVM`` and ``ClassicalTiming``. SPEC-QHDL-004 (§6.4): ``pulsed_laser`` has a model.
"""

from __future__ import annotations

import copy
import math
import typing
from functools import cache

import pytest

from qcsope.errors import PhysicsError, QHDLError
from qcsope.experiment.presets import device_path
from qcsope.hardware import device_from_mapping, load_device
from qcsope.hardware.device import RealizedDevice
from qcsope.hardware.registry import REGISTRY
from qcsope.hardware.yamlio import safe_load
from qcsope.physics import base
from qcsope.physics.base import CalibrationData, ClassicalTiming, DetectorPOVM, PhysicalComponent
from qcsope.physics.environment import NOMINAL_ENVIRONMENT
from qcsope.physics.models import MODEL_REGISTRY, build_component
from qcsope.physics.sources.laser import PulsedLaser


@cache
def _p1() -> RealizedDevice:
    return load_device(device_path("p1_single_qubit"), preset="literature_2026").realize(seed=1)


def test_spec_qhdl_002_component_action_union() -> None:
    members = set(typing.get_args(base.ComponentAction))
    assert {DetectorPOVM, ClassicalTiming} <= members
    assert not hasattr(base, "DetectorResponse")


@pytest.mark.parametrize(
    "name",
    [
        "get_geometry",
        "get_material_parameters",
        "get_control_parameters",
        "set_control_parameters",
        "derive_dynamics",
        "effects_included",
        "calibrate",
        "failure_modes",
    ],
)
def test_spec_qhdl_002_interface_methods_exist(name: str) -> None:
    assert callable(getattr(PhysicalComponent, name))


def test_spec_qhdl_002_every_model_on_a_device_exposes_the_interface() -> None:
    rd = _p1()
    seen = 0
    for cid, comp in sorted(rd.device.components.items()):
        if comp.type not in MODEL_REGISTRY:
            continue
        m = build_component(rd, cid)
        assert m.spec is REGISTRY[comp.type]
        geo = m.get_geometry()
        assert geo.component_id == cid
        assert geo.ports == tuple(p.name for p in m.spec.ports)
        mat = m.get_material_parameters()
        ctl = m.get_control_parameters()
        # 三類互斥，聯集涵蓋全部綁定的參數 / disjoint, and together they cover every bound parameter
        assert not set(geo.dimensions) & set(mat)
        assert not set(ctl) & set(mat)
        assert set(geo.dimensions) | set(mat) | set(ctl) == set(m.parameters())
        assert all(math.isfinite(v) for v in mat.values())
        seen += 1
    assert seen >= 5


def test_spec_qhdl_002_geometry_follows_templates_and_skips_wavelengths() -> None:
    rd = _p1()
    wg = build_component(rd, "rail0").get_geometry().dimensions
    assert {"length", "cross_section.width", "cross_section.height"} <= set(wg)
    assert wg["cross_section.width"] == pytest.approx(700e-9)
    mzi = build_component(rd, "mzi_q0").get_geometry().dimensions
    assert {"arm_length", "coupler_a.gap", "waveguide.width"} <= set(mzi)
    qd = build_component(rd, "qd0")
    assert "wavelength" not in qd.get_geometry().dimensions
    assert "wavelength" in qd.get_material_parameters()


def test_spec_qhdl_002_set_control_parameters_feeds_derive_dynamics() -> None:
    rd = _p1()
    m = build_component(rd, "mzi_q0")
    before = m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 925e-9).matrix
    m.set_control_parameters({"internal_phase.power": 0.02})
    assert m.get_control_parameters()["internal_phase.power"] == 0.02
    assert m.parameters()["internal_phase.power"].source_layer == "runtime"
    after = m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 925e-9).matrix
    assert abs(after - before).max() > 1e-3
    # 裝置本身不變 / the device itself is unchanged
    assert build_component(rd, "mzi_q0").get_control_parameters()["internal_phase.power"] == 0.0


def test_spec_qhdl_002_set_control_rejects_wrong_layer_and_unphysical_values() -> None:
    m = build_component(_p1(), "det_r0")
    with pytest.raises(QHDLError) as e:
        m.set_control_parameters({"system_efficiency": 0.5})  # calibration 欄位 / calibration field
    assert e.value.code == "QHDL-E013"
    with pytest.raises(QHDLError) as e:
        m.set_control_parameters({"bias_fraction": 1.5})
    assert e.value.code == "QHDL-E006"
    with pytest.raises(QHDLError) as e:
        m.set_control_parameters({"bias_fraction": math.nan})
    assert e.value.code == "QHDL-E006"
    # 全部檢查通過才寫入 / all-or-nothing
    before = m.parameters()
    with pytest.raises(QHDLError):
        m.set_control_parameters({"bias_fraction": 0.9, "nope": 1.0})
    assert m.parameters() == before
    m.set_control_parameters({"bias_fraction": 0.9})
    assert m.get_control_parameters()["bias_fraction"] == 0.9


def test_spec_qhdl_002_calibrate_writes_calibration_layer() -> None:
    m = build_component(_p1(), "det_r0")
    old = m.parameters()["system_efficiency"]
    rec = m.calibrate(
        CalibrationData({"system_efficiency": 0.71}, {"system_efficiency": 0.01}, "routine:eff")
    )
    new = rec.values["system_efficiency"]
    assert new.source_layer == "calibration"
    assert new.value_si == 0.71
    assert new.uncertainty_si == 0.01
    assert new.source_ref == "routine:eff"
    assert rec.previous["system_efficiency"] == old
    assert m.get_material_parameters()["system_efficiency"] == 0.71
    act = m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 925e-9)
    assert isinstance(act, DetectorPOVM)
    assert act.efficiency == pytest.approx(0.71, rel=0.05)


def test_spec_qhdl_002_calibrate_respects_runtime_precedence() -> None:
    m = build_component(_p1(), "mzi_q0")
    m.set_control_parameters({"temperature": 300.0})
    # temperature 不是 calibration 欄位 / not a calibration field
    with pytest.raises(QHDLError) as e:
        m.calibrate(CalibrationData({"temperature": 290.0}))
    assert e.value.code == "QHDL-E012"
    with pytest.raises(QHDLError) as e:
        m.calibrate(CalibrationData({"visibility": 2.0}))
    assert e.value.code == "QHDL-E006"
    with pytest.raises(QHDLError) as e:
        m.calibrate(CalibrationData({"visibility": 0.9}, {"visibility": -1.0}))
    assert e.value.code == "QHDL-E006"


def test_spec_qhdl_002_unbound_component_raises() -> None:
    m = MODEL_REGISTRY["waveguide"]("wg", "L1")
    with pytest.raises(PhysicsError) as e:
        m.get_material_parameters()
    assert e.value.code == "PHYS-E001"
    assert m.spec.type_name == "waveguide"


# -- SPEC-QHDL-004: pulsed_laser ------------------------------------------------------------------
def _laser_device(rate: dict[str, object] | None) -> RealizedDevice:
    """P1 裝置加上一個鎖模雷射 / the P1 device plus one mode-locked laser."""
    path = device_path("p1_single_qubit")
    doc = copy.deepcopy(dict(safe_load(path.read_text(encoding="utf-8"))))
    design: dict[str, object] = {"wavelength": {"value": 925, "unit": "nm"}}
    if rate is not None:
        design["repetition_rate"] = rate
    doc["components"].append({"id": "laser0", "type": "pulsed_laser", "fidelity": "L1", "design": design})
    return device_from_mapping(doc, preset="literature_2026", base_dir=path.parent).realize(seed=0)


def test_spec_qhdl_004_pulsed_laser_is_the_clock() -> None:
    rd = _laser_device({"value": 80, "unit": "MHz"})
    m = build_component(rd, "laser0")
    assert isinstance(m, PulsedLaser)
    act = m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 925e-9)
    assert isinstance(act, ClassicalTiming)
    assert act.clock_hz == pytest.approx(80e6)
    assert act.latency_s == 0.0
    assert act.jitter_s == 0.0
    assert "timing_jitter" in m.validity().neglected_effects
    # 沒有給重複頻率時不捏造時脈 / no invented clock without a repetition rate
    m2 = build_component(_laser_device(None), "laser0")
    assert math.isnan(m2.derive_dynamics(m2.parameters(), NOMINAL_ENVIRONMENT, 925e-9).clock_hz)


def test_spec_qhdl_004_pulsed_laser_validity_domain() -> None:
    rd = _laser_device({"value": 50, "unit": "GHz"})
    m = build_component(rd, "laser0")
    warns = m.validity_warnings(m.parameters(), NOMINAL_ENVIRONMENT, 925e-9)
    assert [d.code for d in warns] == ["QHDL-W004"]

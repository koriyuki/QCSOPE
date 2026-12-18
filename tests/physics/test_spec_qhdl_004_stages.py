"""SPEC-QHDL-004（spec 0.2.3 §6.5 規則 1–3）：低溫平台與馬達旋轉台是 ``PhysicalComponent``，回傳
``EnvironmentAction``；環境模型由它們取得 ``cryo_temperature`` 與波片角度誤差。

SPEC-QHDL-004 (spec 0.2.3 §6.5 rules 1–3): the cryostat stage and the motorized rotation stage are
``PhysicalComponent`` subclasses returning an ``EnvironmentAction``; the environment model takes
``cryo_temperature`` and the plate angle errors from them.
"""

from __future__ import annotations

import copy
import math
from functools import cache

import numpy as np
import pytest

from qcsope.errors import PhysicsError
from qcsope.experiment.presets import device_path
from qcsope.hardware import RealizedDevice, ResolvedParam, device_from_mapping, load_device
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.base import CalibrationData, EnvironmentAction, PhysicalComponent
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import NOMINAL_ENVIRONMENT
from qcsope.physics.models import MODEL_REGISTRY, build_component
from qcsope.physics.stages import CryostatStage, RotationStage

DEG = math.pi / 180.0


@cache
def _b1() -> RealizedDevice:
    return load_device(device_path("b1_polarization"), preset="literature_2026").realize(seed=1)


@cache
def _p1() -> RealizedDevice:
    return load_device(device_path("p1_single_qubit"), preset="literature_2026").realize(seed=1)


def test_spec_qhdl_004_stage_types_have_physical_component_models() -> None:
    for name, cls in (("cryostat_stage", CryostatStage), ("rotation_stage", RotationStage)):
        assert MODEL_REGISTRY[name] is cls
        assert issubclass(cls, PhysicalComponent)


def test_spec_qhdl_004_cryostat_sets_cryo_temperature_for_its_readers() -> None:
    rd = _p1()
    m = build_component(rd, "cryo0")
    act = m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 925e-9)
    assert isinstance(act, EnvironmentAction)
    eps = rd.resolve("cryo0.epsilon").value_si
    assert act.values == {"cryo_temperature": eps}
    assert act.spreads == {}
    # 讀取 T_cryo 的元件 / the T_cryo readers
    readers = {c for c, x in rd.device.components.items() if x.type in ("qd_single_photon_source", "snspd")}
    assert set(act.targets) == readers
    assert EnvironmentModel.from_device(rd).means["cryo_temperature"] == eps


def test_spec_qhdl_004_rotation_stage_action_follows_section_7_8() -> None:
    m = build_component(_b1(), "rot_hwp0")
    assert m.carried == ("hwp0",)
    assert m.effects_included() == ("stage_positioning_error",)
    params = dict(m.parameters())
    params["position"] = ResolvedParam("rot_hwp0.position", 22.504 * DEG, None, "runtime", "test")
    act = m.derive_dynamics(params, NOMINAL_ENVIRONMENT, 810e-9)
    assert isinstance(act, EnvironmentAction)
    # 解析度 0.01° → 22.50°；殘差 −0.004° / resolution 0.01° → residual −0.004°
    assert act.values["hwp0.angle_error"] == pytest.approx(-0.004 * DEG, abs=1e-12)
    assert act.spreads["hwp0.angle_error"] == pytest.approx(0.02 * DEG)
    assert act.targets == ("hwp0",)


def test_spec_qhdl_004_rotation_stage_calibration_offset_enters_the_mean() -> None:
    m = build_component(_b1(), "rot_hwp0")
    m.calibrate(CalibrationData({"offset": 0.1 * DEG}, source="test"))
    act = m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 810e-9)
    assert act.values["hwp0.angle_error"] == pytest.approx(0.1 * DEG)


@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
def test_spec_qhdl_004_rotation_stage_l0_is_ideal() -> None:
    path = device_path("b1_polarization")
    doc = copy.deepcopy(dict(safe_load(path.read_text(encoding="utf-8"))))
    for comp in doc["components"]:
        if comp["id"] == "rot_hwp0":
            comp["fidelity"] = "L0"
    rd = device_from_mapping(doc, preset="literature_2026", base_dir=path.parent).realize(seed=1)
    m = build_component(rd, "rot_hwp0")
    act = m.derive_dynamics(m.parameters(), NOMINAL_ENVIRONMENT, 810e-9)
    assert act.values == {"hwp0.angle_error": 0.0}
    assert act.spreads == {"hwp0.angle_error": 0.0}
    assert m.effects_included() == ()
    assert "stage_positioning_error" in m.validity().neglected_effects


def test_spec_qhdl_004_environment_draws_use_the_stage_action() -> None:
    """規則 1：誤差由環境抽樣加上；平均 = 量化殘差，標準差 = repeatability_sigma。
    Rule 1: the environment draw adds the error; mean = quantization residual, std = repeatability."""
    rd = _b1()
    model = EnvironmentModel.from_device(rd)
    assert set(model.stages) == {"hwp0", "qwp0"}
    rt = rd.device.runtime_state()
    rt.set("hwp0.fast_axis_angle", 22.504 * DEG, 0.0)
    rng = np.random.default_rng(7)
    errs = np.array([model.sample(rng, rt).scalar("hwp0.angle_error", math.nan) for _ in range(4000)])
    assert errs.mean() == pytest.approx(-0.004 * DEG, abs=4 * 0.02 * DEG / math.sqrt(4000))
    assert errs.std() == pytest.approx(0.02 * DEG, rel=0.05)


def test_spec_qhdl_004_environment_action_rejects_bad_spreads() -> None:
    with pytest.raises(PhysicsError) as e:
        EnvironmentAction({"k": 0.0}, {"k": -1.0}, (), "c", "L1", ())
    assert e.value.code == "PHYS-E004"
    with pytest.raises(PhysicsError):
        EnvironmentAction({}, {"k": 1.0}, (), "c", "L1", ())

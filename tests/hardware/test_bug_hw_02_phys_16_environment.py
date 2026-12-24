"""HW-02、PHYS-16：``environment`` 區塊在載入時完整驗證 / the block is fully validated at load (bug.md)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from qcsope.hardware import device_from_mapping, validate_qhdl
from qcsope.hardware.diagnostics import QHDLValidationError
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.env_model import EnvironmentModel

SRC = Path("devices/photonic/p1_small.qhdl.yaml")


def _q(value: Any, unit: str) -> dict[str, Any]:
    return {"value": value, "unit": unit}


def _doc(path: str, value: Any) -> dict[str, Any]:
    doc: dict[str, Any] = safe_load(SRC.read_text(encoding="utf-8"))
    doc.pop("overlays", None)
    node = doc["environment"]
    *heads, last = path.split(".")
    for h in heads:
        node = node.setdefault(h, {})
    node[last] = value
    return doc


BAD = [
    ("chip_temperature", _q(25, "degC"), "QHDL-E010"),
    ("chip_temperature", 298.15, "QHDL-E010"),
    ("chip_temperature", _q(298.15, "m"), "QHDL-E010"),
    ("chip_temperature", _q(-5, "K"), "QHDL-E006"),
    ("chip_temperature", {"residual_std": _q(1, "mK")}, "QHDL-E010"),
    ("chip_temprature", _q(298.15, "K"), "QHDL-E013"),
    ("chip_temperature.residual_sdt", _q(1, "mK"), "QHDL-E013"),
    ("chip_temperature.residual_std", 1.0, "QHDL-E010"),
    ("chip_temperature.residual_std", _q(1, "mm"), "QHDL-E010"),
    ("chip_temperature.residual_std", _q(-1, "mK"), "QHDL-E006"),
    ("room_temperature.fluctuation_std", _q(1, "Pa"), "QHDL-E010"),
    ("room_temperature.correlation_time", _q(0, "s"), "QHDL-E006"),
    ("cryostat.epsilon", _q(-1.5, "K"), "QHDL-E006"),
    ("cryostat.epsilon", _q(1.5, "m"), "QHDL-E010"),
    ("cryostat", 4.0, "QHDL-E011"),
    ("air.humidity", 45, "QHDL-E006"),
    ("air.humidity", -3, "QHDL-E006"),
    ("air.humidity", "45%", "QHDL-E010"),
    ("air.humidity", _q(45, "%"), "QHDL-E010"),
    ("air.pressure", _q(-1, "Pa"), "QHDL-E006"),
    ("air.co2_ppm", "many", "QHDL-E010"),
    ("vibration.psd_model", "xx", "QHDL-E006"),
    ("vibration.enabled", "yes", "QHDL-E011"),
    ("vibration.amplitude_rms", 1.0, "QHDL-E010"),
    ("vibration.band.min", _q(5, "kHz"), "QHDL-E006"),
    ("pump_drift", {"std": 0.1}, "QHDL-E011"),
    ("pump_drift", {"std": -0.1, "correlation_time": _q(1, "s")}, "QHDL-E006"),
]


@pytest.mark.parametrize(("path", "value", "code"), BAD)
def test_bug_hw_02_bad_environment_values_are_errors(path: str, value: Any, code: str) -> None:
    with pytest.raises(QHDLValidationError) as ei:
        device_from_mapping(_doc(path, value))
    errors = [d for d in ei.value.diagnostics if d.severity == "error"]
    assert [d.code for d in errors] == [code]
    assert f"environment.{path.split('.')[0]}" in errors[0].location


def test_bug_hw_02_validate_reports_every_mistake(tmp_path: Path) -> None:
    doc = _doc("chip_temperature", _q(25, "degC"))
    doc["environment"]["air"]["humidity"] = 45
    p = tmp_path / "d.qhdl.yaml"
    p.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    codes = [d.code for d in validate_qhdl(p) if d.severity == "error"]
    assert sorted(codes) == ["QHDL-E006", "QHDL-E010"]


def test_bug_phys_16_valid_values_reach_the_model() -> None:
    doc = _doc("air", {"pressure": _q(1013.25, "Pa"), "humidity": _q(0.45, "1"), "co2_ppm": _q(420, "1")})
    doc["environment"]["pump_drift"] = {"std": _q(0.1, "1"), "correlation_time": _q(1, "us")}
    model = EnvironmentModel.from_device(device_from_mapping(copy.deepcopy(doc)).realize(seed=0))
    env = model.nominal()
    assert env.scalar("relative_humidity", -1) == 0.45
    assert env.scalar("air_pressure", -1) == 1013.25
    assert env.scalar("co2_ppm", -1) == 420
    assert model.std("pump_power_factor") == pytest.approx(0.1)

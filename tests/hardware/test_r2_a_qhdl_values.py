"""第二輪稽核 A-01…A-17：QHDL 數值、狀態層與校正的回歸測試（編號見各測試的 docstring）。
Round-2 audit A-01 ... A-17: regressions for QHDL values, state layers and calibration (IDs in the
docstrings)."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from qhdl_helpers import NOW, component, write_yaml

from qcsope.hardware import QHDLValidationError, load_device, validate_qhdl
from qcsope.hardware.yamlio import safe_load
from qcsope.integration.drivers.safety import _design_limits
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import build_component

DEV = Path(__file__).resolve().parents[2] / "devices" / "photonic"
Doc = dict[str, Any]
Write = Callable[..., Path]


@pytest.fixture
def doc() -> Doc:
    d: Doc = safe_load((DEV / "p1_single_qubit.qhdl.yaml").read_text(encoding="utf-8"))
    d["presets"] = {}
    d.pop("overlays", None)
    return d


def _errors(p: Path) -> list[tuple[str, str]]:
    found = validate_qhdl(p, now=NOW)
    return [(x.code, x.message_en + " @ " + x.location) for x in found if x.severity == "error"]


# ----------------------------------------------------------------------------------------- A-01
def _heater_range(doc: Doc, raw: Doc) -> Doc:
    component(doc, "mzi_q0")["design"]["control"]["internal_phase"]["range"] = raw
    return doc


@pytest.mark.parametrize("unit", [None, "V", "nm", "1"])
def test_r2_a_01_heater_range_needs_a_power_unit(doc: Doc, write_device: Write, unit: str | None) -> None:
    """A-01：沒有單位或單位不是功率的加熱器 range 不得變成 60 W 的安全限制。
    A-01: a heater range without a unit, or in a unit that is no power, must not become a 60 W limit."""
    raw = {"min": 0, "max": 60} | ({} if unit is None else {"unit": unit})
    ((code, text),) = _errors(write_device(_heater_range(doc, raw)))
    assert code == "QHDL-E010"
    assert "mzi_q0" in text
    assert "control.internal_phase" in text


def test_r2_a_01_valid_heater_range_is_the_safety_limit(doc: Doc, write_device: Write) -> None:
    """A-01：正確的 range 以 SI 成為安全限制 / a valid range becomes the safety limit in SI."""
    dev = load_device(write_device(_heater_range(doc, {"min": 0, "max": 0.05, "unit": "W"})))
    limit = _design_limits(dev)["mzi_q0.internal_phase.power"]
    assert (limit.lo, limit.hi) == (0.0, 0.05)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ({"min": 0, "max": math.inf, "unit": "mW"}, "QHDL-E006"),
        ({"min": -5, "max": 60, "unit": "mW"}, "QHDL-E006"),
        ({"min": 0, "max": 60, "unit": "mW", "units": "W"}, "QHDL-E013"),
    ],
)
def test_r2_a_01_other_bad_heater_ranges(doc: Doc, write_device: Write, raw: Doc, code: str) -> None:
    """A-01 的同類：無限大、負功率、拼錯的 key / siblings: infinite, negative power, misspelt key."""
    assert [c for c, _ in _errors(write_device(_heater_range(doc, raw)))] == [code]


# ----------------------------------------------------------------------------------------- A-02
def _rail_width(doc: Doc, sigma_nm: float) -> Doc:
    rail = component(doc, "rail0")
    rail["fidelity"] = "L2"
    rail["fabrication"] = {"width_deviation": {"distribution": "normal", "sigma": sigma_nm, "unit": "nm"}}
    return doc


def test_r2_a_02_deviation_adds_to_the_template_nominal(doc: Doc, write_device: Write) -> None:
    """A-02：偏差要加在 template 提供的 700 nm 上，不是 0。
    A-02: the deviation is added to the 700 nm the template supplies, not to 0."""
    assert "width" not in component(doc, "rail0")["design"]
    template = doc["templates"]["wg_sin_925"]["width"]
    assert template == {"value": 700, "unit": "nm"}
    dev = load_device(write_device(_rail_width(doc, 10.0)))
    widths = [dev.realize(s).resolve("rail0.width").value_si * 1e9 for s in range(200)]
    # 平均的標準誤差 10/√200 = 0.71 nm / standard error of the mean
    assert sum(widths) / len(widths) == pytest.approx(700.0, abs=5 * 0.71)
    # 與寫在元件自己的 design 上完全相同 / identical to writing the nominal on the component itself
    component(doc, "rail0")["design"]["width"] = {"nominal": 700, "unit": "nm"}
    own = load_device(write_device(doc, name="own.qhdl.yaml"))
    assert own.realize(3).resolve("rail0.width").value_si == dev.realize(3).resolve("rail0.width").value_si


def test_r2_a_02_a_vanishing_deviation_changes_no_physics(doc: Doc, write_device: Write) -> None:
    """A-02：σ → 0 時的矩陣與沒有偏差時相同（原本是 PHYS-E003，模態截止）。
    A-02: with σ → 0 the matrix equals the one without a deviation (it used to be PHYS-E003, cutoff)."""

    def matrix(path: Path) -> complex:
        rd = load_device(path).realize(0)
        model = build_component(rd, "rail0")
        env = EnvironmentModel.from_device(rd).nominal()
        return complex(model.derive_dynamics(model.parameters(), env, 925e-9).matrix[0, 0])

    tiny = matrix(write_device(_rail_width(doc, 1e-9), name="tiny.qhdl.yaml"))
    del component(doc, "rail0")["fabrication"]
    assert tiny == pytest.approx(matrix(write_device(doc)), rel=1e-5)


def test_r2_a_02_a_deviation_without_a_nominal_is_an_error(doc: Doc, write_device: Write) -> None:
    """A-02：design 與 template 都沒有名義值 → E011 / no nominal in design or template → E011."""
    del doc["templates"]["wg_sin_925"]["width"]
    path = write_device(_rail_width(doc, 10.0))
    assert [c for c, _ in _errors(path)] == ["QHDL-E011"]
    with pytest.raises(QHDLValidationError, match=r"rail0\.width_deviation"):
        load_device(path).realize(0)
    # 量測值不需要名義值 / a measured value needs no nominal
    component(doc, "rail0")["instance"] = {"measured_width": {"value": 702, "unit": "nm"}}
    rd = load_device(write_yaml(path, doc)).realize(0)
    assert rd.resolve("rail0.width").value_si == pytest.approx(702e-9)

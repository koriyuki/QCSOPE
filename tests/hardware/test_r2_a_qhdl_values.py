"""第二輪稽核 A-01…A-17：QHDL 數值、狀態層與校正的回歸測試（編號見各測試的 docstring）。
Round-2 audit A-01 ... A-17: regressions for QHDL values, state layers and calibration (IDs in the
docstrings)."""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from qhdl_helpers import NOW, component, write_yaml

from qcsope.hardware import QHDLValidationError, device_from_mapping, load_device, validate_qhdl
from qcsope.hardware.canonical import canonical_json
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


# ----------------------------------------------------------------------------------------- A-03
CAL_AT = "2027-03-01T09:00:00Z"


def _overlays(doc: Doc, *, chips: list[str], cal_for: list[str]) -> tuple[Doc, dict[str, Doc]]:
    """列出晶片與校正的裝置，每份校正把 det_r0 的效率設為 0.1、0.2…/ a device listing chips and
    calibrations; calibration k sets the efficiency of det_r0 to 0.1 (k + 1)."""
    files: dict[str, Doc] = {f"{c}.instance.yaml": {"layer": "instance", "instance_id": c} for c in chips}
    for k, c in enumerate(cal_for):
        value = {"value": 0.1 * (k + 1), "uncertainty": 0.01, "calibrated_at": CAL_AT, "routine": "r"}
        files[f"{k}.cal.yaml"] = {
            "layer": "calibration",
            "applies_to": {"instance_id": c},
            "entries": {"det_r0.system_efficiency": value},
        }
    doc["overlays"] = {
        "instance": [f"{c}.instance.yaml" for c in chips],
        "calibration": [f"{k}.cal.yaml" for k in range(len(cal_for))],
    }
    return doc, files


@pytest.mark.parametrize("chips", [[], ["chip_A"]])
def test_r2_a_03_calibration_of_an_unlisted_chip_is_an_error(
    doc: Doc, write_device: Write, chips: list[str]
) -> None:
    """A-03：校正的 instance_id 不在列出的實體中 → E014，而不是默默略過。
    A-03: a calibration whose instance_id matches no listed instance is E014 instead of being skipped."""
    d, files = _overlays(doc, chips=chips, cal_for=["chip_B"])
    path = write_device(d, files=files)
    assert [c for c, _ in _errors(path)] == ["QHDL-E014"]
    with pytest.raises(QHDLValidationError, match="chip_B"):
        load_device(path, now=NOW).realize(0)


def test_r2_a_03_calibrations_of_several_listed_chips_still_filter(doc: Doc, write_device: Write) -> None:
    """A-03：列出多個晶片時，各自的校正只套用到自己的晶片，不是錯誤；抽樣實體的校正也不是。
    A-03: with several listed chips each calibration applies to its own chip, without an error; neither is
    a calibration of a sampled instance one."""
    d, files = _overlays(doc, chips=["chip_A", "chip_B"], cal_for=["chip_A", "chip_B", "sampled-seed7"])
    path = write_device(d, files=files)
    assert _errors(path) == []
    dev = load_device(path, now=NOW)
    a, b = (dev.realize(0, instance=o) for o in dev.instance_overlays)
    assert a.resolve("det_r0.system_efficiency").value_si == pytest.approx(0.1)
    assert b.resolve("det_r0.system_efficiency").value_si == pytest.approx(0.2)


# ----------------------------------------------------------------------------------------- A-07
def test_r2_a_07_the_last_override_wins(doc: Doc, write_device: Write) -> None:
    """A-07：再次覆寫同一路徑時，最後一次呼叫生效，即使中間有萬用字元覆寫。
    A-07: when a path is overridden again the last call wins, even over a glob given in between."""
    dev = load_device(write_device(doc))
    for path, value in (
        ("det_r0.system_efficiency", 0.1),
        ("det_*.system_efficiency", 0.2),
        ("det_r0.system_efficiency", 0.3),
    ):
        dev = dev.with_overrides({path: value})
    rd = dev.realize(0)
    assert rd.resolve("det_r0.system_efficiency").value_si == 0.3
    assert rd.resolve("det_r1.system_efficiency").value_si == 0.2


# ----------------------------------------------------------------------------------- A-08, A-09
def _calibrated(doc: Doc, write_device: Write, entries: Doc) -> Path:
    doc["overlays"] = {"calibration": ["c.cal.yaml"]}
    return write_device(doc, files={"c.cal.yaml": {"layer": "calibration", "entries": entries}})


def _offset(**extra: Any) -> Doc:
    offset = {"value": 0.1, "unit": "rad", "uncertainty": 0.01}
    return {"mzi_q0.internal_phase": {"offset": offset, "calibrated_at": CAL_AT, "routine": "fringe"} | extra}


def test_r2_a_08_calibration_of_an_unknown_field_is_e012(doc: Doc, write_device: Write) -> None:
    """A-08：校正未知欄位是 E012（spec §6.6）；欄位屬於其他層仍是 E013。
    A-08: calibrating an unknown field is E012 (spec §6.6); a field of another layer stays E013."""
    value = {"value": 0.5, "unit": "dB/cm", "uncertainty": 0.1, "calibrated_at": CAL_AT, "routine": "r"}
    assert [c for c, _ in _errors(_calibrated(doc, write_device, {"rail0.lss": value}))] == ["QHDL-E012"]
    length = {**value, "unit": "mm"}
    assert [c for c, _ in _errors(_calibrated(doc, write_device, {"rail0.length": length}))] == ["QHDL-E013"]


def test_r2_a_09_calibration_conditions_are_kept(doc: Doc, write_device: Write) -> None:
    """A-09：校正時的 runtime 條件隨值保留，寫入 ``realized_device.json``。
    A-09: the runtime conditions of a calibration stay with the value and reach ``realized_device.json``."""
    laser = {"value": 3, "unit": "mW"}
    chip = {"value": 298.15, "unit": "K"}
    entries = _offset(chip_temperature=chip, conditions={"laser": laser, "stage": "in"})
    path = _calibrated(doc, write_device, entries)
    assert _errors(path) == []
    rd = load_device(path, now=NOW).realize(0)
    got = rd.to_json()["components"]["mzi_q0"]["internal_phase.offset"]["calibration"]
    assert got == {
        "calibrated_at": CAL_AT,
        "routine": "fringe",
        "chip_temperature": "298.15 K",
        "conditions": '{"laser": {"unit": "mW", "value": 3}, "stage": "in"}',
    }
    assert "calibration" not in rd.to_json()["components"]["det_r0"]["system_efficiency"]
    # 寫在值上而不是群組上也可以 / they may also sit on the value instead of the group
    leaf = _offset()
    leaf["mzi_q0.internal_phase"]["offset"]["chip_temperature"] = {"value": 298.15, "unit": "K"}
    rd = load_device(_calibrated(doc, write_device, leaf), now=NOW).realize(0)
    assert rd.resolve("mzi_q0.internal_phase.offset").calibration["chip_temperature"] == "298.15 K"


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        ({"chip_temperature": {"value": 3, "unit": "mm"}}, "QHDL-E010"),
        ({"chip_temperature": {"value": -3, "unit": "K"}}, "QHDL-E006"),
        ({"conditions": [1, 2]}, "QHDL-E011"),
        ({"conditions": {"laser": [1]}}, "QHDL-E011"),
        ({"conditions": {"laser": {"value": 1, "unit": "furlong"}}}, "QHDL-E010"),
    ],
)
def test_r2_a_09_bad_calibration_conditions(doc: Doc, write_device: Write, extra: Doc, code: str) -> None:
    """A-09：不合法的條件要報錯 / malformed conditions are reported."""
    assert [c for c, _ in _errors(_calibrated(doc, write_device, _offset(**extra)))] == [code]


# ----------------------------------------------------------------------------------------- A-06
_KM20 = {"value": 20, "unit": "km"}


@pytest.mark.parametrize(
    ("medium", "code"),
    [
        ({"type": "fibre", "length": _KM20}, "QHDL-E011"),
        ({"type": "waveguide", "length": _KM20}, "QHDL-E011"),  # 沒有損耗模型 / there is no loss model
        ({"type": "electrical", "length": _KM20}, "QHDL-E011"),  # 光學連線 / on an optical connection
        ({"length": _KM20}, "QHDL-E011"),
        ({"type": "fiber", "lenght": _KM20}, "QHDL-E013"),
        ({"type": "fiber", "length": _KM20, "loss": {"value": 0.2, "unit": "dB/km"}}, "QHDL-E013"),
        ({"type": "fiber", "length": {"value": math.inf, "unit": "m"}}, "QHDL-E006"),
        ({"type": "fiber", "length": {"value": -1, "unit": "m"}}, "QHDL-E006"),
        ({"type": "fiber", "length": _KM20}, None),
        ({"type": "free_space", "length": {"value": 1, "unit": "m"}}, None),
    ],
)
def test_r2_a_06_connection_medium(doc: Doc, write_device: Write, medium: Doc, code: str | None) -> None:
    """A-06：medium 拼錯時原本整段光纖的損耗默默消失（算成真空）。
    A-06: a misspelt medium silently removed the whole fibre loss (it was computed as vacuum)."""
    k = next(i for i, c in enumerate(doc["connections"]) if c["to"].startswith("det_"))
    doc["connections"][k]["medium"] = medium
    found = _errors(write_device(doc))
    assert [c for c, _ in found] == ([] if code is None else [code])
    assert all(f"connections[{k}].medium" in text for _, text in found)


# ----------------------------------------------------------------------------------- A-13 … A-16
def test_r2_a_13_yes_and_off_are_strings(doc: Doc, write_device: Write) -> None:
    """A-13：YAML 1.2 的布林只有 true/false；``pnr: yes`` 是字串，不得當成 true。
    A-13: YAML 1.2 knows only true/false; ``pnr: yes`` is a string and must not turn into true."""
    assert safe_load("[yes, No, on, OFF, y]") == ["yes", "No", "on", "OFF", "y"]
    assert safe_load("[true, True, TRUE, false, False, FALSE]") == [True] * 3 + [False] * 3
    path = write_device(doc)
    text = path.read_text(encoding="utf-8")
    assert _errors(path) == []
    path.write_text(text.replace("pnr: false", "pnr: yes"), encoding="utf-8")
    assert {code for code, _ in _errors(path)} == {"QHDL-E011"}


def test_r2_a_14_spellings_of_a_dimensionless_value_hash_alike(doc: Doc) -> None:
    """A-14：``0.9``、``{value: 0.9}`` 與 ``{value: 0.9, unit: "1"}`` 是同一個值，雜湊必須相同（AC-01.3）。
    A-14: these are one value to the parser, so they need one hash (AC-01.3)."""

    def hashed(efficiency: Any, spread: Doc) -> str:
        d = copy.deepcopy(doc)
        det = component(d, "det_r0")
        det["design"]["system_efficiency"] = efficiency
        det["fabrication"] = {"system_efficiency": spread}
        dev = device_from_mapping(d, now=NOW)
        assert dev.realize(0).resolve("det_r0.system_efficiency").value_si == pytest.approx(0.9, abs=0.05)
        return dev.design_hash()

    normal = {"distribution": "normal", "mean": 0.9, "sigma": 0.001}
    spellings = [0.9, {"value": 0.9}, {"nominal": 0.9}, {"value": 0.9, "unit": "1"}]
    assert len({hashed(s, normal) for s in spellings}) == 1
    assert hashed(0.9, normal | {"unit": "1"}) == hashed(0.9, normal)
    assert hashed({"value": 0.91}, normal) != hashed(0.9, normal)
    with_error = {
        "value": 0.9,
        "uncertainty": 0.01,
    }  # 帶不確定度時不是純數字 / no bare number with an error bar
    assert hashed(with_error, normal) == hashed(with_error | {"unit": "1"}, normal) != hashed(0.9, normal)


@pytest.mark.parametrize(("value", "unit"), [(-5, "s"), (0, "s"), (math.inf, "s")])
def test_r2_a_15_calibration_validity_must_be_positive(
    doc: Doc, write_device: Write, value: float, unit: str
) -> None:
    """A-15：非正或無限的有效期讓過期警告失去意義 / no staleness warning makes sense with such a period."""
    doc["device"]["calibration_validity"] = {"value": value, "unit": unit}
    ((code, text),) = _errors(write_device(doc))
    assert (code, "calibration_validity" in text) == ("QHDL-E006", True)


def test_r2_a_15_infinite_numbers_are_e006(doc: Doc, write_device: Write) -> None:
    """A-15：無限的重複率與不確定度 / an infinite repetition rate or uncertainty."""
    broken = copy.deepcopy(doc)
    broken["timing"]["f_rep"] = {"value": math.inf, "unit": "Hz"}
    assert [c for c, _ in _errors(write_device(broken))] == ["QHDL-E006"]
    component(doc, "rail0")["design"]["length"] = {"value": 1, "unit": "mm", "uncertainty": math.inf}
    assert [c for c, _ in _errors(write_device(doc))] == ["QHDL-E006"]


def test_r2_a_15_dataset_hash_must_be_hexadecimal(doc: Doc, write_device: Write) -> None:
    """A-15：64 個 "z" 不是資料集雜湊，不得把 twin_level 升到 V3 / 64 letters "z" are no dataset hash and must not
    lift the twin level to V3."""
    entry = {"value": 0.9, "uncertainty": 0.01, "calibrated_at": CAL_AT, "routine": "r"}

    def attested(sha: str) -> Path:
        cal = {
            "layer": "calibration",
            "attestation": {"origin": "hardware", "dataset_sha256": sha},
            "entries": {"det_r0.system_efficiency": entry},
        }
        doc["overlays"] = {"calibration": ["a.cal.yaml"]}
        return write_device(doc, files={"a.cal.yaml": cal})

    assert [c for c, _ in _errors(attested("z" * 64))] == ["QHDL-E011"]
    assert [c for c, _ in _errors(attested("0" * 64 + "\n"))] == ["QHDL-E011"]
    assert _errors(attested("0123456789abcdefABCDEF0123456789" * 2)) == []


def test_r2_a_15_validate_never_raises(doc: Doc, write_device: Write) -> None:
    """A-15：``!!binary`` 與 400 位的整數原本讓 ``validate_qhdl`` 拋出 TypeError／OverflowError。
    A-15: these made ``validate_qhdl`` raise TypeError / OverflowError."""
    path = write_device(doc)
    text = path.read_text(encoding="utf-8")
    assert "stabilization: tec" in text
    path.write_text(text.replace("stabilization: tec", "stabilization: !!binary enp6"), encoding="utf-8")
    assert [c for c, _ in _errors(path)] == ["QHDL-E011"]
    huge = 10**400
    component(doc, "rail0")["design"]["length"] = {"value": huge, "unit": "nm"}
    component(doc, "rail0")["fabrication"] = {
        "width_deviation": {"distribution": "normal", "sigma": huge, "unit": "nm"}
    }
    component(doc, "det_r0")["design"]["system_efficiency"] = huge
    component(doc, "det_r1")["fabrication"] = {
        "system_efficiency": {"distribution": "table", "values": [0.9], "probs": [huge]}
    }
    codes = [c for c, _ in _errors(write_device(doc))]
    assert set(codes) == {"QHDL-E010", "QHDL-E011"}
    assert canonical_json({"a": huge, "b": {"value": huge, "unit": "nm"}})


@pytest.mark.parametrize("value", [np.float64(0.5), np.float32(0.5), {"value": np.float32(0.5), "unit": "1"}])
def test_r2_a_16_numpy_overrides(doc: Doc, value: Any) -> None:
    """A-16：掃描參數時常見的 NumPy 純量都可以當 override，雜湊與 Python 數字相同。
    A-16: NumPy scalars, common in parameter sweeps, work as overrides and hash like Python numbers."""
    dev = device_from_mapping(doc, now=NOW)
    key = "det_r0.system_efficiency"
    new = dev.with_overrides({key: value})
    assert new.realize(0).resolve(key).value_si == 0.5
    assert new.hash() == dev.with_overrides({key: 0.5}).hash()


def test_r2_a_16_numpy_integers_and_booleans(doc: Doc) -> None:
    """A-16：整數、布林欄位與程式產生的文件 / integers, boolean fields and generated documents."""
    key = "det_r0.system_efficiency"
    dev = device_from_mapping(doc, now=NOW, overrides={key: np.int64(1), "det_r0.pnr": np.True_})
    assert dev.realize(0).resolve(key).value_si == 1.0
    assert dev.components["det_r0"].layer("design")["pnr"].flag is True
    component(doc, "det_r0")["design"]["system_efficiency"] = np.float32(0.5)
    assert device_from_mapping(doc, now=NOW).realize(0).resolve(key).value_si == 0.5
    with pytest.raises(QHDLValidationError, match="QHDL-E010"):
        dev.with_overrides({key: np.True_})

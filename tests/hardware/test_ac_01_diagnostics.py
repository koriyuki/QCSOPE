"""AC-01.2：spec §6.6 每個錯誤碼與警告碼至少一個觸發測試。

AC-01.2: every spec §6.6 error and warning code has at least one triggering test.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from qhdl_helpers import component, minimal_doc

from qcsope.hardware import QHDLValidationError, device_from_mapping

Codes = Callable[..., list[str]]

ALL_CODES = [f"QHDL-E{i:03d}" for i in range(1, 15)] + [f"QHDL-W{i:03d}" for i in range(1, 5)]


def _expect(codes: list[str], code: str) -> None:
    assert code in codes, f"expected {code}, got {codes}"


def test_ac_01_2_minimal_document_is_clean(codes_of: Codes) -> None:
    assert codes_of(minimal_doc()) == []


def test_ac_01_2_e001_unknown_type(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "det0")["type"] = "warp_drive"
    _expect(codes_of(doc), "QHDL-E001")


def test_ac_01_2_e001_unknown_template_type(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["templates"] = {"t0": {"type": "flux_capacitor"}}
    _expect(codes_of(doc), "QHDL-E001")


def test_ac_01_2_e002_duplicate_id(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["components"].append(dict(component(doc, "det0")))
    _expect(codes_of(doc), "QHDL-E002")


def test_ac_01_2_e003_missing_endpoint(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["connections"].append({"from": "wg0.out", "to": "ghost.in"})
    _expect(codes_of(doc), "QHDL-E003")


def test_ac_01_2_e003_missing_port(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["connections"] = [{"from": "wg0.out", "to": "det0.nope"}]
    _expect(codes_of(doc), "QHDL-E003")


@pytest.mark.parametrize(
    ("src", "dst"),
    [("wg0.in", "det0.in"), ("det0.out", "wg0.in")],
    ids=["in_to_in", "electrical_to_optical"],
)
def test_ac_01_2_e004_direction_or_kind(codes_of: Codes, src: str, dst: str) -> None:
    doc = minimal_doc()
    doc["connections"] = [{"from": src, "to": dst}]
    _expect(codes_of(doc), "QHDL-E004")


def test_ac_01_2_e005_two_connections_into_input(codes_of: Codes) -> None:
    doc = minimal_doc()
    wg1 = dict(component(doc, "wg0"))
    wg1["id"] = "wg1"
    doc["components"].append(wg1)
    doc["connections"].append({"from": "wg1.out", "to": "det0.in"})
    _expect(codes_of(doc), "QHDL-E005")


@pytest.mark.parametrize(
    ("cid", "field", "value"),
    [
        ("det0", "system_efficiency", 1.5),
        ("wg0", "length", {"value": -1, "unit": "mm"}),
        ("wg0", "loss", {"value": -0.1, "unit": "dB/cm"}),
    ],
    ids=["efficiency_gt_1", "negative_length", "negative_loss"],
)
def test_ac_01_2_e006_non_physical(codes_of: Codes, cid: str, field: str, value: Any) -> None:
    doc = minimal_doc()
    component(doc, cid)["design"][field] = value
    _expect(codes_of(doc), "QHDL-E006")


def test_ac_01_2_e007_unsupported_fidelity(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "det0")["fidelity"] = "L3"  # snspd 只到 L2 / snspd supports up to L2
    _expect(codes_of(doc), "QHDL-E007")


def test_ac_01_2_e008_include_cycle(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["include"] = ["a.qhdl.yaml"]
    files = {
        "a.qhdl.yaml": {"include": ["b.qhdl.yaml"]},
        "b.qhdl.yaml": {"include": ["a.qhdl.yaml"]},
    }
    _expect(codes_of(doc, files=files), "QHDL-E008")


def test_ac_01_2_e009_dangling_ref(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "wg0")["design"]["cross_section"] = {"ref": "no_such_template"}
    _expect(codes_of(doc), "QHDL-E009")


def test_ac_01_2_e009_ref_type_mismatch(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["templates"] = {"dc0": {"type": "directional_coupler", "gap": {"value": 300, "unit": "nm"}}}
    component(doc, "wg0")["design"]["cross_section"] = {"ref": "dc0"}
    _expect(codes_of(doc), "QHDL-E009")


def test_ac_01_2_e010_unit_dimension(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "wg0")["design"]["length"] = {"value": 1, "unit": "s"}
    _expect(codes_of(doc), "QHDL-E010")


def test_ac_01_2_e011_missing_required(codes_of: Codes) -> None:
    doc = minimal_doc()
    del component(doc, "det0")["design"]["system_efficiency"]
    _expect(codes_of(doc), "QHDL-E011")


def test_ac_01_2_e011_missing_top_level(codes_of: Codes) -> None:
    doc = minimal_doc()
    del doc["device"]
    _expect(codes_of(doc), "QHDL-E011")


def test_ac_01_2_e011_calibration_without_metadata(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "wg0")["calibration"] = {"loss": {"value": 0.5, "unit": "dB/cm"}}
    _expect(codes_of(doc), "QHDL-E011")


def test_ac_01_2_e012_calibration_unknown_component(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["overlays"] = {"calibration": ["c.cal.yaml"]}
    cal = {
        "layer": "calibration",
        "entries": {
            "ghost.loss": {
                "value": 0.5,
                "unit": "dB/cm",
                "uncertainty": 0.01,
                "calibrated_at": "2027-03-01T09:00:00Z",
                "routine": "cutback",
            }
        },
    }
    _expect(codes_of(doc, files={"c.cal.yaml": cal}), "QHDL-E012")


def test_ac_01_2_e013_field_in_wrong_layer(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "wg0")["design"]["measured_length"] = {"value": 10, "unit": "mm"}
    _expect(codes_of(doc), "QHDL-E013")


def test_ac_01_2_e013_unknown_top_level_key(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["warp"] = 9
    _expect(codes_of(doc), "QHDL-E013")


def test_ac_01_2_e014_design_hash_mismatch(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["overlays"] = {"instance": ["i.instance.yaml"]}
    inst = {
        "layer": "instance",
        "instance_id": "chip_x",
        "applies_to": {"design_hash": "sha256:" + "0" * 64},
        "entries": {"wg0.measured_length": {"value": 10.01, "unit": "mm"}},
    }
    _expect(codes_of(doc, files={"i.instance.yaml": inst}), "QHDL-E014")


def test_ac_01_2_w001_unconnected_optical_output(codes_of: Codes) -> None:
    doc = minimal_doc()
    doc["connections"] = []
    _expect(codes_of(doc), "QHDL-W001")


def test_ac_01_2_w002_outside_literature_range(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "det0")["design"]["system_efficiency"] = 0.2  # 典型 0.5–1 / typical 0.5–1
    codes = codes_of(doc)
    _expect(codes, "QHDL-W002")
    assert not [c for c in codes if "-E" in c]


def test_ac_01_2_w003_stale_inline_calibration(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "wg0")["calibration"] = {
        "loss": {
            "value": 0.52,
            "unit": "dB/cm",
            "uncertainty": 0.02,
            "calibrated_at": "2027-02-01T09:00:00Z",  # 比 NOW 早 28 天 / 28 days before NOW
            "routine": "cutback",
        }
    }
    _expect(codes_of(doc), "QHDL-W003")


def test_ac_01_2_w004_outside_model_validity(codes_of: Codes) -> None:
    doc = minimal_doc()
    component(doc, "wg0")["design"]["width"] = {"value": 5, "unit": "um"}  # 模型範圍 0.3–3 µm
    _expect(codes_of(doc), "QHDL-W004")


def test_ac_01_2_errors_raise_with_codes() -> None:
    doc = minimal_doc()
    component(doc, "det0")["type"] = "warp_drive"
    with pytest.raises(QHDLValidationError) as info:
        device_from_mapping(doc)
    assert "QHDL-E001" in info.value.codes
    assert info.value.code == "QHDL-E001"


def test_ac_01_2_every_code_has_a_trigger() -> None:
    """§6.6 的每個碼都在本檔某個 ``_expect`` 呼叫中出現（靜態檢查，與 xdist 分配無關）。
    Every §6.6 code appears in some ``_expect`` call in this module (static, independent of xdist)."""
    source = Path(__file__).read_text(encoding="utf-8")
    expected = set(re.findall(r'_expect\(.*"(QHDL-[EW]\d{3})"\)', source))
    assert set(ALL_CODES) - expected == set()

"""AC-01.5（presets、overrides、calibration overlay）與 AC-01.7（五層優先序、source_layer、E013/E014/W003）。

AC-01.5 (presets, overrides, calibration overlays) and AC-01.7 (five-layer precedence, source_layer,
E013/E014/W003).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from qhdl_helpers import NOW, component, minimal_doc

from qcsope.errors import QHDLError
from qcsope.hardware import (
    Overlay,
    QHDLValidationError,
    RuntimeState,
    device_from_mapping,
    load_device,
    load_overlay,
)

REPO = Path(__file__).resolve().parents[2]
P1_SMALL = REPO / "devices" / "photonic" / "p1_small.qhdl.yaml"
DB_PER_CM = 0.1 * 2.302585092994046 * 100  # 1 dB/cm → 1/m


def _cal(entries: dict[str, Any], **applies: str) -> Overlay:
    return Overlay(
        layer="calibration",
        entries=entries,
        applies_to_instance=applies.get("instance_id"),
        design_hash=applies.get("design_hash"),
        source="<test cal>",
    )


def _loss_cal(value: float, when: str = "2027-03-01T09:00:00Z") -> dict[str, Any]:
    return {
        "wg0.loss": {
            "value": value,
            "unit": "dB/cm",
            "uncertainty": 0.01,
            "calibrated_at": when,
            "routine": "cutback",
        }
    }


# ------------------------------------------------------------------ AC-01.5 presets / overrides
def test_ac_01_5_preset_ideal_sets_all_fidelity_l0() -> None:
    dev = load_device(P1_SMALL, preset="ideal", now=NOW)
    assert set(dev.fidelity_levels().values()) == {"L0"}
    assert load_device(P1_SMALL, now=NOW).fidelity_levels()["mzi_q0"] == "L2"


def test_ac_01_5_preset_projected_changes_template_and_glob() -> None:
    base = load_device(P1_SMALL, now=NOW).realize(0)
    proj = load_device(P1_SMALL, preset="projected_10x", now=NOW).realize(0)
    assert base.resolve("qd0.fiber_coupling_efficiency").value_si == pytest.approx(0.85)
    assert proj.resolve("qd0.fiber_coupling_efficiency").value_si == pytest.approx(0.98)
    assert base.resolve("mzi_q0.waveguide.loss").value_si == pytest.approx(0.5 * DB_PER_CM)
    assert proj.resolve("mzi_q0.waveguide.loss").value_si == pytest.approx(0.05 * DB_PER_CM)
    assert proj.device.hash() != base.device.hash()
    assert proj.device.design_hash() == base.device.design_hash()
    assert proj.manifest_fields()["preset"] == "projected_10x"


def test_ac_01_5_overrides_and_with_overrides() -> None:
    dev = device_from_mapping(minimal_doc(), now=NOW)
    d2 = dev.with_overrides(
        {"det*.design.system_efficiency": 0.8, "wg0.length": {"nominal": 20, "unit": "mm"}}
    )
    rd = d2.realize(0)
    assert rd.resolve("det0.system_efficiency").value_si == pytest.approx(0.8)
    assert rd.resolve("wg0.length").value_si == pytest.approx(0.02)
    assert dev.realize(0).resolve("wg0.length").value_si == pytest.approx(0.01)  # 原裝置不變 / unchanged


def test_ac_01_5_override_errors() -> None:
    with pytest.raises(QHDLValidationError) as info:
        device_from_mapping(minimal_doc(), overrides={"nothing*.design.length": 1}, now=NOW)
    assert "QHDL-E009" in info.value.codes
    with pytest.raises(QHDLValidationError) as info:
        device_from_mapping(minimal_doc(), preset="nope", now=NOW)
    assert "QHDL-E009" in info.value.codes
    with pytest.raises(QHDLValidationError) as info:
        device_from_mapping(minimal_doc(), overrides={"det0.design.system_efficiency": 2.0}, now=NOW)
    assert "QHDL-E006" in info.value.codes


def test_ac_01_5_calibration_overlay_changes_digital_twin() -> None:
    dev = load_device(P1_SMALL, now=NOW)
    rd = dev.realize(0)
    assert rd.resolve("wg_003.loss").source_layer == "calibration"
    assert rd.resolve("wg_003.loss").value_si == pytest.approx(0.52 * DB_PER_CM)
    assert rd.resolve("mzi_q0.internal_phase.offset").value_si == pytest.approx(0.12)
    assert rd.resolve("mzi_q0.internal_phase.power_per_pi").value_si == pytest.approx(29.4e-3)
    # 新的一次校正覆蓋前一次 / a newer calibration run supersedes the previous one
    newer = Overlay(
        layer="calibration",
        entries={
            "wg_003.loss": {
                "value": 0.61,
                "unit": "dB/cm",
                "uncertainty": 0.02,
                "calibrated_at": "2027-03-01T11:00:00Z",
                "routine": "cutback",
            }
        },
        design_hash=dev.design_hash(),
        applies_to_instance="chip_0042",
        source="<newer>",
    )
    rd2 = rd.with_calibration(newer, now=NOW)
    assert rd2.resolve("wg_003.loss").value_si == pytest.approx(0.61 * DB_PER_CM)
    assert rd2.resolve("wg_003.loss").uncertainty_si == pytest.approx(0.02 * DB_PER_CM)
    assert rd2.hash() != rd.hash()
    assert rd2.calibration_sources[-1] == "<newer>"
    assert rd.resolve("wg_003.loss").value_si == pytest.approx(0.52 * DB_PER_CM)  # 不可變 / immutable


# ------------------------------------------------------------------ AC-01.7 precedence
def test_ac_01_7_precedence_chain() -> None:
    doc = minimal_doc()
    dev = device_from_mapping(doc, now=NOW)
    r = dev.realize(0)
    assert r.resolve("wg0.loss").source_layer == "design"
    assert r.resolve("wg0.loss").value_si == pytest.approx(0.5 * DB_PER_CM)

    component(doc, "wg0")["fabrication"] = {
        "loss": {"distribution": "lognormal", "median": 0.5, "sigma_log": 0.2, "unit": "dB/cm"}
    }
    dev = device_from_mapping(doc, now=NOW)
    assert dev.realize(0).resolve("wg0.loss").source_layer == "fabrication_sampled"

    inst = Overlay(
        layer="instance",
        instance_id="chip_1",
        source="<inst>",
        entries={"wg0.measured_loss": {"value": 0.55, "unit": "dB/cm", "uncertainty": 0.03}},
    )
    r = dev.realize(0, instance=inst)
    assert r.resolve("wg0.loss").source_layer == "instance_measured"
    assert r.resolve("wg0.loss").value_si == pytest.approx(0.55 * DB_PER_CM)

    r = r.with_calibration(_cal(_loss_cal(0.57)), now=NOW)
    assert r.resolve("wg0.loss").source_layer == "calibration"
    assert r.resolve("wg0.loss").value_si == pytest.approx(0.57 * DB_PER_CM)

    rt = RuntimeState()
    rt.set("wg0.loss", 99.0, t_s=1.0)
    assert r.resolve("wg0.loss", rt).source_layer == "runtime"
    assert r.resolve("wg0.loss", rt).value_si == 99.0
    assert r.resolve("wg0.loss").source_layer == "calibration"  # 沒有 runtime 時 / without runtime


def test_ac_01_7_runtime_state_api() -> None:
    dev = load_device(P1_SMALL, now=NOW)
    rt = dev.runtime_state()
    assert rt.get("mzi_q0.internal_phase.power") == 0.0
    assert rt.get("wg_003.temperature") == pytest.approx(298.15)
    rt.set("mzi_q0.internal_phase.power", 0.0147, t_s=2.5e-6)
    assert rt.time_of("mzi_q0.internal_phase.power") == 2.5e-6
    assert dev.realize(0).resolve("mzi_q0.internal_phase.power", rt).value_si == pytest.approx(0.0147)
    snap = rt.snapshot()
    assert list(snap) == sorted(snap)
    with pytest.raises(ValueError, match="finite"):
        rt.set("x.y", float("nan"), 0.0)
    with pytest.raises(KeyError):
        rt.get("nope.nope")


def test_ac_01_7_unknown_parameter() -> None:
    rd = device_from_mapping(minimal_doc(), now=NOW).realize(0)
    for path in ("ghost.loss", "wg0.no_such_param", "wg0"):
        with pytest.raises(QHDLError) as info:
            rd.resolve(path)
        assert info.value.code == "QHDL-E012"


def test_ac_01_7_e013_wrong_layer_overlay() -> None:
    rd = device_from_mapping(minimal_doc(), now=NOW).realize(0)
    inst = Overlay(layer="instance", instance_id="c", entries={}, source="<i>")
    with pytest.raises(QHDLValidationError) as info:
        rd.with_calibration(inst, now=NOW)
    assert "QHDL-E013" in info.value.codes
    # instance 欄位寫進 calibration overlay / an instance field inside a calibration overlay
    bad = _cal(
        {
            "wg0.measured_length": {
                "value": 10,
                "unit": "mm",
                "uncertainty": 0.01,
                "calibrated_at": "2027-03-01T09:00:00Z",
                "routine": "x",
            }
        }
    )
    with pytest.raises(QHDLValidationError) as info:
        rd.with_calibration(bad, now=NOW)
    assert "QHDL-E013" in info.value.codes


def test_ac_01_7_e014_mismatches() -> None:
    dev = device_from_mapping(minimal_doc(), now=NOW)
    rd = dev.realize(0)
    with pytest.raises(QHDLValidationError) as info:
        rd.with_calibration(_cal(_loss_cal(0.5), design_hash="sha256:" + "f" * 64), now=NOW)
    assert "QHDL-E014" in info.value.codes
    with pytest.raises(QHDLValidationError) as info:
        rd.with_calibration(_cal(_loss_cal(0.5), instance_id="chip_9999"), now=NOW)
    assert "QHDL-E014" in info.value.codes
    ok = rd.with_calibration(_cal(_loss_cal(0.5), design_hash=dev.design_hash()), now=NOW)
    assert ok.twin_level == "V2"  # 檔案 overlay 沒有實測證明 / files carry no attestation
    bad_inst = Overlay(
        layer="instance", instance_id="c", entries={}, design_hash="sha256:" + "1" * 64, source="<i>"
    )
    with pytest.raises(QHDLValidationError) as info:
        dev.realize(0, instance=bad_inst)
    assert "QHDL-E014" in info.value.codes


def test_ac_01_7_e012_unknown_component_in_overlay() -> None:
    rd = device_from_mapping(minimal_doc(), now=NOW).realize(0)
    entries = _loss_cal(0.5)
    entries["ghost.loss"] = entries.pop("wg0.loss")
    with pytest.raises(QHDLValidationError) as info:
        rd.with_calibration(_cal(entries), now=NOW)
    assert "QHDL-E012" in info.value.codes


def test_ac_01_7_w003_stale_calibration() -> None:
    rd = device_from_mapping(minimal_doc(), now=NOW).realize(0)
    fresh = rd.with_calibration(_cal(_loss_cal(0.5)), now=NOW)
    assert "QHDL-W003" not in [d.code for d in fresh.diagnostics]
    stale = rd.with_calibration(_cal(_loss_cal(0.5)), now=NOW + dt.timedelta(days=3))
    assert "QHDL-W003" in [d.code for d in stale.diagnostics]
    assert stale.resolve("wg0.loss").source_layer == "calibration"  # 警告但仍使用 / warned, still used


def test_ac_01_7_w003_respects_calibration_validity() -> None:
    doc = minimal_doc()
    doc["device"]["calibration_validity"] = {"value": 7 * 86400, "unit": "s"}  # 7 天 / 7 days
    rd = device_from_mapping(doc, now=NOW).realize(0)
    later = rd.with_calibration(_cal(_loss_cal(0.5)), now=NOW + dt.timedelta(days=3))
    assert "QHDL-W003" not in [d.code for d in later.diagnostics]


def test_ac_01_7_calibration_requires_metadata() -> None:
    rd = device_from_mapping(minimal_doc(), now=NOW).realize(0)
    with pytest.raises(QHDLValidationError) as info:
        rd.with_calibration(_cal({"wg0.loss": {"value": 0.5, "unit": "dB/cm"}}), now=NOW)
    assert "QHDL-E011" in info.value.codes


def test_ac_01_7_overlay_file_example_round_trip() -> None:
    cal = load_overlay(REPO / "devices/photonic/cal/chip_0042_2027-03-01.cal.yaml")
    assert cal.layer == "calibration"
    assert cal.applies_to_instance == "chip_0042"
    with pytest.raises(QHDLValidationError):
        load_overlay(REPO / "devices/photonic/p1_small.qhdl.yaml")  # 不是 overlay / not an overlay

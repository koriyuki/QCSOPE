"""SPEC-ENV-011（DEF-PHYS-010.2）：``twin_level`` 不得虛報 V3 或 ``"real"``（spec §4.5）。

SPEC-ENV-011 (DEF-PHYS-010.2, spec §4.5): ``twin_level`` must not over-claim V3 or report ``"real"``.

* overlay 檔沒有實測證明，最多 V2 / overlay files carry no attestation of measurement, so at most V2;
* 只有真實硬體上的 calibration（``origin == "hardware"``）升到 V3；MockLab 的永遠是 V3-mock；
  only calibrations on real hardware reach V3, MockLab's are always V3-mock;
* RealBackend 在實驗室沒有回報 twin_level 時記錄模型的等級，不是 ``"real"`` / RealBackend records the
  model's level when the lab does not report one.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from qhdl_helpers import NOW, minimal_doc

from qcsope.backends import MockLab, RealBackend
from qcsope.backends.lab import SimulatedLab
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Overlay, device_from_mapping, load_device

REPO = Path(__file__).resolve().parents[2]
P1 = REPO / "devices/photonic/p1_single_qubit.qhdl.yaml"


def _cal(origin: str) -> Overlay:
    entries: dict[str, Any] = {
        "wg0.loss": {
            "value": 0.5,
            "unit": "dB/cm",
            "uncertainty": 0.01,
            "calibrated_at": "2027-03-01T09:00:00Z",
            "routine": "cutback",
        }
    }
    return Overlay(layer="calibration", entries=entries, source="<test cal>", origin=origin)


@pytest.mark.parametrize(
    ("origin", "level"),
    [("file", "V2"), ("simulation", "V2"), ("hardware", "V3"), ("mocklab", "V3-mock")],
)
def test_spec_env_011_calibration_origin_sets_the_level(origin: str, level: str) -> None:
    rd = device_from_mapping(minimal_doc(), now=NOW).realize(0)
    assert rd.twin_level == "V1"
    assert rd.with_calibration(_cal(origin), now=NOW).twin_level == level


def test_spec_env_011_levels_never_drop_and_mock_stays_mock() -> None:
    rd = device_from_mapping(minimal_doc(), now=NOW).realize(0)
    hw = rd.with_calibration(_cal("hardware"), now=NOW)
    assert hw.with_calibration(_cal("file"), now=NOW).twin_level == "V3"
    mock = rd.as_mock()
    assert mock.with_calibration(_cal("hardware"), now=NOW).twin_level == "V3-mock"


@pytest.mark.platform_p1
def test_spec_env_011_overlay_files_are_at_most_v2() -> None:
    rd = load_device(REPO / "devices/photonic/p1_small.qhdl.yaml", preset="literature_2026").realize(0)
    assert rd.calibration_sources  # 範例 calibration overlay 已套用 / the example overlay is applied
    assert rd.twin_level == "V2"


def _ry() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name="ry")
    qc.ry(0.7, 0)
    qc.measure(0, 0)
    return qc


@pytest.mark.platform_p1
def test_spec_env_011_simulated_lab_never_claims_v3_or_real() -> None:
    device = load_device(P1, preset="literature_2026")
    lab = SimulatedLab(device.realize(3), seed=3)
    rb = RealBackend(device, lab.drivers)
    # 這個裝置沒有 heralded 光源，detector_efficiency 量不到東西 / this device has no heralded source, so
    # detector_efficiency measures nothing here
    assert rb.calibrate(["mzi_fringe"], shots=2000).results
    assert rb.calibration[-1].origin == "simulation"
    assert rb.model.twin_level in ("V1", "V2")
    assert rb.twin().realized.twin_level == rb.model.twin_level


@pytest.mark.platform_p1
def test_spec_env_011_unreported_level_is_the_models_not_real() -> None:
    device = load_device(P1, preset="literature_2026")
    lab = SimulatedLab(device.realize(3), seed=3, identity={"lab": "BenchDriver", "source": "simulation"})
    rb = RealBackend(device, lab.drivers)
    assert "twin_level" not in rb.identity
    res = rb.run(_ry(), 200).result()
    assert res.manifest["twin_level"] == rb.model.twin_level
    assert rb.capabilities.tiers == (rb.model.twin_level,)


@pytest.mark.platform_p1
def test_spec_env_011_mocklab_calibration_makes_a_v3_mock_twin() -> None:
    device = load_device(P1, preset="literature_2026")
    lab = MockLab(device, seed=4)
    rb = RealBackend(device, lab.drivers)
    # 這個裝置沒有 heralded 光源，detector_efficiency 量不到東西 / this device has no heralded source, so
    # detector_efficiency measures nothing here
    assert rb.calibrate(["mzi_fringe"], shots=2000).results
    assert rb.calibration[-1].origin == "mocklab"
    assert rb.twin().realized.twin_level == "V3-mock"
    assert rb.run(_ry(), 200).result().manifest["twin_level"] == "V3-mock"

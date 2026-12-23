"""AC-18.4、18.5：由量測資料建立數位分身、偵測缺少的物理（spec §12.6.5）。

AC-18.4, 18.5: a digital twin from measurement data, and the detection of missing physics (spec §12.6.5).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from pack_helpers import use_packs, write_pack

from qcsope.backends.mocklab import MockLab, reveal
from qcsope.calibration import run_calibration
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import Device, load_device
from qcsope.integration.dataset import MeasurementDataset, Metrology, Recorder
from qcsope.integration.drivers import open_lab
from qcsope.integration.twin import MISSING_EN, MISSING_ZH, TwinBuilder, write_twin

BENCH = device_path("p1_lab_bench")
PLAIN = device_path("p1_calibration_bench")
XTALK_AB = "thermal_crosstalk:mzi_a.internal_phase->mzi_b.internal_phase"
FAST: dict[str, dict[str, Any]] = {"mzi_fringe": {"points": 21}, "thermal_crosstalk": {"points": 9}}
ROUTINES = ["mzi_fringe", "thermal_crosstalk"]


@pytest.fixture(scope="module")
def device() -> Device:
    return load_device(BENCH, preset="literature_2026")


@pytest.fixture(scope="module")
def measured(device: Device, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Any]:
    """經協定模擬器量測並存檔；回傳資料夾與即時校正結果 / measured over the protocol simulators and saved;
    returns the folder and the live calibration."""
    folder = tmp_path_factory.mktemp("data") / "run1"
    with open_lab(device) as lab:  # sim://mocklab?seed=4
        rec = Recorder(lab.drivers)
        live = run_calibration(
            lab.drivers, device.realize(0).known(), ROUTINES, options=FAST, session_factory=rec.session
        )
        rec.dataset(device, lab.source, "chip_0042").save(folder)
    return folder, live


def _edit_manifest(src: Path, dst: Path, **change: Any) -> Path:
    for f in src.rglob("*"):
        if f.is_file():
            (dst / f.relative_to(src)).parent.mkdir(parents=True, exist_ok=True)
            (dst / f.relative_to(src)).write_bytes(f.read_bytes())
    doc = {**json.loads((src / "manifest.json").read_text(encoding="utf-8")), **change}
    (dst / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    return dst


# ---------------------------------------------------------------------------------- AC-18.4
def test_ac_18_4_twin_recovers_the_hidden_chip(device: Device, measured: tuple[Path, Any]) -> None:
    folder, live = measured
    data = MeasurementDataset.load(folder)
    instance, calibration, report = TwinBuilder().fit(device.realize(0).known(), data, ROUTINES)
    truth = reveal(MockLab(device, seed=4))
    for shifter in ("mzi_a.internal_phase", "mzi_b.internal_phase"):
        est = report.parameters[f"{shifter}.power_per_pi"]
        assert 0 < est.sigma < 1e-3 * 0.06
        assert abs(est.value - truth.hidden[f"{shifter}.power_per_pi"]) < 3 * est.sigma
    for link in ("mzi_a.internal_phase->mzi_b.internal_phase", "mzi_b.internal_phase->mzi_a.internal_phase"):
        est = report.parameters[f"thermal.{link}.r_th"]
        assert abs(est.value - truth.hidden[f"thermal:{link}"]) < 3 * est.sigma
    # 離線分析與在儀器上校正的結果位元相同 / the offline analysis equals the live calibration bit for bit
    assert {k: p.value for k, p in live.entries().items()} == {
        k: v["value"] for k, v in calibration.entries.items()
    }
    # 每個值都有不確定度，時間是量測時間 / every value has an uncertainty and the time of the measurement
    for raw in calibration.entries.values():
        assert raw["uncertainty"] > 0
        assert raw["calibrated_at"] == data.recorded_at
    assert (instance.layer, calibration.layer, instance.instance_id) == (
        "instance",
        "calibration",
        "chip_0042",
    )
    assert report.model_is_adequate, report.text()
    assert report.twin_level == "V3-mock"  # MockLab 永遠不是 V3 / MockLab never counts as V3
    # design 沒有被改變 / the design is untouched
    assert calibration.design_hash == device.design_hash()


def test_ac_18_4_twin_in_a_data_pack(
    device: Device, measured: tuple[Path, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """twin fit 的輸出放進資料包後，載入裝置就使用量測值；真實硬體的資料才是 V3 / the output of twin fit in a
    data pack is used on load; only hardware data give V3."""
    plain = load_device(PLAIN, preset="literature_2026")
    for source, level in (("mocklab", "V3-mock"), ("hardware", "V3"), ("simulation", "V2")):
        folder = _edit_manifest(
            measured[0], tmp_path / f"d_{source}", source=source, device_id=plain.id, design_hash=None
        )
        name = f"pack_{source}"
        use_packs(tmp_path, monkeypatch)
        argv = ["twin", "fit", "--device", str(PLAIN), "--preset", "literature_2026", "--data", str(folder)]
        argv += ["--out", str(tmp_path / name / "twins/chip"), "--routines", "mzi_fringe,thermal_crosstalk"]
        assert main(argv) == 0
        write_pack(tmp_path, name, entry={"twin": "twins/chip"})
        monkeypatch.setenv("QCSOPE_DATAPACK", name)
        rd = load_device(PLAIN, preset="literature_2026").realize(0)
        assert rd.twin_level == level
        hit = rd.resolve("mzi_a.internal_phase.power_per_pi")
        assert hit.source_layer == "calibration"
        want = measured[1].entries()["mzi_a.internal_phase.power_per_pi"]
        assert hit.value_si == pytest.approx(want.value, rel=1e-3)
        doc = yaml.safe_load((tmp_path / name / "twins/chip/calibration.yaml").read_text(encoding="utf-8"))
        assert doc["attestation"]["origin"] == source
        assert doc["attestation"]["dataset_sha256"] == MeasurementDataset.load(folder).sha256


def test_ac_18_4_metrology_goes_to_the_instance_layer(
    device: Device, measured: tuple[Path, Any], tmp_path: Path
) -> None:
    folder = _edit_manifest(measured[0], tmp_path / "d", metrology="metrology.csv")
    (folder / "metrology.csv").write_text(
        "parameter,value,uncertainty,unit,method\ndc_h.measured_gap,302.1,0.8,nm,SEM\n", encoding="utf-8-sig"
    )
    data = MeasurementDataset.load(folder)
    assert data.metrology == (Metrology("dc_h.measured_gap", 302.1, 0.8, "nm", "SEM"),)
    fit = TwinBuilder().fit(device.realize(0).known(), data, ["mzi_fringe"])
    out = write_twin(tmp_path / "twin", *fit)
    from qcsope.hardware.overlays import load_overlay

    inst, cal = load_overlay(out / "instance.yaml"), load_overlay(out / "calibration.yaml")
    assert cal.applies_to_instance == inst.instance_id == "chip_0042"
    rd = device.realize(0, instance=inst).with_calibration(cal)
    assert rd.resolve("dc_h.gap").value_si == pytest.approx(302.1e-9)
    assert rd.resolve("dc_h.gap").source_layer.startswith("instance")
    assert fit[2].parameters["dc_h.measured_gap"].routine == "SEM"


def test_ac_18_4_bayesian_combines_with_what_was_known(device: Device, measured: tuple[Path, Any]) -> None:
    data = MeasurementDataset.load(measured[0])
    path = "mzi_a.internal_phase.power_per_pi"
    model = device.realize(0).known()
    _, first, ls = TwinBuilder().fit(model, data, ["mzi_fringe"])
    known = model.with_calibration(first)
    _, _, flat = TwinBuilder().fit(model, data, ["mzi_fringe"], "bayesian")
    assert flat.parameters[path].value == ls.parameters[path].value  # 沒有先驗 / no prior
    _, _, post = TwinBuilder().fit(known, data, ["mzi_fringe"], "bayesian")
    a, b = ls.parameters[path], post.parameters[path]
    assert b.prior == pytest.approx((a.value, a.sigma))
    assert b.sigma == pytest.approx(a.sigma / math.sqrt(2), rel=0.05)
    with pytest.raises(ValueError, match="unknown method"):
        TwinBuilder().fit(model, data, ["mzi_fringe"], "magic")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------- AC-18.5
def test_ac_18_5_removed_effect_is_reported_as_missing_physics(
    measured: tuple[Path, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """模型拿掉熱串擾：參數不變，差異超過門檻，報告明說 / without thermal crosstalk in the model the parameters
    stay put, the discrepancy exceeds the threshold and the report says so."""
    text = PLAIN.read_text(encoding="utf-8")
    less, n = re.subn(r"\nthermal:\n(?:  .*\n)+", "\n", text)
    assert n == 1
    (tmp_path / PLAIN.name).write_text(less, encoding="utf-8")
    (tmp_path / BENCH.name).write_text(BENCH.read_text(encoding="utf-8"), encoding="utf-8")
    argv = ["twin", "fit", "--device", str(tmp_path / BENCH.name), "--preset", "literature_2026"]
    argv += ["--data", str(measured[0]), "--out", str(tmp_path / "twin")]
    assert main(argv) == 1
    out = capsys.readouterr().out
    assert MISSING_ZH in out
    assert MISSING_EN in out
    doc = json.loads((tmp_path / "twin/report.json").read_text(encoding="utf-8"))
    assert XTALK_AB in doc["missing_physics"]
    assert doc["model_discrepancy"][XTALK_AB] > 5 * doc["discrepancy_threshold"]
    assert "mzi_fringe:mzi_a" not in doc["missing_physics"]
    want = measured[1].entries()["mzi_a.internal_phase.power_per_pi"].value
    got = doc["parameters"]["mzi_a.internal_phase.power_per_pi"]["value"]
    assert got == pytest.approx(want, rel=1e-6)  # 差異沒有被塞進參數 / not forced into a parameter


# ---------------------------------------------------------------------------------- datasets
def test_dataset_round_trip_and_line_endings(measured: tuple[Path, Any], tmp_path: Path) -> None:
    data = MeasurementDataset.load(measured[0])
    again = data.save(tmp_path / "copy")
    assert again == data
    for f in (tmp_path / "copy").rglob("*.*"):
        if f.is_file():
            f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))
    assert MeasurementDataset.load(tmp_path / "copy") == data
    with pytest.raises(HardwareError, match="not overwritten"):
        data.save(tmp_path / "copy")


def _broken(tmp_path: Path, scan: str = "shots,mzi_a.internal_phase.power,n:10,n:01\n100,0.01,60,30\n",
            **change: Any) -> Path:  # fmt: skip
    doc: dict[str, Any] = {
        "dataset_schema": "1.0",
        "source": "hardware",
        "device_id": "qcsope_p1_lab_bench",
        "instance_id": "c1",
        "recorded_at": "2027-03-01T09:00:00Z",
        "scans": [
            {
                "file": "a.csv",
                "routine": "mzi_fringe",
                "target": "mzi_a",
                "sources": ["qd_a"],
                "detectors": ["det_a0", "det_a1"],
            }
        ],
        **change,
    }
    (tmp_path / "a.csv").write_text(scan, encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    return tmp_path


def test_hand_written_dataset(tmp_path: Path) -> None:
    """省略 n:00 時由 shots 補足 / n:00 is the remainder when omitted."""
    p = MeasurementDataset.load(_broken(tmp_path)).scans[0].points[0]
    assert (p.cell((False, False)), p.cell((True, False)), p.cell((True, True))) == (10, 60, 0)


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"scan": "shots,mzi_a.internal_phase.power,n:10,n:01\n100,0.01,80,30\n"}, "add up"),
        ({"scan": "shots,mzi_a.internal_phase.power,n:1,n:01\n100,0.01,80,3\n"}, "does not fit"),
        ({"scan": "shots,mzi_a.internal_phase.power,n:10,n:01\n100,nan,80,3\n"}, "control"),
        ({"scan": "shots,mzi_a.internal_phase.power,n:10,n:01\n100,0.1,8.5,3\n"}, "8.5"),
        ({"scan": "shots,mzi_a.internal_phase.power,n:10,n:01\n100,0.1\n"}, "unequal length"),
        ({"source": "guess"}, "source must be"),
        ({"dataset_schema": "9"}, "dataset_schema"),
        ({"recorded_at": "yesterday"}, "recorded_at|isoformat"),
        ({"scans": []}, "no scan"),
        ({"device_id": None, "scans": [{"file": "../x.csv"}]}, "inside the folder"),
    ],
)
def test_malformed_datasets_are_hw_e008(kw: dict[str, Any], message: str, tmp_path: Path) -> None:
    with pytest.raises(HardwareError, match=message) as err:
        MeasurementDataset.load(_broken(tmp_path, **kw))
    assert err.value.code == "HW-E008"


def test_data_of_another_device_or_layout_are_refused(device: Device, tmp_path: Path) -> None:
    model = device.realize(0).known()
    other = MeasurementDataset.load(_broken(tmp_path, device_id="someone_else"))
    with pytest.raises(HardwareError, match="belong to device"):
        TwinBuilder().fit(model, other)
    lacking = MeasurementDataset.load(_broken(tmp_path))
    with pytest.raises(HardwareError, match="lacks the control columns"):
        TwinBuilder().fit(model, lacking)


# ---------------------------------------------------------------------------------- CLI
def test_calibrate_with_the_packs_instruments(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["calibrate", "--device", str(device_path("p1_single_qubit")), "--routines", "mzi_fringe"]
    argv += ["--shots", "2000"]
    assert main([*argv, "--dry-run", "--out", str(tmp_path / "runs/dry")]) == 0
    assert "mzi_q0.internal_phase.power" in capsys.readouterr().out
    assert not (tmp_path / "runs").exists()
    data = tmp_path / "data"
    assert main([*argv, "--save-data", str(data), "--out", str(tmp_path / "runs/cal")]) == 0
    doc = json.loads((tmp_path / "runs/cal/calibration.json").read_text(encoding="utf-8"))
    man = json.loads((tmp_path / "runs/cal/manifest.json").read_text(encoding="utf-8"))
    assert (doc["twin_level"], man["twin_level"], man["source"]) == ("V3-mock", "V3-mock", "mocklab")
    assert MeasurementDataset.load(data).scans[0].routine == "mzi_fringe"
    assert main([*argv, "--mocklab", "--dry-run"]) == 2
    assert main(["lab", "check", "--device", str(device_path("p1_single_qubit"))]) == 0
    assert main(["lab", "drivers"]) == 0

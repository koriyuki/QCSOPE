"""所有命令共用同一個預設 preset；資料集記住量測時的 preset（bug.md UI-04）。

Every command shares one default preset, and a dataset remembers the preset it was taken with (bug.md UI-04).
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any

import pytest

import qcsope.cli
import qcsope.cli_hardware
from qcsope.backends.real import RealBackend
from qcsope.backends.virtual import VirtualBackend
from qcsope.cli import main
from qcsope.cli_hardware import open_device
from qcsope.experiment.presets import device_path
from qcsope.hardware import DEFAULT_PRESET, QHDLValidationError, load_device
from qcsope.integration.dataset import MeasurementDataset
from qcsope.integration.twin import TwinBuilder

BENCH = str(device_path("p1_lab_bench"))


@pytest.mark.parametrize(
    "argv",
    [
        ["compile", "c.py", "--out", "p.json"],
        ["run", "c.py", "--shots", "10", "--out", "runs/r"],
        ["qec", "--out", "runs/q"],
        ["calibrate", "--out", "runs/c"],
        ["bom"],
        ["suggest"],
        ["assemble"],
        ["lab", "check"],
        ["loop", "status"],
        ["layout", "check", "--gds", "a.gds"],
    ],
    ids=lambda a: a[0],
)
def test_bug_ui_04_every_command_asks_for_the_shared_default(
    argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str | None] = []

    def opened(path: Any, preset: str | None) -> Any:
        asked.append(preset)
        raise ValueError("stop here")

    monkeypatch.setattr(qcsope.cli, "open_device", opened)
    monkeypatch.setattr(qcsope.cli_hardware, "open_device", opened)
    monkeypatch.chdir(tmp_path)
    Path("c.py").write_text(
        "from qcsope import QuantumCircuit\ncircuit = QuantumCircuit(1, 1)\ncircuit.measure(0, 0)\n",
        encoding="utf-8",
    )
    assert main([*argv, "--device", BENCH]) != 0
    assert main([*argv, "--device", BENCH, "--preset", "ideal"]) != 0
    assert asked == [None, "ideal"]


def test_bug_ui_04_the_default_is_the_one_of_the_backends() -> None:
    for backend in (VirtualBackend, RealBackend):
        assert inspect.signature(backend).parameters["preset"].default == DEFAULT_PRESET
    assert open_device(BENCH, None).preset == DEFAULT_PRESET
    assert open_device(BENCH, "none").preset is None


def test_bug_ui_04_a_file_without_the_default_preset_is_used_as_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = device_path("p1_single_qubit").read_text(encoding="utf-8")
    assert "\n  literature_2026:" in text
    own = tmp_path / "chip.qhdl.yaml"
    own.write_text(text.replace("\n  literature_2026:", "\n  as_measured:"), encoding="utf-8")
    assert open_device(own, None).preset is None
    assert "literature_2026" in capsys.readouterr().err
    with pytest.raises(
        QHDLValidationError, match="QHDL-E009"
    ):  # 明確指定時仍是錯誤 / an explicit one must exist
        open_device(own, "literature_2026")


def test_bug_ui_04_twin_fit_starts_from_the_model_of_the_calibration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    few = ["--routines", "mzi_fringe,thermal_crosstalk"]
    assert main(["calibrate", "--device", BENCH, "--save-data", "d", "--out", "runs/c", *few]) == 0
    data = MeasurementDataset.load("d")
    assert data.preset == DEFAULT_PRESET
    assert main(["twin", "fit", "--device", BENCH, "--data", "d", "--out", "tw", *few]) == 0
    report = json.loads(next(Path("tw").glob("*.json")).read_text(encoding="utf-8"))
    assert not report["missing_physics"]
    assert not any("preset" in w for w in report["warnings"])
    # 別的 preset：照做，但在報告中警告 / another preset is accepted, with a warning in the report
    dev = load_device(BENCH)
    _, _, other = TwinBuilder().fit(dev.realize(0).known(), data, ["mzi_fringe", "thermal_crosstalk"])
    assert any("preset 'literature_2026'" in w and "'none'" in w for w in other.warnings)
    # 錄製時用的 preset 是預設 / the recorded preset is the default for later commands
    manifest = Path("d/manifest.json")
    manifest.write_text(manifest.read_text("utf-8").replace('"literature_2026"', '"none"'), encoding="utf-8")
    capsys.readouterr()
    assert main(["twin", "fit", "--device", BENCH, "--data", "d", "--out", "tw2", *few]) == 1


def test_bug_ui_04_older_datasets_say_nothing_about_the_preset(tmp_path: Path) -> None:
    doc = {
        "dataset_schema": "1.0",
        "source": "simulation",
        "device_id": "d",
        "instance_id": "chip",
        "recorded_at": "2026-12-01T00:00:00Z",
        "metrology": "metrology.csv",
    }
    (tmp_path / "manifest.json").write_text(json.dumps(doc), encoding="utf-8")
    (tmp_path / "metrology.csv").write_text(
        "parameter,value,uncertainty,unit,method\ndc_a.measured_gap,302.1,0.8,nm,SEM\n", encoding="utf-8"
    )
    data = MeasurementDataset.load(tmp_path)
    assert data.preset is None
    assert "preset" not in json.loads(data.files()["manifest.json"])

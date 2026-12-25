"""R2-H-06：沒有量到任何東西的校正不升高 twin_level，也不算成功。

R2-H-06: a calibration that measured nothing neither raises the twin level nor counts as a success.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from qcsope.backends.mocklab import MockLab
from qcsope.backends.real import RealBackend
from qcsope.calibration import CalibrationError, CalibrationSet, overlay_from_entries, run_calibration
from qcsope.calibration.routines import Parameter
from qcsope.cli import main
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.hardware.overlays import Overlay
from qcsope.integration.closed_loop import ClosedLoopCalibrator

DEV = Path(__file__).resolve().parents[2] / "devices/photonic"
BENCH = DEV / "p1_lab_bench.qhdl.yaml"
P2 = DEV / "p2_fbqc_small.qhdl.yaml"


def test_r2_h_06_an_empty_overlay_keeps_the_twin_level() -> None:
    rd = load_device(BENCH).realize(0).known()
    empty = CalibrationSet().to_overlay(rd)
    for origin in ("hardware", "mocklab", "simulation", "file"):
        assert rd.with_calibration(replace(empty, origin=origin)).twin_level == rd.twin_level == "V1"
    one = overlay_from_entries(rd, {"det_a0.system_efficiency": Parameter(0.9, 0.01)}, (), "x")
    levels = {
        o: rd.with_calibration(replace(one, origin=o)).twin_level for o in ("hardware", "mocklab", "file")
    }
    assert levels == {"hardware": "V3", "mocklab": "V3-mock", "file": "V2"}


def test_r2_h_06_an_instance_measured_on_hardware_is_v3() -> None:
    """只有元件量測（metrology）而沒有校正的分身：等級由實體的來源決定 / a twin with metrology only gets its
    level from where the instance was measured (spec §4.5)."""
    dev = load_device(BENCH)
    gap = {"dc_h.measured_gap": {"value": 302.1, "unit": "nm"}}
    inst = Overlay("instance", gap, instance_id="chip")
    levels = {
        o: dev.realize(0, instance=replace(inst, origin=o)).twin_level
        for o in ("hardware", "mocklab", "file")
    }
    assert levels == {"hardware": "V3", "mocklab": "V3-mock", "file": "V2"}


def test_r2_h_06_an_empty_list_of_routines_is_refused() -> None:
    dev = load_device(BENCH, preset="literature_2026")
    lab = MockLab(dev, seed=1)
    with pytest.raises(CalibrationError, match="no calibration routine was given") as err:
        run_calibration(lab.drivers, dev.realize(0).known(), [])
    assert err.value.code == "CAL-E002"
    backend = RealBackend(dev, lab.drivers)
    circ = QuantumCircuit(1, 1, name="c").measure(0, 0)
    for bad in ((), ("mzi_fringes",)):  # 在請人確認之前就拒絕 / refused before anyone is asked
        with pytest.raises(CalibrationError):
            ClosedLoopCalibrator(backend, backend.twin(), bad, [circ])


def test_r2_h_06_a_routine_that_does_not_apply_leaves_no_overlay() -> None:
    dev = load_device(DEV / "p1_single_qubit.qhdl.yaml", preset="literature_2026")
    b = RealBackend(dev, MockLab(dev, seed=4))
    level = b.model.twin_level
    # 沒有 heralded 光源 / there is no heralded source
    assert b.calibrate(["detector_efficiency"]).skipped == ("detector_efficiency",)
    assert b.calibration == ()
    assert b.model.twin_level == level


@pytest.mark.parametrize("command", ["calibrate", "twin", "loop"])
@pytest.mark.parametrize("text", ["", ",", " , "])
def test_r2_h_06_empty_routines_on_the_command_line(
    command: str, text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = {
        "calibrate": ["calibrate", "--device", str(BENCH), "--out", str(tmp_path / "runs/c")],
        "twin": [
            "twin",
            "fit",
            "--device",
            str(BENCH),
            "--data",
            str(tmp_path),
            "--out",
            str(tmp_path / "t"),
        ],
        "loop": ["loop", "run", "--device", str(BENCH), "--auto"],
    }[command]
    with pytest.raises(SystemExit) as err:
        main([*argv, f"--routines={text}"])
    assert err.value.code == 2
    assert "at least one routine name" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("mocklab", [True, False], ids=["mocklab", "pack"])
def test_r2_h_06_nothing_calibrated_is_a_failure(
    mocklab: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P2 沒有任何適用的流程：以前印出「✓ 0 routine(s) … V3-mock」並回傳 0 / no routine applies to P2; the
    command used to print a success with 0 routines."""
    out = tmp_path / "runs" / "c"
    argv = ["calibrate", "--device", str(P2), "--preset", "ideal", "--out", str(out)]
    argv += ["--mocklab"] if mocklab else ["--save-data", str(tmp_path / "data")]
    assert main(argv) == 1
    cap = capsys.readouterr()
    assert "nothing was calibrated" in cap.err
    assert "✓" not in cap.out
    assert not out.exists()
    assert not (tmp_path / "data").exists()  # 沒有 0 個掃描的資料集 / no dataset without scans

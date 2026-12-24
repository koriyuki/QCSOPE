"""沒有量到的參數不寫入校正；每顆晶片有自己的校正紀錄（bug.md INT-15、16、28、29、37、38）。

Parameters that were not measured never enter a calibration, and every chip has its own calibration history
(bug.md INT-15, 16, 28, 29, 37, 38).
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from qcsope.backends.mocklab import MockLab
from qcsope.backends.real import RealBackend
from qcsope.calibration import FitError, RoutineResult, run_calibration
from qcsope.calibration.calset import CalibrationSet, _determined
from qcsope.calibration.routines import Parameter
from qcsope.calibration.session import Counts, LabSession
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device, RealizedDevice, load_device
from qcsope.hardware.overlays import Overlay
from qcsope.integration.closed_loop import ClosedLoopCalibrator
from qcsope.integration.dataset import MeasurementDataset, Recorder
from qcsope.integration.drift import DriftTracker
from qcsope.integration.history import HISTORY_FILE, CalibrationHistory, chip_folder
from qcsope.integration.twin import Estimate, FitReport, TwinBuilder

CHIP = device_path("p1_single_qubit")
B1 = device_path("b1_polarization")
BENCH = device_path("p1_calibration_bench")
CZ = device_path("p1_postselected_cz")
T0 = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
OFFSET = "mzi_q0.internal_phase.offset"


# --------------------------------------------------------------------- INT-15: undetermined parameters
class _Dark(LabSession):
    """光沒有到達探測器的實驗室 / a lab in which no light reaches the detectors."""

    def measure(self, *a: Any, **kw: Any) -> Counts:
        c = super().measure(*a, **kw)
        return replace(c, patterns={(False,) * len(c.detectors): c.shots})

    def derive(self, model: RealizedDevice | None = None, window_s: float | None = None) -> LabSession:
        return self._share(_Dark(self.drivers, model or self.model, window_s or self.window_s))


@pytest.mark.parametrize("routine", ["mzi_fringe", "thermal_crosstalk", "eo_vpi", "source_tuning", "hom_dip"])
def test_bug_int_15_a_dark_lab_calibrates_nothing(routine: str) -> None:
    device = load_device(BENCH, preset="literature_2026")
    lab = MockLab(device, seed=1)
    with pytest.raises(FitError, match="CAL-E001") as ei:
        run_calibration(
            lab.drivers,
            device.realize(0).known(),
            [routine],
            shots=200,
            session_factory=lambda _name, model: _Dark(lab.drivers, model),
        )
    assert "only 0 clicks" in str(ei.value)


@pytest.mark.platform_b1
@pytest.mark.parametrize("routine", ["waveplate_offset", "detector_efficiency"])
def test_bug_int_15_a_dark_polarization_bench_calibrates_nothing(routine: str) -> None:
    device = load_device(B1, preset="literature_2026")
    lab = MockLab(device, seed=1)
    with pytest.raises(FitError, match="only 0 clicks"):
        run_calibration(
            lab.drivers,
            device.realize(0).known(),
            [routine],
            shots=200,
            session_factory=lambda _name, model: _Dark(lab.drivers, model),
        )


@pytest.fixture(scope="module")
def device() -> Device:
    return load_device(CHIP, preset="literature_2026")


@pytest.fixture(scope="module")
def recorded(device: Device, tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("data") / "run1"
    lab = MockLab(device, seed=3, drift=False)
    rec = Recorder(lab.drivers)
    run_calibration(
        lab.drivers,
        device.realize(0).known(),
        ["mzi_fringe"],
        options={"mzi_fringe": {"points": 21}},
        session_factory=rec.session,
    )
    rec.dataset(device, "mocklab", "chip_7").save(folder)
    return folder


def _without_clicks(src: Path, dst: Path) -> Path:
    """同一個資料集，但每個 shot 都沒有點擊 / the same dataset with no click in any shot."""
    for f in src.rglob("*"):
        if not f.is_file():
            continue
        out = dst / f.relative_to(src)
        out.parent.mkdir(parents=True, exist_ok=True)
        if f.suffix != ".csv":
            out.write_bytes(f.read_bytes())
            continue
        with f.open(encoding="utf-8", newline="") as h:
            rows = list(csv.DictReader(h))
        for r in rows:
            for c in r:
                if c.startswith("n:"):
                    r[c] = "0" if "1" in c else r["shots"]
        with out.open("w", encoding="utf-8", newline="") as h:
            w = csv.DictWriter(h, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    return dst


def test_bug_int_15_twin_fit_refuses_data_without_clicks(
    recorded: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dark = _without_clicks(recorded, tmp_path / "dark")
    twin = tmp_path / "twin"
    args = ["twin", "fit", "--device", str(CHIP), "--preset", "literature_2026", "--out", str(twin)]
    assert main([*args, "--data", str(dark)]) == 1
    assert "CAL-E001" in capsys.readouterr().err
    assert not twin.exists()
    assert main([*args, "--data", str(recorded)]) == 0
    assert (twin / "calibration.yaml").is_file()


def _result(**entries: tuple[float, float, str | None]) -> RoutineResult:
    named = {k.replace("__", "."): Parameter(*v) for k, v in entries.items()}
    return RoutineResult("mzi_fringe", "m", named, named)


def test_bug_int_15_what_the_data_leave_open_is_not_written() -> None:
    good = _result(m__offset=(0.3, 0.02, "rad"), m__power_per_pi=(0.02, 1e-4, "W"))
    assert _determined(good) is good
    r = _determined(
        _result(
            m__offset=(0.3, 0.02, "rad"),
            m__coupling_angle=(0.8, 0.6, "rad"),
            d0__system_efficiency=(1.0, 94.0, None),
            d1__system_efficiency=(0.8, 0.01, None),
            d1__dark_count_rate=(0.0, 1.0, "Hz"),
        )
    )
    assert set(r.entries) == {"m.offset", "d1.system_efficiency", "d1.dark_count_rate"}
    assert set(r.undetermined) == {"m.coupling_angle", "d0.system_efficiency"}
    warning = CalibrationSet((r,)).warnings()
    assert "d0.system_efficiency = 1 ± 94" in warning[0]
    # 後面的流程量到了就不再提醒 / measured by a later routine: no warning
    later = _result(m__coupling_angle=(0.8, 0.01, "rad"), d0__system_efficiency=(0.9, 0.01, None))
    assert CalibrationSet((r, later)).warnings() == ()
    for bad in (
        _result(m__offset=(-2.1, 18.0, "rad"), m__power_per_pi=(0.009, 1e-4, "W")),
        _result(m__offset=(0.3, 0.02, "rad"), m__power_per_pi=(0.009, 0.039, "W")),
        _result(m__v_pi=(3.0, math.inf, "V"), m__offset=(0.3, 0.02, "rad")),
        _result(d0__system_efficiency=(1.0, 94.0, None)),
    ):
        with pytest.raises(FitError, match="do not determine"):
            _determined(bad)


@pytest.mark.platform_p1
def test_bug_int_15_an_unknown_upstream_path_does_not_set_the_detector_efficiency() -> None:
    """CZ 晶片的讀出 MZI 前面還有未校正的干涉儀，模型不知道有多少光到達：以前寫出效率 1.0 ± 94。
    An uncalibrated interferometer stands before the read-out MZIs of the CZ chip, so the model does not know
    how much light arrives: an efficiency of 1.0 ± 94 used to be written."""
    device = load_device(CZ)
    backend = RealBackend(device, MockLab(device, seed=3).drivers)
    cal = backend.calibrate(["mzi_fringe"], points=13)
    for path, p in cal.entries().items():
        if path.endswith("system_efficiency"):
            assert p.sigma < p.value
    assert {"d_q0_0.system_efficiency", "d_q0_1.system_efficiency"} <= set(cal.undetermined())
    assert "r2_q0_mzi.internal_phase.offset" in cal.entries()
    assert "d_q0_0.system_efficiency" in cal.warnings()[0]


# --------------------------------------------------------------------------- INT-16: one history per chip
def _overlay(entries: dict[str, Any], origin: str = "mocklab") -> Overlay:
    return Overlay(layer="calibration", entries=entries, design_hash="sha256:x", source="<t>", origin=origin)


def _entry(value: float, at: str) -> dict[str, Any]:
    return {"value": value, "uncertainty": 0.001, "unit": "rad", "calibrated_at": at, "routine": "mzi_fringe"}


def _fit(value: float) -> FitReport:
    est = Estimate(value, 0.001, "rad", "mzi_fringe")
    return FitReport({OFFSET: est}, {}, {}, "V3-mock", dataset_sha256="a" * 64, source="mocklab")


def _commit(h: CalibrationHistory, hours: float, value: float) -> None:
    at = T0 + dt.timedelta(hours=hours)
    h.commit(at, "accepted", True, [_overlay({OFFSET: _entry(value, at.isoformat())})], _fit(value))


def test_bug_int_16_a_history_belongs_to_one_chip(tmp_path: Path) -> None:
    h = CalibrationHistory(tmp_path / "h")
    assert h.claim("chip_a", "mocklab") == "chip_a"
    _commit(h, 0, 1.0)
    again = CalibrationHistory(tmp_path / "h")
    assert again.chips == {("chip_a", "mocklab")}
    assert again.claim("chip_a", "mocklab") == "chip_a"
    assert again.claim("unknown", "mocklab") == "chip_a"  # 沒說是哪顆，就是紀錄的那顆 / not told: that chip
    for chip, source in (("chip_b", "mocklab"), ("chip_a", "hardware")):
        with pytest.raises(HardwareError, match="chip_a") as ei:
            again.claim(chip, source)
        assert ei.value.code == "HW-E008"


def test_bug_int_16_an_older_history_is_recognised_by_its_datasets(recorded: Path, tmp_path: Path) -> None:
    folder = tmp_path / "h"
    h = CalibrationHistory(folder)
    data = MeasurementDataset.load(recorded)
    h.commit(T0, "accepted", True, [_overlay({OFFSET: _entry(1.0, "2026-12-01T00:00:00Z")})], _fit(1.0), data)
    lines = [json.loads(x) for x in (folder / HISTORY_FILE).read_text(encoding="utf-8").splitlines()]
    for e in lines:
        for key in ("instance_id", "source", "overlay_sha256"):
            del e[key]
    (folder / HISTORY_FILE).write_text("".join(json.dumps(e) + "\n" for e in lines), encoding="utf-8")
    old = CalibrationHistory(folder)
    assert old.chips == {("chip_7", "mocklab")}
    with pytest.raises(HardwareError, match="chip_7"):
        old.claim("chip_8", "mocklab")


def test_bug_int_16_the_loop_refuses_the_history_of_another_chip(device: Device) -> None:
    history = CalibrationHistory()
    history.claim("chip_a", "mocklab")
    _commit(history, 0, 1.0)
    backend = RealBackend(device, MockLab(device, seed=1).drivers)
    circuit = QuantumCircuit(1, 1, name="c")
    circuit.measure(0, 0)
    with pytest.raises(HardwareError, match="chip_a") as ei:
        ClosedLoopCalibrator(
            backend, backend.twin(), ["mzi_fringe"], [circuit], history=history, instance_id="chip_b"
        )
    assert ei.value.code == "HW-E008"


def test_bug_int_16_the_default_folder_is_per_chip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    root = Path("runs/loops") / load_device(CHIP).id
    status = ["loop", "status", "--device", str(CHIP)]
    for chip, value in (("chipA", 1.0), ("chipB", 2.0)):
        h = CalibrationHistory(chip_folder(root, chip))
        h.claim(chip, "mocklab")
        _commit(h, 0, value)
        assert main([*status, *([] if chip == "chipA" else ["--instance", chip])]) == 0
        assert f"{chip} (mocklab)" in capsys.readouterr().out
    assert main(status) == 1  # 兩顆晶片：要說是哪一顆 / two chips: say which one
    assert "chipA, chipB" in capsys.readouterr().err
    assert main(["loop", "rollback", "--device", str(CHIP), "--instance", "chipB", "--version", "1"]) == 0


def test_bug_int_16_the_history_of_an_earlier_version_is_still_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    root = Path("runs/loops") / load_device(CHIP).id  # 以前直接放在裝置的資料夾 / the place used before
    h = CalibrationHistory(root)
    h.claim("chipA", "mocklab")
    _commit(h, 0, 1.0)
    status = ["loop", "status", "--device", str(CHIP)]
    for args in ([], ["--instance", "chipA"]):
        assert main([*status, *args]) == 0
        assert "chipA (mocklab)" in capsys.readouterr().out
    assert main([*status, "--instance", "chipB"]) == 0
    got = capsys.readouterr()
    assert "no calibration history" in got.out
    assert "chipA" in got.err


@pytest.mark.parametrize("name", ["wafer 3/die:7", "晶片一", "..", ""])
def test_bug_int_16_any_chip_id_gives_a_folder(name: str, tmp_path: Path) -> None:
    p = chip_folder(tmp_path, name)
    assert p.parent == tmp_path
    assert p.name.isascii()
    assert not set(p.name) & set('<>:"/\\|?* ')
    assert p != chip_folder(tmp_path, name + "x")
    assert chip_folder(tmp_path, "chip_0042").name == "chip_0042"


# ------------------------------------------------------------------- INT-28: times without a time zone
def test_bug_int_28_a_time_without_a_zone_is_utc() -> None:
    h = CalibrationHistory()
    entries = {"a.offset": _entry(1, "2026-12-01"), "b.offset": _entry(1, "2026-12-01T06:00:00Z")}
    h.commit(T0, "initial", True, [_overlay(entries)])
    tracker = DriftTracker(86400, 0.01)
    s = tracker.schedule(h, T0)
    assert (s.due_at, s.parameter) == (T0 + dt.timedelta(days=1), "a.offset")
    naive = dt.datetime(2026, 12, 2)
    assert s.is_due(naive)
    assert not s.is_due(naive - dt.timedelta(seconds=1))
    assert tracker.schedule(CalibrationHistory(), naive).due_at == naive.replace(tzinfo=dt.UTC)


def test_bug_int_28_a_naive_clock_is_utc_in_the_history() -> None:
    h = CalibrationHistory()
    e = h.commit(T0.replace(tzinfo=None), "initial", True, [])
    assert e.at == "2026-12-01T00:00:00Z"
    assert replace(e, at="2026-12-01T00:00:00").when == T0


# --------------------------------------------------------- INT-29, 37, 38: damaged history folders
@pytest.fixture
def kept(tmp_path: Path) -> Path:
    h = CalibrationHistory(tmp_path / "hist")
    for i in range(3):
        _commit(h, i, 1.0 + 0.1 * i)
    return tmp_path / "hist"


def test_bug_int_29_a_missing_overlay_is_a_history_error(kept: Path) -> None:
    (kept / "0002/overlay_0.yaml").unlink()
    with pytest.raises(HardwareError) as ei:
        CalibrationHistory(kept)
    assert ei.value.code == "HW-E008"
    assert "line 2" in str(ei.value)


@pytest.mark.parametrize("body", ["layer: [", "layer: nonsense\n", "[1, 2]\n"])
def test_bug_int_29_a_damaged_overlay_is_a_history_error(body: str, kept: Path) -> None:
    (kept / "0002/overlay_0.yaml").write_text(body, encoding="utf-8")
    with pytest.raises(HardwareError, match="HW-E008"):
        CalibrationHistory(kept)


@pytest.mark.parametrize("line", ["[]", "{}", '{"history_schema": "9"}'])
def test_bug_int_29_a_foreign_event_is_a_history_error(line: str, kept: Path) -> None:
    f = kept / HISTORY_FILE
    f.write_text(line + "\n" + f.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(HardwareError, match="line 1"):
        CalibrationHistory(kept)


def test_bug_int_37_an_edited_version_is_noticed(kept: Path) -> None:
    f = kept / "0002/overlay_0.yaml"
    text = f.read_text(encoding="utf-8")
    assert "value: 1.1" in text
    f.write_text(text.replace("value: 1.1", "value: 9.1"), encoding="utf-8")
    with pytest.raises(HardwareError, match="0002") as ei:
        CalibrationHistory(kept)
    assert "changed after it was written" in str(ei.value)
    f.write_text(text, encoding="utf-8")
    assert len(CalibrationHistory(kept).entries) == 3


def test_bug_int_38_an_interrupted_write_costs_only_that_event(kept: Path) -> None:
    f = kept / HISTORY_FILE
    whole = f.read_bytes()
    f.write_bytes(whole[:-30])
    h = CalibrationHistory(kept)
    assert [e.version for e in h.entries] == [1, 2]
    assert "interrupted" in h.warnings[0]
    assert h.next_version() == 4  # 中斷的那次留下的資料夾不重用 / its folder is not reused
    h.rollback(1, T0)  # 之後的寫入接在完整的內容後面 / later writes follow the complete part
    again = CalibrationHistory(kept)
    assert again.warnings == ()
    assert again.active is not None
    assert again.active.version == 1
    assert f.read_bytes().startswith(whole.splitlines(keepends=True)[0])


def test_bug_int_38_a_missing_line_end_loses_nothing(kept: Path) -> None:
    f = kept / HISTORY_FILE
    f.write_bytes(f.read_bytes().rstrip(b"\n"))
    h = CalibrationHistory(kept)
    assert (len(h.entries), h.warnings) == (3, ())
    _commit(h, 3, 1.3)
    assert [e.version for e in CalibrationHistory(kept).entries] == [1, 2, 3, 4]


def test_bug_int_38_a_damaged_line_in_the_middle_is_still_an_error(kept: Path) -> None:
    f = kept / HISTORY_FILE
    lines = f.read_bytes().splitlines(keepends=True)
    f.write_bytes(lines[0] + lines[1][:-30] + b"\n" + lines[2])
    with pytest.raises(HardwareError, match="line 2"):
        CalibrationHistory(kept)


def test_bug_int_15_the_twin_reports_what_it_left_out(device: Device, recorded: Path) -> None:
    data = MeasurementDataset.load(recorded)
    _, calibration, report = TwinBuilder().fit(device.realize(0).known(), data, ["mzi_fringe"])
    assert OFFSET in calibration.entries
    assert all(e.sigma < math.pi for e in report.parameters.values())
    assert not any("not determined" in w for w in report.warnings)

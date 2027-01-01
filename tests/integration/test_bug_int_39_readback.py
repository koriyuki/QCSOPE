"""bug.md INT-39：儀器讀回的值與要求值不符時是嚴重警告，校正也不再把要求值當成實際值。

bug.md INT-39: a read-back that differs from the request is a critical warning, and calibration no longer takes
the request for what was really set.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from pack_helpers import use_packs, write_pack

import qcsope.backends.lab as bench
from qcsope.backends import RealBackend
from qcsope.backends.drivers import apply_control
from qcsope.backends.mocklab import MockLab, reveal
from qcsope.calibration import run_calibration
from qcsope.calibration.fitting import FitError
from qcsope.cli import main
from qcsope.dashboard import write_run_bundle
from qcsope.errors import CRITICAL, BackendError, HardwareError, critical_first
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device, load_device
from qcsope.integration.closed_loop import ApprovalRequest, ClosedLoopCalibrator
from qcsope.integration.dataset import Recorder
from qcsope.integration.drivers import LabConnection, open_lab
from qcsope.integration.drivers.lab import load_lab_file
from qcsope.integration.drivers.memory import _Part
from qcsope.integration.readiness import check_pack

BENCH = device_path("p1_lab_bench")
CHIP = device_path("p1_single_qubit")
B1 = device_path("b1_polarization")
HEAT = (
    "mzi_a.internal_phase.power"  # 安全範圍 0–60 mW，預設允差 0.6 mW / safe range; default tolerance 0.6 mW
)
NAMES = ("voltage", "heater", "rotation", "delay", "tagger", "fpga")
Change = Callable[[float], float]


def _memory(device: Path, **tolerance: Any) -> LabConnection:
    """記憶體內的儀器；``tolerance`` 是儀器 → readback_tolerance / instruments in memory; ``tolerance`` maps
    instruments to their readback_tolerance."""
    instruments = [
        {"id": n, "driver": f"mock-scpi-{n}", "address": "sim://memory"}
        | ({"readback_tolerance": tolerance[n]} if n in tolerance else {})
        for n in NAMES
    ]
    return open_lab(load_device(device), instruments=instruments)


@pytest.fixture
def memory(monkeypatch: pytest.MonkeyPatch) -> Callable[..., LabConnection]:
    """每個寫入都先經過 ``change``、並照實回報的儀器 / instruments that pass every write through ``change`` and say
    so."""
    put = _Part._set

    def make(change: Change, device: Path = BENCH, **tolerance: Any) -> LabConnection:
        monkeypatch.setattr(_Part, "_set", lambda self, ch, v: put(self, ch, change(v)))
        return _memory(device, **tolerance)

    return make


def _mocklab(monkeypatch: pytest.MonkeyPatch, change: Change, *facades: str) -> None:
    """MockLab 的儀器改為做 ``change`` 並照實回報 / MockLab instruments do ``change`` instead and say so."""
    for facade, setter in (("_Heater", "set_power"), ("_Voltage", "set_voltage"), ("_Delay", "set_position")):
        if facade in facades:
            put = getattr(getattr(bench, facade), setter)
            monkeypatch.setattr(
                getattr(bench, facade), setter, lambda self, ch, v, put=put: put(self, ch, change(v))
            )


# ---------------------------------------------------------------------------------- the warning
def test_bug_int_39_a_different_read_back_is_a_critical_warning(
    memory: Callable[..., LabConnection],
) -> None:
    lab = memory(lambda _v: 2e-3)
    apply_control(lab.drivers, HEAT, 10e-3)
    (text,) = lab.warnings
    level, _, text = text.partition(" ")
    assert level == CRITICAL == "[CRITICAL]"
    zh, en = text.split(" / ")
    for part in (zh, en):
        assert part.startswith(HEAT)
        assert "10 mW" in part
        assert "2 mW" in part
        assert "0.6 mW" in part
    assert "要求" in zh
    assert "the instrument reports 2 mW" in en
    assert lab.runtime.get(HEAT) == 2e-3
    assert [(r.value, r.readback, r.deviates) for r in lab.log] == [(10e-3, 2e-3, True)]


def test_bug_int_39_it_is_said_right_away_and_the_work_goes_on(
    memory: Callable[..., LabConnection], caplog: pytest.LogCaptureFixture
) -> None:
    """不等到幾小時的量測結束才說 / not only after hours of measuring."""
    lab = memory(lambda v: 0.5 * v)
    said: list[int] = []
    for v in (0.0, 10e-3, 20e-3, 30e-3):  # 第二點起超出允差 / beyond the tolerance from the second point on
        apply_control(lab.drivers, HEAT, v)
        said.append(len(caplog.records))
    assert said == [0, 1, 1, 1]
    (record,) = caplog.records
    assert (record.name, record.levelno) == ("qcsope.lab", logging.CRITICAL)
    assert record.getMessage() == f"⚠ {lab.warnings[0]}"
    assert [r.value for r in lab.log] == [0.0, 10e-3, 20e-3, 30e-3]


def test_bug_int_39_critical_warnings_come_first() -> None:
    a, b = f"{CRITICAL} a", f"{CRITICAL} b"
    assert critical_first(["x", a, "y", b, "x", a]) == (a, b, "x", "y")


def test_bug_int_39_once_per_control_however_many_points(memory: Callable[..., LabConnection]) -> None:
    lab = memory(lambda v: 0.5 * v)
    for v in np.linspace(0.0, 20e-3, 11):
        apply_control(lab.drivers, HEAT, float(v))
        apply_control(lab.drivers, "eo_e.voltage", float(v) * 100)
    heat, volts = lab.warnings
    assert sum(r.deviates for r in lab.log) > 10
    assert "requested 2 mW, the instrument reports 1 mW" in heat  # 第一次超出允差 / the first beyond it
    assert volts.startswith(f"{CRITICAL} eo_e.voltage")
    # 只看後來的寫入時，只列出後來不符的控制量，文字不變 / later writes list later deviations, in the same words
    mark = lab.drivers.mark()
    assert lab.drivers.warnings(mark) == ()
    apply_control(lab.drivers, "eo_e.voltage", 2.0)
    assert lab.drivers.warnings(mark) == (volts,)


@pytest.mark.parametrize(
    ("path", "asked", "good", "bad", "shown"),
    [
        (HEAT, 0.0, 0.5e-3, 0.7e-3, ("0 mW", "0.7 mW")),  # 要求 0 時允差不是 0 / not zero for a request of 0
        (HEAT, 1e-4, 6.9e-4, 7.1e-4, ("0.1 mW", "0.71 mW")),
        ("eo_e.voltage", 0.0, 0.05, -0.07, ("0 V", "-0.07 V")),
        ("qd_h2.stark_voltage", -1.0, -1.05, -0.9, ("-1 V", "-0.9 V")),
        ("path_h1.delay_stage", 0.0, 3.9e-3, 4.1e-3, ("0 mm", "4.1 mm")),
    ],
)
def test_bug_int_39_the_default_tolerance_is_one_percent_of_the_safe_range(
    path: str,
    asked: float,
    good: float,
    bad: float,
    shown: tuple[str, str],
    memory: Callable[..., LabConnection],
) -> None:
    lab = memory(lambda _v: good)
    apply_control(lab.drivers, path, asked)
    assert lab.warnings == ()
    assert lab.runtime.get(path) == pytest.approx(good)
    lab = memory(lambda _v: bad)
    apply_control(lab.drivers, path, asked)
    (text,) = lab.warnings
    assert f"requested {shown[0]}, the instrument reports {shown[1]} " in text


def test_bug_int_39_the_tolerance_belongs_to_the_instrument(memory: Callable[..., LabConnection]) -> None:
    lab = memory(lambda v: 0.9 * v, heater=0.2, delay=0)
    apply_control(lab.drivers, HEAT, 30e-3)  # 差 3 mW，允差 12 mW / 3 mW off, tolerance 12 mW
    apply_control(lab.drivers, "eo_e.voltage", 0.5)  # 差 0.05 V，允差 0.06 V / 0.05 V off, tolerance 0.06 V
    assert lab.warnings == ()
    apply_control(lab.drivers, "path_h1.delay_stage", 1e-6)
    (text,) = lab.warnings
    assert text.startswith(f"{CRITICAL} path_h1.delay_stage")


def test_bug_int_39_a_finite_resolution_is_not_a_deviation(memory: Callable[..., LabConnection]) -> None:
    lab = memory(lambda v: round(v, 4))  # 解析度 0.1 mW、0.1 mV / a resolution of 0.1 mW and 0.1 mV
    for v in np.linspace(0.0, 60e-3, 37):
        apply_control(lab.drivers, HEAT, float(v))
        apply_control(lab.drivers, "eo_e.voltage", float(v))
    assert lab.warnings == ()


@pytest.mark.platform_b1
def test_bug_int_39_a_whole_turn_is_the_same_angle(memory: Callable[..., LabConnection]) -> None:
    path = "hwp0.fast_axis_angle"
    lab = memory(lambda v: v % math.tau, B1, rotation=0)
    apply_control(lab.drivers, path, math.radians(-10.0))
    assert math.degrees(lab.runtime.get(path)) == pytest.approx(350.0)
    assert lab.warnings == ()
    # 安全範圍 ±360°，但允差以一圈計：3.6° / the safe range is ±360°, the tolerance counts one turn: 3.6°
    lab = memory(lambda v: v + math.radians(3.5), B1)
    apply_control(lab.drivers, path, 0.0)
    assert lab.warnings == ()
    lab = memory(lambda v: v + math.radians(3.7), B1)
    apply_control(lab.drivers, path, 0.0)
    (text,) = lab.warnings
    assert "requested 0 deg, the instrument reports 3.7 deg" in text


@pytest.mark.platform_b1
def test_bug_int_39_a_move_is_checked_once_it_has_arrived(memory: Callable[..., LabConnection]) -> None:
    lab = memory(lambda _v: 0.2, B1)
    mount = lab.drivers.waveplates["hwp0"]
    mount.move_to(0.5)
    assert lab.warnings == ()
    mount.wait_until_ready(1.0)
    (text,) = lab.warnings
    assert text.startswith(f"{CRITICAL} hwp0.fast_axis_angle")
    assert [(r.value, r.readback, r.deviates) for r in lab.log] == [(0.5, pytest.approx(0.2), True)]
    assert lab.runtime.get("hwp0.fast_axis_angle") == pytest.approx(0.2)


@pytest.mark.parametrize("path", sorted(BENCH.parent.glob("*.qhdl.yaml")), ids=lambda p: p.stem)
def test_bug_int_39_the_shipped_labs_do_what_they_are_told(path: Path) -> None:
    """連允差 0 都沒有提醒：只剩單位換算的捨入 / not a single warning even at tolerance 0: only the rounding of
    unit conversions is left."""
    instruments = [
        {"id": n, "driver": f"mock-scpi-{n}", "address": "sim://mocklab?seed=4", "readback_tolerance": 0}
        for n in NAMES
    ]
    lab = open_lab(load_device(path), instruments=instruments)
    written = 0
    for control, lim in lab.guard.limits.limits.items():
        for share in (0.0, 0.123456789, 1.0 / 3.0, 1.0):
            try:
                apply_control(lab.drivers, control, lim.lo + share * (lim.hi - lim.lo))
            except BackendError as exc:  # MockLab 沒有這個通道 / MockLab has no such channel
                if exc.code != "BACK-E004":
                    raise
            else:
                written += 1
    assert written >= 4
    assert sum(r.readback is not None for r in lab.log) >= written
    assert lab.warnings == ()
    assert not any(r.deviates for r in lab.log)


# ---------------------------------------------------------------------------------- the lab file
def _lab_yaml(folder: Path, value: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "lab.yaml"
    f.write_text(
        'lab_schema: "1.0"\ndevices:\n  "*":\n    instruments:\n'
        '      - {id: heaters, driver: mock-scpi-heater, address: "sim://mocklab", '
        f"readback_tolerance: {value}}}\n",
        encoding="utf-8",
    )
    return f


@pytest.mark.parametrize("value", ["-0.01", ".nan", ".inf", "1 %", "true", "", "[0.01]", "1" + "0" * 400])
def test_bug_int_39_an_impossible_tolerance_is_refused(
    value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = write_pack(tmp_path, "my_lab", drivers="lab.yaml")
    f = _lab_yaml(pack, value)
    use_packs(tmp_path, monkeypatch, "my_lab")
    for read in (lambda: load_lab_file(f), lambda: check_pack(pack), lambda: open_lab(load_device(BENCH))):
        with pytest.raises(HardwareError, match="readback_tolerance must be a finite number ≥ 0") as err:
            read()
        assert err.value.code == "HW-E010"
        assert "lab.yaml" in err.value.message_en
        assert "'heaters'" in err.value.message_en


def test_bug_int_39_a_tolerance_given_in_python_is_checked_too(
    memory: Callable[..., LabConnection],
) -> None:
    with pytest.raises(HardwareError, match="readback_tolerance must be") as err:
        memory(lambda v: v, heater="0.01")
    assert err.value.code == "HW-E010"


@pytest.mark.parametrize("value", ["0", "0.002", "2e-2", "1"])
def test_bug_int_39_the_key_reaches_the_guard(value: str, tmp_path: Path) -> None:
    (entry,) = load_lab_file(_lab_yaml(tmp_path, value))["*"]
    assert entry["readback_tolerance"] == float(value)
    others = [{"id": n, "driver": f"mock-scpi-{n}", "address": "sim://memory"} for n in ("tagger", "fpga")]
    lab = open_lab(load_device(BENCH), instruments=[entry, *others])
    assert lab.guard.tolerance["mzi_a.internal_phase"] == float(value)


# ---------------------------------------------------------------------------------- calibration
def _bench_lab(device: Device) -> tuple[LabConnection, Any]:
    return open_lab(device), device.realize(0).known()


@pytest.mark.parametrize(
    ("facade", "routine", "entry", "change"),
    [
        ("_Heater", "mzi_fringe", "mzi_a.internal_phase.power_per_pi", lambda v: 0.9 * v),
        ("_Voltage", "eo_vpi", "eo_e.v_pi", lambda v: 0.9 * v),
        ("_Voltage", "eo_vpi", "eo_e.v_pi", lambda v: min(max(v, -1.0), 1.0)),
    ],
    ids=["supply 10 % low", "voltage 10 % low", "voltage limited to 1 V"],
)
def test_bug_int_39_fits_use_what_the_instrument_really_set(
    facade: str, routine: str, entry: str, change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    """以前 P_π、V_π 照要求的值擬合，差 32σ、108σ 與 14σ / fitted against the request, P_π and V_π were 32σ, 108σ
    and 14σ off."""
    device = load_device(BENCH, preset="literature_2026")
    truth = reveal(MockLab(device, seed=4)).hidden[entry]
    _mocklab(monkeypatch, change, facade)
    lab, model = _bench_lab(device)
    rec = Recorder(lab.drivers)
    kw: dict[str, Any] = {"targets": ["mzi_a"]} if routine == "mzi_fringe" else {}
    cal = run_calibration(
        lab.drivers, model, [routine], session_factory=rec.session, points=21, shots=5000, **kw
    )
    p = cal.entries()[entry]
    assert abs(p.value - truth) < 5 * p.sigma
    assert p.sigma < 0.05 * truth
    # 錄下的資料也是實際的控制量 / the recorded data hold the actual controls as well
    control = entry.replace("power_per_pi", "power").replace("v_pi", "voltage")
    scan = [r for r in lab.log if r.path == control and r.readback is not None][: len(rec.scans[0].points)]
    assert [c.controls[control] for c in rec.scans[0].points] == [r.readback for r in scan]
    (warning,) = cal.warnings()
    assert warning.startswith(f"{CRITICAL} {control}")


def test_bug_int_39_within_the_tolerance_calibration_and_runs_share_one_scale() -> None:
    """電源低 0.5 %：在允差內，校正與之後的執行都用要求的值，誤差互相抵消 / a supply 0.5 % low is within the
    tolerance: calibration and later runs both use requested values, and the error cancels."""
    device = load_device(CHIP, preset="literature_2026")
    ones = []
    for gain in (1.0, 0.995):
        with pytest.MonkeyPatch.context() as mp, open_lab(device) as lab:
            _mocklab(mp, lambda v, gain=gain: gain * v, "_Heater")  # type: ignore[misc]
            backend = RealBackend(device, lab.drivers)
            cal = backend.calibrate(["mzi_fringe"], points=21, shots=20_000)
            control = "mzi_q0.internal_phase.power"
            asked = [r.value for r in lab.log if r.path == control][:21]
            assert list(np.asarray(cal.results[0].data["power_w"])) == asked
            qc = QuantumCircuit(1, 1)
            qc.ry(math.pi / 2, 0)
            qc.measure(0, 0)
            real = backend.run(backend.compile(qc), 400_000).result()
            ones.append(real.probabilities()["1"])
            assert lab.warnings == cal.warnings() == ()
    # 與準確的電源比較，只看電源造成的改變（統計誤差 0.0016）；用讀回的值時為 0.010
    # compared with an exact supply, so only the supply's effect counts (statistical error 0.0016); it is 0.010
    # with the values read back
    assert abs(ones[1] - ones[0]) < 0.005


@pytest.mark.parametrize(
    ("facade", "routine", "control"),
    [
        ("_Voltage", "eo_vpi", "eo_e.voltage"),
        ("_Voltage", "source_tuning", "qd_h2.stark_voltage"),
        ("_Delay", "hom_dip", "path_h1.delay_stage"),
    ],
)
def test_bug_int_39_a_stuck_instrument_calibrates_nothing(
    facade: str, routine: str, control: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """以前 eo_vpi 由完全平坦的資料寫出 V_π = 2.0 ± 0.4 V / eo_vpi used to write V_π = 2.0 ± 0.4 V from data that
    were completely flat."""
    device = load_device(BENCH, preset="literature_2026")
    _mocklab(monkeypatch, lambda _v: 0.0, facade)
    lab, model = _bench_lab(device)
    with pytest.raises(FitError, match="CAL-E001") as err:
        run_calibration(lab.drivers, model, [routine], shots=2000)
    warnings = [n for n in err.value.__notes__ if n.startswith("⚠")]
    assert sum(n.startswith(f"⚠ {CRITICAL} {control}") for n in warnings) == 1
    with pytest.raises(FitError) as again, lab:  # 離開 with 時不重複 / leaving ``with`` does not repeat them
        raise err.value
    assert [n for n in again.value.__notes__ if n.startswith("⚠")] == warnings


# ---------------------------------------------------------------------------------- runs, loop, command line
def _circuit(theta: float = 1.0) -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name="ry")
    qc.ry(theta, 0)
    qc.measure(0, 0)
    return qc


def test_bug_int_39_a_run_records_the_controls_it_could_not_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = load_device(CHIP, preset="literature_2026")
    _mocklab(monkeypatch, lambda v: 0.5 * v, "_Heater")
    lab = open_lab(device)
    backend = RealBackend(device, lab.drivers)
    prog = backend.compile(_circuit())

    def told() -> list[str]:
        return [w for w in backend.run(prog, 100).result().manifest["warnings"] if ".power：" in w]

    first = told()
    assert first == list(lab.warnings)
    assert {w.split("：")[0] for w in first} >= {f"{CRITICAL} mzi_q0.internal_phase.power"}
    result = backend.run(prog, 100).result()
    log = write_run_bundle(tmp_path, result, run_id="r") / "log.jsonl"
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [e["message"] for e in entries if e["level"] == "critical"] == first
    monkeypatch.undo()  # 儀器修好之後 / once the instrument is repaired
    assert told() == []


def test_bug_int_39_the_loop_tells_the_approver_and_the_report(monkeypatch: pytest.MonkeyPatch) -> None:
    device = load_device(CHIP, preset="literature_2026")
    _mocklab(monkeypatch, lambda v: 0.9 * v, "_Heater")
    lab = open_lab(device)
    backend = RealBackend(device, lab.drivers)
    seen: list[ApprovalRequest] = []

    def approver(request: ApprovalRequest) -> bool:
        seen.append(request)
        return True

    loop = ClosedLoopCalibrator(
        backend,
        backend.twin(),
        ["mzi_fringe"],
        [_circuit()],
        approver=approver,
        shots=5000,
        options={"mzi_fringe": {"points": 21}},
    )
    report = loop.step()
    assert [s.stage for s in seen] == ["measure", "apply"]
    assert lab.warnings
    assert set(lab.warnings) <= set(report.warnings)
    assert set(seen[1].warnings) & set(lab.warnings)
    assert report.warnings == critical_first(report.warnings)
    assert len(set(report.warnings)) == len(report.warnings)


def _lines(text: str, control: str) -> int:
    return sum(line.strip().startswith(f"⚠ {CRITICAL} {control}：") for line in text.splitlines())


def test_bug_int_39_calibrate_prints_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _mocklab(monkeypatch, lambda v: 0.9 * v, "_Heater")
    argv = ["calibrate", "--device", str(BENCH), "--shots", "3000", "--out", str(tmp_path / "cal")]
    assert main([*argv, "--routines", "mzi_fringe,thermal_crosstalk"]) == 0
    text = capsys.readouterr()
    manifest = json.loads((tmp_path / "cal/manifest.json").read_text(encoding="utf-8"))
    for control in (HEAT, HEAT.replace("mzi_a", "mzi_b")):
        assert _lines(text.out, control) == 1
        assert _lines(text.err, control) == 0
        assert sum(w.startswith(f"{CRITICAL} {control}") for w in manifest["warnings"]) == 1


def test_bug_int_39_a_failed_calibrate_prints_it_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _mocklab(monkeypatch, lambda _v: 0.0, "_Voltage")
    argv = ["calibrate", "--device", str(BENCH), "--shots", "500", "--out", str(tmp_path / "cal")]
    assert main([*argv, "--routines", "eo_vpi"]) == 1
    assert _lines(capsys.readouterr().err, "eo_e.voltage") == 1


@pytest.mark.parametrize("auto", [True, False], ids=["auto", "approved"])
def test_bug_int_39_loop_run_prints_it_once_over_all_loops(
    auto: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _mocklab(monkeypatch, lambda v: 0.9 * v, "_Heater")
    monkeypatch.setattr("builtins.input", lambda _p: "yes")
    argv = ["loop", "run", "--device", str(CHIP), "--history", str(tmp_path / "h"), "--shots", "2000"]
    argv += ["--routines", "mzi_fringe", "--max-loops", "2", *(["--auto"] if auto else [])]
    assert main(argv) == 1
    text = capsys.readouterr().out
    assert "calibration 2 (" in text
    assert _lines(text, "mzi_q0.internal_phase.power") == 1
    # 每一版的報告檔都有 / the report file of every version has it
    for version in ("0001", "0002"):
        doc = json.loads((tmp_path / f"h/{version}/report.json").read_text(encoding="utf-8"))
        assert sum(w.startswith(f"{CRITICAL} mzi_q0.internal_phase.power") for w in doc["warnings"]) == 1


def test_bug_int_39_the_template_shows_the_key(tmp_path: Path) -> None:
    assert main(["data", "init", "my_lab", "--dir", str(tmp_path)]) == 0
    text = (tmp_path / "my_lab/templates/lab.yaml.txt").read_text(encoding="utf-8")
    (heaters, *_) = yaml.safe_load(text)["devices"]["my_chip"]["instruments"]
    assert heaters["readback_tolerance"] == 0.01

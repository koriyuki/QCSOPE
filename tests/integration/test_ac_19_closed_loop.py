"""AC-19.1–19.4：閉環校正、人工確認、版本紀錄與漂移排程（spec §12.6.6）。

AC-19.1–19.4: closed-loop calibration, human approval, versioned history and drift scheduling (spec §12.6.6).
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from instrument_helpers import install_acme

from qcsope.backends.drivers import HeaterDriver, SourceTuningDriver, apply_control
from qcsope.backends.mocklab import HiddenSpec, MockLab, reveal
from qcsope.backends.real import RealBackend
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device, load_device
from qcsope.integration.closed_loop import ApprovalRequest, ClosedLoopCalibrator, LoopReport
from qcsope.integration.drift import DriftTracker
from qcsope.integration.drivers import LabConnection, Transport, find_plugin, open_lab
from qcsope.integration.drivers.lab import wiring
from qcsope.integration.history import CalibrationHistory
from qcsope.integration.twin import Estimate, FitReport

CHIP = device_path("p1_single_qubit")
SHIFTER = "mzi_q0.internal_phase"
T0 = dt.datetime(2027, 1, 1, tzinfo=dt.UTC)
HOUR = 3600.0
FAST: dict[str, dict[str, Any]] = {"mzi_fringe": {"points": 21}}


def _circuits() -> list[QuantumCircuit]:
    out = []
    for name, theta in (("half", math.pi / 2), ("third", math.pi / 3)):
        c = QuantumCircuit(1, 1, name=name)
        c.ry(theta, 0)
        c.measure(0, 0)
        out.append(c)
    return out


@pytest.fixture(autouse=True)
def _acme(monkeypatch: pytest.MonkeyPatch) -> None:
    install_acme(monkeypatch)


@pytest.fixture(scope="module")
def device() -> Device:
    return load_device(CHIP, preset="literature_2026")


def _loop(lab: MockLab, device: Device, **kw: Any) -> ClosedLoopCalibrator:
    backend = RealBackend(device, lab.drivers)
    kw = {"require_human_approval": False, "options": FAST, "shots": 50_000, **kw}
    kw.setdefault("clock", lambda: T0 + dt.timedelta(seconds=reveal(lab).clock_s))
    return ClosedLoopCalibrator(backend, backend.twin(), ["mzi_fringe"], _circuits(), **kw)


@pytest.fixture(scope="module")
def drifted(device: Device, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """一台持續漂移的模擬機器：校正、等 5 小時、再校正，共三輪 / a drifting simulated machine: calibrate, wait
    five hours, calibrate again; three rounds."""
    lab = MockLab(device, seed=3, hidden=HiddenSpec(drift_sigma=0.05 / HOUR))
    folder = tmp_path_factory.mktemp("loop") / "history"
    loop = _loop(lab, device, history=CalibrationHistory(folder), instance_id="chip_7")
    rounds: list[list[LoopReport]] = []
    offsets = []
    for _ in range(3):
        offsets.append(reveal(lab).offset_at(SHIFTER))
        rounds.append(list(loop.run(lambda r: r.accepted, max_loops=3)))
        lab.drivers.timing.wait(5 * HOUR)
    return {"lab": lab, "loop": loop, "rounds": rounds, "folder": folder, "offsets": offsets}


# ---------------------------------------------------------------------------------- AC-19.1
def test_ac_19_1_the_loop_recovers_after_drift(drifted: dict[str, Any]) -> None:
    lab, rounds = drifted["lab"], drifted["rounds"]
    assert abs(reveal(lab).drift_rad_per_s[SHIFTER]) * 5 * HOUR > 0.05
    for reports in rounds:
        assert reports[-1].accepted
        assert max(reports[-1].tvd.values()) < 0.01
    for reports in rounds[1:]:  # 漂移確實讓舊校正失效 / the drift did break the old calibration
        assert max(reports[0].tvd_before.values()) > 0.02
    for reports, truth in zip(rounds, drifted["offsets"], strict=True):
        fit = reports[-1].fit
        assert fit is not None
        est = fit.parameters[f"{SHIFTER}.offset"]
        assert abs(math.remainder(est.value - truth, 2 * math.pi)) < 5 * est.sigma


def test_ac_19_1_the_updated_calibration_is_in_use(drifted: dict[str, Any]) -> None:
    loop = drifted["loop"]
    active = loop.history.active
    assert active is not None
    assert loop.backend.calibration == active.overlays
    assert len(loop.backend.calibration) == 1  # 被取代的 overlay 不累積 / superseded overlays do not pile up
    assert loop.twin.realized.twin_level == "V3-mock"


def test_ac_19_1_an_unreached_threshold_alerts(device: Device) -> None:
    loop = _loop(MockLab(device, seed=5), device, tvd_threshold=1e-7)
    reports = loop.run(lambda r: r.accepted, max_loops=2)
    assert [r.status for r in reports] == ["alert", "alert"]
    assert reports[0].applied  # 比沒校正好，所以留用 / kept: better than no calibration
    assert "too few shots" in " ".join(reports[0].warnings)
    active = loop.history.active
    assert active is not None
    assert loop.backend.calibration == active.overlays
    assert (active.version == 2) == reports[1].applied


def test_ac_19_1_heaters_settle_before_verification(device: Device) -> None:
    """只等 5 τ 時殘餘 0.7 % 的功率誤差會被誤認為校正不良 / after only 5 τ the remaining 0.7 % power error would
    pass for a bad calibration."""
    lab = MockLab(device, seed=3, drift=False)
    backend = RealBackend(device, lab.drivers)
    t = reveal(lab).clock_s
    backend.run(_circuits()[0], 100, settle_s=1e-3)
    assert reveal(lab).clock_s - t >= 1e-3


# ---------------------------------------------------------------------------------- AC-19.2
class _Bench(Transport):
    """把 tcp:// 位址接到協定模擬器，並記下線上的每個指令 / answers tcp:// addresses with protocol simulators
    and records every command on the wire."""

    def __init__(self, address: str, simulator: Any, sent: list[bytes]) -> None:
        self.address, self._sim, self.sent = address, simulator, sent

    def write(self, cmd: bytes) -> None:
        self.sent.append(cmd)
        self._sim.handle(cmd)

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        self.sent.append(cmd)
        ans = self._sim.handle(cmd)
        assert ans is not None
        return bytes(ans)


def _real_lab(device: Device) -> tuple[LabConnection, list[bytes]]:
    """程式眼中的真實實驗室（source = hardware）/ a lab the software takes for real (source = hardware)."""
    backing = MockLab(device, seed=4).drivers
    needs = wiring(device)
    sent: list[bytes] = []
    with open_lab(device) as listed:
        instruments = [
            {
                "id": i.id,
                "driver": i.plugin.replace("mock-scpi", "acme"),
                "address": f"tcp://bench:{n}",
                "channels": dict(i.channels),
            }
            for n, i in enumerate(listed.instruments, 1)
        ]
        limits = listed.guard.limits
    sims = {
        i["address"]: find_plugin(i["driver"]).simulator(
            backing, {"channels": i["channels"], "tuning_channels": needs[SourceTuningDriver]}
        )
        for i in instruments
    }
    lab = open_lab(
        device, instruments=instruments, limits=limits, opener=lambda a, _t: _Bench(a, sims[a], sent)
    )
    assert lab.source == "hardware"
    assert needs[HeaterDriver]
    sent.clear()
    return lab, sent


def _guarded(device: Device, **kw: Any) -> tuple[ClosedLoopCalibrator, LabConnection, list[bytes]]:
    lab, sent = _real_lab(device)
    backend = RealBackend(device, lab.drivers)
    loop = ClosedLoopCalibrator(
        backend, backend.twin(), ["mzi_fringe"], _circuits(), options=FAST, shots=50_000, **kw
    )
    return loop, lab, sent


def test_ac_19_2_without_approval_nothing_reaches_the_wire(device: Device) -> None:
    loop, lab, sent = _guarded(device)
    assert loop.require_human_approval  # 預設值 / the default
    for _ in range(2):
        r = loop.step()
        assert r.status == "awaiting_approval"
        assert r.request is not None
        assert r.request.stage == "measure"
        assert r.request.ranges[f"{SHIFTER}.power"] == (0.0, pytest.approx(0.06))
    assert loop.run(lambda _r: False)[-1].status == "awaiting_approval"  # 不會空轉 / does not spin
    assert sent == []
    assert not lab.log


def test_ac_19_2_new_controls_wait_for_their_own_approval(device: Device) -> None:
    loop, lab, sent = _guarded(device)
    loop.step()
    loop.approve()
    r = loop.step()  # 掃描完成，等待寫入新控制量 / scans done; the new controls wait
    assert r.status == "awaiting_approval"
    assert r.request is not None
    assert r.request.stage == "apply"
    wanted = {(c.control, c.new) for c in r.request.changes}
    assert f"{SHIFTER}.power" in {c for c, _ in wanted}
    assert "→" in r.text()
    written = {(w.path, w.value) for w in lab.log}
    assert not wanted & written
    assert loop.backend.calibration == ()  # 模型也還沒換 / the model has not changed either
    before = len(sent)
    assert loop.step().status == "awaiting_approval"
    assert len(sent) == before
    loop.approve()
    done = loop.step()
    assert done.accepted
    assert done.fit is not None
    assert done.fit.twin_level == "V3"
    assert wanted <= {(w.path, w.value) for w in lab.log}
    # 確認只用一次：下一次循環重新詢問 / an approval is used once: the next loop asks again
    before = len(sent)
    assert loop.step().status == "awaiting_approval"
    assert len(sent) == before
    loop.discard()
    with pytest.raises(HardwareError, match="nothing is waiting"):
        loop.approve()


def test_ac_19_2_the_approver_sees_the_request_and_can_refuse(device: Device) -> None:
    seen: list[ApprovalRequest] = []

    def approver(request: ApprovalRequest) -> bool:
        seen.append(request)
        return request.stage == "measure"

    loop, lab, _ = _guarded(device, approver=approver)
    r = loop.step()
    assert [s.stage for s in seen] == ["measure", "apply"]
    assert r.status == "awaiting_approval"
    assert not {(c.control, c.new) for c in seen[1].changes} & {(w.path, w.value) for w in lab.log}
    # 掃描結束後加熱器回到原本的值 / the heaters are back where they were after the scans
    last = {w.path: w.value for w in lab.log if w.path.endswith(".power")}
    assert set(last.values()) <= {0.0} | {c.old for c in seen[1].changes}
    assert len({s.id for s in seen}) == 2
    changed = replace(seen[1], changes=(replace(seen[1].changes[0], new=0.05),))
    assert changed.id != seen[1].id


def test_ac_19_2_the_driver_layer_refuses_writes_outside_the_approval(device: Device) -> None:
    loop, lab, sent = _guarded(device)
    path = f"{SHIFTER}.power"
    with (
        loop._writes(lambda p, v: p == path and v == 0.01),
        pytest.raises(HardwareError) as err,
    ):
        apply_control(lab.drivers, path, 0.02)
    assert err.value.code == "HW-E009"
    assert sent == []
    with loop._writes(lambda p, v: p == path and v == 0.01):
        apply_control(lab.drivers, path, 0.01)
    assert sent
    sent.clear()
    with pytest.raises(HardwareError, match="HW-E009"):  # 循環的確認只在循環中有效 / it ends with the loop
        apply_control(lab.drivers, path, 0.01)
    assert sent == []
    lab.approve(lambda _text: True)  # 使用者自己的操作另外確認 / the user's own work has its own approval
    apply_control(lab.drivers, path, 0.02)
    assert sent


def test_ac_19_2_real_instruments_always_need_a_person(device: Device) -> None:
    lab, sent = _real_lab(device)
    backend = RealBackend(device, lab.drivers)
    with pytest.raises(HardwareError, match="simulated labs only") as err:
        ClosedLoopCalibrator(backend, backend.twin(), ["mzi_fringe"], _circuits(), 0.01, False)
    assert err.value.code == "HW-E009"
    assert sent == []


def test_ac_19_2_a_failed_loop_still_switches_real_heaters_off(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """還原不需要另外確認 / putting the controls back needs no approval of its own."""
    loop, lab, _ = _guarded(device, approver=lambda _request: True)
    monkeypatch.setattr(loop.backend.drivers.detectors, "get_timestamps", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        loop.step()
    power = [r.value for r in lab.log if r.path == f"{SHIFTER}.power"]
    assert max(power) > 0.0
    assert power[-1] == 0.0
    assert loop.backend.touched == ()


def test_ac_19_2_real_instruments_need_safety_limits(device: Device) -> None:
    raw = MockLab(device)

    class Bare(type(raw.drivers.timing)):  # type: ignore[misc]
        def identify(self) -> dict[str, str]:
            return {"source": "hardware"}

    backend = RealBackend(device, replace(raw.drivers, timing=Bare(raw._lab)))
    with pytest.raises(HardwareError) as err:
        ClosedLoopCalibrator(backend, backend.twin(), "all", _circuits())
    assert err.value.code == "HW-E001"


# ---------------------------------------------------------------------------------- AC-19.3
def test_ac_19_3_every_loop_is_a_version_with_a_time_stamp(drifted: dict[str, Any]) -> None:
    loop, folder = drifted["loop"], drifted["folder"]
    n = sum(len(r) for r in drifted["rounds"])
    entries = loop.history.entries
    assert [e.version for e in entries] == list(range(n + 1))
    assert entries[0].status == "initial"
    times = [e.when for e in entries]
    assert times == sorted(times)
    assert times[-1] - times[1] >= dt.timedelta(hours=10)
    for e in entries[1:]:
        entry = e.overlays[-1].entries[f"{SHIFTER}.offset"]
        assert entry["calibrated_at"] == e.at  # type: ignore[index, call-overload]
        for name in ("overlay_0.yaml", "report.json", "data/manifest.json"):
            assert (folder / f"{e.version:04d}" / name).is_file()


def test_ac_19_3_any_version_can_be_restored(drifted: dict[str, Any], device: Device, tmp_path: Path) -> None:
    lab, folder = drifted["lab"], drifted["folder"]
    copy = tmp_path / "history"
    for f in folder.rglob("*"):
        if f.is_file():
            (copy / f.relative_to(folder)).parent.mkdir(parents=True, exist_ok=True)
            (copy / f.relative_to(folder)).write_bytes(f.read_bytes())
    history = CalibrationHistory(copy)  # 另一個行程讀同一份紀錄 / another process reads the same history
    loop = _loop(lab, device, history=history)
    circuit = _circuits()[0]
    controls = {}
    for e in history.entries:
        loop.rollback(e.version)
        controls[e.version] = loop.backend.controls(circuit)[f"{SHIFTER}.power"]
        assert loop.history.active == e
        assert loop.backend.model.twin_level == ("V1" if e.version == 0 else "V3-mock")
    assert len(set(controls.values())) == len(controls)
    loop.rollback(1)
    again = CalibrationHistory(copy)
    assert again.active is not None
    assert again.active.version == 1
    assert again.next_version() == max(controls) + 1  # 回復後不重用編號 / numbers are never reused
    assert again.entries == history.entries
    for f in folder.rglob("*"):  # 已寫出的版本不變 / written versions stay as they were
        if f.is_file() and f.name != "history.jsonl":
            assert (copy / f.relative_to(folder)).read_bytes() == f.read_bytes()
    with pytest.raises(HardwareError, match="no version 99"):
        loop.rollback(99)
    (copy / "history.jsonl").write_text('{"event": "commit"}\n', encoding="utf-8")
    with pytest.raises(HardwareError, match="HW-E008"):
        CalibrationHistory(copy)


# ---------------------------------------------------------------------------------- AC-19.4
def test_ac_19_4_the_measured_drift_sets_the_next_calibration(drifted: dict[str, Any]) -> None:
    loop, truth = drifted["loop"], reveal(drifted["lab"])
    s = drifted["rounds"][-1][-1].schedule
    assert s is not None
    rate = s.rates[f"{SHIFTER}.offset"]
    assert abs(rate.rate - truth.drift_rad_per_s[SHIFTER]) < 4 * rate.sigma
    assert (s.reason, s.parameter) == ("drift", f"{SHIFTER}.offset")
    last = loop.history.entries[-1].when
    wait = (s.due_at - last).total_seconds()
    assert wait == pytest.approx(0.02 / abs(rate.rate), rel=1e-6)  # 容許相位 2τ / tolerated phase 2τ
    assert wait < loop.backend.device.calibration_validity_s
    assert s.is_due(loop.clock())  # 已過 5 小時 / five hours have passed


def _history(device: Device, points: list[tuple[float, float]], sigma: float = 1e-3) -> CalibrationHistory:
    """(小時, 相位) → 校正紀錄 / (hours, phase) → a calibration history."""
    h = CalibrationHistory()
    base = RealBackend(device, MockLab(device).drivers)
    for hours, value in points:
        at = T0 + dt.timedelta(hours=hours)
        name = f"{SHIFTER}.offset"
        stamp = at.strftime("%Y-%m-%dT%H:%M:%SZ")
        raw = {"value": value, "uncertainty": sigma, "unit": "rad", "calibrated_at": stamp, "routine": "x"}
        from qcsope.hardware.overlays import Overlay

        ov = Overlay("calibration", {name: raw}, design_hash=base.device.design_hash(), origin="mocklab")
        fit = FitReport({name: Estimate(value, sigma, "rad", "mzi_fringe")}, {}, {}, "V3-mock")
        h.commit(at, "accepted", True, (ov,), fit)
    return h


def test_ac_19_4_expiry_coincides_with_qhdl_w003(device: Device) -> None:
    tracker = DriftTracker(device.calibration_validity_s, 0.01)
    empty = tracker.schedule(CalibrationHistory(), T0)
    assert (empty.reason, empty.due_at) == ("uncalibrated", T0)
    h = _history(device, [(0.0, 0.5)])
    s = tracker.schedule(h, T0)
    assert s.reason == "expiry"
    active = h.active
    assert active is not None
    model = device.realize(0).known()
    for shift, stale in ((-1, False), (1, True)):
        rd = model.with_calibration(active.overlays[0], s.due_at + dt.timedelta(seconds=shift))
        assert ("QHDL-W003" in {d.code for d in rd.diagnostics}) == stale


def test_ac_19_4_noise_is_not_drift_and_phases_wrap(device: Device) -> None:
    tracker = DriftTracker(device.calibration_validity_s, 0.01)
    noisy = tracker.schedule(_history(device, [(0, 0.500), (1, 0.501), (2, 0.4995), (3, 0.5005)]), T0)
    assert noisy.reason == "expiry"
    # 跨過 ±π 仍是 +0.05 rad/h / crossing ±π is still +0.05 rad/h
    pts = [(h, math.remainder(3.1 + 0.05 * h, 2 * math.pi)) for h in range(4)]
    s = tracker.schedule(_history(device, pts), T0)
    assert s.reason == "drift"
    assert s.rates[f"{SHIFTER}.offset"].rate * HOUR == pytest.approx(0.05, rel=1e-3)
    assert (s.due_at - T0).total_seconds() == pytest.approx((3 + 0.02 / 0.05) * HOUR, rel=1e-3)


# ---------------------------------------------------------------------------------- CLI
def test_ac_19_cli_run_status_and_rollback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ["--device", str(CHIP), "--history", str(tmp_path / "h")]
    fast = ["--routines", "mzi_fringe"]
    monkeypatch.setattr("builtins.input", lambda _p: "no")
    assert main(["loop", "run", *args, *fast]) == 1
    assert "waiting for approval" in capsys.readouterr().out
    answers = iter(["yes", "yes"])
    monkeypatch.setattr("builtins.input", lambda _p: next(answers))
    assert main(["loop", "run", *args, *fast]) == 0
    assert "accepted" in capsys.readouterr().out
    assert main(["loop", "status", *args]) == 0
    assert "*    1" in capsys.readouterr().out
    assert main(["loop", "rollback", *args, "--version", "0"]) == 0
    assert main(["loop", "status", *args]) == 0
    assert "*    0" in capsys.readouterr().out


def test_ac_19_cli_auto_is_refused_on_real_instruments(
    device: Device, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab, sent = _real_lab(device)
    monkeypatch.setattr("qcsope.integration.drivers.open_lab", lambda _d: lab)
    assert main(["loop", "run", "--device", str(CHIP), "--history", str(tmp_path / "h"), "--auto"]) != 0
    out = capsys.readouterr()
    assert "HW-E009" in out.out + out.err
    assert sent == []

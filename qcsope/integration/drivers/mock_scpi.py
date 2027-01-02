"""模擬儀器的驅動 ``mock-scpi-*``：僅供離線模擬測試，不是任何廠商的協定（spec §12.6.4 規則 6，AC-18.2）。

Drivers of the simulated instruments, ``mock-scpi-*``: for offline simulation and tests only, not the protocol
of any vendor (spec §12.6.4 rule 6, AC-18.2).

替代資料包的六類儀器都說這個自訂的文字協定，位址只能是 ``sim://`` 或本機的 TCP 埠（``offline_only``）。真實的雷射、電源與
加熱器用 ``qcodes-*``（:mod:`~qcsope.integration.drivers.qcodes_adapter`），時間標記器、FPGA 與馬達用廠商 SDK 的外掛
（docs/hardware.md）。
The six instrument classes of the stand-in pack speak this made-up text protocol, at ``sim://`` addresses or TCP
ports of this computer only (``offline_only``). Real lasers, supplies and heaters use ``qcodes-*``
(:mod:`~qcsope.integration.drivers.qcodes_adapter`); time taggers, FPGAs and motors use plug-ins on the SDKs of
their vendors (docs/hardware.md).

協定（每行一個指令；ch 是儀器通道）/ protocol (one command per line; ch is the instrument channel)::

    *IDN?  *OPC?  SYST:ERR?                         身分、完成、錯誤佇列 / identity, done, error queue
    SOUR<ch>:POW <W>        SOUR<ch>:POW?           雷射、加熱器 / laser, heater
    OUTP<ch> ON|OFF         OUTP<ch>?               雷射輸出 / laser emission
    SOUR<ch>:VOLT <V>       SOUR<ch>:VOLT?          EO 調變器、Stark 調諧 / EO modulator, Stark tuning
    MOV<ch>:ANG <deg>       MOV<ch>:ANG?  MOV<ch>:BUSY?   旋轉台 / rotation mount
    MOV<ch>:POS <mm>        MOV<ch>:POS?  MOV<ch>:BUSY?   平移台 / translation stage
    ACQ:STAR  ACQ:STOP  COUN?  TAGS?                時間標記器 / time tagger
    SEQ:LOAD <PIR JSON>  FF:LOAD <JSON>  SWIT<ch>:PATT <JSON>  TRIG <n>  SYNC  WAIT <s>   FPGA

每次寫入後讀取錯誤佇列；非零即 HW-E003。
The error queue is read after every write; non-zero is HW-E003.
"""

from __future__ import annotations

import base64
import contextlib
import json
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.drivers import (
    DelayStageDriver,
    DriverSet,
    EODriver,
    FFRule,
    HeaterDriver,
    LaserDriver,
    PhotonDetectorDriver,
    SourceTuningDriver,
    SwitchDriver,
    TimeTagStream,
    TimingController,
    WaveplateDriver,
)
from qcsope.compiler.pir import PhysicalIR
from qcsope.errors import HardwareError, QCSOPEError, choices
from qcsope.integration.drivers.plugin import DriverPlugin, Simulator
from qcsope.integration.drivers.transport import Transport, transport_error
from qcsope.results.events import CAUSE_UNKNOWN, EventBatch

__all__ = [
    "MockScpiDelayStage",
    "MockScpiFpga",
    "MockScpiHeater",
    "MockScpiLaser",
    "MockScpiRotationStage",
    "MockScpiTimeTagger",
    "MockScpiVoltageSource",
]


#: 錯誤佇列最多讀這麼多筆 / at most this many entries are read from the error queue
_ERROR_QUEUE = 32


def _no_error(answer: str) -> bool:
    return answer.split(",", 1)[0].strip() in ("0", "+0")


# ---------------------------------------------------------------------------- instrument side of the driver
class _Scpi:
    """指令與回應的共同處理 / shared handling of commands and answers."""

    def __init__(self, transport: Transport, config: Mapping[str, Any]) -> None:
        self._t = transport
        self._timeout_s = float(config.get("timeout_s", 5.0))
        self._channels = {str(k): str(v) for k, v in (config.get("channels") or {}).items()}
        self._fresh = True

    def ask(self, cmd: str, timeout_s: float | None = None) -> str:
        raw = self._t.query(cmd.encode("utf-8"), self._timeout_s if timeout_s is None else timeout_s)
        try:
            return raw.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise self.garbled(cmd, repr(raw[:40])) from exc

    def send(self, cmd: str) -> None:
        if self._fresh:  # 連線前留下的錯誤不是這個指令造成的 / errors from before the connection are not ours
            self._clear_errors()
            self._fresh = False
        self._t.write(cmd.encode("utf-8"))
        err = self.ask("SYST:ERR?")
        if not _no_error(err):
            with contextlib.suppress(HardwareError):
                self._clear_errors()  # 其餘的不能算到下一個指令 / the rest must not be blamed on the next one
            raise transport_error(
                self._t.address,
                f"儀器回報錯誤 {err}（{cmd[:60]}）",
                f"instrument error {err} ({cmd[:60]})",
                "錯誤號碼的意義見儀器手冊；常見的原因是通道號碼不存在、數值超出此型號的範圍，或輸出被聯鎖",
                "the instrument's manual explains the number; common causes are a channel that does not exist, a "
                "value outside the range of this model, or an interlocked output",
            )

    def _clear_errors(self) -> None:
        for _ in range(_ERROR_QUEUE):
            if _no_error(self.ask("SYST:ERR?")):
                return

    def number(self, cmd: str) -> float:
        ans = self.ask(cmd)
        try:
            value = float(ans)
        except ValueError as exc:
            raise self.garbled(cmd, ans) from exc
        if not math.isfinite(value):
            raise self.garbled(cmd, ans)
        return value

    def garbled(self, cmd: str, ans: str) -> HardwareError:
        return transport_error(
            self._t.address,
            f"'{cmd[:40]}' 的回應無法解讀：{ans[:60]}",
            f"cannot interpret the answer to '{cmd[:40]}': {ans[:60]}",
            "確認實驗室檔的 driver 與儀器型號相符，且沒有其他程式使用同一條連線",
            "check that the driver in the lab file matches the instrument model and that no other program uses "
            "the same connection",
        )

    def ch(self, channel: str) -> str:
        if channel not in self._channels:
            raise HardwareError(
                "HW-E010",
                f"實驗室檔沒有 '{channel}' 的儀器通道",
                f"the lab file maps no instrument channel to '{channel}'",
                f"在實驗室檔這台儀器的 channels 加上 {channel}: <儀器通道>；目前有："
                f"{choices(self._channels, channel)}",
                f"add {channel}: <instrument channel> to the channels of this instrument in the lab file; "
                f"now present: {choices(self._channels, channel)}",
            )
        return self._channels[channel]


class _LaserDriver(_Scpi, LaserDriver):
    def set_power(self, channel: str, watts: float) -> None:
        self.send(f"SOUR{self.ch(channel)}:POW {float(watts)!r}")

    def get_power(self, channel: str) -> float:
        return self.number(f"SOUR{self.ch(channel)}:POW?")

    def set_emission(self, channel: str, on: bool) -> None:
        self.send(f"OUTP{self.ch(channel)} {'ON' if on else 'OFF'}")

    def get_emission(self, channel: str) -> bool:
        return self.number(f"OUTP{self.ch(channel)}?") != 0.0


class _HeaterDriver(_Scpi, HeaterDriver):
    def connect(self, address: str) -> None:
        del address  # 連線由 transport 負責 / the transport is already open

    def set_power(self, channel: str, watts: float) -> None:
        self.send(f"SOUR{self.ch(channel)}:POW {float(watts)!r}")

    def get_power(self, channel: str) -> float:
        return self.number(f"SOUR{self.ch(channel)}:POW?")


class _VoltageDriver(_Scpi, EODriver, SourceTuningDriver):
    def set_voltage(self, channel: str, volts: float) -> None:
        self.send(f"SOUR{self.ch(channel)}:VOLT {float(volts)!r}")

    def get_voltage(self, channel: str) -> float:
        return self.number(f"SOUR{self.ch(channel)}:VOLT?")


class _Motion(_Scpi):
    def __init__(self, transport: Transport, config: Mapping[str, Any]) -> None:
        super().__init__(transport, config)
        self._move_timeout_s = float(config.get("move_timeout_s", 60.0))

    def settle(self, channel: str, timeout_s: float) -> None:
        end = time.monotonic() + timeout_s
        while self.number(f"MOV{channel}:BUSY?") != 0.0:
            if time.monotonic() > end:
                raise transport_error(
                    self._t.address,
                    f"通道 {channel} 在 {timeout_s:g} s 內沒有到位",
                    f"channel {channel} did not arrive within {timeout_s:g} s",
                    "確認馬達已啟用、歸零且沒有卡住；行程較長時加大 timeout_s（實驗室檔的 move_timeout_s）",
                    "check that the motor is enabled, homed and not blocked; allow a larger timeout_s "
                    "(move_timeout_s in the lab file) for a long travel",
                )
            time.sleep(0.02)


class _MountDriver(_Motion, WaveplateDriver):
    def __init__(self, transport: Transport, config: Mapping[str, Any]) -> None:
        super().__init__(transport, config)
        self._c = str(config["channel"])

    def connect(self, port: str) -> None:
        del port

    def set_angle(self, rad: float) -> None:
        self.move_to(rad)
        self.wait_until_ready(self._move_timeout_s)

    def get_angle(self) -> float:
        return math.radians(self.number(f"MOV{self._c}:ANG?"))

    def move_to(self, rad: float) -> None:
        self.send(f"MOV{self._c}:ANG {float(math.degrees(rad))!r}")

    def wait_until_ready(self, timeout_s: float) -> None:
        self.settle(self._c, timeout_s)


class _DelayDriver(_Motion, DelayStageDriver):
    def set_position(self, channel: str, meters: float) -> None:
        self.send(f"MOV{self.ch(channel)}:POS {1e3 * float(meters)!r}")
        self.settle(self.ch(channel), self._move_timeout_s)

    def get_position(self, channel: str) -> float:
        return 1e-3 * self.number(f"MOV{self.ch(channel)}:POS?")


class _TaggerDriver(_Scpi, PhotonDetectorDriver):
    def start(self) -> None:
        self.send("ACQ:STAR")

    def stop(self) -> None:
        self.send("ACQ:STOP")

    def get_counts(self) -> Mapping[str, int]:
        by_input = self._json("COUN?")
        out = {}
        for d, c in self._channels.items():
            n = by_input.get(c, 0)
            try:
                out[d] = int(n)
                if out[d] != float(n) or out[d] < 0:
                    raise ValueError(n)
            except (TypeError, ValueError, OverflowError) as exc:
                raise self.garbled("COUN?", f"{c}: {n!r}") from exc
        return out

    def get_timestamps(self) -> TimeTagStream:
        doc = self._json("TAGS?")
        names = {c: d for d, c in self._channels.items()}
        try:
            cols = [np.frombuffer(base64.b64decode(doc[k]), dtype) for k, dtype in _COLUMNS]
            table = tuple(names.get(str(c), f"input:{c}") for c in doc["inputs"])
            n, slot = int(doc["shots"]), float(doc["slot_s"])
        except (KeyError, TypeError, ValueError) as exc:
            raise self.garbled("TAGS?", str(exc)) from exc
        shot, det, t = cols
        in_range = det.size == 0 or (int(det.min()) >= 0 and int(det.max()) < len(table))
        if not (shot.size == det.size == t.size) or not in_range:
            raise self.garbled("TAGS?", "column lengths")
        # 真實儀器不知道點擊的成因 / a real instrument does not know what caused a click
        cause = np.full(shot.size, CAUSE_UNKNOWN, np.int8)
        return EventBatch(shot.astype(np.int64), det.astype(np.int32), t.astype(float), cause, table, n, slot)

    def _json(self, cmd: str) -> dict[str, Any]:
        ans = self.ask(cmd)
        try:
            doc = json.loads(ans)
        except ValueError as exc:
            raise self.garbled(cmd, ans) from exc
        if not isinstance(doc, dict):
            raise self.garbled(cmd, ans)
        return doc


class _FpgaDriver(_Scpi, TimingController, SwitchDriver):
    def __init__(self, transport: Transport, config: Mapping[str, Any]) -> None:
        super().__init__(transport, config)
        self._period_s = 12.5e-9

    def configure_sequence(self, pir: PhysicalIR) -> None:
        self._period_s = pir.slot_s * (1 + max((i.slot for i in pir.instructions), default=0))
        self.send("SEQ:LOAD " + json.dumps(pir.to_json(), ensure_ascii=False))

    def load_feedforward(self, rules: Sequence[FFRule]) -> None:
        self.send("FF:LOAD " + json.dumps([[r.condition, r.action] for r in rules], ensure_ascii=False))

    def load_sequence(self, channel: str, slots: NDArray[np.int64], states: NDArray[np.float64]) -> None:
        body = {"slots": [int(s) for s in slots], "states": [float(x) for x in states]}
        self.send(f"SWIT{self.ch(channel)}:PATT {json.dumps(body)}")

    def trigger(self, n_shots: int = 1) -> None:
        self.send(f"TRIG {int(n_shots)}")
        self._done(2.0 * n_shots * self._period_s)

    def synchronize(self) -> None:
        self.send("SYNC")
        self._done(0.0)

    def wait(self, seconds: float) -> None:
        self.send(f"WAIT {float(seconds)!r}")
        self._done(float(seconds))

    def identify(self) -> Mapping[str, str]:
        return {"lab": self.ask("*IDN?")}

    def _done(self, expected_s: float) -> None:
        ans = self.ask("*OPC?", self._timeout_s + expected_s)
        if ans not in ("1", "+1"):
            raise self.garbled("*OPC?", ans)


_COLUMNS = (("shot", "<i8"), ("input", "<i4"), ("t_s", "<f8"))


# ---------------------------------------------------------------------------- protocol simulators
class _ScpiSimulator(Simulator):
    """SCPI 端：把指令轉給 ``backing`` 的驅動 / the SCPI side: commands go to the ``backing`` drivers."""

    def __init__(self, name: str, backing: DriverSet, config: Mapping[str, Any]) -> None:
        self._name = name
        self._lab = backing
        self._logical = {str(v): str(k) for k, v in (config.get("channels") or {}).items()}
        self._inputs = {str(k): str(v) for k, v in (config.get("channels") or {}).items()}
        self._errors: list[str] = []

    def handle(self, cmd: bytes) -> bytes | None:
        text = cmd.decode("utf-8").strip()
        head, _, arg = text.partition(" ")
        if head == "*IDN?":
            return f"QCSOPE,{self._name}-SIM,0,1.0".encode()
        if head == "SYST:ERR?":
            return (self._errors.pop(0) if self._errors else '0,"No error"').encode()
        if head == "*OPC?":
            return b"1"
        m = re.fullmatch(r"([A-Z]+)(\w*?)((?::[A-Z]+)?\??)", head)
        try:
            if m is None:
                raise KeyError(head)
            answer = self._dispatch(m.group(1) + m.group(3), m.group(2), arg)
        except KeyError:
            self._errors.append('-113,"Undefined header"')
            return b"" if head.endswith("?") else None
        except (ValueError, QCSOPEError) as exc:
            self._errors.append(f'-200,"{str(exc).splitlines()[0]}"')
            return b"" if head.endswith("?") else None
        return None if answer is None else answer.encode("utf-8")

    def _channel(self, ch: str) -> str:
        return self._logical[ch]

    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        raise KeyError(verb)


def _set_get(
    verb: str, name: str, arg: str, setter: Callable[[float], None], getter: Callable[[], float]
) -> str | None:
    if verb == name:
        setter(float(arg))
        return None
    if verb == f"{name}?":
        return repr(float(getter()))
    raise KeyError(verb)


def _present(driver: Any) -> Any:
    if driver is None:
        raise ValueError("not connected")
    return driver


class _LaserSim(_ScpiSimulator):
    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        d, c = _present(self._lab.laser), self._channel(ch)
        if verb == "OUTP":
            d.set_emission(c, {"ON": True, "OFF": False}[arg])
            return None
        if verb == "OUTP?":
            return str(int(d.get_emission(c)))
        return _set_get(verb, "SOUR:POW", arg, lambda v: d.set_power(c, v), lambda: d.get_power(c))


class _HeaterSim(_ScpiSimulator):
    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        d, c = _present(self._lab.heater), self._channel(ch)
        return _set_get(verb, "SOUR:POW", arg, lambda v: d.set_power(c, v), lambda: d.get_power(c))


class _VoltageSim(_ScpiSimulator):
    def __init__(self, name: str, backing: DriverSet, config: Mapping[str, Any]) -> None:
        super().__init__(name, backing, config)
        self._tuning = set(config.get("tuning_channels") or ())

    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        c = self._channel(ch)
        d = _present(self._lab.tuning if c in self._tuning else self._lab.eo)
        return _set_get(verb, "SOUR:VOLT", arg, lambda v: d.set_voltage(c, v), lambda: d.get_voltage(c))


class _MountSim(_ScpiSimulator):
    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        d = self._lab.waveplates[self._channel(ch)]
        if verb == "MOV:BUSY?":
            return "0"
        return _set_get(
            verb,
            "MOV:ANG",
            arg,
            lambda v: d.set_angle(math.radians(v)),
            lambda: math.degrees(d.get_angle()),
        )


class _DelaySim(_ScpiSimulator):
    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        d, c = _present(self._lab.delay), self._channel(ch)
        if verb == "MOV:BUSY?":
            return "0"
        return _set_get(
            verb,
            "MOV:POS",
            arg,
            lambda v: d.set_position(c, 1e-3 * v),
            lambda: 1e3 * d.get_position(c),
        )


class _TaggerSim(_ScpiSimulator):
    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        d = self._lab.detectors
        if verb == "ACQ:STAR":
            d.start()
            return None
        if verb == "ACQ:STOP":
            d.stop()
            return None
        if verb == "COUN?":
            return json.dumps({self._inputs[k]: v for k, v in d.get_counts().items() if k in self._inputs})
        if verb == "TAGS?":
            ev = d.get_timestamps()
            keep = np.array([n in self._inputs for n in ev.detector_table], bool)
            sel = keep[ev.detector] if ev.detector.size else np.zeros(0, bool)
            col = np.cumsum(keep) - 1
            data = (ev.shot[sel], col[ev.detector[sel]], ev.t_click_s[sel])
            doc: dict[str, Any] = {
                "shots": ev.n_shots,
                "slot_s": ev.slot_s,
                "inputs": [self._inputs[n] for n in ev.detector_table if n in self._inputs],
            }
            for (key, dtype), x in zip(_COLUMNS, data, strict=True):
                doc[key] = base64.b64encode(np.asarray(x).astype(dtype).tobytes()).decode("ascii")
            return json.dumps(doc)
        raise KeyError(verb)


class _FpgaSim(_ScpiSimulator):
    def _dispatch(self, verb: str, ch: str, arg: str) -> str | None:
        t = self._lab.timing
        if verb == "SEQ:LOAD":
            t.configure_sequence(PhysicalIR.from_json(json.loads(arg)))
        elif verb == "FF:LOAD":
            t.load_feedforward([FFRule(str(c), str(a)) for c, a in json.loads(arg)])
        elif verb == "SWIT:PATT":
            body = json.loads(arg)
            slots, states = np.array(body["slots"], np.int64), np.array(body["states"], float)
            _present(self._lab.switch).load_sequence(self._channel(ch), slots, states)
        elif verb == "TRIG":
            t.trigger(int(arg))
        elif verb == "SYNC":
            t.synchronize()
        elif verb == "WAIT":
            t.wait(float(arg))
        else:
            raise KeyError(verb)
        return None


# ---------------------------------------------------------------------------- plug-ins
class _ScpiPlugin(DriverPlugin):
    version = "1.0"
    offline_only = True
    _driver: Callable[[Transport, Mapping[str, Any]], Any]
    _sim: type[_ScpiSimulator]

    def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
        return type(self)._driver(transport, config)

    def simulator(self, backing: DriverSet, config: Mapping[str, Any]) -> Simulator:
        return self._sim(self.name.upper(), backing, config)


class MockScpiLaser(_ScpiPlugin):
    """雷射：平均功率與輸出開關 / laser: average power and emission."""

    name = "mock-scpi-laser"
    supported_parts = ("QCSOPE-StandIn:LASER-*",)
    implements = (LaserDriver,)
    _driver = _LaserDriver
    _sim = _LaserSim


class MockScpiVoltageSource(_ScpiPlugin):
    """電壓源：EO 調變器與量子點 Stark 調諧 / voltage source: EO modulators and quantum-dot Stark tuning."""

    name = "mock-scpi-voltage"
    supported_parts = ("QCSOPE-StandIn:EOM-*",)
    implements = (EODriver, SourceTuningDriver)
    _driver = _VoltageDriver
    _sim = _VoltageSim


class MockScpiHeater(_ScpiPlugin):
    """熱光相移器的多通道加熱器電源 / multi-channel heater supply of thermo-optic phase shifters."""

    name = "mock-scpi-heater"
    supported_parts = ("QCSOPE-StandIn:PS-THERMAL", "QCSOPE-StandIn:MZI-*")
    implements = (HeaterDriver,)
    _driver = _HeaterDriver
    _sim = _HeaterSim


class MockScpiRotationStage(_ScpiPlugin):
    """電動旋轉台 / motorised rotation mounts."""

    name = "mock-scpi-rotation"
    supported_parts = ("QCSOPE-StandIn:ROT-*",)
    implements = (WaveplateDriver,)
    _driver = _MountDriver
    _sim = _MountSim


class MockScpiDelayStage(_ScpiPlugin):
    """電動平移台（光程延遲）/ motorised translation stage (optical delay)."""

    name = "mock-scpi-delay"
    supported_parts = ("QCSOPE-StandIn:FREE-SPACE",)
    implements = (DelayStageDriver,)
    _driver = _DelayDriver
    _sim = _DelaySim


class MockScpiTimeTagger(_ScpiPlugin):
    """單光子探測器的時間標記器 / time tagger of the single-photon detectors."""

    name = "mock-scpi-tagger"
    supported_parts = ("QCSOPE-StandIn:TAGGER-*",)
    implements = (PhotonDetectorDriver,)
    _driver = _TaggerDriver
    _sim = _TaggerSim


class MockScpiFpga(_ScpiPlugin):
    """FPGA 時序控制器：序列、feed-forward、主動開關 / FPGA timing: sequence, feed-forward, active switches."""

    name = "mock-scpi-fpga"
    supported_parts = ("QCSOPE-StandIn:FPGA-*",)
    implements = (TimingController, SwitchDriver)
    _driver = _FpgaDriver
    _sim = _FpgaSim

"""QCoDeS 轉接外掛：真實的雷射、電源、加熱器、溫控器與光功率計（spec §12.6.4 規則 6；extra ``[lab]``）。

QCoDeS adapter plug-ins: real lasers, supplies, heaters, temperature controllers and power meters (spec §12.6.4
rule 6; extra ``[lab]``)::

    driver           介面 interface                 options 中的量 / quantities among the options
    qcodes-laser     LaserDriver                   power、emission
    qcodes-voltage   EODriver、SourceTuningDriver  voltage
    qcodes-heater    HeaterDriver                  power；或 voltage、measured_voltage、measured_current 與 resistance
    qcodes-monitor   MonitorDriver（唯讀 read only） readings：名稱 → 量 / name → quantity

每個量是 QCoDeS 類別的一個參數，或儀器手冊上的指令；``{ch}`` 是儀器通道 / a quantity is a parameter of a QCoDeS class
or a pair of commands from the instrument's manual; ``{ch}`` is the instrument channel::

    options:
      instrument: qcodes.instrument_drivers.Keysight:KeysightN6705B
      voltage: "ch{ch}.source_voltage"
      measured_voltage: "ch{ch}.voltage"
      measured_current: "ch{ch}.current"
      resistance: {1: 812, 2: 790}                                 # Ω

    options:
      power: {set: "SOUR{ch}:POW {value:.6f}", get: "SOUR{ch}:POW?", unit: mW}
      emission: {set: "OUTP{ch} {value}", get: "OUTP{ch}?", states: ["0", "1"]}    # 關、開 / off, on

單位取自 QCoDeS 參數，或寫在 ``unit``。位址是 ``sim://`` 時不看這些選項，改用模擬儀器的指令，所以同一份檔案只換位址就能離線
試跑。
The unit is that of the QCoDeS parameter, or the one given as ``unit``. At a ``sim://`` address these options are
not used: the commands are those of the simulated instrument, so the same file runs offline with other addresses.

繞不過安全檢查的原因 / why nothing gets around the safety checks:

* 位元組全部經過我們的 transport（逾時、HW-E003、中斷後丟棄連線）/ every byte goes through our transport (timeouts,
  HW-E003, connections dropped after an interrupt);
* QCoDeS 類別只有在受保護的寫入期間可以送指令，其餘時候（例如連線時）只能查詢，否則是 HW-E009；手冊確認過不改變輸出的指令列在
  ``allowed_commands`` / a QCoDeS class may send commands only during a guarded write; at any other time, such as
  while connecting, it may only ask, or it is HW-E009. Commands that the manual shows to change no output go under
  ``allowed_commands``;
* 沒有詢問儀器的讀值（QCoDeS 記住的上一次設定）不算讀回，是 HW-E010 / a value that QCoDeS remembers from the last
  setting, without asking the instrument, is no read-back: HW-E010.
"""

from __future__ import annotations

import importlib
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, TypeVar

from qcsope.backends.drivers import (
    DriverSet,
    EODriver,
    HeaterDriver,
    LaserDriver,
    MonitorDriver,
    SourceTuningDriver,
)
from qcsope.errors import HardwareError, QCSOPEError, choices
from qcsope.integration.drivers.mock_scpi import MockScpiHeater, MockScpiLaser, MockScpiVoltageSource
from qcsope.integration.drivers.plugin import DriverPlugin, Simulator
from qcsope.integration.drivers.transport import Transport, transport_error
from qcsope.units import parse_quantity

__all__ = ["QcodesHeater", "QcodesLaser", "QcodesMonitor", "QcodesVoltageSource"]

_T = TypeVar("_T")
#: 核心加進 config 的鍵，不是使用者的選項 / keys the core adds to the config, no options of the user
_CORE = frozenset({"channels", "tuning_channels"})
_COMMON = ("timeout_s", "instrument", "arguments", "allowed_commands")
#: 量 → 單位的量綱 / quantity → the dimension of its unit
_DIMENSION = {"power": "W", "voltage": "V", "measured_voltage": "V", "measured_current": "A"}
_READABLE = ("K", "W", "V", "A")
_PLACEHOLDER = re.compile(r"\{(?:ch|value(:[^{}]*)?)\}")
#: 同一個狀態的不同寫法 / different words for one state
_WORDS = {"ON": 1.0, "TRUE": 1.0, "OFF": 0.0, "FALSE": 0.0}


def _bad(address: str, zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
    return HardwareError("HW-E010", f"{address}：{zh}", f"{address}: {en}", hint_zh, hint_en)


class _Resource:
    """PyVISA 資源的替身，QCoDeS 由它讀寫；真正的連線是我們的 transport。
    Stands in for a PyVISA resource, which QCoDeS reads and writes; the real connection is our transport."""

    session = 0
    visalib = None
    read_termination: str | None = None
    timeout: float = 5000.0  # ms，PyVISA 的單位 / the unit of PyVISA

    def __init__(self, transport: Transport, allowed: frozenset[str]) -> None:
        self.resource_name = transport.address
        self._t = transport
        self._allowed = allowed
        self._crlf = False
        self.writing = False  # 正在執行受保護的寫入 / a guarded write is going on
        self.asked = 0  # 詢問過儀器的次數 / how often the instrument was asked

    @property
    def write_termination(self) -> str:
        return "\r\n" if self._crlf else "\n"

    @write_termination.setter
    def write_termination(self, end: str) -> None:
        if end not in ("\n", "\r\n"):
            raise _bad(
                self.resource_name,
                f"不支援以 {end!r} 結尾的指令",
                f"commands ending in {end!r} are not supported",
                "QCSOPE 的連線以換行結尾；這台儀器需要自己的驅動外掛（docs/hardware.md）",
                "the connections of QCSOPE end commands with a line feed; this instrument needs a driver "
                "plug-in of its own (docs/hardware.md)",
            )
        self._crlf = end == "\r\n"

    def _encoded(self, cmd: str) -> bytes:
        text = cmd.rstrip("\r\n")
        # 一行可以有多個指令，例如 "VOLT 5;*OPC?" / one line can hold several commands, e.g. "VOLT 5;*OPC?"
        asks = all("?" in part for part in re.split(r"[;\r\n]", text))
        if not (self.writing or asks or text in self._allowed):
            raise HardwareError(
                "HW-E009",
                f"{self.resource_name}：QCoDeS 驅動想在受保護的寫入以外送出 '{text}'，已擋下",
                f"{self.resource_name}: the QCoDeS driver wants to send '{text}' outside a guarded write; refused",
                "在儀器手冊查這個指令；確定它不改變任何輸出後，在實驗室檔這台儀器的 options 加上 "
                f"allowed_commands: ['{text}']",
                "look the command up in the manual of the instrument; once sure that it changes no output, add "
                f"allowed_commands: ['{text}'] to the options of this instrument in the lab file",
            )
        return (text + "\r" * self._crlf).encode("utf-8")

    def write(self, cmd: str) -> int:
        self._t.write(self._encoded(cmd))
        return len(cmd)

    def query(self, cmd: str, delay: float | None = None) -> str:
        del delay
        sent = self._encoded(cmd)
        self.asked += 1
        raw = self._t.query(sent, 1e-3 * self.timeout)
        try:
            return raw.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise _garbled(self.resource_name, cmd, repr(raw[:40])) from exc

    def close(self) -> None:
        """連線由 ``LabConnection`` 關閉 / the connection is closed by ``LabConnection``."""


def _garbled(address: str, what: str, answer: str) -> HardwareError:
    return transport_error(
        address,
        f"'{what[:60]}' 的回應無法解讀：{answer[:60]}",
        f"cannot interpret the answer to '{what[:60]}': {answer[:60]}",
        "核對實驗室檔的 options 與儀器手冊，並確認沒有其他程式使用同一條連線",
        "compare the options in the lab file with the manual of the instrument, and make sure that no other "
        "program uses the same connection",
    )


@dataclass(frozen=True, slots=True)
class _Quantity:
    """一個通道的一個量 / one quantity of one channel.

    Attributes:
        name: 量與通道，用於訊息 / the quantity and its channel, for messages.
        parameter: QCoDeS 參數 / the QCoDeS parameter.
        scale: 一個儀器單位是多少 SI / one unit of the instrument in SI.
        offset: 加上的 SI 值（°C → K）/ added in SI (°C → K).
        states: 開關的 (關, 開) 值 / the (off, on) values of a switch.
    """

    name: str
    resource: _Resource
    parameter: Any
    scale: float = 1.0
    offset: float = 0.0
    states: tuple[Any, Any] = (False, True)

    def set(self, value: float) -> None:
        self._send(value / self.scale)

    def get(self) -> float:
        got = self._ask()
        try:
            value = float(got) * self.scale + self.offset
        except (TypeError, ValueError) as exc:
            raise _garbled(self.resource.resource_name, self.name, str(got)) from exc
        if not math.isfinite(value):
            raise _garbled(self.resource.resource_name, self.name, str(got))
        return value

    def turn(self, on: bool) -> None:
        self._send(self.states[on])

    def is_on(self) -> bool:
        got = self._ask()
        off, on = (_state(s) == _state(got) for s in self.states)
        if off == on:
            raise _garbled(self.resource.resource_name, self.name, str(got))
        return on

    def _send(self, value: object) -> None:
        self.resource.writing = True
        try:
            _translated(self.resource.resource_name, self.name, lambda: self.parameter.set(value))
        finally:
            self.resource.writing = False

    def _ask(self) -> Any:
        before = self.resource.asked
        got = _translated(self.resource.resource_name, self.name, self.parameter.get)
        if self.resource.asked == before:
            raise _bad(
                self.resource.resource_name,
                f"{self.name} 的值來自 QCoDeS 的記憶，沒有詢問儀器，不能當作讀回",
                f"the value of {self.name} comes from the memory of QCoDeS, not from the instrument; it is no "
                "read-back",
                "改用會讀取儀器的參數，或以 get 寫出手冊上的查詢指令",
                "name a parameter that reads the instrument, or give the query of the manual as get",
            )
        return got


def _state(value: object) -> object:
    """可以互相比較的狀態：ON、"1"、"+1" 與 True 相同 / a state that compares equal for ON, "1", "+1" and True."""
    text = str(value).strip().upper()
    try:
        return _WORDS[text] if text in _WORDS else float(text)
    except ValueError:
        return text


def _translated(address: str, what: str, fn: Callable[[], _T]) -> _T:
    """執行 QCoDeS 的程式；它的例外都是 HW-E003 / run code of QCoDeS; its exceptions are HW-E003."""
    try:
        return fn()
    except HardwareError as exc:
        exc.args = exc.args[:1]  # QCoDeS 會在後面加字 / QCoDeS appends to it
        raise
    except Exception as exc:
        raise transport_error(
            address,
            f"{what}：QCoDeS 回報 {type(exc).__name__}: {exc}",
            f"{what}: QCoDeS reports {type(exc).__name__}: {exc}",
            "常見的原因：數值超出這個型號的範圍，或實驗室檔的 options 與儀器不符",
            "common causes: a value outside the range of this model, or options in the lab file that do not fit "
            "the instrument",
        ) from exc


class _Settings:
    """一台儀器在實驗室檔中的設定與它的 QCoDeS 物件 / the settings of an instrument in the lab file and its QCoDeS
    object.

    Args:
        quantities: 這個外掛使用的選項 / the options this plug-in uses.
        simulated: ``sim://`` 位址使用的選項 / the options used at a ``sim://`` address.
    """

    def __init__(
        self,
        transport: Transport,
        config: Mapping[str, Any],
        quantities: tuple[str, ...],
        simulated: Mapping[str, Any],
    ) -> None:
        self.address = transport.address
        self.channels = {str(k): str(v) for k, v in (config.get("channels") or {}).items()}
        options = {str(k): v for k, v in config.items() if k not in _CORE}
        known = (*_COMMON, *quantities)
        if unknown := sorted(set(options) - set(known)):
            raise _bad(
                self.address,
                f"不認得的 options：{unknown}",
                f"unknown options: {unknown}",
                f"可用：{choices(known, unknown[0])}",
                f"available: {choices(known, unknown[0])}",
            )
        timeout_s = float(options.get("timeout_s", 5.0))
        self.options = dict(simulated) if self.address.startswith("sim://") else options
        allowed = frozenset(str(c) for c in self.options.get("allowed_commands") or ())
        self._resource = _Resource(transport, allowed)
        self._instrument = self._open(timeout_s)

    def _open(self, timeout_s: float) -> Any:
        try:
            from qcodes.instrument import VisaInstrument
        except ImportError as exc:
            raise transport_error(
                self.address,
                "這個驅動需要 QCoDeS",
                "this driver needs QCoDeS",
                'pip install "qcsope[lab]"',
                'pip install "qcsope[lab]"',
            ) from exc
        where = self.options.get("instrument")
        cls: Any = VisaInstrument if where is None else self._class(str(where), VisaInstrument)
        # 位元組經過我們的 transport，所以不給 QCoDeS 位址 / the bytes go through our transport, so QCoDeS gets no address
        return _translated(
            self.address,
            str(where or "QCoDeS"),
            lambda: cls(
                f"qcsope_{id(self._resource):x}",
                None,
                resource=self._resource,
                timeout=timeout_s,
                device_clear=False,
                **dict(self.options.get("arguments") or {}),
            ),
        )

    def _class(self, where: str, base: type) -> Any:
        module, _, name = where.partition(":")
        try:
            found = getattr(importlib.import_module(module), name)
        except (ImportError, AttributeError, ValueError) as exc:
            raise _bad(
                self.address,
                f"找不到 QCoDeS 類別 '{where}'（{exc}）",
                f"cannot find the QCoDeS class '{where}' ({exc})",
                "寫成 模組:類別，例如 qcodes.instrument_drivers.Keithley:Keithley2450",
                "write module:class, e.g. qcodes.instrument_drivers.Keithley:Keithley2450",
            ) from exc
        if not (isinstance(found, type) and issubclass(found, base)):
            raise _bad(
                self.address,
                f"'{where}' 不是 QCoDeS 的 VisaInstrument",
                f"'{where}' is no VisaInstrument of QCoDeS",
                "以文字指令控制的儀器才能經由這個轉接；使用廠商 SDK 的儀器需要自己的外掛（docs/hardware.md）",
                "only instruments controlled with text commands go through this adapter; one that uses the SDK "
                "of its vendor needs a plug-in of its own (docs/hardware.md)",
            )
        return found

    def channel(self, channel: str) -> str:
        if channel not in self.channels:
            raise _bad(
                self.address,
                f"實驗室檔沒有 '{channel}' 的儀器通道",
                f"the lab file maps no instrument channel to '{channel}'",
                f"在這台儀器的 channels 加上 {channel}: <儀器通道>；目前有：{choices(self.channels, channel)}",
                f"add {channel}: <instrument channel> to the channels of this instrument; now present: "
                f"{choices(self.channels, channel)}",
            )
        return self.channels[channel]

    def per_channel(self, name: str, *, writes: bool) -> dict[str, _Quantity]:
        """元件通道 → 這個量 / component channel → this quantity."""
        if name not in self.options:
            raise _bad(
                self.address,
                f"options 缺少 {name}",
                f"the options lack {name}",
                f'寫出 QCoDeS 參數或手冊上的指令，例如 {name}: {{set: "...{{ch}} {{value}}", get: "...{{ch}}?"}}',
                "give a QCoDeS parameter or the commands of the manual, e.g. "
                f'{name}: {{set: "...{{ch}} {{value}}", get: "...{{ch}}?"}}',
            )
        return {
            c: self.quantity(name, self.options[name], ch, (_DIMENSION.get(name, ""),), writes=writes)
            for c, ch in self.channels.items()
        }

    def quantity(
        self, name: str, raw: object, ch: str, dimensions: tuple[str, ...], *, writes: bool
    ) -> _Quantity:
        """一個通道的量；``dimensions`` 為空字串時是開關 / the quantity of one channel; an empty dimension means a
        switch."""
        spec = {"parameter": raw} if isinstance(raw, str) else raw
        keys = ("parameter", "set", "get", "unit", "states")
        if (
            not isinstance(spec, Mapping)
            or not set(spec) <= set(keys)
            or ("parameter" in spec) == ("get" in spec)
            or (writes and "parameter" not in spec and "set" not in spec)
        ):
            raise _bad(
                self.address,
                f"{name} 的寫法不對：{raw!r}",
                f"{name} is malformed: {raw!r}",
                '寫 QCoDeS 參數的名稱，例如 "ch{ch}.source_voltage"，或 {set: "VOLT{ch} {value}", get: "VOLT{ch}?", '
                "unit: V}",
                'write the name of a QCoDeS parameter, e.g. "ch{ch}.source_voltage", or {set: "VOLT{ch} {value}", '
                'get: "VOLT{ch}?", unit: V}',
            )
        label = f"{name}[{ch}]" if ch else name
        switch = dimensions == ("",)
        if "parameter" in spec:
            parameter = self._named(label, str(spec["parameter"]).replace("{ch}", ch), writes)
            states = (False, True)
        else:
            parameter = self._commanded(label, ch, spec, writes)
            states = ("OFF", "ON")  # type: ignore[assignment]
        if switch:
            return _Quantity(
                label, self._resource, parameter, states=self._states(label, spec.get("states"), states)
            )
        scale, offset = self._unit(label, str(spec.get("unit") or parameter.unit or ""), dimensions, writes)
        return _Quantity(label, self._resource, parameter, scale, offset)

    def _named(self, label: str, path: str, writes: bool) -> Any:
        """QCoDeS 儀器中的參數，例如 ``ch1.voltage`` / a parameter of the QCoDeS instrument, e.g. ``ch1.voltage``."""
        node = self._instrument
        for part in path.split("."):
            members = [*getattr(node, "parameters", ()), *getattr(node, "submodules", ())]
            node = None if part.startswith("_") else getattr(node, part, None)
            if node is None:
                raise _bad(
                    self.address,
                    f"{label}：QCoDeS 儀器沒有 '{path}'",
                    f"{label}: the QCoDeS instrument has no '{path}'",
                    f"可用：{choices(members, part)}",
                    f"available: {choices(members, part)}",
                )
        if not getattr(node, "gettable", False) or (writes and not getattr(node, "settable", False)):
            raise _bad(
                self.address,
                f"{label}：'{path}' 不是可讀{'寫' if writes else '取'}的參數",
                f"{label}: '{path}' is no parameter that can be read{' and set' if writes else ''}",
                "每次寫入都要讀回；換一個參數，或以 set 與 get 寫出手冊上的指令",
                "every write is read back; name another parameter, or give the commands of the manual as set and get",
            )
        return node

    def _commanded(self, label: str, ch: str, spec: Mapping[str, Any], writes: bool) -> Any:
        """以手冊上的指令建立 QCoDeS 參數 / a QCoDeS parameter made from commands of the manual."""
        commands = {}
        for key in ("get", "set") if writes else ("get",):
            text = str(spec[key])
            left = _PLACEHOLDER.sub("", text)
            if "{" in left or "}" in left or ("{value" in text) != (key == "set"):
                raise _bad(
                    self.address,
                    f"{label} 的 {key} 指令 {text!r} 不對",
                    f"the {key} command of {label}, {text!r}, is malformed",
                    "可用的大括號只有 {ch} 與 {value}（可加格式，例如 {value:.6f}）；set 必須有 {value}，get 不可有",
                    "the only braces are {ch} and {value} (with a format if needed, e.g. {value:.6f}); set needs "
                    "{value} and get must not have it",
                )
            # QCoDeS 以 {} 代入數值 / QCoDeS fills the value into {}
            commands[f"{key}_cmd"] = _PLACEHOLDER.sub(
                lambda m: ch if m.group() == "{ch}" else f"{{{m.group(1) or ''}}}", text
            )
        name = f"q{len(self._instrument.parameters)}"
        return self._instrument.add_parameter(name, label=label, unit=str(spec.get("unit") or ""), **commands)

    def _unit(self, label: str, unit: str, dimensions: tuple[str, ...], writes: bool) -> tuple[float, float]:
        """單位換算成 SI 的倍率與偏移 / the factor and offset that turn the unit into SI."""
        if "K" in dimensions and not writes and unit in ("°C", "degC", "C", "Celsius"):
            return 1.0, 273.15
        for d in dimensions:
            try:
                return parse_quantity({"value": 1.0, "unit": unit}, d), 0.0
            except QCSOPEError:
                continue
        raise _bad(
            self.address,
            f"{label} 的單位 {unit!r} 不能換算成 {'、'.join(dimensions)}",
            f"the unit {unit!r} of {label} does not convert to {' or '.join(dimensions)}",
            f"在 {label.partition('[')[0]} 寫 unit:，例如 unit: m{dimensions[-1]}；以 dBm 設定的儀器請改用它的瓦特模式",
            f"state unit: for {label.partition('[')[0]}, e.g. unit: m{dimensions[-1]}; switch an instrument that is "
            "set in dBm to watts",
        )

    def _states(self, label: str, raw: object, default: tuple[Any, Any]) -> tuple[Any, Any]:
        if raw is None:
            return default
        if not isinstance(raw, list | tuple) or len(raw) != 2 or raw[0] == raw[1]:
            raise _bad(
                self.address,
                f"{label} 的 states 必須是 [關, 開] 兩個不同的值，得到 {raw!r}",
                f"the states of {label} must be two different values [off, on], got {raw!r}",
                '例如 states: ["0", "1"]；文字要加引號，否則 YAML 會把 on、off 讀成真假值',
                'e.g. states: ["0", "1"]; quote words, since YAML reads a bare on or off as true or false',
            )
        if isinstance(
            default[0], str
        ):  # YAML 把沒有引號的 ON／OFF 讀成真假值 / YAML reads a bare ON / OFF as a bool
            words = [({True: "ON", False: "OFF"}[x] if isinstance(x, bool) else str(x)) for x in raw]
            return words[0], words[1]
        return raw[0], raw[1]


# ---------------------------------------------------------------------------- the §12.3 interfaces
class _Laser(LaserDriver):
    def __init__(self, s: _Settings) -> None:
        self._s = s
        self._power = s.per_channel("power", writes=True)
        self._emission = s.per_channel("emission", writes=True)

    def set_power(self, channel: str, watts: float) -> None:
        self._s.channel(channel)
        self._power[channel].set(watts)

    def get_power(self, channel: str) -> float:
        self._s.channel(channel)
        return self._power[channel].get()

    def set_emission(self, channel: str, on: bool) -> None:
        self._s.channel(channel)
        self._emission[channel].turn(on)

    def get_emission(self, channel: str) -> bool:
        self._s.channel(channel)
        return self._emission[channel].is_on()


class _Voltage(EODriver, SourceTuningDriver):
    def __init__(self, s: _Settings) -> None:
        self._s = s
        self._voltage = s.per_channel("voltage", writes=True)

    def set_voltage(self, channel: str, volts: float) -> None:
        self._s.channel(channel)
        self._voltage[channel].set(volts)

    def get_voltage(self, channel: str) -> float:
        self._s.channel(channel)
        return self._voltage[channel].get()


class _Heater(HeaterDriver):
    """以功率設定，或以電壓源推動已知的電阻；後者讀回的是量到的 V × I。
    Set by power, or a voltage source across a known resistance; the latter reads back the measured V × I."""

    def __init__(self, s: _Settings) -> None:
        self._s = s
        by_voltage = ("voltage", "measured_voltage", "measured_current")
        if ("power" in s.options) == any(k in s.options for k in (*by_voltage, "resistance")):
            raise _bad(
                s.address,
                "options 要有 power，或 voltage、measured_voltage、measured_current 與 resistance，兩者擇一",
                "the options need either power, or voltage, measured_voltage, measured_current and resistance",
                "儀器能直接設定功率時寫 power，否則寫後面四項",
                "use power for an instrument that is set in watts, and the other four otherwise",
            )
        self._power = s.per_channel("power", writes=True) if "power" in s.options else {}
        if not self._power:
            self._drive, self._volts, self._amps = (
                s.per_channel(k, writes=k == "voltage") for k in by_voltage
            )
            self._ohms = {c: self._resistance(ch) for c, ch in s.channels.items()}

    def _resistance(self, ch: str) -> float:
        raw = self._s.options.get("resistance")
        value = {str(k): v for k, v in raw.items()}.get(ch) if isinstance(raw, Mapping) else raw
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value < math.inf:
            raise _bad(
                self._s.address,
                f"通道 {ch} 的 resistance 必須是正的電阻值（Ω），得到 {value!r}",
                f"the resistance of channel {ch} must be a positive number of ohms, got {value!r}",
                "寫一個數字給所有通道，或 {儀器通道: 電阻}，例如 resistance: {1: 812, 2: 790}",
                "give one number for all channels, or {instrument channel: resistance}, e.g. resistance: {1: 812, 2: 790}",
            )
        return float(value)

    def connect(self, address: str) -> None:
        del address  # 連線由 transport 負責 / the transport is already open

    def set_power(self, channel: str, watts: float) -> None:
        self._s.channel(channel)
        if self._power:
            self._power[channel].set(watts)
        else:
            self._drive[channel].set(math.sqrt(max(watts, 0.0) * self._ohms[channel]))

    def get_power(self, channel: str) -> float:
        self._s.channel(channel)
        if self._power:
            return self._power[channel].get()
        return self._volts[channel].get() * self._amps[channel].get()


class _Monitor(MonitorDriver):
    def __init__(self, s: _Settings) -> None:
        readings = s.options.get("readings")
        if not isinstance(readings, Mapping) or not readings:
            raise _bad(
                s.address,
                "options 需要 readings：名稱 → 量",
                "the options need readings: name → quantity",
                '例如 readings: {chip_temperature: {get: "KRDG? A", unit: K}}',
                'e.g. readings: {chip_temperature: {get: "KRDG? A", unit: K}}',
            )
        self._readings = {
            str(name): s.quantity(str(name), raw, "", _READABLE, writes=False)
            for name, raw in readings.items()
        }

    def read(self) -> Mapping[str, float]:
        return {name: q.get() for name, q in self._readings.items()}


# ---------------------------------------------------------------------------- plug-ins
class _Qcodes(DriverPlugin):
    """依名稱選用的通用外掛，不對應特定零件 / generic plug-ins, chosen by name; they belong to no particular part."""

    version = "1.0"
    _driver: Callable[[_Settings], Any]
    _quantities: tuple[str, ...]
    #: 模擬儀器（``mock-scpi-*``）的指令 / the commands of the simulated instrument (``mock-scpi-*``)
    _simulated: ClassVar[Mapping[str, Any]]
    _mock: type[DriverPlugin]

    def create(self, transport: Transport, config: Mapping[str, Any]) -> Any:
        return type(self)._driver(_Settings(transport, config, self._quantities, self._simulated))

    def simulator(self, backing: DriverSet, config: Mapping[str, Any]) -> Simulator:
        return self._mock().simulator(backing, config)


class QcodesLaser(_Qcodes):
    """雷射的平均功率與輸出開關 / average power and emission of a laser."""

    name = "qcodes-laser"
    implements = (LaserDriver,)
    _driver = _Laser
    _quantities = ("power", "emission")
    _simulated: ClassVar[Mapping[str, Any]] = {
        "power": {"set": "SOUR{ch}:POW {value}", "get": "SOUR{ch}:POW?", "unit": "W"},
        "emission": {"set": "OUTP{ch} {value}", "get": "OUTP{ch}?"},
    }
    _mock = MockScpiLaser


class QcodesVoltageSource(_Qcodes):
    """電壓源：EO 調變器與量子點 Stark 調諧 / voltage source: EO modulators and quantum-dot Stark tuning."""

    name = "qcodes-voltage"
    implements = (EODriver, SourceTuningDriver)
    _driver = _Voltage
    _quantities = ("voltage",)
    _simulated: ClassVar[Mapping[str, Any]] = {
        "voltage": {"set": "SOUR{ch}:VOLT {value}", "get": "SOUR{ch}:VOLT?", "unit": "V"}
    }
    _mock = MockScpiVoltageSource


class QcodesHeater(_Qcodes):
    """熱光相移器的加熱器：功率輸出，或電壓源 / heaters of thermo-optic shifters: a power output or a voltage source."""

    name = "qcodes-heater"
    implements = (HeaterDriver,)
    _driver = _Heater
    _quantities = ("power", "voltage", "measured_voltage", "measured_current", "resistance")
    _simulated: ClassVar[Mapping[str, Any]] = {
        "power": {"set": "SOUR{ch}:POW {value}", "get": "SOUR{ch}:POW?", "unit": "W"}
    }
    _mock = MockScpiHeater


class _MonitorSim(Simulator):
    """固定讀值的溫度計 / a thermometer that always reads the same."""

    def handle(self, cmd: bytes) -> bytes | None:
        return b"293.15" if cmd.endswith(b"?") else None


class QcodesMonitor(_Qcodes):
    """唯讀：溫控器的溫度、光功率計的功率 / read only: the temperature of a controller, the power of a meter."""

    name = "qcodes-monitor"
    implements = (MonitorDriver,)
    _driver = _Monitor
    _quantities = ("readings",)
    _simulated: ClassVar[Mapping[str, Any]] = {"readings": {"temperature": {"get": "TEMP?", "unit": "K"}}}

    def simulator(self, backing: DriverSet, config: Mapping[str, Any]) -> Simulator:
        return _MonitorSim()

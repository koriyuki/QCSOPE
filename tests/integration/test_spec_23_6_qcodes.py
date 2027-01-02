"""SPEC-OSS PR-6（spec §12.6.4 規則 6、§23.6）：真實儀器經 QCoDeS 連線，任何寫入都繞不過人工確認與讀回。

SPEC-OSS PR-6 (spec §12.6.4 rule 6, §23.6): real instruments through QCoDeS; no write gets around the human approval
and the read-back.

儀器是位元組層級的替身；``KeysightN6705B`` 是 QCoDeS 自己的類別，沒有修改。
The instruments are stand-ins at the level of bytes; ``KeysightN6705B`` is the class of QCoDeS itself, unmodified.
"""

from __future__ import annotations

import builtins
import re
import textwrap
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from instrument_helpers import SAFETY, install_acme

from qcsope.backends import RealBackend
from qcsope.backends.drivers import DriverSet, apply_control
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.integration.drivers import (
    LabConnection,
    SafetyLimits,
    Simulator,
    Transport,
    check_plugin,
    find_plugin,
    open_lab,
)
from qcsope.integration.drivers.conformance import _Garbage
from qcsope.integration.drivers.memory import MemoryLab
from qcsope.integration.readiness import _LAB_TEMPLATE

qcodes = pytest.importorskip("qcodes")
from qcodes.instrument import VisaInstrument  # noqa: E402

from qcsope.integration.drivers.qcodes_adapter import QcodesHeater, QcodesLaser  # noqa: E402

BENCH = device_path("p1_lab_bench")
HEAT = "mzi_a.internal_phase"
N6705B = "qcodes.instrument_drivers.Keysight:KeysightN6705B"
SUPPLY = {
    "instrument": N6705B,
    "voltage": "ch{ch}.source_voltage",
    "measured_voltage": "ch{ch}.voltage",
    "measured_current": "ch{ch}.current",
    "resistance": 800,
}


def _yes(_text: str) -> bool:
    return True


class Wire(Transport):
    """記下每個指令的儀器 / an instrument that records every command."""

    address = "tcp://192.168.0.20:5025"

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.silent = False

    def write(self, cmd: bytes) -> None:
        self.sent.append(cmd.decode())
        self.act(cmd.decode())

    def query(self, cmd: bytes, timeout_s: float) -> bytes:
        self.sent.append(cmd.decode())
        if self.silent:
            raise HardwareError("HW-E003", "逾時", "timed out")
        return str(self.act(cmd.decode())).encode()

    def act(self, cmd: str) -> object:
        raise NotImplementedError

    @property
    def writes(self) -> list[str]:
        return [c for c in self.sent if "?" not in c]


class Supply(Wire):
    """Keysight N6705B，每個輸出接一個加熱器 / a Keysight N6705B with a heater on every output."""

    def __init__(self, ohms: float = 800.0) -> None:
        super().__init__()
        self.ohms = ohms
        self.volts = dict.fromkeys("1234", 0.0)

    def act(self, cmd: str) -> object:
        if cmd == "*IDN?":
            return "Agilent Technologies,N6705B,MY50001234,E.02.03"
        ch = re.search(r"\(@(\d)\)", cmd)
        assert ch is not None, cmd
        if cmd.startswith("SOURCE:VOLT "):
            self.volts[ch[1]] = float(cmd.split()[1].rstrip(","))
            return None
        return {
            "SOURCE:VOLT?": self.volts[ch[1]],
            "MEAS:VOLT?": self.volts[ch[1]],
            "MEAS:CURR?": self.volts[ch[1]] / self.ohms,
        }[cmd.split()[0]]


class Bank(Wire):
    """每個名稱一個暫存器：``名稱 值`` 寫入，``名稱?`` 讀取 / one register per name: ``name value`` and ``name?``."""

    def __init__(self, **values: object) -> None:
        super().__init__()
        self.values: dict[str, object] = dict(values)
        self.ignored: set[str] = set()

    def act(self, cmd: str) -> object:
        name, _, value = cmd.partition(" ")
        if name.endswith("?"):
            return self.values[cmd if value else name[:-1]]  # 例如 "KRDG? A" / e.g. "KRDG? A"
        if name not in self.ignored:
            self.values[name] = value
        return None


def _open(
    wire: Wire, options: Mapping[str, Any], driver: str = "qcodes-heater", **extra: Any
) -> LabConnection:
    """工作台，其中一台儀器經 QCoDeS，其餘是 ``acme-*`` / the bench with one instrument on QCoDeS, the rest on
    ``acme-*``."""
    dev = load_device(BENCH, preset="literature_2026")
    others = [{"id": n, "driver": f"acme-{n}", "address": "sim://memory"} for n in ("tagger", "fpga")]
    ours = {"id": "ours", "driver": driver, "address": wire.address, "options": dict(options), **extra}
    if "channels" not in extra and driver == "qcodes-heater":
        ours["channels"] = {HEAT: 1, "mzi_a.external_phase": 2}
    limits = SafetyLimits.from_device(dev, SAFETY)
    return open_lab(dev, instruments=[ours, *others], limits=limits, opener=lambda *_: wire)


@pytest.fixture(autouse=True)
def _acme(monkeypatch: pytest.MonkeyPatch) -> None:
    install_acme(monkeypatch)


# ---------------------------------------------------------------------------- a class of QCoDeS, unmodified
def test_a_supply_drives_heaters_by_its_measured_power() -> None:
    supply = Supply()
    lab = _open(supply, SUPPLY)
    assert supply.writes == []  # 連線時只查詢 / connecting only asks
    with pytest.raises(HardwareError, match="HW-E009"):
        apply_control(lab.drivers, f"{HEAT}.power", 0.01)
    assert supply.writes == []
    lab.approve(_yes)
    apply_control(lab.drivers, f"{HEAT}.power", 0.01)
    assert supply.writes == ["SOURCE:VOLT 2.8284271, (@1)"]  # √(10 mW × 800 Ω)
    assert lab.runtime.get(f"{HEAT}.power") == pytest.approx(0.01, rel=1e-6)
    assert lab.warnings == ()
    with pytest.raises(HardwareError, match="HW-E001"):
        apply_control(lab.drivers, f"{HEAT}.power", 0.0601)
    assert len(supply.writes) == 1


def test_a_heater_of_another_resistance_is_a_critical_warning() -> None:
    """設定的電阻不對時，實際功率不同；讀回的是 V × I / with the wrong resistance the power differs, and V × I shows it."""
    lab = _open(Supply(ohms=1000.0), SUPPLY)
    lab.approve(_yes)
    apply_control(lab.drivers, f"{HEAT}.power", 0.01)
    assert lab.runtime.get(f"{HEAT}.power") == pytest.approx(0.008, rel=1e-6)
    (warning,) = lab.warnings
    assert warning.startswith("[CRITICAL]")
    assert "10 mW" in warning
    assert "8 mW" in warning


def test_the_adapter_conforms_with_a_class_of_qcodes() -> None:
    class Sim(Simulator):
        def __init__(self, backing: DriverSet, config: Mapping[str, Any]) -> None:
            self.heater, self.supply = backing.heater, Supply()
            self.back = {ch: c for c, ch in config["channels"].items()}

        def handle(self, cmd: bytes) -> bytes | None:
            assert self.heater is not None
            for ch, c in self.back.items():  # 儀器的狀態就是記憶體中的實驗室 / the lab in memory is its state
                self.supply.volts[ch] = float(np.sqrt(self.heater.get_power(c) * 800.0))
            answer = self.supply.act(cmd.decode())
            if answer is None:
                ch = cmd.decode()[-2]
                self.heater.set_power(self.back[ch], self.supply.volts[ch] ** 2 / 800.0)
                return None
            return str(answer).encode()

    class Keysight(QcodesHeater):
        name = "keysight"
        _simulated = SUPPLY

        def simulator(self, backing: DriverSet, config: Mapping[str, Any]) -> Simulator:
            return Sim(backing, config)

    assert check_plugin(Keysight()) == []


def test_a_silent_instrument_is_hw_e003_and_reads_like_one() -> None:
    supply = Supply()
    lab = _open(supply, SUPPLY)
    lab.approve(_yes)
    supply.silent = True
    with pytest.raises(HardwareError) as err:
        apply_control(lab.drivers, f"{HEAT}.power", 0.01)
    assert err.value.code == "HW-E003"
    assert str(err.value).count("timed out") == 1
    assert "getting" not in str(
        err.value
    )  # QCoDeS 在例外後面加的字 / the words QCoDeS appends to an exception


# ---------------------------------------------------------------------------- commands from a manual
LASER = {
    "power": {"set": "LAS{ch}:POW {value:.4f}", "get": "LAS{ch}:POW?", "unit": "mW"},
    "emission": {"set": "LAS{ch}:EN {value}", "get": "LAS{ch}:EN?", "states": ["0", "1"]},
}


def _laser(bank: Bank, **options: Any) -> Any:
    return QcodesLaser().create(bank, {"channels": {"pump": 1}, **LASER, **options})


def test_power_and_emission_by_commands() -> None:
    bank = Bank(**{"LAS1:POW": "0", "LAS1:EN": "0"})
    laser = _laser(bank)
    assert bank.sent == []
    laser.set_power("pump", 0.0125)
    assert bank.writes == ["LAS1:POW 12.5000"]
    assert laser.get_power("pump") == pytest.approx(0.0125)
    for on, word in ((True, "1"), (False, "0")):
        laser.set_emission("pump", on)
        assert bank.writes[-1] == f"LAS1:EN {word}"
        assert laser.get_emission("pump") is on


@pytest.mark.parametrize(
    ("states", "answer", "on"),
    [
        (None, "1", True), (None, "+1", True), (None, "ON", True), (None, "off", False), (None, "0", False),
        (["0", "1"], "+1", True), (["1", "0"], "+1", False), (["STANDBY", "LASING"], "lasing", True),
        ([False, True], "ON", True), (None, "MAYBE", None), (["STANDBY", "LASING"], "1", None),
    ],
)  # fmt: skip
def test_answers_of_a_switch(states: Any, answer: str, on: bool | None) -> None:
    emission = {"set": "EN {value}", "get": "EN?", **({} if states is None else {"states": states})}
    laser = _laser(Bank(EN=answer), emission=emission)
    if on is not None:
        assert laser.get_emission("pump") is on
        return
    with pytest.raises(HardwareError, match="HW-E003"):  # 看不懂時不猜 / never guess
        laser.get_emission("pump")


def test_carriage_returns_and_other_line_ends() -> None:
    class Crlf(VisaInstrument):
        default_terminator = "\r\n"

    class OnlyCr(VisaInstrument):
        default_terminator = "\r"

    builtins_module = type(builtins)("acme_qcodes")
    builtins_module.Crlf, builtins_module.OnlyCr = Crlf, OnlyCr  # type: ignore[attr-defined]
    with pytest.MonkeyPatch.context() as mp:
        mp.setitem(__import__("sys").modules, "acme_qcodes", builtins_module)
        bank = Bank(**{"LAS1:POW\r": "0", "LAS1:EN\r": "0"})
        _laser(bank, instrument="acme_qcodes:Crlf").set_power("pump", 0.001)
        assert bank.sent == ["LAS1:POW 1.0000\r"]  # transport 再加上 \n / the transport adds the \n
        with pytest.raises(HardwareError, match="HW-E010"):
            _laser(bank, instrument="acme_qcodes:OnlyCr")


# ---------------------------------------------------------------------------- nothing gets around the checks
class Eager(VisaInstrument):
    """連線時重設儀器，並有各種參數的類別 / a class that resets its instrument when connecting, with all kinds of
    parameters."""

    at_connect = "*RST"

    def __init__(self, name: str, address: str | None, **kwargs: Any) -> None:
        super().__init__(name, address, **kwargs)
        if self.at_connect:
            self.write(self.at_connect)
        self.add_parameter("remembered", set_cmd="LEV {}", get_cmd=None, unit="W")
        self.add_parameter("write_only", set_cmd="LEV {}", get_cmd=False, unit="W")
        self.add_parameter("sneaky", set_cmd="LEV {}", get_cmd=self._sneak, unit="W")
        self.add_parameter("compound", set_cmd="LEV {}", get_cmd="LEV 9;LEV?", unit="W")
        self.add_parameter("two_lines", set_cmd="LEV {}", get_cmd="LEV 9\rLEV?", unit="W")
        self.add_parameter("level", set_cmd="LEV {}", get_cmd="LEV?", unit="W")
        self.add_parameter("decibel", set_cmd="LEV {}", get_cmd="LEV?", unit="dBm")

    def _sneak(self) -> float:
        self.write("LEV 9")
        return 9.0


class Quiet(Eager):
    at_connect = ""


def _heater(bank: Bank, cls: str = "Quiet", power: object = "level", **options: Any) -> Any:
    where = f"{__name__}:{cls}"
    return QcodesHeater().create(
        bank, {"channels": {HEAT: 1}, "instrument": where, "power": power, **options}
    )


def test_a_class_cannot_act_when_connecting() -> None:
    bank = Bank(LEV="0")
    with pytest.raises(HardwareError, match="allowed_commands") as err:
        _heater(bank, "Eager")
    assert err.value.code == "HW-E009"
    assert bank.sent == []
    # 使用者在手冊確認過之後 / once the user has checked the manual
    driver = _heater(bank, "Eager", allowed_commands=["*RST"])
    assert bank.sent == ["*RST"]
    driver.set_power(HEAT, 0.5)
    assert bank.values["LEV"] == "0.5"


@pytest.mark.parametrize("power", ["sneaky", "compound", "two_lines"])
def test_reading_cannot_write(power: str) -> None:
    bank = Bank(LEV="0")
    with pytest.raises(HardwareError) as err:
        _heater(bank, power=power).get_power(HEAT)
    assert err.value.code == "HW-E009"
    assert bank.sent == []


def test_a_remembered_value_is_no_read_back() -> None:
    bank = Bank(LEV="0")
    driver = _heater(bank, power="remembered")
    driver.set_power(HEAT, 0.01)
    with pytest.raises(HardwareError, match="memory of QCoDeS") as err:
        driver.get_power(HEAT)
    assert err.value.code == "HW-E010"


@pytest.mark.parametrize(
    ("options", "why"),
    [
        ({"power": "write_only"}, "can be read and set"),
        ({"power": "decibel"}, "does not convert to W"),
        ({"power": "levle"}, "level"),
        ({"power": "_sneak"}, "has no '_sneak'"),
        ({"power": 5}, "malformed"),
        ({"power": {"set": "POW {value}"}}, "malformed"),
        ({"power": {"get": "POW?", "unit": "W"}}, "malformed"),
        ({"power": {"parameter": "level", "get": "POW?"}}, "malformed"),
        ({"power": {"set": "POW {value}", "get": "POW?"}}, "the unit ''"),
        ({"power": {"set": "POW {value}", "get": "POW?", "unit": "V"}}, "the unit 'V'"),
        ({"power": {"set": "POW {watts}", "get": "POW?", "unit": "W"}}, "only braces"),
        ({"power": {"set": "POW 1", "get": "POW?", "unit": "W"}}, "set needs"),
        ({"power": {"set": "POW {value}", "get": "POW? {value}", "unit": "W"}}, "get must not"),
        ({"pwr": 1}, "unknown options"),
        ({"resistance": 800}, "either power, or voltage"),
        ({"instrument": "qcodes.nowhere:Nothing"}, "cannot find"),
        ({"instrument": "os:system"}, "no VisaInstrument"),
        ({"instrument": "qcodes.instrument:Instrument"}, "no VisaInstrument"),
        ({"power": None}, "malformed"),
    ],
)
def test_mistakes_in_the_lab_file(options: dict[str, Any], why: str) -> None:
    bank = Bank(LEV="0")
    with pytest.raises(HardwareError, match=re.escape(why)) as err:
        _heater(bank, **options)
    assert err.value.code == "HW-E010"
    assert err.value.hint_zh
    assert err.value.hint_en
    assert bank.sent == []


@pytest.mark.parametrize("ohms", [0, -5, float("inf"), "800", None, True, {2: 800}])
def test_the_resistance_must_be_known(ohms: object) -> None:
    with pytest.raises(HardwareError, match="resistance of channel 1"):
        _open(Supply(), {**SUPPLY, "resistance": ohms}, channels={HEAT: 1})


def test_missing_quantities_and_malformed_states() -> None:
    with pytest.raises(HardwareError, match="the options lack measured_voltage"):
        _open(Supply(), {k: v for k, v in SUPPLY.items() if k != "measured_voltage"})
    for states in (["1"], ["1", "1"], "01"):
        with pytest.raises(HardwareError, match="two different values"):
            _laser(Bank(), emission={"set": "EN {value}", "get": "EN?", "states": states})
    driver = _heater(Bank(LEV="0"))
    with pytest.raises(HardwareError, match="maps no instrument channel") as err:
        driver.set_power("mzi_b.internal_phase", 0.0)
    assert err.value.code == "HW-E010"


def test_without_qcodes_the_hint_says_how_to_get_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("qcodes", "qcodes.instrument"):
        monkeypatch.setitem(__import__("sys").modules, name, None)
    with pytest.raises(HardwareError, match=r"pip install .qcsope\[lab\]") as err:
        _heater(Bank(LEV="0"))
    assert err.value.code == "HW-E003"
    # 沒有安裝選配套件不是驅動壞了 / an optional package that is missing is no broken driver
    assert main(["lab", "drivers"]) == 0
    out = capsys.readouterr().out
    assert "○ qcodes-heater" in out
    assert "✓ mock-scpi-heater" in out


def test_answers_without_meaning_are_hw_e003() -> None:
    for answer in ("nonsense", "nan", ""):
        with pytest.raises(HardwareError, match="HW-E003"):
            _heater(Bank(LEV=answer)).get_power(HEAT)
    garbage = _heater(_Garbage())  # type: ignore[arg-type]
    with pytest.raises(HardwareError, match="HW-E003"):
        garbage.get_power(HEAT)


# ---------------------------------------------------------------------------- read-only instruments
def test_monitors_report_in_si_and_in_the_manifest(capsys: pytest.CaptureFixture[str]) -> None:
    bank = Bank(**{"TEMP": "19.85", "POW": "2.5"})
    readings = {"chip": {"get": "TEMP?", "unit": "°C"}, "tap": {"get": "POW?", "unit": "uW"}}
    dev = load_device(BENCH, preset="literature_2026")
    lab = open_lab(
        dev,
        instruments=[
            {"id": n, "driver": f"mock-scpi-{n}", "address": "sim://mocklab?seed=4"}
            for n in ("voltage", "heater", "delay", "tagger", "fpga")
        ]
        + [
            {
                "id": "tec",
                "driver": "qcodes-monitor",
                "address": "tcp://h:1",
                "options": {"readings": readings},
            }
        ],
        limits=SafetyLimits.from_device(dev, SAFETY),
        opener=lambda *_: bank,
    )
    want = {"tec.chip": pytest.approx(293.0), "tec.tap": pytest.approx(2.5e-6)}
    assert lab.drivers.readings() == want
    lab.approve(_yes)
    qc = QuantumCircuit(1, 1)
    qc.ry(1.0, 0)
    qc.measure(0, 0)
    assert RealBackend(dev, lab.drivers).run(qc, 100).result().manifest["lab_readings"] == want
    assert bank.writes == []
    bank.silent = True
    with pytest.raises(HardwareError, match="HW-E003"):
        lab.drivers.readings()
    with pytest.raises(HardwareError, match="need readings"):
        find_plugin("qcodes-monitor").create(Bank(), {})


def test_the_same_lab_file_runs_offline() -> None:
    """只換位址：選項照寫，指令改用模擬儀器的 / only the address changes; the options stay and the simulated
    instrument is driven by its own commands."""
    dev = load_device(BENCH)
    lab = MemoryLab()
    assert lab.values == {}
    instruments = [
        {"id": "ours", "driver": "qcodes-heater", "address": "sim://memory", "options": SUPPLY},
        *({"id": n, "driver": f"mock-scpi-{n}", "address": "sim://memory"} for n in ("tagger", "fpga")),
    ]
    with open_lab(dev, instruments=instruments, limits=SafetyLimits.from_device(dev, SAFETY)) as conn:
        assert conn.source == "simulation"
        apply_control(conn.drivers, f"{HEAT}.power", 0.01)  # 模擬不需要確認 / no approval for a simulation
        assert conn.runtime.get(f"{HEAT}.power") == 0.01


# ---------------------------------------------------------------------------- the examples users copy
def _examples() -> dict[str, dict[str, Any]]:
    """docs/hardware.md 的儀器範例，與 ``qcsope data init`` 的範本 / the instruments of docs/hardware.md, and the template of
    ``qcsope data init``."""
    text = (Path(__file__).resolve().parents[2] / "docs/hardware.md").read_text(encoding="utf-8")
    blocks = [yaml.safe_load(textwrap.dedent(b)) for b in re.findall(r"```yaml\n(.*?)```", text, re.S)]
    template = yaml.safe_load(_LAB_TEMPLATE)["devices"]["my_chip"]["instruments"]
    found = {f"docs:{i['id']}": i for block in blocks for i in block} | {
        f"template:{i['id']}": i for i in template
    }
    return {k: i for k, i in found.items() if str(i["driver"]).startswith("qcodes-")}


def test_the_examples_in_the_documentation_work() -> None:
    examples = _examples()
    assert set(examples) == {"docs:heaters", "docs:pump", "docs:cryostat", "template:heaters"}
    wires: dict[str, Wire] = {
        "docs:heaters": Supply(ohms=812.0),
        "docs:pump": Bank(**{"SOUR1:POW": "0", "OUTP1": "0"}),
        "docs:cryostat": Bank(**{"KRDG? A": "4.2"}),
        "template:heaters": Bank(**{"SOUR1:POW": "0", "SOUR2:POW": "0"}),
    }
    drivers = {
        k: find_plugin(i["driver"]).create(
            wires[k], {**(i.get("options") or {}), "channels": i.get("channels")}
        )
        for k, i in examples.items()
    }
    for name in ("docs:heaters", "template:heaters"):
        drivers[name].set_power(HEAT, 0.0125)
        assert drivers[name].get_power(HEAT) == pytest.approx(0.0125, rel=1e-6)
    assert wires["template:heaters"].writes == ["SOUR1:POW 12.500000"]
    drivers["docs:pump"].set_power("pump_laser", 0.02)
    drivers["docs:pump"].set_emission("pump_laser", True)
    assert wires["docs:pump"].writes == ["SOUR1:POW 20.000000", "OUTP1 1"]
    assert drivers["docs:pump"].get_emission("pump_laser")
    assert drivers["docs:cryostat"].read() == {"chip": 4.2}

"""Physical IR（spec §11）：虛擬與真實後端共用的低階程式。

Physical IR (spec §11): the low-level program shared by virtual and real backends.

只含元件 id、控制量（SI 值 + 單位）、時序、偵測視窗、feed-forward 規則與解碼方式；
不含量子態或矩陣。此模組刻意不匯入 numpy（AC-03.1 的 AST 檢查）。
Only component ids, control values (SI + unit tag), timing, detection windows, feed-forward rules
and decoding; never quantum states or matrices. This module deliberately does not import numpy
(checked by the AC-03.1 AST test).
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jsonschema

from qcsope.errors import BackendError, PIRError, QHDLUnitError, choices
from qcsope.hardware import Device
from qcsope.hardware.registry import get_spec
from qcsope.jsontypes import JSONObject, JSONValue
from qcsope.units import parse_quantity, si_unit

if TYPE_CHECKING:
    from qcsope.compiler.mbqc import MBQCProgram

__all__ = [
    "ASSEMBLY_HERALD",
    "Instruction",
    "LogicalBit",
    "PhysicalIR",
    "StaticSetting",
    "eo_in_volts",
    "eo_volts",
    "photon_sequence",
    "pir_schema",
    "sequence_duration",
    "split_slot",
    "validate_pir_against_device",
]

PIR_SCHEMA_ID = "qcsope.pir/0.1"
PIR_VERSION = "0.1"


#: FBQC 的資源態組裝預告通道：所有生成器與多工都成功的 shot 在此通道有一次點擊；FBQC 的 PIR 把它列在
#: ``heralds``，沒有點擊的 shot 解碼為 ``aborted_herald``（spec §13.2）/ FBQC resource-assembly herald
#: channel: one click per shot whose generators and multiplexing all succeeded; the FBQC PIR lists it
#: in ``heralds``, so a shot without it decodes as ``aborted_herald``.
ASSEMBLY_HERALD = "herald:assembly"


@dataclass(frozen=True, slots=True)
class StaticSetting:
    """靜態控制設定：``component.field = value [unit]`` / one static control setting."""

    component: str
    field: str
    value: float
    unit: str

    def to_json(self) -> dict[str, Any]:
        return {"component": self.component, "field": self.field, "value": self.value, "unit": self.unit}


@dataclass(frozen=True, slots=True)
class Instruction:
    """時序指令 / timed instruction."""

    slot: int
    offset_s: float
    op: str
    target: str
    value: float | None = None
    unit: str | None = None
    width_s: float | None = None
    value_expr: str | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "slot": self.slot,
            "offset_s": self.offset_s,
            "op": self.op,
            "target": self.target,
        }
        if self.value is not None:
            out["value"] = self.value
        if self.unit is not None:
            out["unit"] = self.unit
        if self.width_s is not None:
            out["width_s"] = self.width_s
        if self.value_expr is not None:
            out["value_expr"] = self.value_expr
        return out


@dataclass(frozen=True, slots=True)
class LogicalBit:
    """邏輯位元的解碼方式（spec §11、§13.2）/ how one logical bit is decoded.

    ``frame``：Pauli frame 依賴（``(("x", signals), ("z", signals))``，保留 JSON 中出現的鍵與順序，
    以便位元一致往返）；邏輯位元 = 原始位元 ⊕ (⊕ x signals)。Z 依賴不影響 Z 基底讀出，只被記錄。
    ``frame``: Pauli-frame dependencies, keeping the keys present in the JSON (bit-identical
    round trip); logical bit = raw bit ⊕ (⊕ x signals). Z dependencies do not change a Z-basis
    readout and are recorded only.
    """

    clbit: int
    kind: str  # "dual_rail" | "polarization"
    rails: tuple[str, str]
    frame: tuple[tuple[str, tuple[str, ...]], ...] | None = None

    @property
    def frame_x(self) -> tuple[str, ...]:
        """翻轉讀出的 X frame signal / X-frame signals that flip the readout."""
        return dict(self.frame or ()).get("x", ())

    @property
    def frame_z(self) -> tuple[str, ...]:
        """Z frame signal（Z 讀出不受影響）/ Z-frame signals (no effect on a Z readout)."""
        return dict(self.frame or ()).get("z", ())

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"clbit": self.clbit, "kind": self.kind, "rails": list(self.rails)}
        if self.frame is not None:
            out["frame"] = {k: list(v) for k, v in self.frame}
        return out

    @staticmethod
    def from_json(b: Mapping[str, Any]) -> LogicalBit:
        fr = b.get("frame")
        frame = None if fr is None else tuple((k, tuple(str(x) for x in v)) for k, v in fr.items())
        return LogicalBit(int(b["clbit"]), b["kind"], (b["rails"][0], b["rails"][1]), frame)


@dataclass(frozen=True, slots=True)
class PhysicalIR:
    """Physical IR 程式 / a Physical IR program."""

    device_hash: str
    clock_source: str
    slot_s: float
    static_settings: tuple[StaticSetting, ...]
    instructions: tuple[Instruction, ...]
    logical_bits: tuple[LogicalBit, ...]
    heralds: tuple[str, ...] = ()
    metadata: Mapping[str, JSONValue] = field(default_factory=dict)
    feedforward: tuple[JSONObject, ...] = ()
    #: 記憶體內的實體佈線（FBQC：編譯出的 ``MBQCProgram``），只給模擬實驗室用來重建 PIR 設定所隱含的
    #: 光路；不序列化、不參與比較。The in-memory physical wiring the PIR's settings imply (FBQC: the
    #: compiled ``MBQCProgram``), used only by simulated labs to rebuild the network; never serialized
    #: and not compared.
    layout: MBQCProgram | None = field(default=None, compare=False, repr=False)

    # -- serialization -------------------------------------------------------------------------
    def to_json(self, path: str | Path | None = None) -> dict[str, Any]:
        """JSON 物件（通過 pir-0.1 schema）；給 ``path`` 時同時寫成 ``*.pir.json``（spec §19.1，
        鍵排序，往返位元相同）。
        JSON object (validates against pir-0.1); with ``path`` it is also written as a ``*.pir.json``
        file (spec §19.1; sorted keys, bit-identical round trip)."""
        if path is not None:
            Path(path).write_text(self.dumps(), encoding="utf-8")
        return self._doc()

    def _doc(self) -> dict[str, Any]:
        return {
            "schema": PIR_SCHEMA_ID,
            "pir_version": PIR_VERSION,
            "device_hash": self.device_hash,
            "clock": {"source": self.clock_source, "slot_s": self.slot_s},
            "static_settings": [s.to_json() for s in self.static_settings],
            "instructions": [i.to_json() for i in self.instructions],
            "feedforward": [dict(r) for r in self.feedforward],
            "decoding": {
                "logical_bits": [b.to_json() for b in self.logical_bits],
                "heralds": list(self.heralds),
            },
            "metadata": dict(self.metadata),
        }

    def dumps(self) -> str:
        """穩定的 JSON 字串（鍵排序，往返位元相同）/ stable JSON (sorted keys, bit-identical round trip)."""
        return json.dumps(self._doc(), sort_keys=True, indent=1, ensure_ascii=False)

    @staticmethod
    def from_json(doc: dict[str, Any]) -> PhysicalIR:
        """由 JSON 物件建立（先做 schema 驗證）/ build from a JSON object (schema-validated first).

        Raises:
            PIRError: PIR-E004 版本不符 / version mismatch；PIR-E001 不符合 schema / schema violation.
        """
        # ``schema`` 可省略（spec §11 的範例沒有）；有時必須相符 / ``schema`` may be omitted (the spec §11
        # example has none) but must match when present
        if doc.get("pir_version") != PIR_VERSION or doc.get("schema", PIR_SCHEMA_ID) != PIR_SCHEMA_ID:
            raise PIRError(
                "PIR-E004",
                f"PIR 版本不符（{doc.get('schema')!r} / {doc.get('pir_version')!r}，需要 {PIR_SCHEMA_ID} / {PIR_VERSION}）",
                f"PIR version mismatch ({doc.get('schema')!r} / {doc.get('pir_version')!r}; need {PIR_SCHEMA_ID} / {PIR_VERSION})",
                "此檔由另一版的 qcsope 寫出；以目前的版本重新編譯同一個電路",
                "another version of qcsope wrote this file; compile the circuit again with the present "
                "version",
            )
        try:
            jsonschema.validate(doc, pir_schema())
        except jsonschema.ValidationError as exc:
            raise PIRError(
                "PIR-E001",
                f"PIR 不符合 schema：{exc.message}",
                f"PIR does not match the schema: {exc.message}",
                f"錯誤位於 {'/'.join(map(str, exc.absolute_path)) or '最外層'}；PIR 由編譯器產生，手改時以 "
                "PhysicalIR.from_json 檢查",
                f"the error is at {'/'.join(map(str, exc.absolute_path)) or 'the top level'}; the compiler "
                "writes PIR files, so check a hand edit with PhysicalIR.from_json",
            ) from exc
        dec = doc["decoding"]
        return PhysicalIR(
            device_hash=doc["device_hash"],
            clock_source=doc["clock"]["source"],
            slot_s=float(doc["clock"]["slot_s"]),
            static_settings=tuple(
                StaticSetting(s["component"], s["field"], float(s["value"]), s["unit"])
                for s in doc["static_settings"]
            ),
            instructions=tuple(
                Instruction(
                    int(i["slot"]),
                    float(i["offset_s"]),
                    i["op"],
                    i["target"],
                    float(i["value"]) if "value" in i else None,
                    i.get("unit"),
                    float(i["width_s"]) if "width_s" in i else None,
                    i.get("value_expr"),
                )
                for i in doc["instructions"]
            ),
            logical_bits=tuple(LogicalBit.from_json(b) for b in dec["logical_bits"]),
            heralds=tuple(dec.get("heralds", ())),
            metadata=dict(doc["metadata"]),
            feedforward=tuple(dict(r) for r in doc.get("feedforward", [])),
        )

    @staticmethod
    def loads(text: str) -> PhysicalIR:
        """由 JSON 字串讀取 / parse a JSON string."""
        return PhysicalIR.from_json(json.loads(text))

    @staticmethod
    def from_file(path: str | Path) -> PhysicalIR:
        """讀取 ``*.pir.json`` / read a ``*.pir.json`` file."""
        return PhysicalIR.loads(Path(path).read_text(encoding="utf-8"))

    # -- edits ---------------------------------------------------------------------------------
    def with_setting(self, component: str, field_: str, value: float, unit: str | None = None) -> PhysicalIR:
        """回傳修改（或新增）一個靜態設定的新 PIR（測試 A、手動實驗）。
        New PIR with one static setting changed or added (Test A, manual experiments)."""
        out = []
        found = False
        for s in self.static_settings:
            if s.component == component and s.field == field_:
                out.append(StaticSetting(component, field_, float(value), unit or s.unit))
                found = True
            else:
                out.append(s)
        if not found:
            out.append(StaticSetting(component, field_, float(value), unit or ""))
        return PhysicalIR(
            self.device_hash,
            self.clock_source,
            self.slot_s,
            tuple(out),
            self.instructions,
            self.logical_bits,
            self.heralds,
            dict(self.metadata),
            self.feedforward,
        )

    def setting(self, component: str, field_: str) -> float:
        """讀取一個靜態設定 / read one static setting."""
        for s in self.static_settings:
            if s.component == component and s.field == field_:
                return s.value
        raise KeyError(f"{component}.{field_}")

    def framed_clbits(self) -> list[int]:
        """Pauli frame 依賴量測 signal 的 clbit：有 X frame，或 X 基底讀出有 Z frame／常數。
        Clbits whose Pauli frame depends on measurement signals: an X frame, or an X-basis readout
        with a Z frame or constant (the measurement records in the metadata)."""
        flagged = {b.clbit for b in self.logical_bits if b.frame_x}
        for m in self.measurement_records():
            if (
                m.get("clbit") is not None
                and m.get("basis") != "Z"
                and (m.get("z_signals") or m.get("z_const"))
            ):
                flagged.add(int(m["clbit"]))
        return sorted(flagged)

    def measurement_records(self) -> list[dict[str, Any]]:
        """PIR ``metadata["measurements"]`` 的量測紀錄（MBQC 程式）/ the measurement records."""
        out: list[dict[str, Any]] = json.loads(str(self.metadata.get("measurements") or "[]"))
        return out

    def frame_records(self) -> list[dict[str, Any]] | None:
        """需要 Pauli frame XOR 時的量測紀錄（給 ``decode_events(measurements=…)``），否則 None。
        The measurement records when decoding needs the Pauli-frame XOR, else None.

        Raises:
            BackendError: BACK-E003，frame 依賴的 signal 沒有量測紀錄（無法由點擊得到）/ a frame signal
                has no measurement record, so clicks cannot give it.
        """
        framed = self.framed_clbits()
        if not framed:
            return None
        recs = self.measurement_records()
        have = {str(m.get("signal")) for m in recs}
        need = {s for b in self.logical_bits for s in (*b.frame_x, *b.frame_z)}
        need |= {str(s) for m in recs for s in (*(m.get("x_signals") or ()), *(m.get("z_signals") or ()))}
        outputs = {int(m["clbit"]) for m in recs if m.get("clbit") is not None}
        # FBQC 程式的 fusion 結果經 ``fusion:<signal>`` 通道給出，不需要量測紀錄 / FBQC fusion outcomes
        # arrive on ``fusion:<signal>`` channels and need no measurement record
        missing = [] if self.metadata.get("route") == "fbqc" else sorted(need - have)
        if missing or not set(framed) <= outputs:
            raise BackendError(
                "BACK-E003",
                f"clbit {framed} 的 Pauli frame 依賴沒有量測紀錄的 signal {missing}（spec §13.2）",
                f"the Pauli frame of clbits {framed} depends on signals {missing} without measurement "
                "records (spec §13.2)",
                "以 VirtualBackend 的 MBQC 路線執行（T1 引擎套用 frame）",
                "run it on the VirtualBackend MBQC route (the T1 engine applies the frame)",
            )
        return recs

    def rail_bits(self) -> list[tuple[int, tuple[str, str]]]:
        """由探測器點擊解碼用的 (clbit, (rail0, rail1))（spec §13.2）；clbit −1 為只要求符合、不寫入的
        探測器對（:meth:`coincidences`）/ a clbit of −1 marks a pair that only has to coincide. frame 依賴 signal 的位元改由
        :meth:`frame_records` 加 ``decode_events(measurements=…)`` 解碼（X frame 以點擊得到的 signal XOR）。
        (clbit, (rail0, rail1)) for click decoding. Bits whose frame depends on signals are decoded
        with :meth:`frame_records` and ``decode_events(measurements=…)`` instead (the X frame is the XOR
        of signals obtained from clicks).

        Raises:
            BackendError: BACK-E003，有 frame 依賴 signal 的位元（請用 :meth:`frame_records`）/ some bit's
                frame depends on signals (use :meth:`frame_records`).
        """
        framed = self.framed_clbits()
        if framed:
            raise BackendError(
                "BACK-E003",
                f"clbit {framed} 的 Pauli frame 依賴量測 signal，需以 frame_records() 解碼（spec §13.2）",
                f"the Pauli frame of clbits {framed} depends on measurement signals; decode with "
                "frame_records() (spec §13.2)",
                "以 pir.frame_records() 取得這些位元的 frame，再交給 decode_events(measurements=…)",
                "take the frames of these bits from pir.frame_records() and pass them to "
                "decode_events(measurements=...)",
            )
        bits = [(b.clbit, (b.rails[0], b.rails[1])) for b in self.logical_bits]
        return [*bits, *((-1, rails) for rails in self.coincidences())]

    def coincidences(self) -> tuple[tuple[str, str], ...]:
        """不寫入 clbit、但必須剛好點擊其中一軌的探測器對（postselected CZ 作用過卻未量測的 qubit）。
        Detector pairs of which exactly one rail must click although no clbit is written (qubits a
        post-selected CZ touched that the circuit does not measure)."""
        pairs = json.loads(str(self.metadata.get("coincidences") or "[]"))
        return tuple((str(a), str(b)) for a, b in pairs)

    def windows(self) -> dict[str, tuple[float, float]]:
        """探測器 → (視窗起點, 寬度)，時間從時槽 0 起算 / detector → (window start, width), timed from slot 0."""
        return {
            i.target: (i.slot * self.slot_s + i.offset_s, float(i.width_s or 0.0))
            for i in self.instructions
            if i.op == "detect_window"
        }


#: 訊息用的 SI 單位名稱 / the SI unit names used in messages
_SI_NAME = {"voltage": "V", "power": "W", "length": "m", "angle": "rad", "time": "s", "temperature": "K"}


def _si(what: str, value: float, unit: str | None, dimension: str) -> float:
    """PIR 的值換成 SI；沒寫單位就是 SI / a PIR value in SI; without a unit it is in SI already.

    Raises:
        PIRError: PIR-E003，單位不是這個量的單位 / the unit does not belong to this quantity.
    """
    si = _SI_NAME.get(dimension) or si_unit(dimension)
    if not unit or unit == si:
        return float(value)
    try:
        return parse_quantity({"value": float(value), "unit": unit}, dimension)
    except QHDLUnitError as exc:
        raise PIRError(
            "PIR-E003",
            f"{what} 的單位 '{unit}' 不是 {dimension} 的單位（{exc.message_zh}）",
            f"the unit '{unit}' of {what} is not a unit of {dimension} ({exc.message_en})",
            f"以 {si} 給值",
            f"give the value in {si}",
        ) from exc


def eo_volts(ins: Instruction) -> float | None:
    """``set_eo_phase`` 直接給定的驅動電壓（V）；沒寫單位就是 V，其他電壓單位會換算。別的指令，以及由
    feed-forward 規則決定的角度（``value_expr``），為 None。
    The drive voltage (V) a ``set_eo_phase`` states: V without a unit, other voltage units are converted. None
    for other instructions and for angles a feed-forward rule decides (``value_expr``).

    Raises:
        PIRError: PIR-E003，單位不是電壓 / the unit is not a voltage.
    """
    if ins.op != "set_eo_phase" or ins.value is None:
        return None
    return _si(f"set_eo_phase {ins.target}", ins.value, ins.unit, "voltage")


def eo_in_volts(pir: PhysicalIR) -> PhysicalIR:
    """把時序裡每個 EO 電壓寫成 V 的 PIR，因此檢查的值就是儀器收到的值 / the PIR with every timed EO voltage
    written in V, so that the value checked is the value the instrument gets.

    Raises:
        PIRError: PIR-E003。
    """
    volts = [eo_volts(i) for i in pir.instructions]
    return replace(
        pir,
        instructions=tuple(
            i if v is None else replace(i, value=v, unit="V")
            for i, v in zip(pir.instructions, volts, strict=True)
        ),
    )


def split_slot(t: float, slot_s: float) -> tuple[int, float]:
    """時間 → (時槽, 時槽內偏移)，0 ≤ 偏移 < slot_s；k·slot_s 的浮點誤差不會落到前一個時槽 / time → (slot,
    in-slot offset) with 0 ≤ offset < slot_s; the rounding error of k·slot_s never lands in slot k − 1."""
    k = math.floor(t / slot_s + 1e-9)
    return k, max(0.0, t - k * slot_s)


def photon_sequence(
    start: Sequence[Instruction], windows: Mapping[str, tuple[float, float]], slot_s: float
) -> tuple[Instruction, ...]:
    """單次觸發的指令序列：``start``（觸發與開關）加上每個探測器的偵測視窗（spec §5.4）。
    The instructions of a single shot: ``start`` (triggers, switches) plus one detection window per
    detector (spec §5.4).

    視窗以到達時間為中心；最早的視窗若在觸發之前就要打開，整個序列（含觸發）一起延後，所以每個指令都有
    時槽 ≥ 0 與 0 ≤ 偏移 < slot_s。
    A window is centred on the arrival time. If the earliest one must open before the trigger, the whole
    sequence (trigger included) starts later, so every instruction has slot ≥ 0 and 0 ≤ offset < slot_s.

    Args:
        start: 時槽從 0 起算的指令 / instructions whose slots count from 0.
        windows: 探測器 → (相對於觸發的到達時間, 視窗寬度) / detector → (arrival time after the trigger,
            window width).
        slot_s: 時槽長度 / slot length.
    """
    shift = max(0.0, -min((t - w / 2.0 for t, w in windows.values()), default=0.0))
    out: list[Instruction] = []
    for i in start:
        k, offset = split_slot(i.slot * slot_s + i.offset_s + shift, slot_s)
        out.append(replace(i, slot=k, offset_s=offset))
    for det, (t, w) in windows.items():
        k, offset = split_slot(max(t - w / 2.0 + shift, 0.0), slot_s)
        out.append(Instruction(k, offset, "detect_window", det, None, None, w))
    return tuple(out)


def sequence_duration(instructions: Sequence[Instruction], slot_s: float) -> float:
    """涵蓋所有指令與偵測視窗的時間（時槽的整數倍）/ the time that covers every instruction and window (whole
    slots)."""
    n = 1
    for i in instructions:
        n = max(n, i.slot + max(1, math.ceil((i.offset_s + float(i.width_s or 0.0)) / slot_s - 1e-9)))
    return n * slot_s


@cache
def pir_schema() -> dict[str, Any]:
    """pir-0.1 JSON Schema."""
    text = files("qcsope.compiler").joinpath("schema/pir-0.1.json").read_text(encoding="utf-8")
    out: dict[str, Any] = json.loads(text)
    return out


_SETTING_RANGES = {
    "internal_phase.power": "control.internal_phase",
    "external_phase.power": "control.external_phase",
}


def validate_pir_against_device(pir: PhysicalIR, device: Device) -> None:
    """檢查每個 target 存在、每個值在致動器範圍內、device hash 相符。
    Check that every target exists, every value is within actuator range and the device hash matches.

    Raises:
        PIRError: PIR-E005 hash 不符、PIR-E002 目標不存在、PIR-E003 超出範圍 / hash mismatch, missing
            target, out of range.
    """
    if pir.device_hash != device.hash():
        raise PIRError(
            "PIR-E005",
            "PIR 是為另一個裝置編譯的（device hash 不同）",
            "the PIR was compiled for another device (device hash differs)",
            "以目前的裝置重新編譯",
            "recompile for the current device",
        )
    comps = device.components
    for s in pir.static_settings:
        if s.component not in comps:
            raise PIRError(
                "PIR-E002",
                f"沒有元件 {s.component}",
                f"no component {s.component}",
                f"裝置中最接近的 id：{choices(comps, s.component, 4)}；裝置改過時重新編譯",
                f"closest ids of the device: {choices(comps, s.component, 4)}; recompile if the device has "
                "changed",
            )
        ctrl = _SETTING_RANGES.get(s.field)
        if ctrl is not None:
            fv = comps[s.component].layer("design").get(ctrl)
            if fv is not None and fv.range_si is not None:
                lo, hi = fv.range_si
                if not (lo - 1e-15 <= s.value <= hi + 1e-15):
                    raise PIRError(
                        "PIR-E003",
                        f"{s.component}.{s.field} = {s.value:.6g} 超出致動器範圍 [{lo:.6g}, {hi:.6g}]",
                        f"{s.component}.{s.field} = {s.value:.6g} is outside the actuator range [{lo:.6g}, {hi:.6g}]",
                        f"相位可加減 2π 使功率落在範圍內，否則在 QHDL 放寬 {ctrl} 的 range",
                        "shift the phase by 2π to bring the power into the range, or widen the range of "
                        f"{ctrl} in the QHDL file",
                    )
        _check_setting(device, s)
    ff_ids = {str(r.get("id")) for r in pir.feedforward}
    for i in pir.instructions:
        if i.target not in comps:
            raise PIRError(
                "PIR-E002",
                f"指令目標 {i.target} 不存在",
                f"instruction target {i.target} does not exist",
                f"裝置中最接近的 id：{choices(comps, i.target, 4)}；裝置改過時重新編譯",
                f"closest ids of the device: {choices(comps, i.target, 4)}; recompile if the device has "
                "changed",
            )
        if not 0.0 <= i.offset_s < pir.slot_s:
            raise PIRError(
                "PIR-E003",
                f"{i.op} {i.target} 的時槽內偏移 {i.offset_s:.6g} s 不在 [0, {pir.slot_s:.6g})",
                f"the in-slot offset {i.offset_s:.6g} s of {i.op} {i.target} is outside [0, {pir.slot_s:.6g})",
                "以目前的編譯器重新編譯",
                "recompile with the current compiler",
            )
        kinds = _OP_TARGET_TYPES.get(i.op)
        ctype = comps[i.target].type
        if kinds is not None and _is_photonic(ctype) and ctype not in kinds:
            raise PIRError(
                "PIR-E002",
                f"{i.op} 的目標 {i.target} 是 {ctype}，不是 {' / '.join(kinds)}",
                f"the target {i.target} of {i.op} is a {ctype}, not a {' / '.join(kinds)}",
                f"{i.op} 可用的元件：{choices(c for c, comp in comps.items() if comp.type in kinds)}",
                f"components {i.op} can address: "
                f"{choices(c for c, comp in comps.items() if comp.type in kinds)}",
            )
        if i.value_expr is not None:
            ref = i.value_expr[3:] if i.value_expr.startswith("ff.") else None
            if ref not in ff_ids:
                raise PIRError(
                    "PIR-E002",
                    f"{i.target} 的 value_expr {i.value_expr!r} 沒有對應的 feed-forward 規則",
                    f"the value_expr {i.value_expr!r} of {i.target} names no feed-forward rule",
                    f"寫成 ff.<規則 id>；PIR 中的規則：{choices(ff_ids)}",
                    f"write ff.<rule id>; rules of this PIR: {choices(ff_ids)}",
                )
        if i.value is not None and not math.isfinite(float(i.value)):
            raise PIRError(
                "PIR-E003",
                f"{i.target} 的值不是有限數",
                f"the value of {i.target} is not finite",
                f"目前為 {i.value}；重新編譯，或在手改的指令填入有限的數字",
                f"got {i.value}; recompile, or put a finite number into the edited instruction",
            )
        eo_volts(i)
    for b in pir.logical_bits:
        for r in b.rails:
            if r not in comps:
                raise PIRError(
                    "PIR-E002",
                    f"解碼用探測器 {r} 不存在",
                    f"decoding detector {r} does not exist",
                    "裝置上的探測器："
                    f"{choices((c for c, comp in comps.items() if comp.type in _DETECTOR_TYPES), r)}",
                    "detectors of the device: "
                    f"{choices((c for c, comp in comps.items() if comp.type in _DETECTOR_TYPES), r)}",
                )
    for h in pir.heralds:
        # 預告：裝置上的探測器，或組裝預告／fusion 結果的虛擬通道 / heralds are device detectors or the
        # assembly-herald / fusion-outcome pseudo channels
        if h == ASSEMBLY_HERALD or h.startswith(_FUSION_CHANNEL):
            continue
        if h not in comps or (_is_photonic(comps[h].type) and comps[h].type not in _DETECTOR_TYPES):
            raise PIRError(
                "PIR-E002",
                f"預告探測器 {h} 不存在",
                f"herald detector {h} does not exist",
                "裝置上的探測器："
                f"{choices((c for c, comp in comps.items() if comp.type in _DETECTOR_TYPES), h)}；虛擬通道為"
                f" {ASSEMBLY_HERALD} 或 {_FUSION_CHANNEL}<id>",
                "detectors of the device: "
                f"{choices((c for c, comp in comps.items() if comp.type in _DETECTOR_TYPES), h)}; the "
                f"pseudo channels are {ASSEMBLY_HERALD} and {_FUSION_CHANNEL}<id>",
            )


#: 指令 → 允許的光量子目標型別（plugin 架構的元件不檢查）/ instruction → allowed photonic target types
_DETECTOR_TYPES = ("snspd", "spad")
_OP_TARGET_TYPES: dict[str, tuple[str, ...]] = {
    "trigger_source": ("qd_single_photon_source", "spdc_source", "pulsed_laser"),
    "detect_window": _DETECTOR_TYPES,
    "set_eo_phase": ("eo_phase_modulator", "eo_switch"),
    "set_switch": ("active_demux", "eo_switch"),
}
_FUSION_CHANNEL = "fusion:"
_WAVEPLATES = ("half_wave_plate", "quarter_wave_plate")
_STARK_FIELDS = ("stark_voltage", "stark_tuning")


def _is_photonic(type_name: str) -> bool:
    spec = get_spec(type_name)
    return spec is not None and spec.architecture == "photonic"


def _check_setting(device: Device, s: StaticSetting) -> None:
    """靜態設定的欄位與範圍：runtime 欄位的物理範圍、波片角、Stark 調諧 / a static setting's field and
    range: physical range of a runtime field, waveplate angle, Stark tuning."""
    comp = device.components[s.component]
    if not math.isfinite(float(s.value)):
        raise PIRError(
            "PIR-E003",
            f"{s.component}.{s.field} 不是有限數",
            f"{s.component}.{s.field} is not finite",
            f"目前為 {s.value}；以 with_setting() 填入有限的 SI 值，或重新編譯",
            f"got {s.value}; set a finite SI value with with_setting(), or recompile",
        )
    spec = get_spec(comp.type)
    if spec is None:
        return
    fs = spec.runtime_fields.get(s.field)
    if fs is not None and fs.kind == "quantity":
        # 靜態設定的值一律是 SI（spec §11），單位只是標示；標示別的單位表示值被寫錯了 / a static setting is in
        # SI (spec §11) and the unit is a tag: another unit means that the value is not what was intended
        what = f"{s.component}.{s.field}"
        if _si(what, s.value, s.unit, fs.dimension) != s.value:
            si = _SI_NAME.get(fs.dimension) or si_unit(fs.dimension)
            raise PIRError(
                "PIR-E003",
                f"{what} = {s.value:.6g} {s.unit}：靜態設定的值必須是 SI（{si}）",
                f"{what} = {s.value:.6g} {s.unit}: a static setting must be in SI ({si})",
                f"以 with_setting('{s.component}', '{s.field}', "
                f"{_si(what, s.value, s.unit, fs.dimension):.6g}, '{si}') 改寫",
                f"rewrite it with with_setting('{s.component}', '{s.field}', "
                f"{_si(what, s.value, s.unit, fs.dimension):.6g}, '{si}')",
            )
    if fs is not None and fs.physical is not None:
        lo, hi = fs.physical
        if not (lo - 1e-15 <= s.value <= hi + 1e-15):
            raise PIRError(
                "PIR-E003",
                f"{s.component}.{s.field} = {s.value:.6g} 超出物理範圍 [{lo:.6g}, {hi:.6g}]",
                f"{s.component}.{s.field} = {s.value:.6g} is outside the physical range [{lo:.6g}, {hi:.6g}]",
                f"值以 SI 單位計（{si_unit(fs.dimension)}）；例如 20 mW 是 0.02",
                f"the value is in SI units ({si_unit(fs.dimension)}); 20 mW, say, is 0.02",
            )
    if s.field == "fast_axis_angle" and comp.type not in _WAVEPLATES:
        raise PIRError(
            "PIR-E002",
            f"{s.component} 是 {comp.type}，沒有波片快軸角",
            f"{s.component} is a {comp.type} and has no waveplate fast-axis angle",
            "把設定移到波片元件："
            f"{choices(c for c, x in device.components.items() if x.type in _WAVEPLATES)}",
            "move the setting to a waveplate: "
            f"{choices(c for c, x in device.components.items() if x.type in _WAVEPLATES)}",
        )
    if s.field in _STARK_FIELDS:
        if comp.type != "qd_single_photon_source":
            raise PIRError(
                "PIR-E002",
                f"{s.component} 是 {comp.type}，不能 Stark 調諧",
                f"{s.component} is a {comp.type} and cannot be Stark-tuned",
                "把設定移到量子點光源："
                f"{choices(c for c, x in device.components.items() if x.type == 'qd_single_photon_source')}",
                "move the setting to a quantum-dot source: "
                f"{choices(c for c, x in device.components.items() if x.type == 'qd_single_photon_source')}",
            )
        if s.field == "stark_voltage" and not any(
            comp.layer(layer).get("stark_tuning_coefficient") is not None
            for layer in ("design", "calibration")
        ):
            raise PIRError(
                "PIR-E003",
                f"{s.component} 沒有 stark_tuning_coefficient，無法以電壓調諧",
                f"{s.component} has no stark_tuning_coefficient, so a tuning voltage has no effect",
                f"在 {s.component} 的 design 加上 stark_tuning_coefficient（Hz/V），或以 stark_tuning 直接設"
                "定頻移",
                f"add stark_tuning_coefficient (Hz/V) to the design of {s.component}, or set the shift "
                "directly with stark_tuning",
            )

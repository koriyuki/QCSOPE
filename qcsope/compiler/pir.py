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
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import jsonschema

from qcsope.errors import PIRError
from qcsope.hardware import Device

__all__ = [
    "Instruction",
    "LogicalBit",
    "PhysicalIR",
    "StaticSetting",
    "pir_schema",
    "validate_pir_against_device",
]

PIR_SCHEMA_ID = "qcsope.pir/0.1"
PIR_VERSION = "0.1"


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
    """邏輯位元的解碼方式 / how one logical bit is decoded."""

    clbit: int
    kind: str  # "dual_rail" | "polarization"
    rails: tuple[str, str]

    def to_json(self) -> dict[str, Any]:
        return {"clbit": self.clbit, "kind": self.kind, "rails": list(self.rails)}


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
    metadata: dict[str, str | float | int | bool | None] = field(default_factory=dict)
    feedforward: tuple[dict[str, Any], ...] = ()

    # -- serialization -------------------------------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        """JSON 物件（通過 pir-0.1 schema）/ JSON object (validates against pir-0.1)."""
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
        return json.dumps(self.to_json(), sort_keys=True, indent=1, ensure_ascii=False)

    def to_file(self, path: str | Path) -> Path:
        """寫入 ``*.pir.json`` / write a ``*.pir.json`` file."""
        p = Path(path)
        p.write_text(self.dumps(), encoding="utf-8")
        return p

    @staticmethod
    def from_json(doc: dict[str, Any]) -> PhysicalIR:
        """由 JSON 物件建立（先做 schema 驗證）/ build from a JSON object (schema-validated first).

        Raises:
            PIRError: PIR-E004 版本不符 / version mismatch；PIR-E001 不符合 schema / schema violation.
        """
        if doc.get("pir_version") != PIR_VERSION or doc.get("schema") != PIR_SCHEMA_ID:
            raise PIRError(
                "PIR-E004",
                f"PIR 版本不符（{doc.get('schema')!r} / {doc.get('pir_version')!r}，需要 {PIR_SCHEMA_ID} / {PIR_VERSION}）",
                f"PIR version mismatch ({doc.get('schema')!r} / {doc.get('pir_version')!r}; need {PIR_SCHEMA_ID} / {PIR_VERSION})",
            )
        try:
            jsonschema.validate(doc, pir_schema())
        except jsonschema.ValidationError as exc:
            raise PIRError(
                "PIR-E001",
                f"PIR 不符合 schema：{exc.message}",
                f"PIR does not match the schema: {exc.message}",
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
            logical_bits=tuple(
                LogicalBit(int(b["clbit"]), b["kind"], (b["rails"][0], b["rails"][1]))
                for b in dec["logical_bits"]
            ),
            heralds=tuple(dec["heralds"]),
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

    def windows(self) -> dict[str, tuple[float, float]]:
        """探測器 → (視窗起點, 寬度)（時槽內）/ detector → (window start, width) within the slot."""
        return {
            i.target: (i.slot * self.slot_s + i.offset_s, float(i.width_s or 0.0))
            for i in self.instructions
            if i.op == "detect_window"
        }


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
            raise PIRError("PIR-E002", f"沒有元件 {s.component}", f"no component {s.component}")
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
                    )
    for i in pir.instructions:
        if i.target not in comps:
            raise PIRError(
                "PIR-E002", f"指令目標 {i.target} 不存在", f"instruction target {i.target} does not exist"
            )
    for b in pir.logical_bits:
        for r in b.rails:
            if r not in comps:
                raise PIRError(
                    "PIR-E002", f"解碼用探測器 {r} 不存在", f"decoding detector {r} does not exist"
                )

"""離子阱 PIR 方言 ``qcsope.pir.trapped_ion/0.1``（spec §5.5 ``qcsope.pir_dialects``）。

The trapped-ion PIR dialect ``qcsope.pir.trapped_ion/0.1``.

指令（時間為絕對秒；交互作用表象）/ instructions (absolute seconds; interaction picture):

* ``raman_pulse``：同向 Raman 載波脈衝（Rabi 頻率、雷射相位）/ copropagating carrier pulse.
* ``ms_gate``：反向 Raman 光束的紅藍邊帶雙色脈衝（Mølmer–Sørensen），每個離子各自的自旋相位、
  邊帶失諧 δ / bichromatic sideband pulse with a spin phase per ion and the detuning δ.
* ``detect``：螢光偵測，結果寫入 clbit / fluorescence detection into a clbit.
"""

from __future__ import annotations

from typing import Any

from qcsope.compiler.dialects import PIRDialect

__all__ = ["DIALECT", "SCHEMA"]

_NUM = {"type": "number"}
_POS = {"type": "number", "exclusiveMinimum": 0}


def _op(name: str, required: list[str]) -> dict[str, Any]:
    return {"if": {"properties": {"op": {"const": name}}}, "then": {"required": required}}


SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://qcsope.dev/schema/pir-trapped-ion-0.1.json",
    "title": "QCSOPE Physical IR — trapped-ion dialect 0.1",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "dialect", "device_hash", "instructions", "readout", "metadata"],
    "properties": {
        "schema": {"const": "qcsope.pir.trapped_ion/0.1"},
        "dialect": {"const": "trapped_ion"},
        "device_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
        "instructions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["t_s", "duration_s", "op"],
                "properties": {
                    "t_s": {"type": "number", "minimum": 0},
                    "duration_s": _POS,
                    "op": {"enum": ["raman_pulse", "ms_gate", "detect"]},
                    "target": {"type": "string", "minLength": 1},
                    "targets": {"type": "array", "items": {"type": "string"}, "minItems": 2},
                    "laser": {"type": "string"},
                    "rabi_frequency_hz": {"type": "number", "minimum": 0},
                    "phase_rad": _NUM,
                    "phases_rad": {"type": "array", "items": _NUM, "minItems": 2},
                    "detuning_hz": _NUM,
                    "detector": {"type": "string"},
                    "clbit": {"type": "integer", "minimum": 0},
                },
                "allOf": [
                    _op("raman_pulse", ["target", "laser", "rabi_frequency_hz", "phase_rad"]),
                    _op("ms_gate", ["targets", "laser", "rabi_frequency_hz", "phases_rad", "detuning_hz"]),
                    _op("detect", ["target", "detector", "clbit"]),
                ],
            },
        },
        "readout": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["clbit", "qubit"],
                "properties": {"clbit": {"type": "integer", "minimum": 0}, "qubit": {"type": "string"}},
            },
        },
        "metadata": {
            "type": "object",
            "additionalProperties": {"type": ["string", "number", "integer", "boolean", "null"]},
        },
    },
}


def _n_qubits(rd: Any) -> int:
    return sum(1 for c in rd.device.components.values() if c.type == "trapped_ion")


DIALECT = PIRDialect(
    "trapped_ion",
    "trapped_ion",
    SCHEMA,
    ("raman_pulse", "ms_gate", "detect"),
    "離子阱 PIR：Raman 載波脈衝、Mølmer–Sørensen 雙色脈衝、螢光偵測",
    "trapped-ion PIR: Raman carrier pulses, Mølmer–Sørensen bichromatic pulses, fluorescence detection",
    "ion_hyperfine",
    _n_qubits,
)

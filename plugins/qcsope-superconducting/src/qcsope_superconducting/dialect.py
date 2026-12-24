"""超導 PIR 方言 ``qcsope.pir.superconducting/0.2``（spec §5.5 ``qcsope.pir_dialects``）。

The superconducting PIR dialect ``qcsope.pir.superconducting/0.2``.

``frame_frequencies_hz`` 是每個 qubit 控制線的參考頻率（編譯器假設的閒置頻率）；脈衝在以它旋轉的框架中
描述，所以實際頻率不同的 qubit 會看到失諧的驅動。``frame_frequencies_hz`` holds the reference frequency of
each qubit's control line (the idle frequency the compiler assumed). Pulses are described in the frame
rotating at it, so a qubit whose actual frequency differs sees a detuned drive.

指令（時間為絕對秒）/ instructions (absolute seconds):

* ``drag_pulse``：高斯 DRAG 微波脈衝（峰值 Rabi 頻率、相位、σ、DRAG 係數、失諧）。
* ``flux_pulse``：磁通平台（目標 Φ/Φ0、餘弦上升時間）。
* ``coupler_pulse``：可調耦合器的高斯開啟（振幅 0..1、σ）。
* ``measure``：色散讀出，結果寫入 clbit。
"""

from __future__ import annotations

from typing import Any

from qcsope.compiler.dialects import PIRDialect

__all__ = ["DIALECT", "SCHEMA"]

_NUM = {"type": "number"}
_POS = {"type": "number", "exclusiveMinimum": 0}


def _op(name: str, required: list[str], props: dict[str, Any]) -> dict[str, Any]:
    return {
        "if": {"properties": {"op": {"const": name}}},
        "then": {"required": required, "properties": props},
    }


SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://qcsope.dev/schema/pir-superconducting-0.2.json",
    "title": "QCSOPE Physical IR — superconducting dialect 0.2",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema",
        "dialect",
        "device_hash",
        "frame_frequencies_hz",
        "instructions",
        "readout",
        "metadata",
    ],
    "properties": {
        "schema": {"const": "qcsope.pir.superconducting/0.2"},
        "dialect": {"const": "superconducting"},
        "device_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
        "frame_frequencies_hz": {"type": "object", "additionalProperties": _POS},
        "instructions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["t_s", "duration_s", "op", "target"],
                "properties": {
                    "t_s": {"type": "number", "minimum": 0},
                    "duration_s": _POS,
                    "op": {"enum": ["drag_pulse", "flux_pulse", "coupler_pulse", "measure"]},
                    "target": {"type": "string", "minLength": 1},
                    "amplitude_hz": _NUM,
                    "phase_rad": _NUM,
                    "sigma_s": _POS,
                    "drag": _NUM,
                    "detuning_hz": _NUM,
                    "flux": _NUM,
                    "rise_s": {"type": "number", "minimum": 0},
                    "amplitude": {"type": "number", "minimum": 0, "maximum": 1},
                    "resonator": {"type": "string"},
                    "clbit": {"type": "integer", "minimum": 0},
                },
                "allOf": [
                    _op("drag_pulse", ["amplitude_hz", "phase_rad", "sigma_s", "drag", "detuning_hz"], {}),
                    _op("flux_pulse", ["flux", "rise_s"], {}),
                    _op("coupler_pulse", ["amplitude", "sigma_s"], {}),
                    _op("measure", ["resonator", "clbit"], {}),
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
    return sum(1 for c in rd.device.components.values() if c.type == "transmon")


DIALECT = PIRDialect(
    "superconducting",
    "superconducting",
    SCHEMA,
    ("drag_pulse", "flux_pulse", "coupler_pulse", "measure"),
    "超導 PIR：DRAG 微波脈衝、磁通脈衝、耦合器脈衝、色散讀出",
    "superconducting PIR: DRAG microwave pulses, flux pulses, coupler pulses, dispersive readout",
    "transmon",
    _n_qubits,
)

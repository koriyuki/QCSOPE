"""超導 PIR 方言 ``qcsope.pir.superconducting/0.1``（spec §5.5 ``qcsope.pir_dialects``）。

The superconducting PIR dialect ``qcsope.pir.superconducting/0.1``.

指令（時間為絕對秒；脈衝在各 qubit 閒置頻率的旋轉框架中描述）/ instructions (absolute seconds;
pulses described in each qubit's idle-frequency frame):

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
    "$id": "https://qcsope.dev/schema/pir-superconducting-0.1.json",
    "title": "QCSOPE Physical IR — superconducting dialect 0.1",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "dialect", "device_hash", "instructions", "readout", "metadata"],
    "properties": {
        "schema": {"const": "qcsope.pir.superconducting/0.1"},
        "dialect": {"const": "superconducting"},
        "device_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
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

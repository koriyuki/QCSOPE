"""Logical IR（spec §10.2）：電路的邏輯操作序列，只含閘名、qubit 與角度。

Logical IR (spec §10.2): the circuit's logical operations, holding only gate names, qubits and
angles — never matrices.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from qcsope.jsontypes import JSONObject

__all__ = ["GATE_ARITY", "ClassicalCondition", "LogicalIR", "LogicalOp", "OpName"]

OpName = Literal[
    "h", "x", "y", "z", "s", "sdg", "t", "tdg", "rx", "ry", "rz", "u",
    "cx", "cz", "ccx", "ccz", "swap", "cswap", "measure", "reset", "barrier",
]  # fmt: skip

# (qubit 數, 參數數) / (number of qubits, number of parameters)
GATE_ARITY: dict[str, tuple[int, int]] = {
    "h": (1, 0), "x": (1, 0), "y": (1, 0), "z": (1, 0), "s": (1, 0), "sdg": (1, 0),
    "t": (1, 0), "tdg": (1, 0), "rx": (1, 1), "ry": (1, 1), "rz": (1, 1), "u": (1, 3),
    "cx": (2, 0), "cz": (2, 0), "swap": (2, 0), "ccx": (3, 0), "ccz": (3, 0), "cswap": (3, 0),
    "measure": (1, 0), "reset": (1, 0),
    # 古典控制的 Rz：Rz(θ·b_c)，b_c 為先前量測的 clbit（feed-forward，CP10）/ classically controlled
    # Rz(θ·b_c) on an earlier measured clbit (feed-forward, CP10)
    "rz_if": (1, 1),
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class ClassicalCondition:
    """古典條件（spec §10.2）：只有 clbit 等於 ``value`` 時才執行操作 / classical condition: the op runs
    only when the clbit equals ``value``."""

    clbit: int
    value: int = 1

    def to_json(self) -> dict[str, int]:
        return {"clbit": self.clbit, "value": self.value}


@dataclass(frozen=True, slots=True)
class LogicalOp:
    """一個邏輯操作 / one logical operation."""

    name: str
    qubits: tuple[int, ...]
    params: tuple[float, ...] = ()
    clbits: tuple[int, ...] = ()
    condition: ClassicalCondition | None = None
    #: 在 OpenQASM 原始碼的行號（僅供診斷，不影響相等、JSON 與雜湊）/ line in the OpenQASM source (diagnostics
    #: only; not part of equality, JSON or hashes)
    line: int | None = field(default=None, compare=False, repr=False)

    def to_json(self) -> dict[str, Any]:
        """JSON 表示 / JSON form."""
        out: dict[str, Any] = {
            "name": self.name,
            "qubits": list(self.qubits),
            "params": list(self.params),
            "clbits": list(self.clbits),
        }
        if self.condition is not None:
            out["condition"] = self.condition.to_json()
        return out


@dataclass(frozen=True, slots=True)
class LogicalIR:
    """邏輯電路 / logical circuit."""

    n_qubits: int
    n_clbits: int
    ops: tuple[LogicalOp, ...] = field(default_factory=tuple)
    name: str = "circuit"
    #: 電路的中繼資料（例如 ``compiled_with_known_answer``）/ circuit metadata.
    metadata: JSONObject = field(default_factory=dict, compare=False)

    def to_json(self) -> dict[str, Any]:
        """JSON 表示（run bundle 的 circuit.json）/ JSON form (run-bundle ``circuit.json``)."""
        return {
            "schema": "qcsope.logical_ir/0.1",
            "name": self.name,
            "n_qubits": self.n_qubits,
            "n_clbits": self.n_clbits,
            "ops": [op.to_json() for op in self.ops],
            **({"metadata": dict(self.metadata)} if self.metadata else {}),
        }

    @staticmethod
    def from_json(doc: Mapping[str, Any]) -> LogicalIR:
        """由 :meth:`to_json` 的輸出重建 / rebuild from the output of :meth:`to_json`."""
        ops = tuple(
            LogicalOp(
                str(o["name"]),
                tuple(int(q) for q in o["qubits"]),
                tuple(float(x) for x in o.get("params", ())),
                tuple(int(c) for c in o.get("clbits", ())),
                ClassicalCondition(int(o["condition"]["clbit"]), int(o["condition"].get("value", 1)))
                if o.get("condition")
                else None,
            )
            for o in doc["ops"]
        )
        return LogicalIR(
            int(doc["n_qubits"]),
            int(doc["n_clbits"]),
            ops,
            str(doc.get("name", "circuit")),
            dict(doc.get("metadata") or {}),
        )

    def dumps(self) -> str:
        """穩定的 JSON 字串 / stable JSON string."""
        return json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"))

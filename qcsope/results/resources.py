"""有 QEC 執行的資源報告（spec §15、§16.2）；放在 results 層，``Result.resources`` 可直接讀回。

The resource report of a run with QEC (spec §15, §16.2); it lives in the results layer so that
``Result.resources`` can read it back.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

__all__ = ["LogicalResourceReport"]


@dataclass(frozen=True, slots=True)
class LogicalResourceReport:
    """有 QEC 執行的硬體資源（spec §16.2、AC-12.5）/ hardware resources of a run with QEC.

    Attributes:
        logical_qubits: 邏輯 qubit 數 / logical qubits.
        peak_patches: 同時存在的 patch 數上限（資料 + lattice surgery 輔助 + 蒸餾工廠）/ peak patches.
        cycles: 邏輯週期數（依序排程）/ logical cycles (sequential schedule).
        machine_time_s: 一個 shot 的機器時間 / machine time per shot.
        photons: fusion 消耗的光子數 / photons consumed by fusions.
        photons_generated: 含多工的光子產生數 / photons generated including multiplexing.
        fusions: 物理 fusion 數 / physical fusions.
        resource_states: 資源態數 / resource states.
        sources: 同時運作的光源（GHZ-3 產生器）數 / concurrent sources (GHZ-3 generators).
        t_count: T 閘數 / T gates.
        magic_states: 注入的 magic state 數（蒸餾時含拒絕）/ injected magic states.
        distillation: ``"none"`` 或 ``"15to1"``.
    """

    logical_qubits: int
    peak_patches: int
    cycles: float
    machine_time_s: float
    photons: float
    photons_generated: float
    fusions: float
    resource_states: float
    sources: int
    t_count: int
    magic_states: float
    distillation: str

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> LogicalResourceReport:
        """``to_json`` 的反向；缺欄位時拋出 KeyError，不補零 / inverse of ``to_json``; a missing field
        raises KeyError rather than reading as zero."""
        kinds = {
            "logical_qubits": int,
            "peak_patches": int,
            "sources": int,
            "t_count": int,
            "distillation": str,
        }
        return cls(**{f: kinds.get(f, float)(d[f]) for f in cls.__dataclass_fields__})

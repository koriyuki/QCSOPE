"""CP12 測試共用的裝置與後端 / shared devices and backends for the CP12 tests."""

from __future__ import annotations

import copy
import tempfile
from functools import cache
from typing import Any

from fbqc_helpers import P2, _doc

from qcsope.backends import VirtualBackend
from qcsope.compiler import QECOptions
from qcsope.hardware import Device, device_from_mapping
from qcsope.logical import LogicalErrorModel, build_logical_error_model

# 與 tests/qec 相同：boosted fusion 的 SNSPD 以 L1、效率 0.995 → (2,2) 編碼低於閾值；0.97 → 高於
# As in tests/qec: SNSPDs at L1 with 99.5 % efficiency → the (2,2)-encoded network is below threshold;
# 97 % → above
BELOW = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}
ABOVE = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.97}
SHOTS = 1500


@cache
def device(kind: str = "below") -> Device:
    ov: dict[str, Any] = dict(BELOW if kind == "below" else ABOVE)
    return device_from_mapping(copy.deepcopy(_doc()), preset="ideal", overrides=ov, base_dir=P2.parent)


@cache
def run_dir() -> str:
    return tempfile.mkdtemp(prefix="qcsope-cp12-")


@cache
def model(kind: str = "below", distillation: str = "none", d: int = 3) -> LogicalErrorModel:
    rd = device(kind).realize(1)
    return build_logical_error_model(rd, d, shots=SHOTS, distillation=distillation, run_dir=run_dir())  # type: ignore[arg-type]


def t3_backend(
    kind: str = "below",
    distillation: str = "none",
    *,
    ideal: bool = False,
    seed: int = 1,
    supplied: bool = True,
) -> VirtualBackend:
    """``supplied=False``：後端自己推導邏輯錯誤模型（自帶的模型不隨實體與 overrides 改變）/ the backend
    derives its logical error model itself (a supplied one ignores instances and refuses overrides)."""
    lem = LogicalErrorModel.ideal() if ideal else model(kind, distillation)
    return VirtualBackend(
        device(kind),
        tier="T3",
        seed=seed,
        qec=QECOptions(d=3, shots=SHOTS, distillation=distillation, run_dir=run_dir()),  # type: ignore[arg-type]
        logical_error_model=lem if supplied else None,
    )

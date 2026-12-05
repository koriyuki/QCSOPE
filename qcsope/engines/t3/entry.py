"""T3 引擎的入口（spec §8.5、§19.1）：後端經由這裡取得 T3 引擎，而不靜態匯入理想閘。

The T3 engine's entry point (spec §8.5, §19.1): backends obtain the T3 engine here without
statically importing ideal gates.

T3 是唯一允許「理想閘 + 錯誤通道」的層（§8.5），但 ideal-isolation 合約禁止後端（直接或間接）
匯入 ``qcsope.gatedefs``，且合約不得帶 ``ignore_imports``（§19.1）。所以 :mod:`qcsope.engines.t3.engine`
在匯入時把自己登錄在這裡（``qcsope`` 套件匯入時即匯入它），後端只依賴下列協定。執行期的
``QCSOPE_FORBID_IDEAL`` 守衛仍然檢查每次理想閘呼叫都來自 T3 的堆疊框。
T3 is the only tier allowed "ideal gate + error channel" (§8.5), yet the ideal-isolation contract
forbids backends from importing ``qcsope.gatedefs`` directly or indirectly, with no ``ignore_imports``
(§19.1). So :mod:`qcsope.engines.t3.engine` registers itself here on import (the ``qcsope`` package
imports it), and backends depend only on the protocols below. The run-time ``QCSOPE_FORBID_IDEAL``
guard still checks that every ideal-gate call comes from a T3 stack frame.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t3.pauli import PauliChannel
from qcsope.frontend.ir import LogicalIR, LogicalOp

__all__ = ["LogicalRun", "NoiseFn", "T3Runner", "register_t3_engine", "t3_engine"]

#: (op 索引, op) → [(qubits, 通道)]：在該 op 之後（量測與 reset 為之前）套用 / channels applied
#: after the op (before it for measure and reset).
NoiseFn = Callable[[int, LogicalOp], Sequence[tuple[tuple[int, ...], PauliChannel]]]


class LogicalRun(Protocol):
    """T3 的原始輸出 / raw T3 output."""

    @property
    def bits(self) -> NDArray[np.int8]: ...

    @property
    def error_events(self) -> NDArray[np.int64]: ...


class T3Runner(Protocol):
    """T3 引擎的執行介面 / the T3 engine's run interface."""

    def run(self, ir: LogicalIR, shots: int, noise: NoiseFn | None = None) -> LogicalRun: ...


_FACTORY: list[Callable[[np.random.Generator], T3Runner]] = []


def register_t3_engine(factory: Callable[[np.random.Generator], T3Runner]) -> None:
    """登錄 T3 引擎（:mod:`qcsope.engines.t3.engine` 匯入時呼叫）/ register the T3 engine."""
    _FACTORY[:] = [factory]


def t3_engine(rng: np.random.Generator) -> T3Runner:
    """以 ``rng`` 建立 T3 引擎 / build the T3 engine with ``rng``.

    Raises:
        LookupError: ``qcsope.engines.t3.engine`` 尚未匯入 / the engine module was never imported.
    """
    if not _FACTORY:
        raise LookupError(
            "T3 引擎未登錄：請匯入 qcsope（或 qcsope.engines.t3.engine）/ "
            "the T3 engine is not registered: import qcsope (or qcsope.engines.t3.engine)"
        )
    return _FACTORY[0](rng)

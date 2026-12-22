"""QCSOPE：以物理為基礎的量子電腦模擬器（光量子優先）。

QCSOPE: physics-based quantum computer simulator (photonic first).

權威規格見 / the authoritative specification is ``spec.md`` (v0.2.0).
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from qcsope.errors import QCSOPEError, QHDLError, QHDLUnitError
from qcsope.rng import RandomStreams, make_generator
from qcsope.units import format_quantity, parse_quantity

try:
    __version__: str = version("qcsope")
except PackageNotFoundError:  # pragma: no cover - source tree without install / 未安裝時
    __version__ = "0.0.0+unknown"

# 使用者 API（spec §19.1）/ user API
from qcsope.backends import VirtualBackend
from qcsope.frontend import QASMUnsupported, QuantumCircuit, from_qasm3
from qcsope.hardware import load_device

# 分析層在匯入時登錄 Result.tomography／noise_budget 的實作（results 在下層，不能反向匯入）/
# the analysis layer registers Result.tomography / noise_budget on import (results sits below it)
import qcsope.analysis  # isort: skip

# T3 引擎在匯入時登錄到 qcsope.engines.t3.entry（後端不靜態匯入理想閘，spec §8.5、§19.1）
# the T3 engine registers itself with qcsope.engines.t3.entry on import (spec §8.5, §19.1)
import qcsope.engines.t3.engine  # isort: skip

# LogicalProgram.trace 的實作在 compiler 之上，由 qcsope.backends.t3 匯入時登錄 / the implementation of
# LogicalProgram.trace sits above the compiler and registers when qcsope.backends.t3 is imported
import qcsope.backends.t3  # noqa: F401  # isort: skip

# spec §19.1：``qs.algorithms.shor_factor(...)`` / ``qs.algorithms`` per spec §19.1
from qcsope import algorithms  # isort: skip

__all__ = [
    "QASMUnsupported",
    "QCSOPEError",
    "QHDLError",
    "QHDLUnitError",
    "QuantumCircuit",
    "RandomStreams",
    "VirtualBackend",
    "__version__",
    "algorithms",
    "format_quantity",
    "from_qasm3",
    "load_device",
    "make_generator",
    "parse_quantity",
]

"""QCSOPE：以物理為基礎的量子電腦模擬器（光量子優先）。

QCSOPE: physics-based quantum computer simulator (photonic first).

權威規格見 / the authoritative specification is ``spec.md``（版本見其標頭與 §27.G / version in its header
and §27.G）。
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

# 整合層登錄零件綁定與資料包的解析函式（spec §12.6）/ the integration layer registers the resolver of part
# bindings and data packs (spec §12.6)
import qcsope.integration  # isort: skip

# 分析層在匯入時登錄 Result.tomography／noise_budget 的實作（results 在下層，不能反向匯入）/
# the analysis layer registers Result.tomography / noise_budget on import (results sits below it)
import qcsope.analysis  # isort: skip

# T3 引擎在匯入時登錄到 qcsope.engines.t3.entry（後端不靜態匯入理想閘，spec §8.5、§19.1）
# the T3 engine registers itself with qcsope.engines.t3.entry on import (spec §8.5, §19.1)
import qcsope.engines.t3.engine  # isort: skip

# 主方程式引擎向 qcsope.physics.master 登錄傳播子（L2 量子點求解器用它，SPEC-ENG-001）/ the
# master-equation engine registers its propagator with qcsope.physics.master (used by the L2 QD solvers)
import qcsope.engines.lindblad  # isort: skip

# NoiseBudget.show() 開啟儀表板：儀表板層登錄開啟函式（不需要 fastapi 才能匯入）/ the dashboard layer
# registers the opener of NoiseBudget.show() (importing it does not need fastapi)
import qcsope.dashboard.show  # isort: skip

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

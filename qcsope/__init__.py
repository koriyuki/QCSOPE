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
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

# 分析層在匯入時登錄 Result.tomography／noise_budget 的實作（results 在下層，不能反向匯入）/
# the analysis layer registers Result.tomography / noise_budget on import (results sits below it)
import qcsope.analysis  # noqa: F401  # isort: skip

__all__ = [
    "QCSOPEError",
    "QHDLError",
    "QHDLUnitError",
    "QuantumCircuit",
    "RandomStreams",
    "VirtualBackend",
    "__version__",
    "format_quantity",
    "load_device",
    "make_generator",
    "parse_quantity",
]

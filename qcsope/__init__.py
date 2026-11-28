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

__all__ = [
    "QCSOPEError",
    "QHDLError",
    "QHDLUnitError",
    "RandomStreams",
    "__version__",
    "format_quantity",
    "make_generator",
    "parse_quantity",
]

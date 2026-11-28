"""核心數值 kernel：固定 dtype 的純函式（spec §8.6、§23.5）。

Core numerical kernels: pure functions over fixed-dtype arrays (spec §8.6, §23.5).

每個 kernel 有 NumPy 參考實作，未來的 C++（pybind11）與 Mojo 版本以同一套 conformance 向量驗證。
Each kernel has a NumPy reference; future C++ (pybind11) and Mojo versions are verified against the
same conformance vectors. Kernel 規格見 / kernel specs live in ``qcsope/kernels/SPEC.md``.
"""

from qcsope.kernels.permanent import permanent_glynn, permanent_glynn_batch, permanent_ryser
from qcsope.kernels.registry import (
    BACKENDS,
    KernelRegistry,
    available_backends,
    default_registry,
    get_kernel,
)

default_registry.register("permanent_glynn", "numpy", permanent_glynn)
default_registry.register("permanent_ryser", "numpy", permanent_ryser)
default_registry.register("permanent_glynn_batch", "numpy", permanent_glynn_batch)

__all__ = [
    "BACKENDS",
    "KernelRegistry",
    "available_backends",
    "default_registry",
    "get_kernel",
    "permanent_glynn",
    "permanent_glynn_batch",
    "permanent_ryser",
]

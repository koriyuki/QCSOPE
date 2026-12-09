"""核心數值 kernel：固定 dtype 的純函式（spec §8.6、§23.5）。

Core numerical kernels: pure functions over fixed-dtype arrays (spec §8.6, §23.5).

每個 kernel 有 NumPy 參考實作；C++（pybind11，選配套件 ``qcsope-cpp``，原始碼在 ``cpp/``）與未來的 Mojo
版本以同一套 conformance 向量（``tests/conformance/<kernel>.npz``）驗證。Kernel 規格見
``qcsope/kernels/SPEC.md``。
Each kernel has a NumPy reference; the C++ build (optional ``qcsope-cpp`` package, sources in ``cpp/``)
and a future Mojo port are verified against the same conformance vectors. Specs: ``SPEC.md``.
"""

from collections.abc import Callable
from typing import Any

from qcsope.kernels.frame import frame_cz_layer, frame_inject
from qcsope.kernels.lindblad import lindblad_rhs
from qcsope.kernels.optics import dilate_lossy, fock_amplitudes, sellmeier_n
from qcsope.kernels.permanent import permanent_glynn, permanent_glynn_batch, permanent_ryser
from qcsope.kernels.registry import (
    BACKENDS,
    KernelRegistry,
    available_backends,
    default_registry,
    get_kernel,
    kernel,
    preferred_backend,
    register_cpp_backend,
)
from qcsope.kernels.statevector import sv_apply_1q, sv_apply_2q, sv_measure_project
from qcsope.kernels.tableau import tableau_cz, tableau_h, tableau_s
from qcsope.kernels.unionfind import uf_decode

#: numpy 參考 kernel（明確字典，spec §23.5 規則 3）/ numpy reference kernels (explicit table)
NUMPY_KERNELS: dict[str, Callable[..., Any]] = {
    "permanent_glynn": permanent_glynn,
    "permanent_ryser": permanent_ryser,
    "permanent_glynn_batch": permanent_glynn_batch,
    "sv_apply_1q": sv_apply_1q,
    "sv_apply_2q": sv_apply_2q,
    "sv_measure_project": sv_measure_project,
    "frame_cz_layer": frame_cz_layer,
    "frame_inject": frame_inject,
    "uf_decode": uf_decode,
    "lindblad_rhs": lindblad_rhs,
    "sellmeier_n": sellmeier_n,
    "dilate_lossy": dilate_lossy,
    "fock_amplitudes": fock_amplitudes,
    "tableau_h": tableau_h,
    "tableau_s": tableau_s,
    "tableau_cz": tableau_cz,
}
for _name, _fn in NUMPY_KERNELS.items():
    default_registry.register(_name, "numpy", _fn)
register_cpp_backend(default_registry)

__all__ = [
    "BACKENDS",
    "NUMPY_KERNELS",
    "KernelRegistry",
    "available_backends",
    "default_registry",
    "dilate_lossy",
    "fock_amplitudes",
    "frame_cz_layer",
    "frame_inject",
    "get_kernel",
    "kernel",
    "lindblad_rhs",
    "permanent_glynn",
    "permanent_glynn_batch",
    "permanent_ryser",
    "preferred_backend",
    "sellmeier_n",
    "sv_apply_1q",
    "sv_apply_2q",
    "sv_measure_project",
    "tableau_cz",
    "tableau_h",
    "tableau_s",
    "uf_decode",
]

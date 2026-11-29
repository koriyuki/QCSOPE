"""QCSOPE C++ kernel（pybind11；spec §8.6、CP16）/ QCSOPE C++ kernels.

安裝 / install: ``pip install ./cpp``。``qcsope.kernels`` 在匯入時把 :data:`KERNELS` 登錄為 ``cpp``
後端 / ``qcsope.kernels`` registers :data:`KERNELS` as the ``cpp`` backend on import.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from qcsope_cpp import _kernels

__all__ = ["KERNELS", "__version__"]
__version__ = "1.0.0"


def _sv_measure_project(psi: Any, q: int, p: Any) -> tuple[Any, float]:
    out, prob = _kernels.sv_measure_project(psi, int(q), p)
    return out, float(prob)


#: kernel 名稱 → C++ 實作（明確字典）/ kernel name → C++ implementation (explicit table)
KERNELS: dict[str, Callable[..., Any]] = {
    "permanent_glynn": lambda a: complex(_kernels.permanent_glynn(a)),
    "sv_apply_1q": lambda psi, q, k: _kernels.sv_apply_1q(psi, int(q), k),
    "sv_apply_2q": lambda psi, q0, q1, k: _kernels.sv_apply_2q(psi, int(q0), int(q1), k),
    "sv_measure_project": _sv_measure_project,
    "frame_cz_layer": _kernels.frame_cz_layer,
    "frame_inject": _kernels.frame_inject,
    "uf_decode": _kernels.uf_decode,
    "lindblad_rhs": _kernels.lindblad_rhs,
}

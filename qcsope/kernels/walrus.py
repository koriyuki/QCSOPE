"""The Walrus 的永久式：選配的後端 ``thewalrus``，獨立於 NumPy 參考實作（spec §8.6、extra ``fast-optics``）。

Permanents by The Walrus: the optional backend ``thewalrus``, independent of the NumPy reference (spec §8.6,
extra ``fast-optics``). 第一次呼叫才載入套件：它的即時編譯要幾秒 / loaded on the first call, because its
just-in-time compilation takes seconds.
"""

from __future__ import annotations

from importlib.util import find_spec

import numpy as np
from numpy.typing import NDArray

from qcsope.kernels.permanent import check_square
from qcsope.kernels.registry import KernelRegistry

__all__ = ["register_thewalrus"]


def _perm(a: NDArray[np.complex128], method: str) -> complex:
    from thewalrus import perm

    return complex(perm(a, method=method))


def _glynn(a: NDArray[np.complex128]) -> complex:
    a = np.asarray(a, dtype=np.complex128)
    return _perm(a, "bbfg") if check_square(a.shape) else 1.0 + 0j


def _ryser(a: NDArray[np.complex128]) -> complex:
    a = np.asarray(a, dtype=np.complex128)
    return _perm(a, "ryser") if check_square(a.shape) else 1.0 + 0j


def _glynn_batch(a: NDArray[np.complex128]) -> NDArray[np.complex128]:
    a = np.asarray(a, dtype=np.complex128)
    if a.ndim != 3:
        raise ValueError("batch permanent needs shape (N, n, n) / 需要 (N, n, n)")
    check_square(a.shape[1:])
    return np.array([_glynn(x) for x in a], dtype=np.complex128)


def register_thewalrus(registry: KernelRegistry) -> None:
    """安裝了 The Walrus 時登錄 ``permanent_*`` / register the ``permanent_*`` kernels when it is installed."""
    if find_spec("thewalrus") is None:
        return
    registry.register("permanent_glynn", "thewalrus", _glynn)
    registry.register("permanent_ryser", "thewalrus", _ryser)
    registry.register("permanent_glynn_batch", "thewalrus", _glynn_batch)

"""主方程式傳播子的入口（spec §8.2）：物理模型經由這裡使用 :mod:`qcsope.engines.lindblad` 的求解器。

Entry point of the master-equation propagator (spec §8.2): physics models use the
:mod:`qcsope.engines.lindblad` solver through here.

分層規則（``physics`` 在 ``engines`` 之下）禁止物理模型匯入引擎，所以引擎在匯入時把分段常數
Liouvillian 傳播子登錄在這裡（``qcsope`` 套件匯入時即匯入引擎），物理模型（例如 QD 的 L2 主方程式）
只依賴下列協定，不再自帶求解器（SPEC-ENG-001）。
The layering (``physics`` below ``engines``) forbids physics models from importing the engines, so
the engine registers its piecewise-constant Liouvillian propagator here on import (the ``qcsope``
package imports the engines), and physics models (e.g. the QD L2 master equations) depend only on
the protocol below instead of carrying their own solver.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np
from numpy.typing import NDArray

__all__ = ["Propagator", "register_propagator", "segment_propagator"]

#: (H, 跳躍算符, Δt) → 列優先 vec(ρ) 的傳播子 exp(L Δt) / the row-major vec(ρ) propagator
Propagator = Callable[
    [NDArray[np.complex128], Sequence[NDArray[np.complex128]], float], NDArray[np.complex128]
]

_SOLVER: list[Propagator] = []


def register_propagator(fn: Propagator) -> None:
    """登錄引擎的傳播子（:mod:`qcsope.engines.lindblad` 匯入時呼叫）/ register the engine's propagator."""
    _SOLVER[:] = [fn]


def segment_propagator(
    h: NDArray[np.complex128], c_ops: Sequence[NDArray[np.complex128]], dt: float
) -> NDArray[np.complex128]:
    """常數 H 一段 Δt 的傳播子 exp(L Δt)，作用在列優先（C 順序）展平的 ρ 上 / the propagator of one
    constant-H segment, acting on the row-major (C-order) flattened ρ.

    Raises:
        RuntimeError: 引擎尚未匯入 / the engine has not been imported.
    """
    if not _SOLVER:
        raise RuntimeError(
            "主方程式引擎未登錄；請先 import qcsope / no master-equation engine registered; import qcsope"
        )
    return _SOLVER[0](h, c_ops, dt)

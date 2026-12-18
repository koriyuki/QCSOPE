"""理想閘矩陣。只允許 validation 與抽象層 T2/T3 匯入（spec §3 P1、§23.4、§24.3）。

Ideal gate matrices. Importable only by validation and the abstract tiers T2/T3 (spec §3 P1, §23.4,
§24.3).

環境變數 ``QCSOPE_FORBID_IDEAL=1`` 時，每個函式都會檢查呼叫堆疊：若呼叫來自物理層（T0、T1、
physics、compiler、backends、通道萃取、results）就拋出 ``IdealLeakError``。
With ``QCSOPE_FORBID_IDEAL=1`` every function inspects the call stack and raises ``IdealLeakError``
when called from a physical tier.

由呼叫者往上檢查堆疊時，先遇到抽象層 T3 引擎（``qcsope.engines.t3``）就允許：T3 是唯一允許「理想閘 +
錯誤通道」的執行層（§8.5），由後端啟動也一樣。Walking up the stack, reaching the abstract T3 engine
first allows the call: T3 is the only tier allowed "ideal gate + error channel" (§8.5), even when a
backend started it.
"""

from __future__ import annotations

import inspect
import math
import os

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import IdealLeakError

__all__ = ["ABSTRACT_TIERS", "FORBIDDEN_CALLERS", "gate_matrix", "u3_matrix"]

ComplexMatrix = NDArray[np.complex128]

FORBIDDEN_CALLERS: tuple[str, ...] = (
    "qcsope.physics",
    "qcsope.engines.t0",
    "qcsope.engines.t1",
    "qcsope.channels.extraction",
    "qcsope.channels.primitives",
    "qcsope.compiler",
    "qcsope.backends",
    "qcsope.results",
    "qcsope.engines.t2",
    "qcsope.qec",
    "qcsope.logical",
)

#: 允許使用理想閘的抽象執行層（往上檢查時遇到即停止）/ abstract tiers allowed to use ideal gates.
ABSTRACT_TIERS: tuple[str, ...] = ("qcsope.engines.t3",)


def _guard() -> None:
    if os.environ.get("QCSOPE_FORBID_IDEAL") != "1":
        return
    frame = inspect.currentframe()
    try:
        f = frame.f_back.f_back if frame is not None and frame.f_back is not None else None
        while f is not None:
            mod = str(f.f_globals.get("__name__", ""))
            if any(mod == p or mod.startswith(p + ".") for p in ABSTRACT_TIERS):
                return
            if any(mod == p or mod.startswith(p + ".") for p in FORBIDDEN_CALLERS):
                raise IdealLeakError(
                    f"物理層模組 {mod} 呼叫了理想閘矩陣",
                    f"physical-tier module {mod} called an ideal gate matrix",
                    "物理層必須由元件物理推導作用；理想矩陣只供 validation 比對",
                    "the physical tier must derive actions from component physics; ideal matrices are for validation only",
                )
            f = f.f_back
    finally:
        del frame


def u3_matrix(theta: float, phi: float, lam: float) -> ComplexMatrix:
    """U3(θ, φ, λ)（OpenQASM 慣例）/ U3 in the OpenQASM convention."""
    _guard()
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return np.array(
        [[c, -np.exp(1j * lam) * s], [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c]],
        dtype=np.complex128,
    )


def gate_matrix(name: str, params: tuple[float, ...] = ()) -> ComplexMatrix:
    """單 qubit 理想閘 / ideal single-qubit gate.

    Raises:
        KeyError: 未知閘 / unknown gate.
    """
    _guard()
    r2 = 1 / math.sqrt(2)
    fixed: dict[str, list[list[complex]]] = {
        "id": [[1, 0], [0, 1]],
        "x": [[0, 1], [1, 0]],
        "y": [[0, -1j], [1j, 0]],
        "z": [[1, 0], [0, -1]],
        "h": [[r2, r2], [r2, -r2]],
        "s": [[1, 0], [0, 1j]],
        "sdg": [[1, 0], [0, -1j]],
        "t": [[1, 0], [0, np.exp(1j * math.pi / 4)]],
        "tdg": [[1, 0], [0, np.exp(-1j * math.pi / 4)]],
    }
    if name in fixed:
        return np.array(fixed[name], dtype=np.complex128)
    if name == "rx":
        (a,) = params
        return np.array(
            [[math.cos(a / 2), -1j * math.sin(a / 2)], [-1j * math.sin(a / 2), math.cos(a / 2)]],
            dtype=np.complex128,
        )
    if name == "ry":
        (a,) = params
        return np.array(
            [[math.cos(a / 2), -math.sin(a / 2)], [math.sin(a / 2), math.cos(a / 2)]], dtype=np.complex128
        )
    if name == "rz":
        (a,) = params
        return np.array([[np.exp(-0.5j * a), 0], [0, np.exp(0.5j * a)]], dtype=np.complex128)
    if name in ("u", "u3"):
        th, ph, la = params
        return u3_matrix(th, ph, la)
    raise KeyError(name)

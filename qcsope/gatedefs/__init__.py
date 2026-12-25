"""理想閘矩陣。只允許 validation 與抽象層 T2/T3 匯入（spec §3 P1、§23.4、§24.3）。

Ideal gate matrices. Importable only by validation and the abstract tiers T2/T3 (spec §3 P1, §23.4,
§24.3).

環境變數 ``QCSOPE_FORBID_IDEAL=1`` 時，每個函式（以及 :mod:`qcsope.validation.ideal` 中以 :func:`guarded`
標記的函式）都會檢查呼叫堆疊：若呼叫來自物理層（T0、T1、physics、compiler、backends、通道萃取、results）或架構
plugin，就拋出 ``IdealLeakError``。
With ``QCSOPE_FORBID_IDEAL=1`` every function (and those of :mod:`qcsope.validation.ideal` marked with
:func:`guarded`) inspects the call stack and raises ``IdealLeakError`` when called from a physical tier
or an architecture plug-in.

工作執行緒與工作行程有自己的堆疊，看不到是誰交付工作；堆疊中沒有任何已知的呼叫者時一律拒絕。
Worker threads and processes have a stack of their own that does not show who submitted the work; a
stack without any known caller is refused.

由呼叫者往上檢查堆疊時，先遇到抽象層 T3 引擎（``qcsope.engines.t3``）就允許：T3 是唯一允許「理想閘 +
錯誤通道」的執行層（§8.5），由後端啟動也一樣。Walking up the stack, reaching the abstract T3 engine
first allows the call: T3 is the only tier allowed "ideal gate + error channel" (§8.5), even when a
backend started it.
"""

from __future__ import annotations

import inspect
import math
import multiprocessing
import os
import sys
from collections.abc import Callable
from functools import cache, lru_cache, wraps
from importlib.metadata import entry_points
from typing import Literal, ParamSpec, TypeVar

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import IdealLeakError

__all__ = [
    "ABSTRACT_TIERS",
    "FORBIDDEN_CALLERS",
    "PLUGIN_GROUPS",
    "gate_matrix",
    "guarded",
    "u3_matrix",
]

ComplexMatrix = NDArray[np.complex128]

FORBIDDEN_CALLERS: tuple[str, ...] = (
    "qcsope.physics",
    "qcsope.engines.t0",
    "qcsope.engines.t1",
    "qcsope.engines.lindblad",
    "qcsope.channels",
    "qcsope.compiler",
    "qcsope.backends",
    "qcsope.results",
    "qcsope.engines.t2",
    "qcsope.qec",
    "qcsope.logical",
)

#: 允許使用理想閘的抽象執行層（往上檢查時遇到即停止）/ abstract tiers allowed to use ideal gates.
ABSTRACT_TIERS: tuple[str, ...] = ("qcsope.engines.t3",)


#: 提供物理模型的 plugin 群組（spec §5.5）；登錄在這些群組的套件也算物理層 / plug-in groups that provide
#: physics (spec §5.5); the packages registered in them count as physical tiers too.
PLUGIN_GROUPS: tuple[str, ...] = (
    "qcsope.components",
    "qcsope.physics_models",
    "qcsope.path_generators",
    "qcsope.channel_extractors",
    "qcsope.pir_dialects",
)


@lru_cache(maxsize=1)
def _plugin_packages() -> frozenset[str]:
    """已安裝的架構 plugin 的頂層套件 / top-level packages of the installed architecture plug-ins."""
    found = {ep.module.partition(".")[0] for g in PLUGIN_GROUPS for ep in entry_points(group=g)}
    return frozenset(found - {"qcsope"})


def _in(module: str, packages: tuple[str, ...]) -> bool:
    return any(module == p or module.startswith(p + ".") for p in packages)


@cache
def _role(module: str) -> Literal["abstract", "forbidden", "neutral", "caller"]:
    """堆疊中一個模組的角色 / the role of a module on the call stack.

    ``neutral`` 的模組只是轉手（理想閘與 validation 自己、標準函式庫的執行緒池），不能證明是誰要求理想閘 /
    ``neutral`` modules only pass the call on (the ideal gates and validation themselves, the standard
    library's thread pools) and do not show who asked for the ideal gate.
    """
    if _in(module, ABSTRACT_TIERS):
        return "abstract"
    top = module.partition(".")[0]
    if _in(module, FORBIDDEN_CALLERS) or top in _plugin_packages():
        return "forbidden"
    if _in(module, (__name__, "qcsope.validation")) or top in sys.stdlib_module_names:
        return "neutral"
    # spawn 出的工作行程中 __main__ 是 multiprocessing 的啟動碼；使用者的主程式叫 __mp_main__ / in a spawned
    # worker process __main__ is multiprocessing's bootstrap; the user's script is __mp_main__
    if module == "__main__" and multiprocessing.parent_process() is not None:
        return "neutral"
    return "caller"


def _guard() -> None:
    if os.environ.get("QCSOPE_FORBID_IDEAL") != "1":
        return
    frame = inspect.currentframe()
    known = False
    try:
        f = frame
        while f is not None:
            mod = str(f.f_globals.get("__name__", ""))
            role = _role(mod)
            if role == "abstract":
                return
            known = known or role == "caller"
            if role == "forbidden":
                raise IdealLeakError(
                    f"物理層模組 {mod} 呼叫了理想閘矩陣",
                    f"physical-tier module {mod} called an ideal gate matrix",
                    "物理層必須由元件物理推導作用；理想矩陣只供 validation 比對",
                    "the physical tier must derive actions from component physics; ideal matrices are for validation only",
                )
            f = f.f_back
    finally:
        del frame
    if not known:
        raise IdealLeakError(
            "工作執行緒或行程直接呼叫了理想閘矩陣，無法確認是誰交付的",
            "a worker thread or process called an ideal gate matrix directly; who submitted it is unknown",
            "交付自己模組中的函式，而不是理想閘函式本身",
            "submit a function of your own module instead of the ideal-gate function itself",
        )


P = ParamSpec("P")
R = TypeVar("R")


def guarded(fn: Callable[P, R]) -> Callable[P, R]:
    """讓 ``fn`` 受同一個守衛保護（回傳理想結果的函式）/ put ``fn``, which returns ideal results, behind the
    same guard."""

    @wraps(fn)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        _guard()
        return fn(*args, **kwargs)

    return call


def u3_matrix(theta: float, phi: float, lam: float) -> ComplexMatrix:
    """U3(θ, φ, λ)（OpenQASM 慣例）/ U3 in the OpenQASM convention."""
    _guard()
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return np.array(
        [[c, -np.exp(1j * lam) * s], [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c]],
        dtype=np.complex128,
    )


def _permutation(dim: int, a: int, b: int) -> ComplexMatrix:
    """交換基底態 a 與 b / the permutation that swaps basis states a and b."""
    m = np.eye(dim, dtype=np.complex128)
    m[[a, b]] = m[[b, a]]
    return m


#: 多 qubit 閘（第一個 qubit 為高位）：受控閘與交換都是基底態的重排或變號 / multi-qubit gates (first qubit =
#: high bit): controlled gates and swaps permute basis states or flip a sign
_MULTI: dict[str, ComplexMatrix] = {
    "cx": _permutation(4, 0b10, 0b11),
    "cz": np.diag([1, 1, 1, -1]).astype(np.complex128),
    "swap": _permutation(4, 0b01, 0b10),
    "ccx": _permutation(8, 0b110, 0b111),
    "ccz": np.diag([1, 1, 1, 1, 1, 1, 1, -1]).astype(np.complex128),
    "cswap": _permutation(8, 0b101, 0b110),
}


def gate_matrix(name: str, params: tuple[float, ...] = ()) -> ComplexMatrix:
    """理想閘：單 qubit 閘、cx、cz、swap、ccx、ccz、cswap（第一個 qubit 為高位）/ ideal gate: the
    single-qubit gates, cx, cz, swap, ccx, ccz and cswap (first qubit = high bit).

    Raises:
        KeyError: 未知閘 / unknown gate.
    """
    _guard()
    if name in _MULTI:
        return _MULTI[name].copy()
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

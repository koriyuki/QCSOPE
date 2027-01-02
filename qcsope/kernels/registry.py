"""Kernel 註冊表：以明確字典把 (名稱, 後端) 對應到實作（spec §23.5 規則 3、6）。

Kernel registry: explicit dictionaries map (name, backend) to an implementation
(spec §23.5 rules 3 and 6). 不使用動態 ``getattr`` 派發 / no dynamic ``getattr`` dispatch.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from qcsope.errors import KernelNotFoundError

__all__ = [
    "BACKENDS",
    "Backend",
    "KernelRegistry",
    "available_backends",
    "default_registry",
    "get_kernel",
    "kernel",
    "preferred_backend",
    "register_cpp_backend",
]

Backend = Literal["numpy", "cpp", "mojo"]
BACKENDS: tuple[Backend, ...] = ("numpy", "cpp", "mojo")
Kernel = Callable[..., Any]


class KernelRegistry:
    """Kernel 實作的明確登錄表。
    Explicit table of kernel implementations.

    ``numpy`` 為參考後端；其他後端的每個 kernel 必須先有同名的 ``numpy`` 參考實作。
    ``numpy`` is the reference backend; every kernel of another backend must have a ``numpy``
    reference of the same name.
    """

    def __init__(self) -> None:
        self._table: dict[Backend, dict[str, Kernel]] = {b: {} for b in BACKENDS}

    def register(self, name: str, backend: Backend, fn: Kernel) -> None:
        """登錄一個 kernel 實作。 / Register a kernel implementation.

        Raises:
            ValueError: 後端未知、名稱重複，或非 numpy 後端缺少參考實作 / unknown backend, duplicate
                name, or a non-numpy kernel without a numpy reference.
        """
        if backend not in self._table:
            raise ValueError(f"unknown kernel backend {backend!r} / 未知的 kernel 後端")
        if name in self._table[backend]:
            raise ValueError(f"kernel {name!r} already registered for {backend} / kernel 已登錄")
        if backend != "numpy" and name not in self._table["numpy"]:
            raise ValueError(
                f"kernel {name!r} needs a numpy reference before {backend} / 需要先有 numpy 參考實作"
            )
        self._table[backend][name] = fn

    def get(self, name: str, backend: Backend = "numpy") -> Kernel:
        """取得 kernel 實作。 / Fetch a kernel implementation.

        Raises:
            KernelNotFoundError: 名稱或後端不存在 / unknown name or backend.
        """
        if backend not in self._table:
            raise KernelNotFoundError(
                f"未知的 kernel 後端 '{backend}'",
                f"unknown kernel backend '{backend}'",
                f"可用後端：{', '.join(BACKENDS)}",
                f"valid backends: {', '.join(BACKENDS)}",
            )
        table = self._table[backend]
        if name not in table:
            raise KernelNotFoundError(
                f"後端 '{backend}' 沒有 kernel '{name}'",
                f"kernel '{name}' is not available on backend '{backend}'",
                "改用 backend='numpy'，或確認 kernel 名稱（spec §8.6）",
                "use backend='numpy' or check the kernel name (spec §8.6)",
            )
        return table[name]

    def names(self, backend: Backend = "numpy") -> tuple[str, ...]:
        """列出某後端已登錄的 kernel 名稱（排序）/ Sorted kernel names for a backend."""
        return tuple(sorted(self._table.get(backend, {})))

    def backends_with_kernels(self) -> tuple[Backend, ...]:
        """至少有一個 kernel 的後端 / Backends with at least one kernel."""
        return tuple(b for b in BACKENDS if self._table[b])


default_registry = KernelRegistry()
"""全域預設註冊表；各 kernel 模組在匯入時登錄。
Global default registry; kernel modules register on import."""


def get_kernel(name: str, backend: Backend = "numpy") -> Kernel:
    """從預設註冊表取得 kernel（spec §23.5 規則 6）。
    Fetch a kernel from the default registry (spec §23.5 rule 6)."""
    return default_registry.get(name, backend)


def preferred_backend(name: str) -> Backend:
    """引擎使用的後端：有 C++ 實作就用 ``cpp``，否則 ``numpy``（spec §8.6、AC-16.1）。

    Backend the engines use for ``name``: ``cpp`` when the extension provides it, else ``numpy``.
    ``QCSOPE_REQUIRE_CPP=1`` 時缺少 C++ 實作即報錯（CI 的 C++ 工作用來保證沒有靜默退回 NumPy）/
    with ``QCSOPE_REQUIRE_CPP=1`` a missing C++ implementation is an error (the CI C++ job uses it so the
    engines never fall back to NumPy silently). ``QCSOPE_DISABLE_CPP=1`` 時不會登錄 C++ / with
    ``QCSOPE_DISABLE_CPP=1`` the C++ kernels are never registered.

    Raises:
        KernelNotFoundError: ``QCSOPE_REQUIRE_CPP=1`` 而 ``name`` 沒有 C++ 實作 / C++ required but missing.
    """
    import os

    if name in default_registry.names("cpp"):
        return "cpp"
    if os.environ.get("QCSOPE_REQUIRE_CPP") == "1":
        raise KernelNotFoundError(
            f"QCSOPE_REQUIRE_CPP=1，但 kernel '{name}' 沒有 C++ 實作",
            f"QCSOPE_REQUIRE_CPP=1 but kernel '{name}' has no C++ implementation",
            "以 `pip install ./cpp` 安裝 qcsope-cpp，或取消 QCSOPE_REQUIRE_CPP",
            "install qcsope-cpp with `pip install ./cpp`, or unset QCSOPE_REQUIRE_CPP",
        )
    return "numpy"


def kernel(name: str) -> Kernel:
    """引擎呼叫 kernel 的唯一入口：依 :func:`preferred_backend` 取實作（spec §8.6、§23.5 規則 6）。
    The engines' single entry point to a kernel: the implementation of :func:`preferred_backend`."""
    return default_registry.get(name, preferred_backend(name))


def available_backends() -> tuple[Backend, ...]:
    """目前已安裝（至少有一個 kernel）的後端；``numpy`` 永遠可用。
    Installed backends (with at least one kernel); ``numpy`` is always available."""
    found = default_registry.backends_with_kernels()
    return found if "numpy" in found else ("numpy", *found)


def register_cpp_backend(registry: KernelRegistry) -> tuple[str, ...]:
    """若已安裝 ``qcsope-cpp``（``cpp/``），把其 kernel 登錄為 ``cpp`` 後端；回傳登錄的名稱。

    If the optional ``qcsope-cpp`` extension is installed, register its kernels as the ``cpp`` backend;
    returns the registered names. 這是唯一的邊界匯入（spec §23.5 規則 3）/ the single boundary import.
    設定 ``QCSOPE_DISABLE_CPP=1`` 可停用 / set ``QCSOPE_DISABLE_CPP=1`` to disable.
    """
    import os

    if os.environ.get("QCSOPE_DISABLE_CPP") == "1":
        return ()
    try:
        from qcsope_cpp import KERNELS  # type: ignore[import-not-found,import-untyped,unused-ignore]
    except ImportError:
        return ()
    added = []
    # 舊版擴充可能還帶著已刪除的 kernel：沒有 numpy 參考的略過 / an older extension may still carry deleted
    # kernels: those without a numpy reference are skipped
    for name in sorted(set(KERNELS) & set(registry.names("numpy"))):
        if name not in registry.names("cpp"):
            registry.register(name, "cpp", KERNELS[name])
            added.append(name)
    return tuple(added)

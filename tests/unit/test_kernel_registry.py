"""Kernel registry（spec §8.6、§23.5 規則 6）/ kernel registry tests."""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.errors import KernelNotFoundError
from qcsope.kernels import BACKENDS, KernelRegistry, available_backends, default_registry, get_kernel


def _double(x: np.ndarray) -> np.ndarray:
    return 2.0 * x


def test_register_and_get() -> None:
    reg = KernelRegistry()
    reg.register("double", "numpy", _double)
    assert reg.get("double") is _double
    assert reg.names() == ("double",)
    assert reg.backends_with_kernels() == ("numpy",)


def test_non_numpy_requires_reference() -> None:
    reg = KernelRegistry()
    with pytest.raises(ValueError, match="numpy reference"):
        reg.register("double", "mojo", _double)
    reg.register("double", "numpy", _double)
    reg.register("double", "mojo", _double)
    assert reg.get("double", "mojo") is _double


def test_duplicate_and_unknown_backend_rejected() -> None:
    reg = KernelRegistry()
    reg.register("double", "numpy", _double)
    with pytest.raises(ValueError, match="already registered"):
        reg.register("double", "numpy", _double)
    with pytest.raises(ValueError, match="unknown kernel backend"):
        reg.register("double", "rust", _double)  # type: ignore[arg-type]


def test_missing_kernel_and_backend_raise_bilingual_error() -> None:
    reg = KernelRegistry()
    with pytest.raises(KernelNotFoundError) as info:
        reg.get("permanent_glynn", "mojo")
    assert info.value.code == "KERNEL-E001"
    assert "permanent_glynn" in info.value.message_en
    assert "permanent_glynn" in info.value.message_zh
    with pytest.raises(KernelNotFoundError):
        reg.get("x", "rust")  # type: ignore[arg-type]


def test_default_registry() -> None:
    assert BACKENDS == ("numpy", "thewalrus", "mojo")
    assert "numpy" in available_backends()
    assert available_backends("sv_apply_1q") == ("numpy",)
    assert available_backends("definitely_not_a_kernel") == ()
    with pytest.raises(KernelNotFoundError):
        get_kernel("definitely_not_a_kernel")
    assert isinstance(default_registry, KernelRegistry)

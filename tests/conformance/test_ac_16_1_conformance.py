"""AC-16.1：每個已安裝後端（numpy、cpp、…）通過同一組 kernel conformance 向量（spec §8.6、§23.5 規則 6）。

AC-16.1: every installed backend passes the same kernel conformance vectors.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.kernels import NUMPY_KERNELS, available_backends, default_registry, get_kernel

ROOT = Path(__file__).resolve().parents[2]
VEC = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
from gen_conformance import GENERATORS, run_case  # noqa: E402

#: 浮點容差（SPEC.md）；位元與整數輸出必須完全相同 / float tolerances; bit and integer outputs exact
RTOL = {"permanent_glynn": 1e-10, "permanent_ryser": 1e-10, "permanent_glynn_batch": 1e-10}
ATOL = 1e-12

CASES = [
    (name, backend)
    for name in GENERATORS
    for backend in available_backends()
    if name in default_registry.names(backend)
]


def _load(name: str) -> list[tuple[list[Any], list[np.ndarray]]]:
    with np.load(VEC / f"{name}.npz", allow_pickle=False) as z:
        n = int(z["n_cases"])
        keys = list(z.keys())
        out = []
        for i in range(n):
            ins = sorted((k for k in keys if k.startswith(f"c{i}.in.")), key=lambda k: int(k.split(".")[2]))
            outs = sorted((k for k in keys if k.startswith(f"c{i}.out.")), key=lambda k: int(k.split(".")[2]))
            out.append(([np.array(z[k]) for k in ins], [np.array(z[k]) for k in outs]))
    return out


def test_ac_16_1_every_kernel_has_vectors_and_a_numpy_reference() -> None:
    for name in GENERATORS:
        assert (VEC / f"{name}.npz").is_file(), name
        assert name in NUMPY_KERNELS
    spec = (ROOT / "qcsope/kernels/SPEC.md").read_text(encoding="utf-8")
    for name in NUMPY_KERNELS:
        assert f"`{name}`" in spec, f"{name} missing from SPEC.md"


@pytest.mark.parametrize(("name", "backend"), CASES, ids=[f"{n}-{b}" for n, b in CASES])
def test_ac_16_1_backend_matches_vectors(name: str, backend: str) -> None:
    fn = get_kernel(name, backend)  # type: ignore[arg-type]
    for i, (args, expected) in enumerate(_load(name)):
        got = run_case(fn, name, args)
        assert len(got) == len(expected), (name, i)
        for g, e in zip(got, expected, strict=True):
            g = np.asarray(g)
            assert g.shape == e.shape, (name, backend, i, g.shape, e.shape)
            if e.dtype.kind in "biu":
                assert np.array_equal(g.astype(e.dtype), e), (name, backend, i)
            else:
                scale = max(1.0, float(np.max(np.abs(e))) if e.size else 1.0)
                tol = RTOL.get(name, 1e-12) * scale + ATOL
                assert np.max(np.abs(g - e), initial=0.0) <= tol, (name, backend, i)


def test_ac_16_1_cpp_backend_is_installed_when_requested() -> None:
    """CI 安裝 C++ 擴充後設 QCSOPE_REQUIRE_CPP=1：確保 cpp 後端真的被測到。
    CI sets QCSOPE_REQUIRE_CPP=1 after building the extension, so the cpp backend is really tested."""
    import os

    if os.environ.get("QCSOPE_REQUIRE_CPP") != "1":
        pytest.skip("QCSOPE_REQUIRE_CPP not set / 未要求 C++ 後端")
    assert "cpp" in available_backends()
    # 每個 §8.6 kernel 都有 C++ 實作，且引擎經 preferred_backend 用到它（SPEC-ENG-013）/
    # every §8.6 kernel has a C++ implementation and the engines pick it (SPEC-ENG-013)
    from qcsope.kernels import NUMPY_KERNELS, preferred_backend

    assert set(default_registry.names("cpp")) == set(NUMPY_KERNELS)
    assert {preferred_backend(n) for n in NUMPY_KERNELS} == {"cpp"}

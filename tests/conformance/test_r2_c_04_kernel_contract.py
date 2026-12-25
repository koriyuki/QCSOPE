"""C-04：每個後端在 kernel 入口檢查形狀、索引與有限性，不合時一律 ValueError 且不改動陣列（spec §8.6）。

C-04: every backend checks shapes, indices and finiteness at the kernel entry; an inconsistent call is a
ValueError and leaves the caller's arrays unchanged (spec §8.6). The C++ kernels used to read and write
out of bounds (heap corruption, SIGFPE) on these inputs.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from qcsope.kernels import available_backends, get_kernel

BACKENDS = list(available_backends())


def _c(*shape: int) -> np.ndarray:
    return np.ones(shape, dtype=np.complex128)


def _u(*shape: int) -> np.ndarray:
    return np.full(shape, 7, dtype=np.uint64)


def _i(*rows: Any) -> np.ndarray:
    return np.array(rows, dtype=np.int64)


def _b(n: int) -> np.ndarray:
    return np.zeros(n, dtype=bool)


def _nan(m: int) -> np.ndarray:
    a = np.zeros((m, m), dtype=np.complex128)
    a[0, -1] = complex(0.0, np.nan)
    return a


_P4 = np.full((4, 4), 0.1)

#: (案例, kernel, 參數) / (case, kernel, arguments)
BAD: list[tuple[str, str, tuple[Any, ...]]] = [
    ("cz-z-rows", "frame_cz_layer", (_u(4, 2), _u(1, 2), _i([0, 3]))),
    ("cz-z-words", "frame_cz_layer", (_u(4, 2), _u(4, 1), _i([0, 3]))),
    ("cz-x-1d", "frame_cz_layer", (_u(4), _u(4), _i([0, 3]))),
    ("cz-odd-pairs", "frame_cz_layer", (_u(4, 2), _u(4, 2), _i(0, 1, 2))),
    # 第一對有效、第二對越界：陣列也不得改動 / a valid pair before the bad one must not be applied
    ("cz-index", "frame_cz_layer", (_u(4, 2), _u(4, 2), _i([0, 1], [2, 4]))),
    ("cz-negative-index", "frame_cz_layer", (_u(4, 2), _u(4, 2), _i([0, 1], [-1, 2]))),
    ("inject-z", "frame_inject", (_u(4, 2), _u(1, 2), _u(4, 2), _P4, _u(4, 2, 4))),
    ("inject-e", "frame_inject", (_u(4, 2), _u(4, 2), _u(4, 1), _P4, _u(4, 2, 4))),
    ("inject-probs", "frame_inject", (_u(4, 2), _u(4, 2), _u(4, 2), _P4[:3], _u(4, 2, 4))),
    ("inject-rand", "frame_inject", (_u(4, 2), _u(4, 2), _u(4, 2), _P4, _u(4, 1, 4))),
    ("uf-odd-edges", "uf_decode", (_i(0, 1, 1), _b(1), _b(2), _b(2))),
    ("uf-vertex", "uf_decode", (_i([0, 1], [1, 2]), _b(2), _b(2), _b(2))),
    ("uf-negative-vertex", "uf_decode", (_i([0, -1]), _b(1), _b(2), _b(2))),
    ("uf-erased", "uf_decode", (_i([0, 1]), _b(2), _b(2), _b(2))),
    ("uf-syndrome", "uf_decode", (_i([0, 1]), _b(1), _b(3), _b(2))),
    ("lindblad-d0", "lindblad_rhs", (_c(0, 0), _c(0, 0), _c(1, 0, 0))),
    ("lindblad-rho", "lindblad_rhs", (_c(4, 1), _c(2, 2), _c(1, 2, 2))),
    ("lindblad-h", "lindblad_rhs", (_c(2, 2), _c(1, 4), _c(1, 2, 2))),
    ("lindblad-l", "lindblad_rhs", (_c(4, 4), _c(4, 4), _c(4, 2, 2))),
    ("dilate-shape", "dilate_lossy", (_c(2, 3),)),
    ("dilate-nan", "dilate_lossy", (_nan(3),)),
    ("dilate-inf", "dilate_lossy", (np.array([[np.inf + 0j]]),)),
    ("glynn-shape", "permanent_glynn", (_c(2, 3),)),
    ("glynn-too-large", "permanent_glynn", (_c(63, 63),)),
    ("glynn-batch-shape", "permanent_glynn_batch", (_c(2, 2, 3),)),
    ("glynn-batch-too-large", "permanent_glynn_batch", (_c(1, 63, 63),)),
    ("ryser-shape", "permanent_ryser", (_c(2, 3),)),
    ("ryser-too-large", "permanent_ryser", (_c(63, 63),)),
    ("fock-u", "fock_amplitudes", (_c(2, 3), _i(1, 1), _i([1, 1]))),
    ("fock-s", "fock_amplitudes", (_c(2, 2), _i(1, 1, 0), _i([1, 1]))),
    ("fock-outs", "fock_amplitudes", (_c(2, 2), _i(1, 1), _i(1, 1))),
    ("fock-negative", "fock_amplitudes", (_c(2, 2), _i(1, 1), _i([3, -1]))),
    ("fock-too-many", "fock_amplitudes", (_c(2, 2), _i(62, 1), _i([1, 1]))),
    ("tableau-z", "tableau_h", (_u(4, 1), _u(3, 1), _u(4), 0)),
    ("tableau-r", "tableau_s", (_u(4, 1), _u(4, 1), _u(3), 0)),
    ("tableau-cz-r", "tableau_cz", (_u(4, 1), _u(4, 1), _u(3), 0, 1)),
    ("sv-size", "sv_apply_1q", (_c(3), 0, _c(2, 2))),
    ("sv-k", "sv_apply_2q", (_c(4), 0, 1, _c(2, 2))),
    ("sv-qubit", "sv_measure_project", (_c(4), 2, np.diag([1.0 + 0j, 0.0]))),
    ("sellmeier-c", "sellmeier_n", (np.ones(2), np.ones(2), np.ones(3))),
]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(("name", "args"), [c[1:] for c in BAD], ids=[c[0] for c in BAD])
def test_r2_c_04_inconsistent_arguments_are_refused(backend: str, name: str, args: tuple[Any, ...]) -> None:
    mine = [np.array(a, copy=True) if isinstance(a, np.ndarray) else a for a in args]
    with pytest.raises(ValueError, match=" / "):
        get_kernel(name, backend)(*mine)  # type: ignore[arg-type]
    for a, b in zip(args, mine, strict=True):
        if isinstance(a, np.ndarray):
            assert np.array_equal(a, b, equal_nan=a.dtype.kind == "c")


@pytest.mark.parametrize("backend", BACKENDS)
def test_r2_c_04_tableau_qubit_out_of_range(backend: str) -> None:
    for q in (-1, 64):
        with pytest.raises(IndexError):
            get_kernel("tableau_h", backend)(_u(4, 1), _u(4, 1), _u(4), q)  # type: ignore[arg-type]


@pytest.mark.parametrize("backend", BACKENDS)
def test_r2_c_04_another_photon_number_is_zero_amplitude(backend: str) -> None:
    """輸出光子數不同（即使很大）→ 振幅 0 / an output with another, even huge, photon number gives 0."""
    u = np.eye(2, dtype=np.complex128)
    out = get_kernel("fock_amplitudes", backend)(u, _i(1, 1), _i([1, 1], [10**12, 0], [0, 1]))  # type: ignore[arg-type]
    assert out.tolist() == [1.0, 0.0, 0.0]

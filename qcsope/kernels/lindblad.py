"""Lindblad 右端項 kernel（spec §8.6 ``lindblad_rhs``）/ the Lindblad right-hand side kernel.

dρ/dt = −i[H, ρ] + Σ_k (L_k ρ L_k† − ½{L_k† L_k, ρ})（ħ = 1）。
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

__all__ = ["lindblad_rhs"]

C128 = NDArray[np.complex128]


def lindblad_rhs(rho: C128, h: C128, ls: C128) -> C128:
    """rho: c128[d, d]；h: c128[d, d]；ls: c128[k, d, d]（k 可為 0）/ k may be 0."""
    rho = np.asarray(rho, dtype=np.complex128)
    h = np.asarray(h, dtype=np.complex128)
    out = -1j * (h @ rho - rho @ h)
    for c in np.asarray(ls, dtype=np.complex128).reshape(-1, *rho.shape):
        cd = c.conj().T
        cdc = cd @ c
        out = out + c @ rho @ cd - 0.5 * (cdc @ rho + rho @ cdc)
    return np.ascontiguousarray(out, dtype=np.complex128)

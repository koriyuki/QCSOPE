"""Lindblad 右端項 kernel（spec §8.6 ``lindblad_rhs``）/ the Lindblad right-hand side kernel.

dρ/dt = −i[H, ρ] + Σ_k (L_k ρ L_k† − ½{L_k† L_k, ρ})（ħ = 1）。
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

__all__ = ["lindblad_rhs"]

C128 = NDArray[np.complex128]


def lindblad_rhs(rho: C128, h: C128, ls: C128) -> C128:
    """rho: c128[d, d]（d ≥ 1）；h: c128[d, d]；ls: c128[k, d, d]（k 可為 0）/ d ≥ 1; k may be 0.

    Raises:
        ValueError: 形狀不符 / inconsistent shapes.
    """
    rho = np.asarray(rho, dtype=np.complex128)
    h = np.asarray(h, dtype=np.complex128)
    jumps = np.asarray(ls, dtype=np.complex128)
    if rho.ndim != 2 or rho.shape[0] != rho.shape[1] or rho.shape[0] < 1:
        raise ValueError("rho must be c128[d, d] with d >= 1 / rho 須為 c128[d, d]，d >= 1")
    if h.shape != rho.shape:
        raise ValueError("H must be c128[d, d] / H 須為 c128[d, d]")
    if jumps.ndim != 3 or jumps.shape[1:] != rho.shape:
        raise ValueError("L must be c128[k, d, d] / L 須為 c128[k, d, d]")
    out = -1j * (h @ rho - rho @ h)
    for c in jumps:
        cd = c.conj().T
        cdc = cd @ c
        out = out + c @ rho @ cd - 0.5 * (cdc @ rho + rho @ cdc)
    return np.ascontiguousarray(out, dtype=np.complex128)

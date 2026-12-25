"""線性光學的共用運算：損耗擴張與么正性檢查（spec §7.9）。

Shared linear-optics operations: loss dilation and unitarity checks (spec §7.9).

有損 S（m×m，σ_max ≤ 1）以 Sz.-Nagy（Halmos）擴張嵌入 2m×2m 么正矩陣：
A lossy S (m×m, σ_max ≤ 1) embeds into a 2m×2m unitary via the Sz.-Nagy (Halmos) dilation::

    U = [[S, (I − S S†)^{1/2}], [(I − S† S)^{1/2}, −S†]]

環境模式（後 m 個）最後被 trace out，保證 CPTP。非方陣 S 先以零補成方陣。純函式（kernel 候選）。
The environment modes (last m) are traced out, guaranteeing CPTP. A non-square S is zero-padded.
Pure functions (kernel candidates).
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError
from qcsope.kernels import kernel

__all__ = ["dilate", "max_singular_value", "survival_probabilities", "unitarity_error"]

ComplexArray = NDArray[np.complex128]


def max_singular_value(s: ComplexArray) -> float:
    """最大奇異值 / largest singular value."""
    return float(np.linalg.norm(np.asarray(s, dtype=complex), ord=2))


def unitarity_error(u: ComplexArray) -> float:
    """‖U†U − I‖₂ / spectral-norm deviation from unitarity."""
    u = np.asarray(u, dtype=complex)
    return float(np.linalg.norm(u.conj().T @ u - np.eye(u.shape[1]), ord=2))


def dilate(s: ComplexArray, tol: float = 1e-12) -> ComplexArray:
    """Sz.-Nagy 么正擴張 / Sz.-Nagy unitary dilation.

    Raises:
        PhysicsError: PHYS-E004，σ_max > 1（非收縮，非物理）/ not a contraction (non-physical).
    """
    s = np.asarray(s, dtype=complex)
    m = max(s.shape)
    sq = np.zeros((m, m), dtype=complex)
    sq[: s.shape[0], : s.shape[1]] = s
    smax = max_singular_value(sq)
    if smax > 1.0 + tol:
        raise PhysicsError(
            "PHYS-E004",
            f"模式轉換矩陣不是收縮（σ_max = {smax:.6g} > 1），違反能量守恆",
            f"mode-transfer matrix is not a contraction (σ_max = {smax:.6g} > 1); violates energy conservation",
            "被動元件的矩陣不能有增益；把它除以 σ_max，或檢查損耗是否以 e^(-αL/2) 乘在振幅上",
            "a passive element has no gain; divide the matrix by σ_max, or check that the loss multiplies "
            "the amplitude as e^(-αL/2)",
        )
    # 數值核心在 kernel（SVD 建構，近乎么正的 S 也得到機器精度的么正 U）/ the numerical core is the
    # dilate_lossy kernel (C++ when installed; the NumPy reference is SVD-based, so a nearly unitary S still gives a unitary U)
    out: ComplexArray = np.asarray(kernel("dilate_lossy")(sq.astype(np.complex128)), dtype=np.complex128)
    return out


def survival_probabilities(s: ComplexArray) -> NDArray[np.float64]:
    """單光子由輸入模式 i 存活的機率 ‖S e_i‖² / single-photon survival from input mode i."""
    s = np.asarray(s, dtype=complex)
    out: NDArray[np.float64] = np.sum(np.abs(s) ** 2, axis=0)
    return out

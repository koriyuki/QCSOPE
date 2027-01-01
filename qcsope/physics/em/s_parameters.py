"""由 S 參數檔求任一波長的轉換矩陣（spec §23.6 PR-7）。

The transfer matrix at any wavelength from an S-parameter file (spec §23.6 PR-7).

檔案只有離散的頻率。內插分成兩部分 / a file holds discrete frequencies only. Interpolation works in two parts::

    T(ω) = G(ω) e^{iΦ(ω)}

* Φ：相鄰取樣之間整個矩陣的共同相位變化（以功率加權）的累積，也就是共同的傳播延遲 / the accumulated phase
  change common to the whole matrix between neighbouring samples (weighted by power): the common delay.
* G：移除共同相位後緩慢變化的部分 / what remains after removing it, which varies slowly.

兩者都用三次樣條，在取樣點上與檔案完全相同。以下情形拒絕求值，不給出看似合理的數字 / both use cubic splines that
agree with the file at its samples. Evaluation is refused, rather than returning a plausible number, when:

* 波長不在檔案的頻帶內：絕不外推 / the wavelength is outside the band of the file: never extrapolated;
* 旁邊的取樣不是被動的：σ_max > 1 + 1e-6 / a neighbouring sample is not passive;
* 取樣太疏：共同相位每步超過 1/4 圈（延遲不再唯一），或 G 的內插誤差估計超過 1e-3 / the samples are too far
  apart: more than a quarter turn of common phase per step (the delay is no longer unique), or an estimated
  interpolation error of G above 1e-3.

群延遲與其色散由同一個內插式的導數得到，所以時序與頻譜重疊也來自檔案 / the group delay and its dispersion are
derivatives of the same interpolant, so timing and spectral overlaps come from the file too.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray
from scipy.interpolate import CubicSpline

from qcsope.errors import PhysicsError
from qcsope.hardware.s_parameters import PASSIVITY_TOLERANCE, SParameterTable, max_singular_values
from qcsope.physics.base import C_LIGHT

__all__ = ["MAX_INTERPOLATION_ERROR", "FileTransfer", "file_transfer", "interpolation_error"]

#: 內插誤差估計的上限（振幅，相對於矩陣的大小）/ the largest estimated interpolation error that is accepted (of
#: the amplitudes, relative to the size of the matrix)
MAX_INTERPOLATION_ERROR = 1e-3
#: 相鄰取樣之間共同相位變化的上限（rad）/ the largest common phase change between neighbouring samples (rad)
MAX_PHASE_STEP = math.pi / 2.0
#: 波導群折射率的下限，用來由長度推得至少應有的延遲 / a lower bound of the group index of a waveguide, for the least
#: delay a given length must have
_MIN_GROUP_INDEX = 1.3
#: 頻率視為相同的相對差 / the relative difference below which two frequencies count as equal
_SAME = 1e-12
#: 視為被擋住、不因移除損耗而恢復的奇異值（−120 dB）/ a singular value that counts as blocked (−120 dB), which
#: removing the loss does not bring back
_BLOCKED = 1e-6


@dataclass(frozen=True, slots=True, eq=False)
class FileTransfer:
    """一個波長的轉換矩陣與它對角頻率的導數 / the transfer matrix at one wavelength and its derivatives with
    respect to the angular frequency.

    Attributes:
        matrix: complex128[輸出, 輸入] / [outputs, inputs].
        slope: dT/dω（s）。
        curvature: d²T/dω²（s²）。
    """

    matrix: NDArray[np.complex128]
    slope: NDArray[np.complex128]
    curvature: NDArray[np.complex128]

    def delays(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        """每個輸出的群延遲（s）與群延遲色散（s²），以各輸入的功率加權 / group delay (s) and its dispersion
        (s²) per output, weighted by the power from each input.

        τ_i = Σ_j Im(T*_ij dT_ij/dω) / Σ_j |T_ij|²。沒有光的輸出使用整個矩陣的平均 / an output without light takes
        the average of the whole matrix.
        """
        mean = self.mean_delay()
        total = float(np.sum(np.abs(self.matrix) ** 2))
        rows = [
            _delay(t, d, c) if float(np.sum(np.abs(t) ** 2)) > 1e-12 * total else mean
            for t, d, c in zip(self.matrix, self.slope, self.curvature, strict=True)
        ]
        return tuple(r[0] for r in rows), tuple(r[1] for r in rows)

    def mean_delay(self) -> tuple[float, float]:
        """整個矩陣的平均群延遲（s）與色散（s²）/ mean group delay (s) and dispersion (s²) of the matrix."""
        if not np.any(self.matrix):
            return 0.0, 0.0
        return _delay(self.matrix, self.slope, self.curvature)

    def with_loss(self, scale: float) -> FileTransfer:
        """損耗（dB）乘上 ``scale``：T = V σ W† → V σ^scale W†；0 為最接近的無損元件 / the loss (in dB)
        multiplied by ``scale``; 0 gives the nearest lossless part.

        延遲不變，所以導數跟著矩陣一起換 / the delays stay, so the derivatives change along with the matrix.
        """
        if scale == 1.0:
            return self
        v, sigma, _ = np.linalg.svd(self.matrix, full_matrices=False)
        ratio = np.where(sigma > _BLOCKED, np.maximum(sigma, _BLOCKED) ** (scale - 1.0), 0.0)
        gain = (v * ratio) @ v.conj().T  # V σ^(scale−1) V†
        return FileTransfer(gain @ self.matrix, gain @ self.slope, gain @ self.curvature)


def _delay(
    t: NDArray[np.complex128], d: NDArray[np.complex128], c: NDArray[np.complex128]
) -> tuple[float, float]:
    power = float(np.sum(np.abs(t) ** 2))
    slope = float(np.sum(np.imag(np.conj(t) * d)))
    d_power = 2.0 * float(np.sum(np.real(np.conj(t) * d)))
    d_slope = float(np.sum(np.imag(np.conj(t) * c)))  # Im(d* d) = 0
    return slope / power, (d_slope * power - slope * d_power) / power**2


@dataclass(frozen=True, slots=True, eq=False)
class _Fit:
    """一個矩陣區塊的內插式，以 x ∈ [0, 1] 表示頻帶 / the interpolant of one block, with the band as x ∈ [0, 1]."""

    x: NDArray[np.float64]
    width_hz: float
    block: NDArray[np.complex128]  # [K, 輸出 outputs, 輸入 inputs]
    steps: NDArray[np.float64]  # 每個區間的共同相位變化 / common phase change per interval
    error: NDArray[np.float64]  # 每個區間的內插誤差估計 / estimated interpolation error per interval
    phase: CubicSpline
    slow: CubicSpline


@lru_cache(maxsize=256)
def _fit(table: SParameterTable, outputs: tuple[int, ...], inputs: tuple[int, ...]) -> _Fit:
    f = table.frequency_hz
    width = float(f[-1] - f[0])
    x = (f - f[0]) / width
    block = table.s[:, outputs, :][:, :, inputs]
    steps = np.angle(np.einsum("kij,kij->k", block[1:], np.conj(block[:-1])))
    phase = np.concatenate([[0.0], np.cumsum(steps)])
    g = block * np.exp(-1j * phase)[:, None, None]
    slow = CubicSpline(x, g)
    return _Fit(x, width, block, steps, _interval_errors(x, g, slow), CubicSpline(x, phase), slow)


def _interval_errors(
    x: NDArray[np.float64], g: NDArray[np.complex128], slow: CubicSpline
) -> NDArray[np.float64]:
    """每個區間的內插誤差估計（相對於矩陣的 Frobenius 範數），寧可高估 / the estimated interpolation error of every
    interval, relative to the Frobenius norm of the matrix, and rather too high than too low.

    e = h²|G″|/8 是線性內插的誤差。對相位差每步 δ 的兩條路徑 e = δ²/8，而三次樣條的誤差是 δ⁴ 的量級，所以以 6 e²
    估計。取樣太少時看不到更高階的變化：三個取樣以 e 本身估計，兩個取樣連彎曲都看不到，以整個變化量估計（所以只適合
    整個頻帶都不變的矩陣）。樣條的誤差每隔一個區間約減為 0.27 倍，所以取樣太疏的區間也使附近的區間不可靠。
    e = h²|G″|/8 is the error of linear interpolation. For two paths whose phases drift apart by δ per step it is
    δ²/8, while that of the cubic spline goes as δ⁴, estimated as 6 e². Few samples do not show changes of higher
    order: three are estimated by e itself, and two, which do not even show a bend, by the whole change (so they
    only suit a matrix that is constant over the band). The error of a spline falls to about 0.27 per interval,
    so an interval sampled too coarsely makes those near it unreliable too.
    """
    norm = np.sqrt(np.sum(np.abs(g) ** 2, axis=(1, 2)))
    size = np.maximum(np.maximum(norm[1:], norm[:-1]), 1e-300)
    if len(x) == 2:
        return np.asarray(np.sqrt(np.sum(np.abs(g[1:] - g[:-1]) ** 2, axis=(1, 2))) / size, dtype=float)
    bend = np.sqrt(np.sum(np.abs(slow(x, 2)) ** 2, axis=(1, 2)))
    e = np.diff(x) ** 2 * np.maximum(bend[1:], bend[:-1]) / (8.0 * size)
    own = np.log(np.maximum(e if len(x) == 3 else 6.0 * e**2, 1e-300))
    fall = np.arange(len(own)) * math.log(0.3)
    left = np.maximum.accumulate(own - fall) + fall
    right = (np.maximum.accumulate((own + fall)[::-1]))[::-1] - fall
    return np.asarray(np.exp(np.maximum(left, right)), dtype=float)


def _port_indices(table: SParameterTable, names: tuple[str, ...], component_id: str) -> tuple[int, ...]:
    missing = [p for p in names if p not in table.ports]
    if missing:
        raise PhysicsError(
            "PHYS-E004",
            f"'{component_id}' 的 S 參數檔 {table.file} 沒有埠 {', '.join(missing)}",
            f"the S-parameter file {table.file} of '{component_id}' lacks the ports {', '.join(missing)}",
            f"檔案的埠依序對應 {list(table.ports)}；修正 s_parameters 的 ports",
            f"the file ports are assigned to {list(table.ports)}; correct ports in s_parameters",
        )
    return tuple(table.ports.index(p) for p in names)


def file_transfer(
    table: SParameterTable,
    outputs: tuple[str, ...],
    inputs: tuple[str, ...],
    wavelength_m: float,
    component_id: str,
    path_length_m: float = 0.0,
) -> FileTransfer:
    """在 ``wavelength_m`` 由 ``inputs`` 到 ``outputs`` 的轉換矩陣 / the transfer matrix from ``inputs`` to
    ``outputs`` at ``wavelength_m``.

    Args:
        path_length_m: 光在元件中至少走過的長度，用來發現取樣太疏而看似正常的檔案 / the least length the light
            travels in the part, which reveals files sampled too coarsely that look fine.

    Raises:
        PhysicsError: PHYS-E004，波長在頻帶外、旁邊的取樣不是被動的、取樣太疏，或檔案缺少埠 / the wavelength is
            outside the band, a neighbouring sample is not passive, the samples are too far apart, or a port is
            missing from the file.
    """
    out, into = _port_indices(table, outputs, component_id), _port_indices(table, inputs, component_id)
    nodes = table.frequency_hz
    f = C_LIGHT / wavelength_m
    if not nodes[0] * (1.0 - _SAME) <= f <= nodes[-1] * (1.0 + _SAME):
        raise _outside(table, wavelength_m, component_id)
    f = min(max(f, float(nodes[0])), float(nodes[-1]))
    k = min(max(int(np.searchsorted(nodes, f, side="right")) - 1, 0), len(nodes) - 2)
    node = next((i for i in (k, k + 1) if abs(f - nodes[i]) <= _SAME * f), None)
    near = [k, k + 1] if node is None else [node]
    top = float(np.max(max_singular_values(table)[near]))
    if top > 1.0 + PASSIVITY_TOLERANCE:
        raise _not_passive(table, wavelength_m, component_id, top)
    fit = _fit(table, out, into)
    _check_sampling(table, fit, k, node is None, wavelength_m, component_id, path_length_m)
    x = (f - float(nodes[0])) / fit.width_hz
    g, g1, g2 = (np.asarray(fit.slow(x, n), dtype=complex) for n in range(3))
    p, p1, p2 = (float(fit.phase(x, n)) for n in range(3))
    turn = complex(math.cos(p), math.sin(p))
    per_omega = 1.0 / (2.0 * math.pi * fit.width_hz)  # dx/dω
    matrix = fit.block[node] if node is not None else g * turn
    return FileTransfer(
        _limited(matrix, min(1.0, float(np.max(np.linalg.norm(fit.block[near], 2, axis=(1, 2)))))),
        (g1 + 1j * p1 * g) * turn * per_omega,
        (g2 + 2j * p1 * g1 + (1j * p2 - p1 * p1) * g) * turn * per_omega**2,
    )


def _limited(t: NDArray[np.complex128], cap: float) -> NDArray[np.complex128]:
    """內插不得比旁邊的取樣放大更多：把奇異值限制在 ``cap`` / interpolation must not amplify more than the samples
    next to it: singular values are limited to ``cap``."""
    v, sigma, wh = np.linalg.svd(t, full_matrices=False)
    if sigma[0] <= cap:
        return t.copy()
    out: NDArray[np.complex128] = (v * np.minimum(sigma, cap)) @ wh
    return out


def interpolation_error(table: SParameterTable, outputs: tuple[str, ...], inputs: tuple[str, ...]) -> float:
    """整個頻帶中最大的內插誤差估計 / the largest estimated interpolation error over the band."""
    fit = _fit(table, _port_indices(table, outputs, table.file), _port_indices(table, inputs, table.file))
    return float(np.max(fit.error))


# ---------------------------------------------------------------------------- refusals
def _nm(frequency_hz: float) -> str:
    return f"{C_LIGHT / frequency_hz * 1e9:.6f}".rstrip("0").rstrip(".")


def _outside(table: SParameterTable, wavelength_m: float, component_id: str) -> PhysicsError:
    low, high = _nm(float(table.frequency_hz[-1])), _nm(float(table.frequency_hz[0]))
    at = _nm(C_LIGHT / wavelength_m)
    return PhysicsError(
        "PHYS-E004",
        f"'{component_id}' 的 S 參數檔 {table.file} 涵蓋 {low}–{high} nm，不含 {at} nm；不做外推",
        f"the S-parameter file {table.file} of '{component_id}' covers {low}–{high} nm, not {at} nm; it is never "
        "extrapolated",
        "匯出涵蓋光源波長與頻寬的掃描（頻寬較大的光源會在線寬兩側的波長各求值一次）",
        "export a sweep that covers the wavelength and the bandwidth of the source (for broadband sources the part "
        "is also evaluated on both sides of the line)",
    )


def _not_passive(table: SParameterTable, wavelength_m: float, component_id: str, top: float) -> PhysicsError:
    at = _nm(C_LIGHT / wavelength_m)
    return PhysicsError(
        "PHYS-E004",
        f"'{component_id}' 的 S 參數檔 {table.file} 在 {at} nm 不是被動的：最大奇異值 {top:.9g} > 1，會放大光",
        f"the S-parameter file {table.file} of '{component_id}' is not passive at {at} nm: its largest singular "
        f"value {top:.9g} > 1 would amplify light",
        "檢查匯出設定（振幅而非功率、dB 或線性、埠的正規化）；數值誤差造成的超出要在匯出時修正",
        "look at the export settings (amplitude rather than power, dB or linear, normalization of the ports); an "
        "excess from numerical errors has to be corrected at export",
    )


def _check_sampling(
    table: SParameterTable,
    fit: _Fit,
    k: int,
    between: bool,
    wavelength_m: float,
    component_id: str,
    path_length_m: float,
) -> None:
    """取樣夠密才能內插：共同延遲必須唯一，內插誤差必須夠小 / interpolation needs samples that are close enough:
    the common delay must be unique and the interpolation error small."""
    gap = float(table.frequency_hz[k + 1] - table.frequency_hz[k])
    step = abs(float(fit.steps[k]))
    least = 2.0 * math.pi * gap * _MIN_GROUP_INDEX * path_length_m / C_LIGHT
    error = float(fit.error[k]) if between else 0.0
    if max(step, least) <= MAX_PHASE_STEP and error <= MAX_INTERPOLATION_ERROR:
        return
    # 需要的間隔：相位每步 ≤ 1/8 圈、誤差隨間隔的 4 次方（三次樣條）/ the spacing needed: an eighth of a turn per
    # step, and the error of a cubic spline goes with its 4th power
    factor = max(
        max(step, least) / (MAX_PHASE_STEP / 2.0), (error / MAX_INTERPOLATION_ERROR) ** 0.25 * 1.5, 2.0
    )
    at, need = _nm(C_LIGHT / wavelength_m), f"{gap / factor / 1e9:.3g}"
    points = math.ceil(fit.width_hz / (gap / factor)) + 1
    raise PhysicsError(
        "PHYS-E004",
        f"'{component_id}' 的 S 參數檔 {table.file} 在 {at} nm 附近取樣太疏（間隔 {gap / 1e9:.3g} GHz），無法可靠地內插",
        f"the S-parameter file {table.file} of '{component_id}' is sampled too coarsely near {at} nm ({gap / 1e9:.3g} "
        "GHz apart) to interpolate reliably",
        f"以約 {need} GHz 以下的間隔重新匯出（整個頻帶約 {points} 點），或縮小頻帶",
        f"export it again with a spacing of about {need} GHz or less (some {points} points for the whole band), or "
        "over a narrower band",
    )


def shifted(t: FileTransfer, left: NDArray[np.complex128], right: NDArray[np.complex128]) -> FileTransfer:
    """前後各乘上一個與頻率無關的矩陣 / multiplied by frequency-independent matrices on both sides."""
    return replace(
        t,
        matrix=left @ t.matrix @ right,
        slope=left @ t.slope @ right,
        curvature=left @ t.curvature @ right,
    )

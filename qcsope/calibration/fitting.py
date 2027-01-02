"""計數資料的擬合（最小 Pearson χ²）/ fitting of count data (minimum Pearson χ²).

每個資料點是 N 個 shot 中 k 個「事件」（點擊、符合計數）；模型給出每個 shot 的機率 p(x; θ)。
Each data point is k events (clicks, coincidences) out of N shots; the model gives the per-shot
probability p(x; θ)::

    r_i = (k_i − N_i p_i) / √(N_i p_i (1 − p_i))          （Pearson 殘差 / residuals）
    Cov(θ) = (Jᵀ J)⁻¹ · max(1, χ²/ν)                       （J 以固定權重的中央差分求得）
    J 的各欄正規化後，最大與最小奇異值之比超過 ``MAX_CONDITION`` 時參數不可辨識 → CAL-E001
    CAL-E001 (unidentifiable) when the singular values of J with normalised columns span more than
    ``MAX_CONDITION``

χ²/ν > 1 時（例如實驗室的環境雜訊在點之間造成額外散佈）以 χ²/ν 放大協方差，使報告的不確定度
仍然誠實。When χ²/ν > 1 (e.g. lab environment noise scattering the points) the covariance is scaled by
χ²/ν so the reported uncertainties stay honest.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import least_squares, lsq_linear

from qcsope.errors import QCSOPEError

__all__ = [
    "MAX_CONDITION",
    "POOL_MIN_EXPECTED",
    "CountFit",
    "FitError",
    "fit_counts",
    "multinomial_fit",
    "pooled_pearson",
]

Model = Callable[[NDArray[np.float64]], NDArray[np.float64]]
_P_FLOOR = 1e-12
# Cochran：期望計數低於 5 的格子合併後才計入 χ² / cells expected below 5 are pooled before the χ² test
POOL_MIN_EXPECTED = 5.0
#: 正規化後 Jacobian 的條件數上限：再大時最弱的參數組合只剩差分的捨入誤差，算出的 σ 沒有意義 / largest
#: condition number of the normalised Jacobian; beyond it the weakest parameter combination is only the
#: round-off of the finite differences and its σ means nothing
MAX_CONDITION = 1e5
#: 收斂到捨入誤差所需的 Gauss–Newton 步數上限；通常 3–6 步 / limit on the Gauss–Newton steps that converge to
#: rounding error; usually 3–6 suffice
_MAX_POLISH = 30


class FitError(QCSOPEError):
    """擬合失敗（CAL-E001）/ a fit failed (CAL-E001)."""


@dataclass(frozen=True, slots=True)
class CountFit:
    """擬合結果 / fit result.

    Attributes:
        names: 參數名 / parameter names.
        values: 最佳值 / best values.
        cov: 協方差（已依 χ²/ν 放大）/ covariance (scaled by χ²/ν).
        chi2: χ²；dof: 自由度 / degrees of freedom.
    """

    names: tuple[str, ...]
    values: NDArray[np.float64]
    cov: NDArray[np.float64]
    chi2: float
    dof: int

    @property
    def chi2_red(self) -> float:
        return self.chi2 / self.dof if self.dof > 0 else 0.0

    def __getitem__(self, name: str) -> float:
        return float(self.values[self.names.index(name)])

    def sigma(self, name: str) -> float:
        i = self.names.index(name)
        return float(np.sqrt(max(self.cov[i, i], 0.0)))

    def propagate(self, fn: Callable[[NDArray[np.float64]], float], h: float = 1e-6) -> tuple[float, float]:
        """衍生量與其標準差（delta 法）/ a derived quantity and its σ (delta method)."""
        v = fn(self.values)
        g = np.zeros(self.values.size)
        for i in range(self.values.size):
            step = h * max(1.0, abs(self.values[i]))
            up, dn = self.values.copy(), self.values.copy()
            up[i] += step
            dn[i] -= step
            g[i] = (fn(up) - fn(dn)) / (2 * step)
        return float(v), float(np.sqrt(max(g @ self.cov @ g, 0.0)))


def _jacobian(fn: Model, x: NDArray[np.float64], w: NDArray[np.float64], h: float) -> NDArray[np.float64]:
    cols = []
    for i in range(x.size):
        step = h * max(1.0, abs(x[i]))
        up, dn = x.copy(), x.copy()
        up[i] += step
        dn[i] -= step
        cols.append((fn(up) - fn(dn)) * w / (2 * step))
    return np.stack(cols, axis=1)


def _finish(
    names: Sequence[str],
    x: NDArray[np.float64],
    expected: Model,
    w: NDArray[np.float64],
    chi2: float,
    dof: int,
) -> CountFit:
    jac = _jacobian(expected, x, w, 1e-6)
    norm = np.linalg.norm(jac, axis=0)
    cond, vt, sv = np.inf, np.eye(x.size), np.ones(x.size)
    if jac.shape[0] >= x.size and np.all(np.isfinite(norm)) and np.all(norm > 0.0):
        _, sv, vt = np.linalg.svd(jac / norm, full_matrices=False)
        cond = float(sv[0] / sv[-1]) if sv[-1] > 0.0 else np.inf
    if not cond <= MAX_CONDITION:
        weak = [nm for nm, v in zip(names, norm, strict=True) if not v > 0.0] or [
            nm for nm, v in zip(names, vt[-1], strict=True) if abs(v) > 0.1
        ]
        raise FitError(
            "CAL-E001",
            f"資料無法決定參數 {', '.join(weak)}（Fisher 矩陣奇異，條件數 {cond:.1e}）",
            f"the data do not determine {', '.join(weak)} (singular Fisher matrix, condition number {cond:.1e})",
            hint_zh="增加掃描點或 shots，或擴大掃描範圍",
            hint_en="use more scan points or shots, or a wider scan",
        )
    # (JᵀJ)⁻¹ = D⁻¹ V S⁻² Vᵀ D⁻¹，對角線必為正 / positive on the diagonal by construction
    half = (vt.T / sv) / norm[:, None]
    cov = half @ half.T
    scale = max(1.0, chi2 / dof) if dof > 0 else 1.0
    return CountFit(tuple(names), x, cov * scale, float(chi2), int(dof))


def _start(
    names: Sequence[str],
    x0: Sequence[float] | NDArray[np.float64],
    bounds: tuple[Sequence[float], Sequence[float]] | None,
) -> tuple[NDArray[np.float64], tuple[NDArray[np.float64], NDArray[np.float64]]]:
    """初值夾進界內：由計數得到的粗估可能落在外面 / the start value clamped into the bounds: a coarse guess made
    from the counts can lie outside.

    Raises:
        FitError: CAL-E001，界取自掃描範圍，而掃描的控制量沒有改變 / a bound taken from the scan range is
            empty because the scanned control never changed.
    """
    x = np.asarray(x0, dtype=float)
    lo, hi = bounds if bounds is not None else ([-np.inf] * x.size, [np.inf] * x.size)
    low, high = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
    empty = [nm for nm, a, b in zip(names, low, high, strict=True) if not a < b]
    if empty:
        raise FitError(
            "CAL-E001",
            f"掃描的控制量沒有改變，資料無法決定 {', '.join(empty)}",
            f"the scanned control did not change: the data do not determine {', '.join(empty)}",
            hint_zh="確認儀器有照要求設定控制量",
            hint_en="check that the instrument sets the control as requested",
        )
    return np.clip(x, low, high), (low, high)


def _minimise(
    names: Sequence[str],
    resid: Model,
    x0: NDArray[np.float64],
    box: tuple[NDArray[np.float64], NDArray[np.float64]],
) -> NDArray[np.float64]:
    """殘差平方和的極小點，準到捨入誤差 / the minimum of the sum of squared residuals, to rounding error.

    ``least_squares`` 比較平方和的大小；平方和在極小點附近是平的，所以它的解最多準到約 √ε。這裡從它的解出發，以
    Gauss–Newton 步（界限內的線性最小平方解）解 Jᵀr = 0，直到步長不再縮小；J 以四階差分求得。
    ``least_squares`` compares sums of squares, which are flat around the minimum, so its solution is good to about
    √ε at best. From there Gauss–Newton steps (linear least squares within the bounds) solve Jᵀr = 0 until they
    stop shrinking; J comes from fourth-order differences.

    Raises:
        FitError: CAL-E001，最佳化失敗 / the optimisation failed.
    """
    sol = least_squares(resid, x0, bounds=box, x_scale="jac", method="trf")
    if not sol.success:
        raise FitError(
            "CAL-E001",
            f"擬合失敗：{sol.message}",
            f"fit failed: {sol.message}",
            f"提高 shot 數，或把掃描點改到 {'、'.join(names)} 會改變計數的範圍",
            f"raise the shots, or move the scan points to where the counts depend on {', '.join(names)}",
        )
    low, high = box
    x, norm = np.asarray(sol.x, dtype=float), np.linalg.norm(sol.jac, axis=0)
    if not (np.all(np.isfinite(norm)) and np.all(norm > 0.0)):
        return x  # 有參數不影響資料，由 _finish 回報 / a parameter has no effect: _finish reports it
    r, last = resid(x), np.inf
    for _ in range(_MAX_POLISH):
        # 差分步長為 0.1σ，且不超出界限 / steps of 0.1σ that stay within the bounds
        h = np.clip(np.minimum(x - low, high - x) / 2, 1e-6 * np.maximum(1.0, np.abs(x)), 0.1 / norm)
        scaled = (
            np.stack(
                [
                    (8 * (resid(x + d) - resid(x - d)) - resid(x + 2 * d) + resid(x - 2 * d)) / (12 * d.sum())
                    for d in np.diag(h)
                ],
                axis=1,
            )
            / norm
        )
        if not np.linalg.cond(scaled) <= MAX_CONDITION:
            break
        step = lsq_linear(scaled, -r, ((low - x) * norm, (high - x) * norm), method="bvls").x
        size = float(np.linalg.norm(scaled @ step))
        new = np.clip(x + step / norm, low, high)
        r_new = resid(new)
        if not (size < last / 2 and r_new @ r_new <= r @ r + 1e-9 * (1.0 + r @ r)):
            break
        x, r, last = new, r_new, size
    return x


def _require_events(names: Sequence[str], events: float) -> None:
    """n 個事件最多決定 n 個參數 / n events determine n parameters at most.

    Raises:
        FitError: CAL-E001。
    """
    if events < len(names):
        raise FitError(
            "CAL-E001",
            f"只有 {events:.0f} 個點擊或符合計數，無法決定 {len(names)} 個參數（{', '.join(names)}）",
            f"only {events:.0f} clicks or coincidences: they cannot determine {len(names)} parameters "
            f"({', '.join(names)})",
            hint_zh="確認光源已開啟、光有到達探測器，或增加 shots",
            hint_en="check that the source is on and that light reaches the detectors, or use more shots",
        )


def fit_counts(
    names: Sequence[str],
    prob: Model,
    k: NDArray[np.float64],
    n: NDArray[np.float64],
    x0: Sequence[float] | NDArray[np.float64],
    bounds: tuple[Sequence[float], Sequence[float]] | None = None,
) -> CountFit:
    """以二項計數擬合 p(θ)（每列獨立）/ fit p(θ) to independent binomial counts.

    Args:
        prob: θ → 每個資料點的機率 / θ → per-point probabilities.
        k, n: 事件數與 shot 數 / events and shots.

    Raises:
        FitError: CAL-E001，事件數少於參數數、最佳化失敗，或參數不可辨識 / fewer events than parameters, the
            optimisation failed, or the parameters are unidentifiable.
    """
    k = np.asarray(k, dtype=float)
    n = np.asarray(n, dtype=float)
    _require_events(names, float(k.sum()))

    def resid(theta: NDArray[np.float64]) -> NDArray[np.float64]:
        p = np.clip(prob(theta), _P_FLOOR, 1.0 - _P_FLOOR)
        return np.asarray((k - n * p) / np.sqrt(n * p * (1.0 - p)))

    x = _minimise(names, resid, *_start(names, x0, bounds))
    p = np.clip(prob(x), _P_FLOOR, 1.0 - _P_FLOOR)
    w = 1.0 / np.sqrt(n * p * (1.0 - p))
    chi2 = float(np.sum(resid(x) ** 2))

    def expected(theta: NDArray[np.float64]) -> NDArray[np.float64]:
        return np.asarray(n * np.clip(prob(theta), _P_FLOOR, 1.0 - _P_FLOOR))

    return _finish(names, x, expected, w, chi2, k.size - x.size)


def pooled_pearson(k: NDArray[np.float64], mu: NDArray[np.float64], groups: int = 1) -> tuple[float, int]:
    """合併小期望格子後的 Pearson χ² 與格子數 / Pearson χ² after pooling small cells, and the cell count.

    期望值 < 1 的格子使 Pearson 統計量遠離 χ²_ν（多數時候貢獻約為期望值，偶爾極大）。
    每組內把期望最小的格子依序合併，直到合併格 ≥ ``POOL_MIN_EXPECTED``；合併後的格子數決定自由度。
    Cells with expected counts below one push Pearson's statistic far from χ²_ν (usually they add about
    their expectation, occasionally a huge term). Within each group the smallest cells are merged in
    order until the pooled cell reaches ``POOL_MIN_EXPECTED``; the pooled cell count sets the dof.
    """
    k = np.asarray(k, dtype=float)
    mu = np.asarray(mu, dtype=float)
    if k.size % groups:
        raise ValueError("cells do not split evenly into groups")
    chi2 = 0.0
    cells = 0
    for kg, mg in zip(np.split(k, groups), np.split(mu, groups), strict=True):
        order = np.argsort(mg)
        kk, mm = list(kg[order]), list(mg[order])
        while len(mm) > 1 and mm[0] < POOL_MIN_EXPECTED:
            m0, k0 = mm.pop(0), kk.pop(0)
            mm[0] += m0
            kk[0] += k0
            j = 0
            while j + 1 < len(mm) and mm[j] > mm[j + 1]:
                mm[j], mm[j + 1], kk[j], kk[j + 1] = mm[j + 1], mm[j], kk[j + 1], kk[j]
                j += 1
        a, b = np.asarray(kk), np.asarray(mm)
        chi2 += float(np.sum((a - b) ** 2 / b))
        cells += len(mm)
    return chi2, cells


def multinomial_fit(
    names: Sequence[str],
    cells: Model,
    k: NDArray[np.float64],
    n_total: float,
    x0: Sequence[float] | NDArray[np.float64],
    bounds: tuple[Sequence[float], Sequence[float]] | None = None,
    groups: int = 1,
) -> CountFit:
    """多項分布格子計數的擬合（含所有格子）/ fit multinomial cell counts (all cells included).

    ``groups`` 個獨立的多項分布可攤平成一個向量：``cells(θ)`` 回傳每格的期望計數 / ``n_total``。
    ``groups`` independent multinomials may be flattened into one vector: ``cells(θ)`` returns each
    cell's expected count divided by ``n_total``.

    Raises:
        FitError: CAL-E001，事件數少於參數數、最佳化失敗，或參數不可辨識 / fewer events than parameters, the
            optimisation failed, or the parameters are unidentifiable.
    """
    k = np.asarray(k, dtype=float)
    # 計數最多的一格是「沒有點擊」/ the fullest cell is the "no click" one
    per_cell = np.sum(k.reshape(groups, -1), axis=0)
    _require_events(names, float(np.sum(per_cell) - np.max(per_cell)))

    def resid(theta: NDArray[np.float64]) -> NDArray[np.float64]:
        p = np.clip(cells(theta), _P_FLOOR, 1.0)
        return np.asarray((k - n_total * p) / np.sqrt(n_total * p))

    x = _minimise(names, resid, *_start(names, x0, bounds))
    w = 1.0 / np.sqrt(n_total * np.clip(cells(x), _P_FLOOR, 1.0))

    def expected(theta: NDArray[np.float64]) -> NDArray[np.float64]:
        return np.asarray(n_total * np.clip(cells(theta), _P_FLOOR, 1.0))

    chi2, n_cells = pooled_pearson(k, expected(x), groups)
    return _finish(names, x, expected, w, chi2, n_cells - groups - x.size)

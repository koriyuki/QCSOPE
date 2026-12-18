"""多項分布擬合的 χ² 在小期望格子合併後服從 χ²_ν（AC-07.3 的 χ²/ν 檢查依賴此性質）。

The multinomial-fit χ² follows χ²_ν once small-expectation cells are pooled (the AC-07.3 χ²/ν check
relies on it). Without pooling, cells expected below one made the Klyshko fit's χ²/ν ≈ 0.78 on average
with 12 % of MockLab seeds below 0.3 (200 seeds, KS p = 3e-15); pooled, the mean is 1.01 (KS p = 0.28).
"""

from __future__ import annotations

import numpy as np
from scipy import stats

from qcsope.calibration.fitting import POOL_MIN_EXPECTED, multinomial_fit, pooled_pearson

# 與 Klyshko 擬合相同的形狀：每組 8 格，其中兩格期望 < 1 / Klyshko-like: 8 cells, two expected below one
P = np.array([0.99, 2.3e-3, 2.8e-5, 1.3e-7, 2.6e-3, 2.6e-3, 3.1e-5, 4.5e-7])
P = P / P.sum()
N = 2_000_000


def test_pooling_merges_small_cells_per_group() -> None:
    mu = np.concatenate([N * P, N * P])
    k = mu.copy()
    chi2, cells = pooled_pearson(k, mu, groups=2)
    assert chi2 == 0.0
    assert cells == 2 * 6  # 0.26 + 0.9 + 56 → one pooled cell per group
    pooled = np.sort(N * P)[:3].sum()
    assert pooled >= POOL_MIN_EXPECTED


def test_pooled_statistic_is_chi2_distributed() -> None:
    rng = np.random.default_rng(7)
    mu = N * P
    stat, dof = [], set()
    for _ in range(2000):
        k = rng.multinomial(N, P).astype(float)
        c, n = pooled_pearson(k, mu)
        stat.append(c)
        dof.add(n - 1)
    assert dof == {5}
    assert stats.kstest(stat, stats.chi2(5).cdf).pvalue > 1e-3


def test_multinomial_fit_reports_pooled_dof() -> None:
    rng = np.random.default_rng(3)
    k = rng.multinomial(N, P).astype(float)

    def cells(theta: np.ndarray) -> np.ndarray:
        q = P.copy()
        q[1] *= theta[0]
        return q / q.sum()

    fit = multinomial_fit(["s"], cells, k, float(N), [1.0], ([0.5], [2.0]))
    assert fit.dof == 6 - 1 - 1
    assert abs(fit["s"] - 1.0) < 5 * fit.sigma("s")

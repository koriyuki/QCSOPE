"""共用測試設定 / Shared test configuration.

測試命名：``test_ac_NN_k_*`` 對應驗收條件 AC-NN.k（spec §25.1），可用 ``pytest -k ac_00`` 執行。
Naming: ``test_ac_NN_k_*`` maps to acceptance criterion AC-NN.k (spec §25.1); run with
``pytest -k ac_00``.
"""

from __future__ import annotations

import os

# 每個 xdist worker 只用一條 BLAS 執行緒，避免小矩陣運算的過度訂閱（4 核心上可慢 10 倍以上）。
# One BLAS thread per xdist worker: oversubscription slows tiny-matrix code by 10× or more.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """專案根目錄 / repository root."""
    return REPO_ROOT

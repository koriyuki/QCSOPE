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

import tempfile  # noqa: E402

# 通道萃取的磁碟快取（預設 ~/.qcsope/cache/channels/）在測試中改到一個暫存目錄：不汙染家目錄，且每次
# 測試執行從空快取開始（xdist worker 繼承同一目錄，寫入為原子改名）。/ the channel disk cache goes to a
# temporary directory during tests (workers share it; writes are atomic renames).
os.environ.setdefault("QCSOPE_CACHE_DIR", tempfile.mkdtemp(prefix="qcsope-channel-cache-"))
os.environ.setdefault("QCSOPE_RUNS_DIR", tempfile.mkdtemp(prefix="qcsope-runs-"))
# NoiseBudget.show() 不在測試中開瀏覽器 / NoiseBudget.show() opens no browser in tests
os.environ.setdefault("QCSOPE_DASHBOARD", "off")

# 測試一律使用內建的替代資料包，不受使用者選擇的真實資料影響 / tests always use the built-in stand-in pack,
# whatever real data pack the user has selected
os.environ["QCSOPE_DATAPACK"] = "standin"
os.environ.pop("QCSOPE_DATAPACK_STRICT", None)
os.environ["QCSOPE_HOME"] = tempfile.mkdtemp(prefix="qcsope-home-")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """專案根目錄 / repository root."""
    return REPO_ROOT


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """``hardware`` 測試會寫入真實儀器，只有設定 QCSOPE_HARDWARE=1 才執行（AC-18.6）/ ``hardware`` tests write
    to real instruments and run only with QCSOPE_HARDWARE=1 (AC-18.6)."""
    if os.environ.get("QCSOPE_HARDWARE") == "1":
        return
    skip = pytest.mark.skip(reason="needs real instruments: set QCSOPE_HARDWARE=1 (docs/hardware.md)")
    for item in items:
        if "hardware" in item.keywords and item.get_closest_marker("hardware") is not None:
            item.add_marker(skip)

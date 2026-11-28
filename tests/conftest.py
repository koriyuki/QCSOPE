"""共用測試設定 / Shared test configuration.

測試命名：``test_ac_NN_k_*`` 對應驗收條件 AC-NN.k（spec §25.1），可用 ``pytest -k ac_00`` 執行。
Naming: ``test_ac_NN_k_*`` maps to acceptance criterion AC-NN.k (spec §25.1); run with
``pytest -k ac_00``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """專案根目錄 / repository root."""
    return REPO_ROOT

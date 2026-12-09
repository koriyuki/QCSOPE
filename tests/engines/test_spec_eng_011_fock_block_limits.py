"""SPEC-ENG-011（spec §8.1、§27.B）：``FockEngine.output_distribution`` 先對整個光路檢查
``max_photons``／``max_modes``，不相連子光路的分塊計算不可繞過 SIM-E001。

The limits are checked on the whole network before disconnected blocks are solved separately.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork
from qcsope.errors import SimulationError


def _identity_net(m: int) -> LinearOpticalNetwork:
    """m 個互不相連的單模（每個模式自成一塊）/ m disconnected single modes (one block each)."""
    return LinearOpticalNetwork(
        np.eye(m, dtype=np.complex128),
        tuple(f"i{k}" for k in range(m)),
        tuple(f"o{k}" for k in range(m)),
        delays_s=np.zeros(m),
    )


def test_spec_eng_011_photon_limit_holds_across_blocks() -> None:
    m = 4
    photons = list(np.eye(m, dtype=np.complex128))  # 每塊 1 個光子、共 4 個 / one per block, four in all
    with pytest.raises(SimulationError) as e:
        FockEngine(max_photons=3).output_distribution(_identity_net(m), photons)
    assert e.value.code == "SIM-E001"
    assert "max_photons" in str(e.value)
    dist = FockEngine(max_photons=4).output_distribution(_identity_net(m), photons)
    assert dist == pytest.approx({(1, 1, 1, 1): 1.0})


def test_spec_eng_011_mode_limit_holds_across_blocks() -> None:
    m = 6
    photons = list(np.eye(m, dtype=np.complex128)[:2])
    with pytest.raises(SimulationError) as e:
        FockEngine(max_modes=5).output_distribution(_identity_net(m), photons)
    assert e.value.code == "SIM-E001"
    assert "max_modes" in str(e.value)
    assert FockEngine(max_modes=6).output_distribution(_identity_net(m), photons)

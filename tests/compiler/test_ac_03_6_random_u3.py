"""AC-03.6：隨機 U3(θ, φ, λ) 100 組。L0 與理想一致；L1 經控制合成後保真度 > 0.99。

AC-03.6: 100 random U3 gates. L0 equals the ideal reference; at L1 the state fidelity after
control synthesis exceeds 0.99.

L1 的檢查使用沒有製程抽樣的設計裝置（V1，控制系統所知 = 實際），使保真度只反映 L1 物理
（損耗、多光子、暗計數、有限消光比），而非未校正的製程誤差（後者屬於 AC-03.3 與 CP7 的校正）。
The L1 check uses the design device without fabrication sampling (V1: known = actual), so the
fidelity reflects L1 physics only, not uncalibrated fabrication error (AC-03.3, CP7 calibration).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from cp3_helpers import B1, P1, backend, circuit, random_u3

from qcsope.analysis import state_fidelity, state_tomography
from qcsope.backends import VirtualBackend
from qcsope.hardware import device_from_mapping
from qcsope.hardware.yamlio import safe_load
from qcsope.validation import ideal_distribution, ideal_output_state

PLATFORMS = [
    pytest.param("p1", marks=pytest.mark.platform_p1),
    pytest.param("b1", marks=pytest.mark.platform_b1),
]


def _angles(n: int, seed: int = 2026) -> list[tuple[float, float, float]]:
    rng = np.random.default_rng(seed)
    return [random_u3(rng) for _ in range(n)]


def _design_backend(path: Path) -> VirtualBackend:
    """L1、無製程抽樣的設計裝置 / L1 design device without fabrication sampling."""
    doc = safe_load(path.read_text(encoding="utf-8"))
    for comp in doc["components"]:
        comp.pop("fabrication", None)
    return VirtualBackend(device_from_mapping(doc, base_dir=path.parent), preset=None, seed=1)


@pytest.mark.parametrize("platform", PLATFORMS)
def test_ac_03_6_l0_random_u3_match_ideal(platform: str) -> None:
    b = backend(platform, "ideal")
    for angles in _angles(100):
        qc = circuit(("u", angles))
        exact = b.exact(qc)
        ideal = ideal_distribution(qc.to_ir())
        assert exact.get("1", 0.0) == pytest.approx(ideal.get("1", 0.0), abs=1e-12), angles
        assert exact.get("0", 0.0) == pytest.approx(ideal.get("0", 0.0), abs=1e-12), angles


def _l1_fidelities(path: Path, n: int) -> list[float]:
    b = _design_backend(path)
    out = []
    for angles in _angles(n):
        qc = circuit(("u", angles))
        rho = state_tomography(b, qc).rho
        out.append(state_fidelity(rho, ideal_output_state(qc.to_ir())))
    return out


@pytest.mark.platform_p1
def test_ac_03_6_l1_random_u3_fidelity_subset() -> None:
    """CI 子集：30 組 / CI subset of 30 gates."""
    fids = _l1_fidelities(P1, 30)
    assert min(fids) > 0.99


@pytest.mark.slow
@pytest.mark.platform_p1
def test_ac_03_6_l1_random_u3_fidelity_full() -> None:
    """完整 100 組（nightly）/ the full 100 gates (nightly)."""
    fids = _l1_fidelities(P1, 100)
    assert min(fids) > 0.99


@pytest.mark.platform_b1
def test_ac_03_6_b1_l1_fidelity_limited_by_pbs_extinction() -> None:
    """B1：PBS 有限消光比（20/30 dB）造成約 1 % 讀出誤差，保真度仍 > 0.98。
    B1: the PBS's finite extinction (20/30 dB) adds ~1 % readout error; fidelity stays > 0.98."""
    fids = _l1_fidelities(B1, 15)
    assert min(fids) > 0.98
    assert float(np.mean(fids)) < 0.9999  # 讀出誤差可見 / the readout error is visible

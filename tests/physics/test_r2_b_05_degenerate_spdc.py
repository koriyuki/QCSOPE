"""R2 B-05：簡併 type-0/I 的 Schmidt 數由晶體的群速色散決定，不由數值範圍決定 / the Schmidt number of degenerate
type-0/I SPDC follows from the crystal's group-velocity dispersion, not from the numerical box (spec §7.11).

信號與閒置群速相同時，一階色散不限制 Ω_s − Ω_i；原本 PPLN 775→1550 nm 的 K = 20.7 只反映格點範圍。
With equal group velocities first-order dispersion leaves Ω_s − Ω_i unbounded; the old K = 20.7 of PPLN
775→1550 nm only reflected the extent of the grid.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.errors import PhysicsError
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import get_material
from qcsope.physics.sources.spdc import SPDCSource, joint_spectral_amplitude

C = 299_792_458.0
LENGTH = 1e-2


def _spectrum(crystal: str, pump_nm: float, pump_bandwidth: float, apodization: str = "none"):  # type: ignore[no-untyped-def]
    src = SPDCSource("s", "L2", {"crystal": crystal, "phase_matching": "type_0", "apodization": apodization})
    p = params(
        pump_wavelength=pump_nm * 1e-9,
        crystal_length=LENGTH,
        pump_power=1e-3,
        pump_bandwidth=pump_bandwidth,
        temperature=293.15,
    )
    return src.spectrum(p, EnvironmentSample())


def test_r2_b_05_schmidt_number_with_full_dispersion() -> None:
    """與完整 Sellmeier 色散、1.4 倍範圍的獨立計算比較 / against an independent calculation with the complete
    Sellmeier dispersion on a range 1.4 times as wide."""
    js = _spectrum("ppln", 775.0, 0.22e12)
    sigma = 2.0 * math.pi * 0.22e12 / math.sqrt(8.0 * math.log(2.0))
    step = 0.8 * sigma
    n = int(1.4 * js.omega_s[-1] / step)
    grid = step * np.arange(-n, n + 1)
    total = step * np.arange(-2 * n, 2 * n + 1)
    mat = get_material("LiNbO3")
    w0 = math.pi * C / 775e-9

    def k(omega: np.ndarray) -> np.ndarray:
        return np.array([mat.n(2.0 * math.pi * C / w, 293.15, "e") * w / C for w in omega])

    ks, kp = k(w0 + grid), k(2.0 * w0 + total)
    idx = np.add.outer(np.arange(grid.size), np.arange(grid.size))
    dk = kp[idx] - ks[:, None] - ks[None, :]
    dk -= dk[n, n]
    f = np.exp(-((grid[:, None] + grid[None, :]) ** 2) / (4.0 * sigma**2)) * np.sinc(
        dk * LENGTH / 2.0 / math.pi
    )
    lam = np.linalg.eigvalsh(f @ f.T)
    full = float(lam.sum() ** 2 / np.sum(lam**2))
    assert full > 80.0
    assert js.schmidt_number == pytest.approx(full, rel=0.01)  # 四階色散以上 / fourth order and above


@pytest.mark.parametrize("apodization", ["none", "gaussian"])
@pytest.mark.parametrize(("crystal", "pump_nm"), [("ppln", 775.0), ("ppktp", 775.0)])
def test_r2_b_05_joint_spectrum_vanishes_at_the_edge(crystal: str, pump_nm: float, apodization: str) -> None:
    """格點邊緣沒有殘留的振幅（原本角落為最大值）/ no amplitude is left at the edge (the corner used to be the
    maximum)."""
    js = _spectrum(crystal, pump_nm, 0.5e12, apodization)
    a = np.abs(js.jsa)
    edge = max(a[0].max(), a[-1].max(), a[:, 0].max(), a[:, -1].max())
    assert edge < 0.05 * a.max()  # 第 8 個 sinc 瓣為 1/(8π) = 0.04 / the 8th sinc lobe
    assert js.exchange_overlap == pytest.approx(1.0, abs=1e-12)  # 對稱 / symmetric


def test_r2_b_05_bandwidth_follows_the_dispersion() -> None:
    """|Ω_s − Ω_i| 的尺度為 √(1/(k'' L))：長度 4 倍，頻寬減半 / the width scales as √(1/(k''L))."""

    def rms(length: float) -> float:
        js = joint_spectral_amplitude(3e12, length, 1e-12, 1e-12, apodization="gaussian", gvd=(1e-25, 1e-25))
        p = np.sum(np.abs(js.jsa) ** 2, axis=1)
        return float(np.sqrt(np.sum(p * js.omega_s**2) / np.sum(p)))

    assert rms(4e-2) == pytest.approx(0.5 * rms(1e-2), rel=0.01)


def test_r2_b_05_unbounded_spectrum_is_an_error() -> None:
    """沒有色散也沒有濾波器時沒有邊界：報錯；加濾波器即可 / nothing bounds the spectrum: an error, unless filtered."""
    with pytest.raises(PhysicsError, match="unbounded") as err:
        joint_spectral_amplitude(1e12, 1e-2, 1e-10, 1e-10)
    assert err.value.code == "PHYS-E004"
    assert joint_spectral_amplitude(1e12, 1e-2, 1e-10, 1e-10, filter_sigma=1e12).schmidt_number >= 1.0

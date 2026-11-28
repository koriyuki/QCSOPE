"""AC-03.2（測試 B）：L0 物理模擬 = 理想參考；這是理想矩陣唯一合法的用途（spec §9.3、§24.1）。

AC-03.2 (Test B): L0 physics equals the ideal reference — the only legitimate use of ideal matrices.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from cp3_helpers import accepted_p1, backend, circuit, five_sigma, h_circuit

from qcsope.compiler import compile_measurement
from qcsope.validation import ideal_distribution, ideal_measurement_effects

PLATFORMS = [
    pytest.param("p1", marks=pytest.mark.platform_p1),
    pytest.param("b1", marks=pytest.mark.platform_b1),
]


@pytest.mark.parametrize("platform", PLATFORMS)
def test_ac_03_2_l0_hadamard_is_fifty_fifty(platform: str) -> None:
    """L0：H 後 P(0) = P(1) = 0.5（5σ），沒有 erasure / L0: fair coin within 5σ, no erasure."""
    shots = 20_000
    res = backend(platform, "ideal", seed=11).run(h_circuit(), shots=shots, seed=5).result()
    assert res.shot_classes == {"accepted": shots, "aborted_herald": 0, "erased": 0, "invalid": 0}
    p0 = res.counts.get("0", 0) / shots
    assert abs(p0 - 0.5) <= five_sigma(0.5, shots)


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize(
    "gates",
    [
        (("h", ()),),
        (("x", ()),),
        (("ry", (0.9,)),),
        (("u", (2.1, 0.4, -0.3)),),
        (("h", ()), ("t", ()), ("h", ())),
        (("sdg", ()), ("rx", (1.3,)), ("z", ())),
    ],
)
def test_ac_03_2_l0_exact_distribution_matches_ideal(
    platform: str, gates: tuple[tuple[str, tuple[float, ...]], ...]
) -> None:
    """L0 精確機率與理想分布相差 < 1e-12 / exact L0 probabilities equal the ideal distribution."""
    qc = circuit(*gates)
    exact = backend(platform, "ideal").exact(qc)
    ideal = ideal_distribution(qc.to_ir())
    for k in ("0", "1"):
        assert exact.get(k, 0.0) == pytest.approx(ideal.get(k, 0.0), abs=1e-12)
    assert sum(v for k, v in exact.items() if k not in ("0", "1")) < 1e-15


def _check_instrument(platform: str, theta: float, phi: float) -> None:
    b = backend(platform, "ideal")
    prog = compile_measurement(b.realized, theta, phi)
    instr = b.extract_measurement(prog)
    ref = ideal_measurement_effects(theta, phi)
    for m in ("0", "1", "erased", "invalid"):
        assert float(np.max(np.abs(instr.effect(m) - ref[m]))) < 1e-10, m
    assert instr.tp_error() < 1e-12


@pytest.mark.platform_p1
@pytest.mark.parametrize(("theta", "phi"), [(0.3, 0.0), (math.pi / 2, 0.0), (1.2, math.pi), (2.2, 0.0)])
def test_ac_03_2_dr_measure_instrument_matches_ideal(theta: float, phi: float) -> None:
    """dr_measure(θ, φ)（MZI + 2 SNSPD）：萃取的 instrument 與理想參考差 < 1e-10。
    P1 的 MZI-only 模組量測 XZ 平面的基底 / the MZI-only module measures XZ-plane bases."""
    _check_instrument("p1", theta, phi)


@pytest.mark.platform_b1
@pytest.mark.parametrize(("theta", "phi"), [(0.3, 0.4), (math.pi / 2, 0.0), (1.2, -2.1), (2.2, math.pi / 2)])
def test_ac_03_2_pol_measure_instrument_matches_ideal(theta: float, phi: float) -> None:
    """pol_measure（HWP + QWP + PBS + 2 SPAD）：萃取的 instrument 與理想參考差 < 1e-10。"""
    _check_instrument("b1", theta, phi)


@pytest.mark.platform_p1
def test_ac_03_2_l0_sampled_matches_exact_for_rotation() -> None:
    """L0 抽樣與精確機率一致（5σ）/ L0 sampling agrees with the exact probability (5σ)."""
    qc = circuit(("ry", (1.1,)))
    b = backend("p1", "ideal")
    p1 = accepted_p1(b.exact(qc))
    shots = 20_000
    res = b.run(qc, shots=shots, seed=3).result()
    assert abs(res.counts.get("1", 0) / shots - p1) <= five_sigma(p1, shots)
    assert p1 == pytest.approx(math.sin(1.1 / 2) ** 2, abs=1e-12)

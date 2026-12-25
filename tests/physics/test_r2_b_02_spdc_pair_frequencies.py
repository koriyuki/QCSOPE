"""R2 B-02：信號與閒置光子的頻率反向偏移，同一對用 JSA 的交換重疊（spec §7.11）/ the signal and idler shift
in opposite directions, and one pair interferes with the exchange overlap of its JSA.

閒置光子曾得到信號的頻移，同一發射的光子又一律視為相同，所以失諧的信號–閒置干涉看起來完美。
The idler used to get the signal's shift and photons of one emission were always taken as identical, so
detuned signal–idler interference looked perfect.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from phys_helpers import params

from qcsope.backends.executor import (
    _distinguishable,
    _private_slots,
    _spectral_grid,
    _spectral_input,
    _with_private_copies,
)
from qcsope.engines.t0.detection import detector_occupations
from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput
from qcsope.physics.base import SourceEmission
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.spdc import SPDCSource, joint_spectral_amplitude, phase_matching

S = 2**-0.5
SPLITTER = LinearOpticalNetwork(np.array([[S, 1j * S], [1j * S, S]]), ("a", "b"), ("c", "d"))
T0 = 303.15
PUMP_FWHM = 0.22e12
LENGTH = 1e-2


def _emission(level: str, detuning_k: float, apodization: str = "none") -> SourceEmission:
    src = SPDCSource(
        "s", level, {"crystal": "ppktp", "phase_matching": "type_ii", "apodization": apodization}
    )
    p = params(
        pump_wavelength=775e-9,
        crystal_length=LENGTH,
        pump_power=1e-3,
        pump_bandwidth=PUMP_FWHM,
        temperature=T0,
        phase_matching_temperature=T0,
    )
    return src.derive_dynamics(p, EnvironmentSample.of({"s.temperature": T0 + detuning_k}), 1550e-9)


def _sigma(fwhm_hz: float) -> float:
    return 2.0 * math.pi * fwhm_hz / math.sqrt(8.0 * math.log(2.0))


def _p11(em: SourceEmission, route: str) -> float:
    """一對光子進入 50:50 分束器後兩側各一個的機率 / P(1,1) of one pair behind a 50:50 splitter."""
    eye = np.eye(2, dtype=np.complex128)
    inp, net = MixedInput(1.0, (eye[0], eye[1])), SPLITTER
    if route == "gram":
        inputs = _distinguishable(inp, [0, 0], [em], None, [0, 1])
    else:
        nu = _spectral_grid([em], 1550e-9, 64)
        assert nu is not None
        slots = _private_slots([em])
        net = LinearOpticalNetwork(
            net.S, net.modes_in, net.modes_out, internal_phase=np.ones((2, 64), dtype=np.complex128)
        )
        net = _with_private_copies(net, slots)
        inputs = _spectral_input(inp, [0, 0], [em], nu, None, [0, 1])
    occ = detector_occupations(net, inputs, FockEngine(2), ("c", "d"))
    assert float(np.sum(occ.probabilities)) == pytest.approx(1.0, abs=1e-12)
    assert occ.truncated_weight == pytest.approx(0.0, abs=1e-12)
    at = [tuple(o) for o in occ.occupations.tolist()]
    return float(occ.probabilities[at.index((1, 1))]) if (1, 1) in at else 0.0


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_r2_b_02_energy_conservation(level: str) -> None:
    """ω_s + ω_i = ω_p：兩個頻移大小相等、方向相反 / the two shifts are equal and opposite."""
    em = _emission(level, 20.0)
    signal, idler = (em.frequency_offset_hz(k) for k in range(2))
    assert abs(signal) > 1e11
    assert signal + idler == 0.0


@pytest.mark.parametrize("route", ["gram", "spectral"])
def test_r2_b_02_one_detuned_pair(route: str) -> None:
    """晶體偏離匹配點 20 K 時 P(1,1) 由 JSA 的反對稱部分決定（曾為 0）/ 20 K away from the matched point
    P(1,1) follows from the antisymmetric part of the JSA (it used to be 0).

    參考值由完整公式在更大更密的格點上直接積分 / the reference integrates the formula on a larger grid.
    """
    dks, dki, dk0, _ = phase_matching("ppktp", "type_ii", 775e-9, T0 + 20.0, T0)
    w = np.linspace(-4e13, 4e13, 2001)
    s, i = np.meshgrid(w, w, indexing="ij")
    f = np.exp(-((s + i) ** 2) / (4 * _sigma(PUMP_FWHM) ** 2))
    f *= np.sinc(0.5 * LENGTH * (dk0 + dks * s + dki * i) / math.pi)
    expected = 0.5 * (1.0 - float(np.sum(f * f.T) / np.sum(f * f)))
    assert expected > 0.59  # > ½：反聚束 / above ½: antibunching
    # 光源的 JSA 每側只留 8 個 sinc 瓣（權重 1.3 %）/ the source keeps 8 sinc lobes per side (1.3 % of weight)
    assert _p11(_emission("L2", 20.0), route) == pytest.approx(expected, abs=2e-3)


@pytest.mark.parametrize("route", ["gram", "spectral"])
def test_r2_b_02_matched_pair_still_interferes(route: str) -> None:
    """在匹配點 PPKTP type-II 的 JSA 幾乎對稱 / at the matched point the PPKTP type-II JSA is symmetric."""
    assert _p11(_emission("L2", 0.0), route) < 1e-3
    assert _p11(_emission("L1", 0.0), route) == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize("dk0", [0.0, 150.0, -400.0])
def test_r2_b_02_exchange_overlap_closed_form(dk0: float) -> None:
    """高斯相位匹配：E 為兩個二維高斯積分的比，有封閉形式 / with Gaussian phase matching E is a ratio of
    two-dimensional Gaussian integrals.

    f = exp(−xᵀA x − bᵀx)，∬ exp(−xᵀB x − cᵀx) = π/√det B · exp(cᵀB⁻¹c/4)。
    """
    sigma, dks, dki = _sigma(PUMP_FWHM), 2.4e-10, -1.7e-10
    js = joint_spectral_amplitude(sigma, LENGTH, dks, dki, apodization="gaussian", dk0=dk0)
    g = 0.193 * (0.5 * LENGTH) ** 2
    d = np.array([dks, dki])
    a = np.full((2, 2), 0.25 / sigma**2) + g * np.outer(d, d)
    b = 2.0 * g * dk0 * d
    swap = np.array([[0.0, 1.0], [1.0, 0.0]])

    def integral(m: np.ndarray, c: np.ndarray) -> float:
        unit = 1e12  # 無因次化 / dimensionless
        m, c = m * unit**2, c * unit
        return float(math.pi / math.sqrt(np.linalg.det(m)) * math.exp(0.25 * c @ np.linalg.solve(m, c)))

    expected = integral(a + swap @ a @ swap, b + swap @ b) / integral(2.0 * a, 2.0 * b)
    assert js.exchange_overlap == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_r2_b_02_signal_of_one_source_with_idler_of_another(level: str) -> None:
    """兩個同樣失諧的光源：信號與信號重疊不變，信號與另一個光源的閒置相差 2δ / two sources with the same
    detuning: the signals still overlap, the signal of one and the idler of the other are 2δ apart.

    高斯頻譜：|⟨ξ_a|ξ_b⟩|² = exp(−Δ²/(4σ²))，Δ = 2δ / for Gaussian spectra of intensity σ.
    """
    em = _emission(level, 10.0)
    delta = 2.0 * math.pi * 2.0 * em.frequency_offset_hz(0)
    eye = np.eye(4, dtype=np.complex128)
    out = _distinguishable(
        MixedInput(1.0, tuple(eye)), [0, 0, 1, 1], [em, em], None, [0, 1, 0, 1]
    )  # sA, iA, sB, iB
    gram = out[0].gram
    assert gram is not None
    expected = math.exp(-(delta**2) / (4.0 * _sigma(PUMP_FWHM) ** 2))
    assert expected < 0.2
    assert abs(gram[0, 3]) ** 2 == pytest.approx(expected, rel=1e-9)
    assert abs(gram[1, 2]) ** 2 == pytest.approx(expected, rel=1e-9)
    assert abs(gram[0, 2]) ** 2 == pytest.approx(1.0)
    assert abs(gram[1, 3]) ** 2 == pytest.approx(1.0)
    assert float(np.linalg.eigvalsh(gram)[0]) > -1e-12

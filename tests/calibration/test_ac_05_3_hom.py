"""AC-05.3：校準 C1（同一量子點 HOM）與 C5（遠端量子點 HOM），經 T0 多光子引擎計算。

AC-05.3: calibration C1 (same-QD HOM) and C5 (remote-QD HOM), computed with the T0 engine.

C5 是預測而非擬合：只用 Zhai et al. 2022 報告的 τ_r、Γ*（單一量子點 HOM 得到）與 Δν_S；
遠端可見度由兩個量子點的指數波包（頻率差 Δ 依 Lorentzian 分布）與正交雜質模型在引擎中算出。
C5 is a prediction, not a fit: only the paper's τ_r, Γ* and Δν_S enter; the remote visibility comes
out of the engine from exponential wavepackets with a Lorentzian-distributed detuning.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.calibration.literature import load_literature
from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput, distinguishability_branches
from qcsope.engines.t0.wavepacket import ExponentialWavepacket, gram_matrix
from qcsope.hardware import ResolvedParam
from qcsope.physics.sources.qd import QuantumDotSource
from qcsope.units import parse_quantity

LIT = load_literature()
S2 = 1 / math.sqrt(2)
BS = LinearOpticalNetwork(
    np.array([[S2, 1j * S2], [1j * S2, S2]], dtype=np.complex128), ("a", "b"), ("c", "d")
)
EYE = np.eye(2, dtype=np.complex128)


def _hom_visibility(packets: list[ExponentialWavepacket], purities: list[float]) -> float:
    """V = 1 − P(1,1)/P(1,1)_dist，P(1,1)_dist = 1/2 / HOM visibility from the engine."""
    base = MixedInput(1.0, (EYE[0], EYE[1]), gram_matrix(packets))
    dist, _ = FockEngine().mixed_output_distribution(BS, distinguishability_branches(base, purities))
    return 1.0 - 2.0 * dist.get((1, 1), 0.0)


def test_ac_05_3_c1_same_qd_hom_through_engine() -> None:
    """C1：量子點模型的 M → 引擎 HOM 可見度（Tomm 2021）/ QD model M → engine HOM visibility."""
    lp = LIT["Tomm2021"]
    d = lp.data["C1"]
    tau = parse_quantity(lp.from_paper["radiative_lifetime"], "time")
    g_star = parse_quantity(lp.fitted["pure_dephasing_rate_0K"], "rate")
    qd = QuantumDotSource("qd", "L1", {"phonon.model": "none"})
    params = {
        "radiative_lifetime": ResolvedParam("t", tau, None, "design", "lit"),  # type: ignore[arg-type]
        "pure_dephasing_rate_0K": ResolvedParam("g", g_star, None, "design", "lit"),  # type: ignore[arg-type]
    }
    m = qd.indistinguishability(params)
    x = math.sqrt(m)
    wp = ExponentialWavepacket(1 / tau)
    v = _hom_visibility([wp, wp], [x, x])
    assert v == pytest.approx(m, abs=1e-12)
    assert abs(v - d.value) <= d.bound()


def _zhai() -> tuple[float, float, float]:
    fp = LIT["Zhai2022"].from_paper
    tau = parse_quantity(fp["radiative_lifetime"], "time")
    g_star = parse_quantity(fp["pure_dephasing_rate"], "rate")
    dnu_s = parse_quantity(fp["spectral_fluctuation_fwhm"], "frequency")
    return tau, g_star, dnu_s


def test_ac_05_3_c5_single_qd_visibility() -> None:
    """Zhai 2022 單一量子點：V = γ/(γ + 2Γ*)（靜態環境）/ single-QD visibility."""
    tau, g_star, _ = _zhai()
    gamma = 1 / tau
    m = gamma / (gamma + 2 * g_star)
    wp = ExponentialWavepacket(gamma)
    v = _hom_visibility([wp, wp], [math.sqrt(m)] * 2)
    d = LIT["Zhai2022"].data["C5_single"]
    assert abs(v - d.value) <= d.bound()


def test_ac_05_3_c5_remote_qd_hom_prediction() -> None:
    """C5：兩個獨立量子點的 HOM 可見度 ≈ 0.93（Zhai 2022），由引擎預測 / remote-QD prediction.

    每個量子點中心頻率為 Lorentzian（FWHM Δν_S），頻差 Δ 為 Lorentzian（HWHM 2πΔν_S）；
    以 Gauss–Legendre 對 Δ = s tan θ 積分 / integrate over the Lorentzian detuning.
    """
    tau, g_star, dnu_s = _zhai()
    gamma = 1 / tau
    x = math.sqrt(gamma / (gamma + 2 * g_star))
    s = 2 * math.pi * dnu_s
    nodes, weights = np.polynomial.legendre.leggauss(400)
    theta = 0.5 * math.pi * nodes
    v = 0.0
    for th, w in zip(theta, weights, strict=True):
        delta = s * math.tan(th)
        packets = [ExponentialWavepacket(gamma, 0.0, 0.0), ExponentialWavepacket(gamma, 0.0, delta)]
        v += w * 0.5 * _hom_visibility(packets, [x, x])  # dθ/π，θ ∈ (−π/2, π/2)
    d = LIT["Zhai2022"].data["C5"]
    assert abs(v - d.value) <= d.bound()
    # 與論文 Eq. (1) 的一階模型一致（< 0.5 %）/ consistent with the paper's Eq. (1)
    eq1 = 1 / (1 + 2 * math.pi * (g_star / math.pi + dnu_s) * tau)
    assert abs(v - eq1) < 0.005
    assert v < _hom_visibility([ExponentialWavepacket(gamma)] * 2, [x, x])  # 遠端低於單一 / remote < single

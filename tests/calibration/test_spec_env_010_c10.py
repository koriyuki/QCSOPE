"""SPEC-ENV-010 C10：Bayerbach et al. 2023 的 boosted Bell 量測（spec §22，±0.03）。

C10: the boosted Bell-state measurement of Bayerbach et al. 2023 (spec §22, ±0.03).

T0 由 P1 基元 ``fusion_II_boosted1``（兩個 50:50 + 單一 Υ1 輔助態，PNR）萃取 instrument，輸入論文
報告的不完美：Bell 態可見度 V_HV = 0.975、V_± = 0.954 給出 Bell 對角態（另兩個 Bell 態平分
(1 − V_HV)/2，這是唯一的假設），輔助態可見度 0.9899 = 兩顆輔助光子的 HOM 重疊。論文已扣除 SPDC
高階發射並校正偵測效率，所以探測器取理想 PNR。p_c = (1/4) Σ_ψ P(正確標籤 | ρ_ψ)（論文 Eq. 7）。
T0 extracts the instrument of ``fusion_II_boosted1`` and feeds in the paper's reported imperfections:
Bell-state visibilities give a Bell-diagonal state (the two other Bell states share (1 − V_HV)/2, the
only assumption), and the ancilla visibility is the HOM overlap of the two ancilla photons. The paper
subtracts higher-order SPDC emission and corrects for detection, so the detectors are ideal PNR.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from qcsope.calibration.literature import load_literature
from qcsope.channels import extract_instrument
from qcsope.hardware import RealizedDevice, load_device
from qcsope.validation.ideal import bell_state

LIT = load_literature()
DEVICE = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_primitives.qhdl.yaml"
BELL = {(a, b): bell_state(a, b) for a in (0, 1) for b in (0, 1)}
ZZ = np.kron(np.diag([1.0, -1.0]), np.diag([1.0, -1.0]))
XX = np.kron(np.array([[0.0, 1.0], [1.0, 0.0]]), np.array([[0.0, 1.0], [1.0, 0.0]]))


@cache
def _rd() -> RealizedDevice:
    return load_device(DEVICE, preset="ideal").realize(seed=0)


def _expect(op: np.ndarray, v: np.ndarray) -> float:
    return float(np.real(v.conj() @ op @ v))


def _noisy_bell(target: tuple[int, int], v_zz: float, v_xx: float) -> np.ndarray:
    """Bell 對角態：⟨ZZ⟩、⟨XX⟩ 的大小等於論文的可見度 / Bell-diagonal state with |⟨ZZ⟩| = V_HV and
    |⟨XX⟩| = V_±."""
    t = BELL[target]
    zz_t = np.sign(_expect(ZZ, t))
    other = [k for k, v in BELL.items() if np.sign(_expect(ZZ, v)) != zz_t]
    partner = next(k for k, v in BELL.items() if k != target and k not in other)
    w = dict.fromkeys(other, (1.0 - v_zz) / 4.0)
    rest = 1.0 - sum(w.values())
    w[target] = (rest + v_xx) / 2.0
    w[partner] = (rest - v_xx) / 2.0
    rho = sum(p * np.outer(BELL[k], BELL[k].conj()) for k, p in w.items())
    assert abs(abs(float(np.real(np.trace(rho @ ZZ)))) - v_zz) < 1e-12
    assert abs(abs(float(np.real(np.trace(rho @ XX)))) - v_xx) < 1e-12
    return np.asarray(rho)


def _p_correct(primitive: str, input_purity: list[float] | None, v_zz: float, v_xx: float) -> float:
    ins = extract_instrument(_rd(), primitive, input_purity=input_purity)
    succ = [m for m in ins.outcomes if m.startswith("success")]
    total = 0.0
    for t, v in BELL.items():
        ideal = np.outer(v, v.conj())
        label = max(succ, key=lambda m: ins.probability(m, ideal))
        total += ins.probability(label, _noisy_bell(t, v_zz, v_xx)) / 4.0
    return total


def test_spec_env_010_c10_ideal_success_is_theory() -> None:
    """理想裝置：standard 0.5、單一 Υ1 0.625（論文理論值）、兩個 Υ1 0.75 / ideal success probabilities."""
    assert _p_correct("fusion_II", None, 1.0, 1.0) == pytest.approx(0.5, abs=1e-9)
    c10 = LIT["Bayerbach2023"].data["C10"]
    assert _p_correct("fusion_II_boosted1", None, 1.0, 1.0) == pytest.approx(
        c10.conditions["theory"], abs=1e-9
    )
    assert _p_correct("fusion_II_boosted", None, 1.0, 1.0) == pytest.approx(0.75, abs=1e-9)


def test_spec_env_010_c10_boosted_bsm_reproduced() -> None:
    """C10：論文報告的可見度預測 p_c（boosted 與 standard 都在容差內）/ the reported visibilities
    predict p_c for both the boosted and the standard BSM."""
    fp = LIT["Bayerbach2023"].from_paper
    v_zz, v_xx = float(fp["bell_visibility_zz"]), float(fp["bell_visibility_xx"])
    x = math.sqrt(float(fp["ancilla_visibility"]))
    c10, std = LIT["Bayerbach2023"].data["C10"], LIT["Bayerbach2023"].data["C10_standard"]
    p_boost = _p_correct("fusion_II_boosted1", [1.0, 1.0, x, x], v_zz, v_xx)
    p_std = _p_correct("fusion_II", None, v_zz, v_xx)
    print(f"C10: p_c = {p_boost:.4f} vs {c10.value} ± {c10.uncertainty}; standard {p_std:.4f} vs {std.value}")
    assert c10.verified
    assert std.verified
    assert abs(p_boost - c10.value) <= c10.bound()
    assert abs(p_std - std.value) <= std.bound()
    # 提升確實超過 50 % 界限，且不完美使其低於理論 / the boost beats 50 % and stays below theory
    assert 0.5 < p_boost < c10.conditions["theory"]

"""AC-04.3：文獻校準 C1–C4、C6（以及 C7）；資料在 ``data/literature/``（spec §22）。

AC-04.3: literature calibration C1–C4, C6 (and C7), data in ``data/literature/``.

每筆數據的 DOI 已經 Crossref 核對、數值已對照 arXiv 原文（見 YAML 的 ``source``）。模型條件分為
論文報告值（``from_paper``）與等效擬合值（``fitted``）。L2 共振高斯 π 脈衝模型無法重現 Tomm 2021
與 Somaschi 2016 的激發方式（失諧＋腔濾波脈衝、交叉偏振激發），因此 L2 的 g2 預測高於量測值；
這些以 ``xfail(strict=True)`` 標示，待補上對應物理後移除；偏差同時記錄在 YAML 的 ``model_limitation``
（預測值、原因），由測試鎖定並寫進 run manifest。
Every datum's DOI was checked with Crossref and its value against the arXiv text. The L2 resonant
Gaussian π-pulse model cannot reproduce the papers' excitation schemes, so its g2 prediction is
higher than measured; those cases stay ``xfail(strict=True)`` until the physics is added, and the
deviations are recorded under ``model_limitation`` (prediction, reason), pinned by tests and reported
in the run manifest.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qcsope.calibration.literature import load_literature
from qcsope.hardware import ResolvedParam
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.detectors import SNSPD
from qcsope.physics.detectors.threshold import FWHM_TO_SIGMA
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.qd import QuantumDotSource
from qcsope.units import parse_quantity

LIT = load_literature()


def _si(v: object, dim: str) -> float:
    return float(v) if isinstance(v, int | float) else parse_quantity(v, dim)


def _params(**kw: float) -> dict[str, ResolvedParam]:
    return {k.replace("__", "."): ResolvedParam(k, float(v), None, "design", "lit") for k, v in kw.items()}  # type: ignore[arg-type]


def _qd_params(paper: str, *, fitted: bool) -> dict[str, ResolvedParam]:
    lp = LIT[paper]
    fp = lp.from_paper
    kw: dict[str, float] = {
        "radiative_lifetime": _si(fp["radiative_lifetime"], "time"),
        "excitation__pulse_fwhm": _si(fp["pulse_fwhm"], "time"),
    }
    for name in (
        "beta_factor",
        "cavity_outcoupling_efficiency",
        "fiber_coupling_efficiency",
        "laser_leakage_fraction",
    ):
        if name in fp:
            kw[name] = float(fp[name])
    if "excitation_probability" in fp:
        kw["excitation__pulse_area"] = 2 * math.asin(math.sqrt(float(fp["excitation_probability"])))
    if fitted:
        kw["pure_dephasing_rate_0K"] = _si(lp.fitted["pure_dephasing_rate_0K"], "rate")
        kw["reexcitation_coefficient"] = float(lp.fitted["reexcitation_coefficient"])
    return _params(**kw)


def _qd(level: str) -> QuantumDotSource:
    return QuantumDotSource("qd", level, {"phonon.model": "none"})


def test_ac_04_3_all_gating_data_are_verified() -> None:
    """閘門數據必須 verified，且有 DOI、出處與核對日期 / gating data are verified with provenance."""
    keys = {k for p in LIT.values() for k in p.data}
    assert {"C1", "C2", "C3", "C4_M", "C4_g2", "C6", "C7"} <= keys
    for paper in LIT.values():
        assert paper.doi.startswith("10.")
        for d in paper.data.values():
            assert d.verified, d.key
            assert d.verified_by, d.key
            assert d.verified_on, d.key
            assert d.source, d.key


def test_ac_04_3_c3_efficiency_predicted_from_reported_factors() -> None:
    """C3：效率鏈 π·β·κ·η_optics（論文報告值）預測光纖端效率 / efficiency chain prediction."""
    d = LIT["Tomm2021"].data["C3"]
    eta = _qd("L1").efficiency(_qd_params("Tomm2021", fitted=False))
    assert abs(eta - d.value) <= d.bound()
    # L2 以主方程式求 p_exc（共振 π 脈衝）/ L2 derives p_exc from the master equation
    p = dict(_qd_params("Tomm2021", fitted=False))
    p.pop("excitation.pulse_area")
    eta2 = _qd("L2").efficiency(p)
    assert abs(eta2 - d.value) <= d.bound()


def test_ac_04_3_c1_hom_visibility() -> None:
    """C1：同一量子點 HOM 可見度（L1，擬合等效去相位）/ same-QD HOM visibility."""
    d = LIT["Tomm2021"].data["C1"]
    m = _qd("L1").indistinguishability(_qd_params("Tomm2021", fitted=True))
    assert abs(m - d.value) <= d.bound()
    g_star = _si(LIT["Tomm2021"].fitted["pure_dephasing_rate_0K"], "rate")
    assert (
        0.0 < g_star * _si(LIT["Tomm2021"].from_paper["radiative_lifetime"], "time") < 0.05
    )  # 弱去相位 / weak


def test_ac_04_3_c2_g2() -> None:
    """C2：g2(0)（L1 等效再激發 + 論文的雷射漏光）/ g2 with the effective re-excitation."""
    d = LIT["Tomm2021"].data["C2"]
    g2 = _qd("L1").g2(_qd_params("Tomm2021", fitted=True))
    assert abs(g2 - d.value) <= d.bound()
    # 擬合的 c_re 低於共振 π 脈衝的 L2 值（0.42），與論文較溫和的激發方式一致
    assert float(LIT["Tomm2021"].fitted["reexcitation_coefficient"]) < 0.42


def test_ac_04_3_c4_somaschi_indistinguishability_and_g2() -> None:
    """C4：高不可區分性（M）與 g2 / high indistinguishability and g2."""
    dm, dg = LIT["Somaschi2016"].data["C4_M"], LIT["Somaschi2016"].data["C4_g2"]
    qd = _qd("L1")
    p = _qd_params("Somaschi2016", fitted=True)
    assert abs(qd.indistinguishability(p) - dm.value) <= dm.bound()
    assert abs(qd.g2(p) - dg.value) <= dg.bound()


@pytest.mark.xfail(
    strict=True,
    reason="模型限制：L2 只有共振高斯 π 脈衝，不含失諧＋腔濾波激發 / L2 lacks the detuned cavity-filtered scheme",
)
def test_ac_04_3_c2_g2_l2_resonant_pulse_limitation() -> None:
    d = LIT["Tomm2021"].data["C2"]
    g2 = _qd("L2").g2(_qd_params("Tomm2021", fitted=False))
    assert abs(g2 - d.value) <= d.bound()


@pytest.mark.xfail(
    strict=True, reason="模型限制：L2 不含交叉偏振激發（p_X = 0.23）/ L2 lacks cross-polarised excitation"
)
def test_ac_04_3_c4_g2_l2_resonant_pulse_limitation() -> None:
    dg = LIT["Somaschi2016"].data["C4_g2"]
    g2 = _qd("L2").g2(_qd_params("Somaschi2016", fitted=False))
    assert abs(g2 - dg.value) <= dg.bound()


@pytest.mark.parametrize(("paper", "key"), [("Tomm2021", "C2"), ("Somaschi2016", "C4_g2")])
def test_ac_04_3_l2_g2_known_deviation_is_quantified(paper: str, key: str) -> None:
    """C2 / C4：L2 的 g2 與文獻不符是已知、已量化的模型偏差（§22 誠實呈現，與 xfail 並存）。
    The L2 g2 mismatch is a known, quantified model deviation (§22 honest reporting next to the xfail):
    the recorded prediction is pinned to the model's current output, so a physics change must update
    the record, and the deviation is real and in the explained direction (L2 overestimates g2)."""
    d = LIT[paper].data[key]
    lim = d.limitation
    assert d.verified
    assert lim is not None
    assert dict(lim.applies_to) == {"component_type": "qd_single_photon_source", "fidelity": "L2"}
    assert lim.reason_zh
    assert lim.reason_en
    g2 = _qd("L2").g2(_qd_params(paper, fitted=False))
    print(f"{key}: L2 g2 = {g2:.4f} vs {d.value} (deviation {d.deviation(g2):.1f} × bound)")
    assert g2 == pytest.approx(lim.predicted, abs=5e-5)
    assert d.deviation(g2) > 1.0


def test_ac_04_3_c6_snspd_system_efficiency() -> None:
    """C6：單光子點擊機率 = 系統效率 0.98 @1550 nm（5σ 抽樣）/ single-photon click probability."""
    d = LIT["Reddy2020"].data["C6"]
    resp = SNSPD("d", "L1", {}).derive_dynamics(
        _params(
            system_efficiency=float(LIT["Reddy2020"].from_paper["system_efficiency"]), dark_count_rate=1.0
        ),
        EnvironmentSample(),
        1550e-9,
    )
    p_click = resp.click_probability(1, 10e-9)
    assert abs(p_click - d.value) <= d.bound()
    n = 200_000
    clicks = np.random.default_rng(6).random(n) < p_click
    std = math.sqrt(p_click * (1 - p_click) / n)
    assert abs(clicks.mean() - d.value) <= d.bound(5 * std)


def test_ac_04_3_c7_snspd_jitter_reproduced() -> None:
    """C7：時間抖動 FWHM 2.7 ps 由模型重現（抽樣 FWHM 在文獻 2σ 內）/ jitter FWHM reproduced."""
    d = LIT["Korzh2020"].data["C7"]
    fwhm = _si(LIT["Korzh2020"].from_paper["timing_jitter_fwhm"], "time")
    resp = SNSPD("d", "L1", {}).derive_dynamics(
        _params(system_efficiency=0.9, timing_jitter_fwhm=fwhm), EnvironmentSample(), 400e-9
    )
    assert isinstance(resp, DetectorPOVM)
    samples = resp.sample_jitter(np.random.default_rng(4), 400_000)
    sampled_fwhm = float(np.std(samples)) / FWHM_TO_SIGMA
    assert abs(sampled_fwhm - d.value) <= d.bound()
    assert sampled_fwhm < 3e-12

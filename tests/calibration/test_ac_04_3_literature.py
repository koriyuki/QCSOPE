"""AC-04.3：文獻校準 C1–C4、C6（以及 C7）；資料在 ``data/literature/``（spec §22）。

AC-04.3: literature calibration C1–C4, C6 (and C7), data in ``data/literature/``.

每筆數據的 DOI 已經 Crossref 核對、數值已對照 arXiv 原文（見 YAML 的 ``source``）。模型條件分為
論文報告值（``from_paper``）與等效擬合值（``fitted``）。L2 以論文的激發方式重現 g2：Tomm 2021 為
失諧＋腔濾波脈衝（YAML ``model.l2``，g2 無擬合），Somaschi 2016 為交叉偏振共振激發的 V 系統。
Every datum's DOI was checked with Crossref and its value against the arXiv text. L2 reproduces g2
with the papers' own excitation schemes: the detuned cavity-filtered pulse of Tomm 2021 (YAML
``model.l2``, no fit for g2) and the cross-polarized V system of Somaschi 2016.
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


_L2_DIMS = {
    "radiative_lifetime": "time",
    "orthogonal_polarization_lifetime": "time",
    "excitation.pulse_fwhm": "time",
    "excitation.pulse_area": "angle",
    "dipole_angle": "angle",
    "temperature": "temperature",
    "eid_coefficient": "s/K",
    "pure_dephasing_rate_0K": "rate",
}


def _l2_case(paper: str) -> tuple[QuantumDotSource, dict[str, ResolvedParam]]:
    """論文的 L2 重現條件（激發方案 + 參數）/ the paper's L2 conditions (scheme and parameters)."""
    l2 = LIT[paper].l2
    raw = {**dict(l2["from_paper"]), **dict(l2.get("fitted") or {})}
    kw = {k: _si(v, _L2_DIMS.get(k, "frequency")) for k, v in raw.items()}
    params = {k: ResolvedParam(k, float(v), None, "design", "lit") for k, v in kw.items()}  # type: ignore[arg-type]
    qd = QuantumDotSource("qd", "L2", {"phonon.model": "none", "excitation.scheme": str(l2["scheme"])})
    return qd, params


def test_ac_04_3_c2_g2_l2_cavity_filtered_detuned() -> None:
    """C2：失諧腔濾波激發的 L2 主方程式，只用論文參數、無擬合，於第一個 Rabi 峰預測 g2；C1 需要殘餘去相位。
    C2: the L2 detuned cavity-filtered master equation, paper parameters only and no fit, predicts g2 at the
    first Rabi peak; C1 needs a residual dephasing.

    論文的 V = 0.975 已修正 g2（Suppl. IV，式 (2)：V = (1 + 2 g2) V_raw），是一般光子的重疊 M。主方程式的
    M_tot = 0.970 含額外光子的損失 (1 − p_b)²，兩者不可直接比較；只用論文參數得 M = 0.989（論文未給電荷雜訊的
    去相位），所以是上界，加上擬合的殘餘去相位後 M = 0.975。
    The paper's V = 0.975 is corrected for g2 (Suppl. IV, Eq. (2)): it is the overlap M of regular photons.
    The master equation's M_tot = 0.970 still holds the loss (1 − p_b)² by extra photons and must not be
    compared with it. The paper's parameters alone give M = 0.989, an upper bound (the paper gives no value
    for the charge-noise dephasing); the fitted residual dephasing brings it to 0.975.
    """
    d, d_m = LIT["Tomm2021"].data["C2"], LIT["Tomm2021"].data["C1"]
    qd, fitted = _l2_case("Tomm2021")
    p = dict(fitted)
    g_star = p.pop("pure_dephasing_rate_0K").value_si
    assert isinstance(g_star, float)
    props, full = qd.properties(p), qd.properties(fitted)
    print(f"C2 L2: g2 = {props.g2:.4f} (QD {qd.intrinsic_g2(p):.4f}), M = {props.indistinguishability:.4f}")
    assert abs(props.g2 - d.value) <= d.bound()
    assert d_m.value < props.indistinguishability < 1.0
    # 殘餘去相位小於 L1 擬合值（L1 沒有激發誘導去相位）/ less than the L1 fit, which has no excitation-induced
    # dephasing
    assert 0.0 < g_star < _si(LIT["Tomm2021"].fitted["pure_dephasing_rate_0K"], "rate")
    assert abs(full.indistinguishability - d_m.value) <= d_m.bound()
    assert full.g2 == pytest.approx(props.g2, abs=1e-4)
    # 工作點在第一個 Rabi 峰：面積稍大或稍小時發射都較少 / the working point is the first Rabi maximum
    assert props.excitation_probability > 0.85
    for f in (0.8, 1.25):
        env = EnvironmentSample.of({"qd.pump_power_factor": f})
        assert qd.properties(p, env).excitation_probability < props.excitation_probability


def test_ac_04_3_c4_l2_cross_polarized_resonant() -> None:
    """C4：交叉偏振 V 系統（精細結構分裂 15 µeV）預測 g2 與 M；H 偏振壽命擬合 p_X = 0.23。
    C4: the cross-polarized V system predicts g2 and M; the H lifetime is fitted to p_X = 0.23."""
    dg, dm = LIT["Somaschi2016"].data["C4_g2"], LIT["Somaschi2016"].data["C4_M"]
    qd, p = _l2_case("Somaschi2016")
    props = qd.properties(p)
    print(
        f"C4 L2: g2 = {props.g2:.5f}, M = {props.indistinguishability:.4f}, p_X = {props.excitation_probability:.4f}"
    )
    assert props.excitation_probability == pytest.approx(0.23, abs=1e-3)
    assert abs(props.g2 - dg.value) <= dg.bound()
    assert abs(props.indistinguishability - dm.value) <= dm.bound()


@pytest.mark.parametrize("paper", ["Tomm2021", "Somaschi2016"])
def test_ac_04_3_l2_scheme_is_what_lowers_g2(paper: str) -> None:
    """同一個量子點改用共振 π 脈衝（二能階）時 g2 超出文獻容差：低 g2 來自激發方案，不是參數。
    The same dot under a resonant π pulse (two-level) misses the literature g2: the low g2 comes from
    the excitation scheme, not from the parameters."""
    key = "C2" if paper == "Tomm2021" else "C4_g2"
    d = LIT[paper].data[key]
    qd, p = _l2_case(paper)
    p.pop("excitation.pulse_area", None)
    resonant = QuantumDotSource("qd", "L2", {"phonon.model": "none"}).g2(p)
    assert d.limitation is None
    assert d.deviation(resonant) > 1.0
    assert qd.g2(p) < resonant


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

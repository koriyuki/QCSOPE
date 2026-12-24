"""PLUG-02、04、06、12、13：校正不把量不到的參數當成已量到，並遵守設計的範圍。

PLUG-02, 04, 06, 12, 13: calibration does not report parameters it cannot determine as measured, and
keeps to the ranges of the design.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.backends.mocklab import MockLab, reveal
from qcsope.calibration import CalibrationError, CountFit, FitError, fit_counts, run_calibration
from qcsope.calibration import routines as cr
from qcsope.calibration.calset import overlay_from_entries
from qcsope.calibration.literature import load_literature
from qcsope.calibration.session import LabSession
from qcsope.hardware import load_device
from qcsope.rng import make_generator

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "devices/photonic/p1_calibration_bench.qhdl.yaml"


def _bench(seed: int, overrides: dict[str, Any] | None = None) -> tuple[MockLab, Any]:
    dev = load_device(BENCH, preset="literature_2026", overrides=overrides)
    return MockLab(dev, seed=seed, drift=False), dev.realize(0).known()


def _true_angles(lab: MockLab, mzi: str, source: str) -> tuple[float, float]:
    s = LabSession(lab.drivers, reveal(lab).realized)
    nb = s.builder({}, source)
    a, b = nb.model(mzi).coupler_thetas(nb.params(mzi), nb.env, s.wavelength(source))
    return float(a), float(b)


# --------------------------------------------------------------------------------------- PLUG-02
@pytest.mark.parametrize("seed", [4, 5])
def test_bug_plug_02_angles_above_45_degrees_are_within_their_uncertainty(seed: int) -> None:
    """真值 θ > 45°（0.836、0.848 rad）而設計正好在 45°：以前寫出 π/2 − θ ± 0.001，差約 100σ。
    The truth is above 45° and the design sits on 45°: π/2 − θ ± 0.001 used to be written, ~100σ off."""
    lab, model = _bench(seed)
    cal = run_calibration(lab.drivers, model, ["mzi_fringe"])
    largest = 0.0
    for res in cal.results:
        truth = _true_angles(lab, res.target, "qd_a" if res.target == "mzi_a" else "qd_b")
        largest = max(largest, *truth)
        for value, name in zip(truth, ("a", "b"), strict=True):
            p = res.params[f"coupling_angle_{name}"]
            assert abs(p.value - value) < 3.0 * p.sigma, (res.target, name, p, value)
            assert res.entries[f"{res.target}.coupler_{name}.coupling_angle"] == p
        # 每一組解都給出擬合到的 X、Y / every listed solution reproduces the fitted X and Y
        solutions = np.asarray(res.data["coupling_angle_solutions"])
        assert solutions.shape == (4, 2)
        for a, b in solutions:
            assert math.cos(2 * a) * math.cos(2 * b) == pytest.approx(res.params["X"].value, abs=5e-3)
            assert math.sin(2 * a) * math.sin(2 * b) == pytest.approx(res.params["Y"].value, abs=5e-3)
    assert largest > math.pi / 4 + 0.04


def test_bug_plug_02_a_branch_known_from_another_measurement_is_kept() -> None:
    """模型已知道分支時（另外量到的耦合角），沿用該分支，σ 只剩統計誤差。
    With the branch known from another measurement, it is kept and only the statistical σ remains."""
    lab, model = _bench(4)
    truth = _true_angles(lab, "mzi_a", "qd_a")
    known = {
        f"mzi_a.coupler_{c}.coupling_angle": cr.Parameter(v + 0.004, 0.005, "rad")
        for c, v in zip(("a", "b"), truth, strict=True)
    }
    prior = model.with_calibration(
        overlay_from_entries(model, known, (), "metrology"), model.device.reference_time
    )
    (res,) = run_calibration(lab.drivers, prior, ["mzi_fringe"], targets=["mzi_a"]).results
    for c, v in zip(("a", "b"), truth, strict=True):
        p = res.params[f"coupling_angle_{c}"]
        assert p.value > math.pi / 4
        assert p.sigma < 0.01
        assert abs(p.value - v) < 3.0 * p.sigma


def test_bug_plug_02_choice_of_the_solution() -> None:
    h = math.pi / 2
    solutions = ((0.62, 0.60), (0.60, 0.62), (h - 0.60, h - 0.62), (h - 0.62, h - 0.60))
    stat = (0.001, 0.001)
    # 設計 θ = 0.95、製程 ±0.02：低分支被排除，但 a、b 的次序仍不確定 / the low branch is excluded,
    # the order of a and b is not
    a, b = cr._resolve_couplers(solutions, stat, ((0.95, 0.95), (0.02, 0.02)))
    assert {round(a.value, 6), round(b.value, 6)} == {round(h - 0.60, 6), round(h - 0.62, 6)}
    assert a.sigma == pytest.approx(math.hypot(0.001, 0.02))
    # 兩個耦合器的設計不同時次序也確定 / with two different designs the order is known too
    a, b = cr._resolve_couplers(solutions, stat, ((0.62, 0.60), (0.002, 0.002)))
    assert (a.value, b.value) == (0.62, 0.60)
    assert (a.sigma, b.sigma) == pytest.approx(stat)
    # 模型比它宣稱的不準（最近的解差 0.1）：不能用它排除任何解 / a model that is 0.1 off excludes nothing
    a, _ = cr._resolve_couplers(solutions, stat, ((0.72, 0.72), (0.0, 0.0)))
    assert a.sigma == pytest.approx(h - 0.60 - 0.62, abs=0.03)


# --------------------------------------------------------------------------------------- PLUG-04
def test_bug_plug_04_unidentifiable_fits_are_errors() -> None:
    """只看得到 a·b 的模型：以前回傳 σ = 0 或任意大的 σ / a model that only shows a·b used to return σ = 0
    or an arbitrary σ."""
    n = np.full(9, 10_000.0)
    x = np.linspace(0.0, 1.0, 9)
    k = make_generator(5).binomial(10_000, 0.3 + 0.1 * x).astype(float)
    with pytest.raises(FitError) as ei:
        fit_counts(["a", "b", "c"], lambda t: t[0] * t[1] + t[2] * x, k, n, [0.5, 0.5, 0.1])
    assert ei.value.code == "CAL-E001"
    assert "a, b" in ei.value.message_en
    assert "c" not in ei.value.message_en.split("determine")[1].split("(")[0]
    # 參數對資料毫無影響 / a parameter without any effect
    with pytest.raises(FitError, match="CAL-E001"):
        fit_counts(["p", "idle"], lambda t: np.full(9, t[0]), k, n, [0.3, 1.0])
    # 靈敏度差 10⁴ 倍但可辨識的參數不受影響 / identifiable parameters with sensitivities 10⁴ apart still fit
    fit = fit_counts(["p", "slope"], lambda t: t[0] + t[1] * 1e4 * x, k, n, [0.3, 1e-5])
    assert fit["p"] == pytest.approx(0.3, abs=5 * fit.sigma("p"))
    assert fit["slope"] == pytest.approx(1e-5, abs=5 * fit.sigma("slope"))
    assert 0.0 < fit.sigma("slope") < 2e-6


def test_bug_plug_04_three_points_do_not_determine_a_fringe() -> None:
    lab, model = _bench(4)
    with pytest.raises(FitError, match="CAL-E001"):
        run_calibration(lab.drivers, model, ["mzi_fringe"], points=3)


@pytest.mark.parametrize("seed", [5, 10])
def test_bug_plug_04_no_position_without_a_hom_dip(seed: int) -> None:
    """兩個量子點頻率不同時沒有 dip：以前寫出離真值 19–24σ 的路徑長度。
    Without frequency alignment there is no dip; a path length 19–24σ off used to be written."""
    lab, model = _bench(seed)
    with pytest.raises(CalibrationError) as ei:
        run_calibration(lab.drivers, model, ["hom_dip"], shots=5000)
    assert ei.value.code == "CAL-E001"
    assert "no HOM dip" in ei.value.message_en


def test_bug_plug_04_dip_must_lie_inside_the_scan() -> None:
    x = np.linspace(-3.0, 3.0, 13)

    def fit(vis: float, sigma: float, u0: float) -> CountFit:
        cov = np.diag([sigma**2, 0.01])
        return CountFit(("visibility", "u0"), np.array([vis, u0]), cov, 1.0, 1)

    cr._require_dip(fit(0.5, 0.01, 1.0), "u0", x, "dc")
    for bad in (fit(0.5, 0.01, 3.0), fit(0.5, 0.01, -2.9), fit(0.06, 0.02, 0.0)):
        with pytest.raises(CalibrationError, match="CAL-E001"):
            cr._require_dip(bad, "u0", x, "dc")


# --------------------------------------------------------------------------------------- PLUG-06
def test_bug_plug_06_negative_stark_coefficient() -> None:
    """負的 Stark 係數：以前擬合的上下界顛倒而當掉 / the bounds of the fit used to be reversed."""
    minus = {"value": -20, "unit": "GHz/V"}
    lab, model = _bench(4, {"qd_h1.stark_tuning_coefficient": minus, "qd_h2.stark_tuning_coefficient": minus})
    truth = reveal(lab).realized
    (res,) = run_calibration(lab.drivers, model, ["source_tuning"]).results
    k_true = truth.resolve(f"{res.target}.stark_tuning_coefficient").value_si
    k = res.params["stark_tuning_coefficient"]
    assert k.value < 0.0
    assert k_true < 0.0
    assert abs(k.value - k_true) < 3.0 * k.sigma
    v, off = res.params["tuning_voltage"], res.params["center_frequency_offset"]
    assert off.value == pytest.approx(-k.value * v.value, rel=1e-9)
    # 校正後的模型在同一電壓對齊兩個量子點 / the calibrated model aligns the dots at the same voltage
    cal = model.with_calibration(
        overlay_from_entries(model, res.entries, (), "source_tuning"), model.device.reference_time
    )
    s = LabSession(lab.drivers, cal)
    (volt,) = cr._aligned_voltage(s, cr._hom_paths(cal)[0]).values()
    s_true = LabSession(lab.drivers, truth)
    (volt_true,) = cr._aligned_voltage(s_true, cr._hom_paths(truth)[0]).values()
    assert abs(volt_true - v.value) < 3.0 * v.sigma
    assert math.isfinite(volt)


def test_bug_plug_06_a_dot_without_stark_tuning_is_not_tunable() -> None:
    zero = {"value": 0, "unit": "GHz/V"}
    _, model = _bench(4, {"qd_h1.stark_tuning_coefficient": zero, "qd_h2.stark_tuning_coefficient": zero})
    assert [p.tunable for p in cr._hom_paths(model)] == [None]


# --------------------------------------------------------------------------------------- PLUG-12
def test_bug_plug_12_crosstalk_scan_stays_in_the_declared_range(monkeypatch: pytest.MonkeyPatch) -> None:
    """宣告上限 20 mW：以前加熱到 23.6 mW / a declared limit of 20 mW used to be driven to 23.6 mW."""
    import qcsope.calibration.session as session

    limit = {"min": 0, "max": 20, "unit": "mW"}
    lab, model = _bench(4, {f"mzi_{m}.control.internal_phase.range": limit for m in "ab"})
    written: dict[str, float] = {}
    real = session.apply_control

    def spy(drivers: Any, path: str, value: float) -> Any:
        written[path] = max(written.get(path, 0.0), value)
        return real(drivers, path, value)

    monkeypatch.setattr(session, "apply_control", spy)
    cal = run_calibration(lab.drivers, model, ["thermal_crosstalk"], points=9, shots=2000)
    assert len(cal.results) == 2
    for m in "ab":
        assert written[f"mzi_{m}.internal_phase.power"] == pytest.approx(0.020)


# --------------------------------------------------------------------------------------- PLUG-13
def test_bug_plug_13_deviation_of_order_of_magnitude_data() -> None:
    lit = load_literature()
    order = [
        d
        for paper in lit.values()
        for d in paper.data.values()
        if isinstance(d.tolerance, str) and d.uncertainty is None
    ]
    assert {d.key for d in order} >= {"C16", "helios_latency_per_round", "C17_delay_fibre"}
    for d in order:
        assert d.deviation(d.value) == 0.0
        assert d.deviation(10.0 * d.value) == pytest.approx(1.0)
        assert d.deviation(d.value / 100.0) == pytest.approx(-2.0)
        with pytest.raises(ValueError, match=d.key):
            d.deviation(0.0)
    c17 = lit["Prevedel2007"].data["C17"]  # 有不確定度時不變 / unchanged with an uncertainty
    assert c17.deviation(c17.value + 6e-9) == pytest.approx(1.0)
    with pytest.raises(ValueError, match="usable tolerance"):
        dataclasses.replace(order[0], tolerance=None).deviation(1.0)

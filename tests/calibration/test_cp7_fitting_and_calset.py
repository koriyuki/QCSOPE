"""CP7 單元測試：計數擬合、CalibrationSet / overlay / YAML、驅動映射與模擬實驗室。

CP7 unit tests: count fitting, CalibrationSet / overlays / YAML, driver mapping and the simulated lab.
"""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path

import numpy as np
import pytest

from qcsope.backends import MockLab, SimulatedLab
from qcsope.backends.drivers import DriverSet, apply_control, apply_pir
from qcsope.calibration import (
    CalibrationError,
    CalibrationSet,
    Parameter,
    RoutineResult,
    fit_counts,
    multinomial_fit,
    run_calibration,
)
from qcsope.calibration.session import LabSession
from qcsope.compiler.pir import Instruction
from qcsope.errors import BackendError
from qcsope.hardware import load_device
from qcsope.hardware.diagnostics import QHDLValidationError
from qcsope.hardware.overlays import load_overlay
from qcsope.hardware.thermal import CrosstalkLink
from qcsope.rng import make_generator

P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"


# ---------------------------------------------------------------------------------- fitting
def test_fit_counts_recovers_binomial_model_and_pulls_are_unit() -> None:
    """多次重複：拉值 (θ̂ − θ)/σ 的平均 ≈ 0、標準差 ≈ 1 / repeated fits have unit pulls."""
    x = np.linspace(0.0, 2 * math.pi, 25)
    truth = np.array([0.4, 0.3, 0.7])

    def prob(th: np.ndarray) -> np.ndarray:
        return th[0] * (1 + th[1] * np.cos(x + th[2]))

    n = np.full(x.size, 5_000.0)
    rng = make_generator(11)
    pulls = []
    for _ in range(40):
        k = rng.binomial(n.astype(int), prob(truth)).astype(float)
        fit = fit_counts(["a", "v", "phi"], prob, k, n, [0.5, 0.5, 0.0], ([0, 0, -4], [1, 1, 4]))
        pulls.append([(fit[nm] - t) / fit.sigma(nm) for nm, t in zip(fit.names, truth, strict=True)])
        assert fit.dof == x.size - 3
    p = np.array(pulls)
    assert np.all(np.abs(p.mean(axis=0)) < 0.5)
    assert np.all((p.std(axis=0) > 0.6) & (p.std(axis=0) < 1.4))


def test_fits_reach_the_minimum_to_rounding_error() -> None:
    """單一機率的最小 χ² 是二次方程式的根；擬合須與它相同到捨入誤差 / the minimum χ² of one common probability is
    the root of a quadratic equation, which the fit must match to rounding error.

    S(p) = Σ (k_i − n p)² / (n p (1 − p))，S'(p) = 0 ⇒ (m n² − 2 n Σk) p² + 2 Σk² p − Σk² = 0
    """
    k, n = make_generator(7).binomial(20_000, 0.3, 30).astype(float), 20_000.0
    squares, lead = float(k @ k), k.size * n * n - 2 * n * float(k.sum())
    exact = squares / (squares + math.sqrt(squares * (squares + lead)))
    for start in (0.05, 0.9):
        fit = fit_counts(["p"], lambda th: np.full(k.size, th[0]), k, np.full(k.size, n), [start], ([0], [1]))
        assert fit["p"] == pytest.approx(exact, rel=1e-14)


def test_fits_do_not_depend_on_the_start_and_keep_a_bound() -> None:
    """不同初值得到同一個解；碰到界限的參數正好在界上，其餘參數等於固定它時的解 / every start gives the same
    solution; a parameter at its bound is exactly there and the others equal the fit with it fixed."""
    x = np.linspace(0.0, 2 * math.pi, 25)

    def prob(th: np.ndarray) -> np.ndarray:
        return th[0] * (1 + th[1] * np.cos(x + th[2])) / 2

    n = np.full(x.size, 20_000.0)
    k = make_generator(3).binomial(20_000, prob(np.array([0.8, 0.9, 0.7]))).astype(float)
    names, box = ["a", "v", "phi"], ([0.0, 0.0, -4.0], [1.0, 1.0, 4.0])
    fits = [fit_counts(names, prob, k, n, x0, box) for x0 in ([0.5, 0.5, 0.0], [0.9, 0.99, 1.5])]
    spread = np.abs(fits[0].values - fits[1].values) / [fits[0].sigma(nm) for nm in names]
    assert np.max(spread) < 1e-10

    top = 0.85  # 低於最佳值 / below the best value
    held = fit_counts(names, prob, k, n, [0.5, 0.5, 0.0], ([0.0, 0.0, -4.0], [1.0, top, 4.0]))
    fixed = fit_counts(["a", "phi"], lambda th: prob(np.array([th[0], top, th[1]])), k, n, [0.5, 0.0])
    assert held["v"] == top
    for nm in ("a", "phi"):
        assert held[nm] == pytest.approx(fixed[nm], abs=1e-10 * fixed.sigma(nm))


def test_multinomial_fit_and_overdispersion_scaling() -> None:
    """多項分布擬合；χ²/ν > 1 時協方差放大 / covariance is scaled when χ²/ν > 1."""
    rng = make_generator(5)
    q = np.linspace(0.05, 0.6, 12)

    def cells(th: np.ndarray) -> np.ndarray:
        p1 = th[0] * q
        return np.stack([1 - p1, p1], axis=1).ravel() / q.size

    n_each = 20_000
    k = np.stack([rng.multinomial(n_each, [1 - 0.8 * qi, 0.8 * qi]) for qi in q]).ravel().astype(float)
    fit = multinomial_fit(["eta"], cells, k, float(n_each * q.size), [0.5], ([0.0], [1.0]), groups=q.size)
    assert abs(fit["eta"] - 0.8) < 4 * fit.sigma("eta")
    # 加入點間額外散佈 → χ²/ν > 1，σ 隨之放大 / extra scatter inflates χ²/ν and σ
    k2 = k.reshape(-1, 2).copy()
    jitter = (rng.normal(0, 0.03, q.size) * k2[:, 1]).round()
    k2[:, 1] += jitter
    k2[:, 0] -= jitter
    fit2 = multinomial_fit(
        ["eta"], cells, k2.ravel(), float(n_each * q.size), [0.5], ([0.0], [1.0]), groups=q.size
    )
    assert fit2.chi2_red > 2.0
    assert fit2.sigma("eta") > 1.3 * fit.sigma("eta")
    v, s = fit.propagate(lambda th: 2.0 * th[0])
    assert v == pytest.approx(2 * fit["eta"])
    assert s == pytest.approx(2 * fit.sigma("eta"), rel=1e-4)


# ---------------------------------------------------------------------------------- CalibrationSet
def _result(routine: str, path: str, value: float) -> RoutineResult:
    p = Parameter(value, 0.01, "rad")
    return RoutineResult(routine, "x", {"v": p}, {path: p}, (), 1.0, 100)


def test_calibration_set_merging_overlay_and_yaml_round_trip(tmp_path: Path) -> None:
    dev = load_device(P1, preset="literature_2026")
    model = dev.realize(0).known()
    cal = CalibrationSet(
        (
            _result("mzi_fringe", "mzi_q0.internal_phase.offset", 0.1),
            _result("mzi_fringe", "mzi_q0.internal_phase.offset", 0.2),  # 後者覆蓋 / later wins
            RoutineResult(
                "thermal_crosstalk",
                "h->t",
                {},
                {},
                (CrosstalkLink("mzi_q0.internal_phase", "mzi_q0.external_phase", 50.0, 2.0, "calibration"),),
                1.0,
                10,
            ),
        )
    )
    assert cal.entries()["mzi_q0.internal_phase.offset"].value == 0.2
    assert cal.shots == 210
    with pytest.raises(KeyError):
        cal.result("eo_vpi")
    ov = cal.to_overlay(model)
    e = ov.entries["mzi_q0.internal_phase.offset"]
    assert e["routine"] == "mzi_fringe"
    assert e["uncertainty"] == 0.01
    assert "calibrated_at" in e
    rd = model.with_calibration(ov, dev.reference_time)
    r = rd.resolve("mzi_q0.internal_phase.offset")
    assert r.source_layer == "calibration"
    assert r.value_si == pytest.approx(0.2)
    assert rd.crosstalk_links()[0].r_th == 50.0
    # YAML 可再載入為 overlay，且帶有 design_hash / the YAML loads back as an overlay
    out = cal.to_yaml(model, tmp_path / "p1.cal.yaml")
    back = load_overlay(out)
    assert back.layer == "calibration"
    assert back.design_hash == dev.design_hash()
    rd2 = model.with_calibration(back, dev.reference_time)
    assert rd2.resolve("mzi_q0.internal_phase.offset").value_si == pytest.approx(0.2)
    assert rd2.crosstalk_links()[0].r_th == 50.0
    # 指定實體的校正不可套到其他實體（QHDL-E014）/ an instance-bound calibration refuses other instances
    pinned = load_overlay(cal.to_yaml(model, tmp_path / "chip7.cal.yaml", instance_id="chip-7"))
    assert pinned.applies_to_instance == "chip-7"
    with pytest.raises(QHDLValidationError) as ei:
        model.with_calibration(pinned, dev.reference_time)
    assert "QHDL-E014" in str(ei.value)


def test_run_calibration_unknown_and_skipped_routines() -> None:
    dev = load_device(P1, preset="literature_2026")
    lab = MockLab(dev, seed=1)
    with pytest.raises(CalibrationError) as ei:
        run_calibration(lab.drivers, dev.realize(0).known(), ["no_such_routine"])
    assert ei.value.code == "CAL-E002"
    cal = run_calibration(lab.drivers, dev.realize(0).known(), ["hom_dip", "waveplate_offset"])
    assert cal.results == ()
    assert cal.skipped == ("hom_dip", "waveplate_offset")


# ---------------------------------------------------------------------------------- drivers & lab
def test_apply_control_mapping_and_errors() -> None:
    dev = load_device(P1, preset="literature_2026")
    lab = SimulatedLab(dev.realize(0), seed=0)
    apply_control(lab.drivers, "mzi_q0.internal_phase.power", 0.004)
    assert lab.drivers.heater is not None
    assert lab.drivers.heater.get_power("mzi_q0.internal_phase") == pytest.approx(0.004)
    with pytest.raises(BackendError) as ei:
        apply_control(lab.drivers, "mzi_q0.coupler_a.gap", 1.0)
    assert ei.value.code == "BACK-E004"
    bare = DriverSet(lab.drivers.timing, lab.drivers.detectors)
    with pytest.raises(BackendError):
        apply_control(bare, "mzi_q0.internal_phase.power", 0.0)


def test_apply_pir_rejects_unsupported_instructions() -> None:
    dev = load_device(P1, preset="literature_2026")
    lab = SimulatedLab(dev.realize(0), seed=0)
    s = LabSession(lab.drivers, dev.realize(0).known())
    pir = s.pir(["qd0"], ["det_r0", "det_r1"], {})
    bad = dataclasses.replace(pir, instructions=(*pir.instructions, Instruction(0, 0.0, "teleport", "qd0")))
    with pytest.raises(BackendError) as ei:
        apply_pir(lab.drivers, bad)
    assert ei.value.code == "BACK-E004"


def test_simulated_lab_dark_counts_and_clock() -> None:
    """光源關閉時的計數 ≈ 暗計數率 × 時間；實驗室時鐘隨等待前進 / dark counts and the lab clock."""
    dev = load_device(P1, preset="literature_2026")
    rd = dev.realize(0)
    lab = SimulatedLab(rd, seed=4)
    s = LabSession(lab.drivers, rd.known())
    t0 = lab.clock_s
    counts = s.dark_counts(["det_r0", "det_r1"], 2.0)
    assert lab.clock_s == pytest.approx(t0 + 2.0)
    for d in ("det_r0", "det_r1"):
        rate = rd.resolve(f"{d}.dark_count_rate").value_si
        assert abs(counts[d] - 2.0 * rate) < 5 * math.sqrt(2.0 * rate) + 1


def test_lab_session_restores_controls() -> None:
    dev = load_device(P1, preset="literature_2026")
    lab = SimulatedLab(dev.realize(0), seed=0)
    s = LabSession(lab.drivers, dev.realize(0).known())
    s.measure(["qd0"], ["det_r0", "det_r1"], {"mzi_q0.internal_phase.power": 0.01}, 10)
    assert lab.drivers.heater is not None
    assert lab.drivers.heater.get_power("mzi_q0.internal_phase") == pytest.approx(0.01)
    s.restore()
    assert lab.drivers.heater.get_power("mzi_q0.internal_phase") == pytest.approx(0.0)

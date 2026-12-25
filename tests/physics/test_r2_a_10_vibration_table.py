"""R2 A-10：``psd_model: table`` 的振動（spec §6.1）/ vibration with a tabulated PSD.

原本 ``table`` 通過驗證但無處可給表，執行時才失敗。/ ``table`` used to validate although no table could be
given, and the run failed.
"""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope import QuantumCircuit
from qcsope.backends import VirtualBackend
from qcsope.compiler.modules import ModuleInstruments
from qcsope.experiment.core.experiment import _environment_default
from qcsope.hardware import Device, device_from_mapping
from qcsope.hardware.diagnostics import QHDLValidationError
from qcsope.hardware.environment import psd_integral
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import TabulatedPSDProcess

DEVICE = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_calibration_bench.qhdl.yaml"
BASE = safe_load(DEVICE.read_text(encoding="utf-8"))


def _q(value: float, unit: str) -> dict[str, Any]:
    return {"value": value, "unit": unit}


def _table(*points: tuple[float, float]) -> list[dict[str, Any]]:
    return [{"frequency": _q(f, "Hz"), "psd": _q(s, "nm^2/Hz")} for f, s in points]


#: 1/f、共振峰、1/f² 三段 / a 1/f part, a resonance and a 1/f² tail
POINTS = ((1.0, 1e-2), (40.0, 2.5e-4), (50.0, 4e-2), (60.0, 2.5e-4), (1000.0, 9e-7))


def _device(**vibration: Any) -> Device:
    doc = copy.deepcopy(BASE)
    doc["presets"] = {}
    doc["environment"]["vibration"] = vibration
    return device_from_mapping(doc)


def _process(**vibration: Any) -> TabulatedPSDProcess:
    model = EnvironmentModel.from_device(_device(**vibration).realize(seed=0))
    (p,) = [p for p in model.processes if p.name == "vibration_displacement"]
    assert isinstance(p, TabulatedPSDProcess)
    assert model.std("vibration_displacement") == p.rms
    return p


def _integral(points: tuple[tuple[float, float], ...], weight: Any = lambda f: 1.0) -> float:
    """雙對數內插 PSD 的數值積分（獨立於程式的封閉形式）/ numerical integral of the log–log interpolated PSD."""
    f = np.geomspace(points[0][0], points[-1][0], 400_001)
    lf, ls = np.log(np.array(points)).T
    return float(np.trapezoid(np.exp(np.interp(np.log(f), lf, ls)) * weight(f), f))


def test_r2_a_10_rms_is_the_integral_of_the_table() -> None:
    p = _process(psd_model="table", psd_table=_table(*POINTS))
    assert p.rms == pytest.approx(1e-9 * math.sqrt(_integral(POINTS)), rel=1e-6)
    flat, one_over_f = psd_integral([(2.0, 3.0), (5.0, 3.0)]), psd_integral([(1.0, 1.0), (100.0, 0.01)])
    assert flat[0] == pytest.approx(9.0)
    assert one_over_f[0] == pytest.approx(math.log(100.0))
    np.testing.assert_allclose(p.psd(np.array([0.5, 1.0, 50.0, 2e3])), [0.0, 1e-20, 4e-20, 0.0], rtol=1e-9)


def test_r2_a_10_amplitude_rescales_the_table() -> None:
    p = _process(psd_model="table", psd_table=_table(*POINTS), amplitude_rms=_q(5, "nm"))
    assert p.rms == pytest.approx(5e-9, rel=1e-12)
    ratio = p.points[2][1] / p.points[0][1]
    assert ratio == pytest.approx(4.0, rel=1e-12)  # 形狀不變 / same shape


def test_r2_a_10_autocorrelation_follows_the_table() -> None:
    """C(Δt) = ∫ S(f) cos(2π f Δt) df，路徑與逐步推進都一樣 / for whole paths and for stepping."""
    p = _process(psd_model="table", psd_table=_table(*POINTS))
    dt = np.array([0.0, 2e-3, 0.01, 0.02, 0.1])
    rng = np.random.default_rng(7)
    n = 6_000
    paths = np.stack([p.sample_path(dt, rng) for _ in range(n)])
    stepped = np.empty((1_500, 2))
    for k in range(len(stepped)):
        state = p.initial(rng)
        for _ in range(4):
            state = p.advance(state, 2.5e-3, rng)
        stepped[k] = p.value(state), p.value(p.advance(state, 0.02, rng))
    var = 1e-18 * _integral(POINTS)
    for j, lag in enumerate(dt):
        expected = 1e-18 * _integral(POINTS, lambda f, lag=lag: np.cos(2.0 * math.pi * f * lag))
        got = float(np.mean(paths[:, 0] * paths[:, j]))
        assert got == pytest.approx(expected, abs=5.0 * math.sqrt(2.0 / n) * var)
    expected = 1e-18 * _integral(POINTS, lambda f: np.cos(2.0 * math.pi * f * 0.02))
    assert expected > 0.4 * var  # 50 Hz 的峰在 20 ms 重現 / the 50 Hz peak recurs after 20 ms
    got = float(np.mean(stepped[:, 0] * stepped[:, 1]))
    assert got == pytest.approx(expected, abs=5.0 * math.sqrt(2.0 / len(stepped)) * var)


@pytest.mark.parametrize(
    ("vibration", "code", "where"),
    [
        ({"psd_model": "table"}, "QHDL-E011", "psd_table"),
        ({"psd_model": "table", "psd_table": _table((1.0, 1.0))}, "QHDL-E011", "psd_table"),
        ({"psd_model": "table", "psd_table": [[1, 2], [3, 4]]}, "QHDL-E011", "psd_table[0]"),
        ({"psd_model": "table", "psd_table": _table((2.0, 1.0), (1.0, 1.0))}, "QHDL-E006", "[1].frequency"),
        ({"psd_model": "table", "psd_table": _table((1.0, 1.0), (2.0, 0.0))}, "QHDL-E006", "[1].psd"),
        ({"psd_model": "table", "psd_table": _table((0.0, 1.0), (2.0, 1.0))}, "QHDL-E006", "[0].frequency"),
        (
            {
                "psd_model": "table",
                "psd_table": [
                    {"frequency": _q(1, "Hz"), "psd": _q(1, "nm")},
                    {"frequency": _q(2, "Hz"), "psd": _q(1, "nm^2/Hz")},
                ],
            },
            "QHDL-E010",
            "[0].psd",
        ),
        (
            {"psd_model": "table", "psd_table": _table((1.0, 1.0), (2.0, 1.0)), "band": {"min": _q(1, "Hz")}},
            "QHDL-E011",
            "band",
        ),
        ({"psd_model": "white", "psd_table": _table((1.0, 1.0), (2.0, 1.0))}, "QHDL-E011", "psd_table"),
    ],
)
def test_r2_a_10_bad_tables_are_load_errors(vibration: dict[str, Any], code: str, where: str) -> None:
    with pytest.raises(QHDLValidationError) as err:
        _device(**vibration)
    errors = [d for d in err.value.diagnostics if d.severity == "error"]
    assert code in [d.code for d in errors]
    assert any(where in str(d.location) for d in errors if d.code == code)


def test_r2_a_10_injection_starts_from_the_table() -> None:
    """注入的「目前值」是表的 rms / an injection's current value is the table's rms."""
    rd = _device(psd_model="table", psd_table=_table(*POINTS)).realize(seed=0)
    rms = 1e-9 * math.sqrt(_integral(POINTS))
    assert _environment_default(rd, "vibration_amplitude") == pytest.approx(rms, rel=1e-6)


def test_r2_a_10_compiler_grid_spans_the_table() -> None:
    """編譯器的環境格點為 ±4 rms / the compiler's environment grid spans ±4 rms."""
    path = DEVICE.with_name("p2_fbqc_small.qhdl.yaml")
    doc = safe_load(path.read_text(encoding="utf-8"))
    doc["environment"]["vibration"] = {"psd_model": "table", "psd_table": _table(*POINTS)}
    rd = device_from_mapping(doc, preset="literature_2026", base_dir=path.parent).realize(seed=0)
    fibre = next(c for c, x in rd.device.components.items() if x.type == "fiber_delay_line")
    axis = ModuleInstruments(rd, cache_dir=False).env_axes([fibre])["vibration_displacement"]
    rms = 1e-9 * math.sqrt(_integral(POINTS))
    assert (axis[0], axis[-1]) == (pytest.approx(-4.0 * rms, rel=1e-6), pytest.approx(4.0 * rms, rel=1e-6))


@pytest.mark.platform_b1
def test_r2_a_10_device_runs_with_a_table(tmp_path: Path) -> None:
    path = DEVICE.with_name("b1_polarization.qhdl.yaml")
    doc = safe_load(path.read_text(encoding="utf-8"))
    doc["environment"]["vibration"] = {"psd_model": "table", "psd_table": _table(*POINTS)}
    dev = device_from_mapping(doc, preset="literature_2026", base_dir=path.parent)
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    assert VirtualBackend(dev, seed=1).run(qc, shots=20).result().n_shots == 20

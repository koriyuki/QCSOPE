"""SPEC-ENV-001/002/004/006：共享環境隨機過程、執行期適用範圍檢查、Ciddor 濕度、SeedSequence。

SPEC-ENV-001/002/004/006: shared environment processes (spec §7.14, §7.16), the run-time validity
check (§7.17), Ciddor with humidity, and SeedSequence-derived streams (P7).
"""

from __future__ import annotations

import copy
import math
from functools import cache
from typing import Any

import numpy as np
import pytest

from qcsope.backends import VirtualBackend
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice, device_from_mapping, load_device
from qcsope.hardware.diagnostics import QHDLValidationError
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.env_model import DEFAULT_CORRELATION_TIME_S, EnvironmentModel
from qcsope.physics.environment import OneOverFProcess, OUProcess
from qcsope.physics.materials import air_index
from qcsope.physics.models import build_component, component_params


def _doc(name: str) -> dict[str, Any]:
    return dict(safe_load(device_path(name).read_text(encoding="utf-8")))


def _realize(doc: dict[str, Any], name: str, **ov: Any) -> RealizedDevice:
    dev = device_from_mapping(
        copy.deepcopy(doc), preset="literature_2026", overrides=ov, base_dir=device_path(name).parent
    )
    return dev.realize(seed=0)


@cache
def _bench_with_vibration() -> RealizedDevice:
    """p1_calibration_bench（兩條自由空間光程）加上 1/f 振動 / two free-space paths plus 1/f vibration."""
    doc = _doc("p1_calibration_bench")
    env = dict(doc.get("environment") or {})
    env["vibration"] = {
        "enabled": True,
        "psd_model": "one_over_f",
        "amplitude_rms": {"value": 2.0, "unit": "nm"},
        "band": {"min": {"value": 1, "unit": "Hz"}, "max": {"value": 1, "unit": "kHz"}},
    }
    doc["environment"] = env
    return _realize(doc, "p1_calibration_bench", **{"path_h*.fidelity": "L2"})


# -- ENV-001: temperature drift is a shared OU process ---------------------------------------------------
def test_spec_env_001_chip_drift_is_a_shared_ou_process() -> None:
    rd = load_device(device_path("p1_calibration_bench"), preset="literature_2026").realize(seed=0)
    model = EnvironmentModel.from_device(rd)
    (chip,) = [p for p in model.processes if p.name == "chip_temperature"]
    assert isinstance(chip, OUProcess)
    assert chip.std == pytest.approx(1e-4)  # residual_std 0.1 mK
    assert {"mzi_a", "mzi_b"} <= set(chip.affects)
    # QHDL 未給相關時間：使用並記錄預設值 / missing correlation time: default used and recorded
    assert chip.correlation_time_s == DEFAULT_CORRELATION_TIME_S["chip_temperature"]
    assert any(a.startswith("chip_temperature.correlation_time") for a in model.assumptions)
    assert not model.stds  # 不再有每次抽樣獨立的高斯 / no per-draw i.i.d. Gaussians


def test_spec_env_001_correlation_time_from_qhdl() -> None:
    doc = _doc("p1_calibration_bench")
    doc["environment"] = copy.deepcopy(doc["environment"])
    doc["environment"]["chip_temperature"]["correlation_time"] = {"value": 5, "unit": "s"}
    model = EnvironmentModel.from_device(_realize(doc, "p1_calibration_bench"))
    (chip,) = [p for p in model.processes if p.name == "chip_temperature"]
    assert isinstance(chip, OUProcess)
    assert chip.correlation_time_s == pytest.approx(5.0)
    assert not any(a.startswith("chip_temperature") for a in model.assumptions)


@pytest.mark.parametrize("tau", [0.0, -5.0, float("inf")])
def test_spec_env_001_non_positive_correlation_time_is_qhdl_e006(tau: float) -> None:
    """§7.14 規則 2：解析期以 QHDL-E006 攔截 / rejected at parse time with QHDL-E006."""
    doc = _doc("p1_calibration_bench")
    doc["environment"] = copy.deepcopy(doc["environment"])
    doc["environment"]["chip_temperature"]["correlation_time"] = {"value": tau, "unit": "s"}
    with pytest.raises(QHDLValidationError) as e:
        _realize(doc, "p1_calibration_bench")
    codes = {d.code: d.location for d in e.value.diagnostics}
    assert "QHDL-E006" in codes
    assert codes["QHDL-E006"].endswith("environment.chip_temperature.correlation_time")


def test_spec_env_001_correlation_time_dimension_is_qhdl_e010() -> None:
    doc = _doc("p1_calibration_bench")
    doc["environment"] = copy.deepcopy(doc["environment"])
    doc["environment"]["chip_temperature"]["correlation_time"] = {"value": 5, "unit": "nm"}
    with pytest.raises(QHDLValidationError) as e:
        _realize(doc, "p1_calibration_bench")
    assert "QHDL-E010" in {d.code for d in e.value.diagnostics}


def test_spec_env_001_defaults_reach_the_run_manifest() -> None:
    """§7.14 規則 1、§21.1：預設值寫入 RunManifest ``environment_assumptions`` / defaults in the manifest."""
    b = VirtualBackend(load_device(device_path("p1_calibration_bench"), preset="literature_2026"), seed=0)
    qc = QuantumCircuit(1, 1)
    qc.measure(0, 0)
    m = b.run(qc, 10, seed=1).result().manifest  # type: ignore[union-attr]
    assert m["environment_assumptions"] == ["chip_temperature.correlation_time = 60 s (default)"]
    assert "independence_assumptions" not in m or not m["independence_assumptions"]
    doc = _doc("p1_calibration_bench")
    doc["environment"] = copy.deepcopy(doc["environment"])
    doc["environment"]["chip_temperature"]["correlation_time"] = {"value": 5, "unit": "s"}
    assert _realize(doc, "p1_calibration_bench").manifest_fields()["environment_assumptions"] == []


def test_spec_env_001_constant_temperature_records_no_default() -> None:
    """§7.14 規則 3：σ = 0 → 常數，無 OU、無預設紀錄 / σ = 0: constant, no process, no default."""
    doc = _doc("p1_calibration_bench")
    doc["environment"] = copy.deepcopy(doc["environment"])
    doc["environment"]["chip_temperature"]["residual_std"] = {"value": 0, "unit": "mK"}
    rd = _realize(doc, "p1_calibration_bench")
    model = EnvironmentModel.from_device(rd)
    assert not [p for p in model.processes if p.name == "chip_temperature"]
    assert model.assumptions == ()
    assert rd.manifest_fields()["environment_assumptions"] == []


def test_spec_env_001_tabletop_chip_follows_the_room_trajectory() -> None:
    """§7.14 規則 4：未給 chip_temperature → 晶片沿用室溫同一條軌跡 / chip follows the room OU."""
    doc = _doc("p1_calibration_bench")
    env = copy.deepcopy(doc["environment"])
    env.pop("chip_temperature")
    env["room_temperature"] = {
        "value": 293.15,
        "unit": "K",
        "fluctuation_std": {"value": 0.2, "unit": "K"},
    }
    doc["environment"] = env
    rd = _realize(doc, "p1_calibration_bench")
    model = EnvironmentModel.from_device(rd)
    names = [p.name for p in model.processes]
    assert "chip_temperature" not in names
    (air,) = [p for p in model.processes if p.name == "air_temperature"]
    assert isinstance(air, OUProcess)
    assert air.correlation_time_s == DEFAULT_CORRELATION_TIME_S["air_temperature"]
    stream = model.stream(1e-3)
    rng = np.random.default_rng(0)
    for _ in range(3):
        sample = stream.draw(rng, None)
        assert sample.scalar("chip_temperature", 0.0) == sample.scalar("air_temperature", 1.0)
    assert model.assumptions == ("room_temperature.correlation_time = 600 s (default)",)


def test_spec_env_001_drift_is_correlated_in_time() -> None:
    """相隔 τ 的兩個時刻相關係數 = e^{−1}（OU 解析式）/ correlation e^{−1} one τ apart."""
    rd = load_device(device_path("p1_calibration_bench"), preset="literature_2026").realize(seed=0)
    model = EnvironmentModel.from_device(rd)
    tau = DEFAULT_CORRELATION_TIME_S["chip_temperature"]
    rng = np.random.default_rng(3)
    pairs = np.array(
        [model.sample_processes(np.array([0.0, tau]), rng)["chip_temperature"] for _ in range(4000)]
    )
    r = np.corrcoef(pairs[:, 0], pairs[:, 1])[0, 1]
    assert r == pytest.approx(math.exp(-1.0), abs=0.05)


def test_spec_env_001_two_mzis_share_the_drift() -> None:
    """§7.16 MUST (a)：兩個 L2 MZI 的相位誤差相關係數 = 1（同一晶片溫度、dφ/dT 同號）；關閉漂移時
    相位不再隨抽樣變化。Two L2 MZIs: phase-error correlation 1 with drift on; no spread with it off."""
    from qcsope.experiment.core.effects import _wavelength

    rd = load_device(device_path("p1_calibration_bench"), preset="literature_2026").realize(seed=0)
    model = EnvironmentModel.from_device(rd)
    lam = _wavelength(rd)
    rng = np.random.default_rng(5)
    phases = []
    for _ in range(300):
        env = model.sample(rng)
        row = []
        for cid in ("mzi_a", "mzi_b"):
            m = build_component(rd, cid)
            row.append(m.phases(component_params(rd, cid), env, lam)[0])  # type: ignore[attr-defined]
        phases.append(row)
    ph = np.array(phases)
    assert ph[:, 0].std() > 0
    assert np.corrcoef(ph[:, 0], ph[:, 1])[0, 1] == pytest.approx(1.0, abs=1e-6)
    doc = _doc("p1_calibration_bench")
    doc["environment"] = copy.deepcopy(doc["environment"])
    doc["environment"]["chip_temperature"].pop("residual_std")
    rd_off = _realize(doc, "p1_calibration_bench")
    off = EnvironmentModel.from_device(rd_off)
    assert all(p.name != "chip_temperature" for p in off.processes)
    m = build_component(rd_off, "mzi_a")
    vals = {m.phases(component_params(rd_off, "mzi_a"), off.sample(rng), lam)[0] for _ in range(5)}  # type: ignore[attr-defined]
    assert len(vals) == 1


# -- ENV-001: vibration is a shared 1/f process ---------------------------------------------------------
def test_spec_env_001_vibration_is_one_over_f() -> None:
    p = OneOverFProcess("v", (), 2e-9, 1.0, 1e3)
    f = np.geomspace(3.0, 300.0, 20)
    slope = np.polyfit(np.log(f), np.log(p.psd(f)), 1)[0]
    assert slope == pytest.approx(-1.0, abs=0.15)
    # 總變異 = rms²（PSD 積分）/ total variance = rms²
    ff = np.geomspace(1e-4, 1e8, 20001)
    assert np.trapezoid(p.psd(ff), ff) == pytest.approx(4e-18, rel=0.02)
    xs = np.array([p.value(p.initial(np.random.default_rng(i))) for i in range(4000)])
    assert xs.std() == pytest.approx(2e-9, rel=0.05)
    # 時間相關與解析式一致 / temporal correlation matches the analytic sum
    rng = np.random.default_rng(1)
    pairs = np.array([p.sample_path(np.array([0.0, 1e-3]), rng) for _ in range(4000)])
    assert np.corrcoef(pairs[:, 0], pairs[:, 1])[0, 1] == pytest.approx(p.correlation(1e-3), abs=0.05)


def test_spec_env_001_vibration_is_shared_by_the_table() -> None:
    rd = _bench_with_vibration()
    model = EnvironmentModel.from_device(rd)
    (vib,) = [p for p in model.processes if p.name == "vibration_displacement"]
    assert isinstance(vib, OneOverFProcess)
    assert set(vib.affects) == {"path_h1", "path_h2"}
    env = model.sample(np.random.default_rng(2))
    a, b = (
        env.scalar("path_h1.vibration_displacement", 0.0),
        env.scalar("path_h2.vibration_displacement", 0.0),
    )
    assert a != 0.0
    assert a == b  # 同一條軌跡 / one shared trajectory


def test_spec_env_001_table_psd_without_a_table_errors() -> None:
    """``psd_model: table`` 已支援（R2 A-10），但沒有 ``psd_table`` 仍是錯誤 / the table model is supported
    (R2 A-10); without a table it is still an error, now at load."""
    doc = _doc("p1_calibration_bench")
    doc["environment"] = {
        **doc["environment"],
        "vibration": {"psd_model": "table", "amplitude_rms": {"value": 1, "unit": "nm"}},
    }
    from qcsope.hardware.diagnostics import QHDLValidationError

    with pytest.raises(QHDLValidationError, match="psd_table"):
        _realize(doc, "p1_calibration_bench")


def test_spec_env_001_t1_stream_keeps_drift_between_shots() -> None:
    """T1 串流：相鄰軌跡相隔一個 shot（≪ τ），晶片溫度幾乎不變；平穩抽樣則各自獨立。
    T1 stream: neighbouring trajectories are one shot apart (≪ τ), so the drift barely moves."""
    rd = load_device(device_path("p1_calibration_bench"), preset="literature_2026").realize(seed=0)
    model = EnvironmentModel.from_device(rd)
    stream = model.stream(1e-6)
    rng = np.random.default_rng(0)
    t = np.array([stream.draw(rng).scalar("chip_temperature", 0.0) for _ in range(200)])
    sd = model.std("chip_temperature")
    assert np.abs(np.diff(t)).max() < 1e-3 * sd
    iid = np.array([model.sample(rng).scalar("chip_temperature", 0.0) for _ in range(200)])
    assert np.abs(np.diff(iid)).mean() > 0.5 * sd


# -- ENV-006: SeedSequence ------------------------------------------------------------------------------
def test_spec_env_006_processes_spawn_from_the_seed_sequence() -> None:
    rd = load_device(device_path("p1_small"), preset="literature_2026").realize(seed=0)
    model = EnvironmentModel.from_device(rd)
    t = np.linspace(0.0, 10.0, 5)
    a = model.sample_processes(t, np.random.default_rng(np.random.SeedSequence(7)))
    b = model.sample_processes(t, np.random.default_rng(np.random.SeedSequence(7)))
    assert all(np.array_equal(a[k], b[k]) for k in a)
    parent = np.random.default_rng(np.random.SeedSequence(7))
    children = parent.spawn(len(model.processes))
    for proc, child in zip(model.processes, children, strict=True):
        assert np.array_equal(a[proc.name], proc.sample_path(t, child))


# -- ENV-004: Ciddor with humidity ----------------------------------------------------------------------
def test_spec_env_004_ciddor_with_humidity() -> None:
    """633 nm、20 °C、101.325 kPa、450 ppm：乾空氣 1.000271800，50 % RH 1.00027137（NIST Ciddor 計算器）。"""
    assert air_index(633e-9, 101325.0, 293.15, 450.0, 0.0) == pytest.approx(1.000271800, abs=2e-9)
    assert air_index(633e-9, 101325.0, 293.15, 450.0, 0.5) == pytest.approx(1.00027137, abs=1e-8)
    # 水氣項與 Edlén（Birch–Downs）一致：Δn = −p_w (3.7345 − 0.0401 σ²) × 1e-10
    t = 293.15
    svp = math.exp(1.2378847e-5 * t * t - 1.9121316e-2 * t + 33.93711047 - 6.3431645e3 / t)
    edlen = -0.5 * svp * (3.7345 - 0.0401 * (1 / 0.633) ** 2) * 1e-10
    shift = air_index(633e-9, 101325.0, t, 450.0, 0.5) - air_index(633e-9, 101325.0, t, 450.0, 0.0)
    assert shift == pytest.approx(edlen, rel=0.03)


@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
def test_spec_env_004_humidity_reaches_free_space_l2() -> None:
    doc = _doc("b1_polarization")
    doc["environment"] = {
        **(doc.get("environment") or {}),
        "air": {"pressure": {"value": 101325, "unit": "Pa"}, "humidity": 0.8},
    }
    rd = _realize(doc, "b1_polarization")
    env = EnvironmentModel.from_device(rd).nominal()
    assert env.scalar("relative_humidity", -1.0) == pytest.approx(0.8)
    m = build_component(rd, "path_s")
    dry = env.values | {"relative_humidity": np.array([0.0])}
    from qcsope.physics.environment import EnvironmentSample

    n_wet = m.n_air(component_params(rd, "path_s"), env, 633e-9)  # type: ignore[attr-defined]
    n_dry = m.n_air(component_params(rd, "path_s"), EnvironmentSample(dry), 633e-9)  # type: ignore[attr-defined]
    assert n_wet < n_dry


# -- ENV-002: run-time validity domains -----------------------------------------------------------------
def test_spec_env_002_out_of_domain_parameter_is_in_the_manifest() -> None:
    """執行期參數超出模型適用範圍 → manifest 的 QHDL-W004 / out-of-domain values reach the manifest."""
    dev = load_device(
        device_path("p1_single_qubit"),
        preset="literature_2026",
        overrides={"qd0.radiative_lifetime": {"value": 5, "unit": "ns"}},
    )
    b = VirtualBackend(dev, seed=0)
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    res = b.run(b.compile(qc), 200).result()
    hits = [w for w in res.manifest["model_validity"] if w["component"] == "qd0"]
    assert hits
    assert hits[0]["code"] == "QHDL-W004"
    assert "radiative_lifetime" in hits[0]["message_en"]
    assert "QHDL-W004" in res.manifest["model_validity_warnings"]
    ok = VirtualBackend(load_device(device_path("p1_single_qubit"), preset="literature_2026"), seed=0)
    res_ok = ok.run(ok.compile(qc), 200).result()
    assert not [w for w in res_ok.manifest["model_validity"] if w["component"] == "qd0"]

"""R3：同一個物理條件不論由裝置設計、單次執行的覆寫或故障注入給定，每個模組都必須看到它。

R3: a physical condition must reach every module, whether it is given by the device design, by the overrides of
one run or by an injected fault.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.executor import environment_samples
from qcsope.compiler.pir import PhysicalIR
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import device_from_mapping, load_device
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.env_model import EnvironmentModel, with_crosstalk
from qcsope.physics.environment import EnvironmentSample

DEVICES = Path(__file__).resolve().parents[2] / "devices/photonic"
SINGLE = DEVICES / "p1_single_qubit.qhdl.yaml"
SMALL = DEVICES / "p1_small.qhdl.yaml"  # 含時間標記器 / with a time tagger


def _hot_backend(**kwargs: Any) -> VirtualBackend:
    """相移器互相加熱的 P1：MZI 以 L2 求值 / P1 whose shifters heat each other, with the MZI at L2."""
    doc = dict(safe_load(SMALL.read_text(encoding="utf-8")))
    doc.pop("overlays", None)
    for comp in doc["components"]:
        if comp["id"] == "mzi_q0":
            comp.pop("runtime")  # 沒有初始功率，才可以用相位驅動 / no initial power, so a phase can drive it
    shifters = ("mzi_q0.internal_phase", "mzi_q0.external_phase")
    r_th = {"value": 800, "unit": "K/W"}
    doc["thermal"] = {
        "crosstalk": [{"heater": h, "target": t, "r_th": r_th} for h, t in (shifters, shifters[::-1])]
    }
    dev = device_from_mapping(
        doc, preset="literature_2026", overrides={"mzi_q0.fidelity": "L2"}, base_dir=SMALL.parent
    )
    return VirtualBackend(dev, seed=3, fabrication="known", **kwargs)


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.rz(0.7, 0)
    qc.h(0)
    qc.measure(0, 0)
    return qc


def _backend(**kwargs: Any) -> VirtualBackend:
    return VirtualBackend(SINGLE, seed=3, fabrication="known", **kwargs)


def _samples(rd: Any, pir: PhysicalIR, overrides: dict[str, dict[str, float]] | None = None) -> list[Any]:
    settings = ExecutionSettings(overrides=overrides or {}, env_batches=3)
    return [
        {k: np.asarray(v).tolist() for k, v in env.values.items()}
        for _, env in environment_samples(rd, pir, 64, 5, settings)
    ]


@pytest.mark.parametrize(
    ("path", "value", "unit"),
    [
        ("qd0.spectral_diffusion_std", 3.0e8, "Hz"),  # 環境程序 / an environment process
        ("qd0.stark_tuning_residual", 2.0e8, "Hz"),
        ("qd0.fiber_coupling_efficiency", 0.4, None),  # 元件作用 / a component action
        ("det_r0.dark_count_rate", 4.0e4, "Hz"),
        ("rail0.n_eff", 1.9, None),
    ],
)
def test_r3_01_design_override_and_injection_agree(path: str, value: float, unit: str | None) -> None:
    given = value if unit is None else {"value": value, "unit": unit}
    designed = load_device(SINGLE, preset="literature_2026", overrides={path: given}).realize(3).known()
    b = _backend()
    prog = b.compile(_circuit())
    cid, param = path.split(".", 1)
    overrides = {cid: {param: value}}
    injected = b.realized.with_injections({path: value})
    want = b.with_realized(designed).exact(prog)
    for got in (
        b.exact(prog, ExecutionSettings(overrides=overrides)),
        b.with_realized(injected).exact(prog),
    ):
        assert got == pytest.approx(want, abs=1e-12)
    draws = _samples(designed, prog.physical_ir)
    assert _samples(b.realized, prog.physical_ir, overrides) == draws
    assert _samples(injected, prog.physical_ir) == draws
    if path == "qd0.stark_tuning_residual":
        assert draws != _samples(b.realized, prog.physical_ir)


def test_r3_01_run_view_layers() -> None:
    """覆寫永遠在最上層，known() 不含覆寫 / overrides stay on top and known() is free of them."""
    rd = _backend().realized
    path = "det_r0.system_efficiency"
    run = rd.with_run_overrides({"det_r0": {"system_efficiency": 0.5}}, {"det_r1": "L0"})
    assert run.with_injections({path: 0.2}).resolve(path).value_si == 0.5
    assert run.with_injections({path: 0.2}).without_injections().resolve(path).value_si == 0.5
    assert run.device.components["det_r1"].fidelity == "L0"
    assert run.known().hash() == rd.known().hash()
    assert run.hash() != rd.hash()
    assert rd.with_run_overrides({}, {}) is rd
    assert rd.with_state(run.state_json()).hash() == run.hash()


def test_r3_06_heaters_driven_by_target_phase_heat_their_neighbours() -> None:
    """以相位驅動的加熱器同樣發熱 / a heater driven by a target phase heats like one driven by a power."""
    rd = _hot_backend().realized
    nominal = EnvironmentModel.from_device(rd).nominal()
    key = "mzi_q0.external_phase.crosstalk_delta_T"

    def rise(field: str, value: float) -> float:
        runtime = rd.device.runtime_state()
        runtime.set(f"mzi_q0.internal_phase.{field}", value, 0.0)
        return with_crosstalk(rd, runtime, nominal).scalar(key, 0.0)

    per_pi = 925e-9 / (2 * 2.45e-5 * 200e-6 * 3.2e3)  # P_π ≈ λ / (2 dn/dT L R_th)
    hot = rise("target", np.pi)
    assert hot > 0.0
    assert hot == pytest.approx(rise("target", 2 * np.pi) / 2, rel=1e-6)
    assert hot == pytest.approx(rise("power", per_pi), rel=0.1)


def test_r3_09_fixed_environment_reaches_exact_results() -> None:
    b = _hot_backend()
    prog = b.compile(_circuit())
    nominal = EnvironmentModel.from_device(b.realized).nominal()
    env = EnvironmentSample({**nominal.values, "chip_temperature": np.array([318.15])}, (9,))
    warm = b.exact(prog, None, env)
    assert warm != pytest.approx(b.exact(prog), abs=1e-4)
    settings = ExecutionSettings(environment=env)
    assert b.exact(prog, settings) == warm
    phys = b.physics(prog, settings=settings)
    assert np.array_equal(phys.probabilities, b.physics(prog, env=env).probabilities)


def test_r3_10_measurement_instrument_has_the_conditions_of_the_run() -> None:
    """萃取的量測與 exact() 有相同的熱串擾與覆寫 / the extracted measurement has the crosstalk and the overrides
    of exact()."""
    b = _hot_backend()
    prog = b.compile(_circuit())
    plus = np.array([1.0, 0.0])
    for overrides in ({}, {"mzi_q0": {"control.external_phase.thermal_resistance": 2.0e3}}):
        inst = b.extract_measurement(prog, overrides=overrides)
        prob = {m: sum(float(np.linalg.norm(k @ plus) ** 2) for k in ks) for m, ks in inst.outcomes.items()}
        exact = b.exact(prog, ExecutionSettings(overrides=overrides, spectral_bins=0))
        clicks = [prob[m] for m in ("0", "1")]
        assert clicks[1] / sum(clicks) == pytest.approx(exact["1"] / (exact["0"] + exact["1"]), abs=3e-3)


@pytest.mark.parametrize("source", ["jitter_rms", "resolution"])
def test_r3_05_time_tagger_jitter_reaches_the_time_stamps(source: str) -> None:
    b = VirtualBackend(SMALL, seed=3)
    tagger = "tagger0"
    prog = b.compile(_circuit())
    sharp = ExecutionSettings(overrides={tagger: {"jitter_rms": 0.0, "resolution": 1e-13}})
    coarse = ExecutionSettings(overrides={tagger: {"jitter_rms": 0.0, "resolution": 1e-13, source: 2e-10}})
    runs = [b.run(prog, shots=1500, seed=2, settings=s).result() for s in (sharp, coarse)]
    spread = []
    for r in runs:
        ev = r.events
        assert ev is not None
        t = ev.t_click_s - ev.shot * r.manifest["shot_period_s"]  # type: ignore[operator]
        spread.append(float(np.std(t[ev.detector == ev.detector[0]])))
    # 光子不變，只有視窗邊緣的點擊進出 / the photons stay the same; only clicks at the window's edge move
    assert runs[0].counts == pytest.approx(runs[1].counts, abs=12)
    assert abs(spread[1] - spread[0]) > 1e-12
    if source == "resolution":
        x = runs[1].events.t_click_s / 2e-10  # type: ignore[union-attr]
        assert np.allclose(x, np.round(x), atol=1e-4)


def test_r3_05_detection_window_covers_the_tagger_jitter() -> None:
    dev = load_device(SMALL, preset="literature_2026")
    wide = load_device(
        SMALL,
        preset="literature_2026",
        overrides={"tagger0.jitter_rms": {"value": 1.0, "unit": "ns"}},
    )
    w = [
        max(x for _, x in VirtualBackend(d).compile(_circuit()).physical_ir.windows().values())
        for d in (dev, wide)
    ]
    assert w[1] > w[0]
    assert w[1] >= 10e-9


def test_r3_19_optics_work_at_the_wavelength_of_the_source() -> None:
    """光源波長偏移時，分束比與相位隨之改變 / when the source is off, the splitting and phases follow."""
    b = _backend()
    prog = b.compile(_circuit())
    (src,) = [c for c, x in b.realized.device.components.items() if x.type == "qd_single_photon_source"]
    lam = {src: {"wavelength": 935e-9}}
    shifted = b.exact(prog, ExecutionSettings(overrides=lam, spectral_bins=0))
    phys = b.physics(prog, settings=ExecutionSettings(spectral_bins=0))
    assert shifted != pytest.approx(b.exact(prog, ExecutionSettings(spectral_bins=0)), abs=1e-6)
    assert phys.probabilities.sum() == pytest.approx(1.0)


def test_r3_16_settings_json_round_trip() -> None:
    from qcsope.backends.executor import settings_from_json, settings_to_json

    env = EnvironmentSample({"temperature_offset:chip": np.array([1.0, 2.0])}, (1, 2))
    s = ExecutionSettings(
        overrides={"a": {"b": 1.0}},
        fidelity={"a": "L0"},
        env_batches=3,
        environment=env,
        max_photons=5,
        max_source_occupation=1,
        w_min=1e-5,
        spectral_bins=4,
        ideal_fusion=True,
    )
    back = settings_from_json(settings_to_json(s))
    assert back is not None
    for f in dataclasses.fields(ExecutionSettings):
        if f.name != "environment":
            assert getattr(back, f.name) == getattr(s, f.name), f.name
    assert back.environment is not None
    assert back.environment.key() == env.key()


def test_r3_11_validity_is_checked_at_the_overridden_values() -> None:
    b = _backend()
    prog = b.compile(_circuit())
    hot = ExecutionSettings(
        overrides={"qd0": {"radiative_lifetime": 5e-9}}
    )  # 模型只到 2 ns / the model ends at 2 ns
    runs = [b.run(prog, shots=10, settings=s).result().manifest for s in (None, hot)]
    assert "QHDL-W004" not in str(runs[0]["model_validity_warnings"])
    assert "QHDL-W004" in str(runs[1]["model_validity_warnings"])


def test_r3_12_dark_counts_of_the_lab_follow_the_hidden_drift() -> None:
    from qcsope.backends.lab import SimulatedLab

    rd = _backend().realized
    lab = SimulatedLab(rd, seed=1, overrides_at=lambda t: {"det_r0": {"dark_count_rate": 1e3 + t}})
    assert lab._dark_rates()["det_r0"] == pytest.approx(1e3)
    assert SimulatedLab(rd, seed=1)._dark_rates()["det_r0"] < 1e3


def test_r3_20_bundle_holds_the_simulated_device(tmp_path: Path) -> None:
    from qcsope.analysis.what_if import load_bundle_run

    other = load_device(
        SINGLE, preset="literature_2026", overrides={"det_r0.system_efficiency": 0.6}
    ).realize(3)
    b = _backend().with_realized(other)
    b.run(_circuit(), shots=20).result().save(tmp_path / "run")
    run = load_bundle_run(tmp_path / "run")
    assert run.backend.realized.hash() == other.hash()

"""R2 E-01、E-07：注入不會靜默無效，也與溫度設定的順序無關（spec §18）。

R2 E-01, E-07: an injection is never silently without effect, and does not depend on when the temperature
is set (spec §18).
"""

from __future__ import annotations

import dataclasses
from typing import Any

import numpy as np
import pytest

from qcsope.backends import VirtualBackend
from qcsope.experiment import EFFECTS, Experiment, ExperimentError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice, load_device
from qcsope.hardware.overlays import Overlay
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import MODEL_REGISTRY, build_component, component_params

# 元件型別 → (裝置, 元件 id) / component type → (device, component id)
PARTS = {
    "half_wave_plate": ("b1_polarization", "hwp0"),
    "quarter_wave_plate": ("b1_polarization", "qwp0"),
    "spdc_source": ("b1_polarization", "spdc0"),
    "spad": ("b1_polarization", "det_h"),
    "mzi": ("p1_small", "mzi_q0"),
    "directional_coupler": ("p1_calibration_bench", "dc_h"),
    "free_space_path": ("p1_calibration_bench", "path_h1"),
    "waveguide": ("p1_single_qubit", "rail0"),
    "qd_single_photon_source": ("p1_single_qubit", "qd0"),
    "snspd": ("p1_single_qubit", "det_r0"),
    "thermo_optic_phase_shifter": ("p2_fbqc_small", "mxt0_ps"),
    "fiber_delay_line": ("p2_fbqc_small", "dl_1m"),
    "eo_switch": ("p2_fbqc_small", "sw_proto"),
    "realtime_decoder": ("p2_fbqc_small", "dec0"),
    "fpga_controller": ("p2_fbqc_small", "fpga0"),
}
# 效果 → (SI 值, mode)：與裝置檔的值不同 / effect → (SI value, mode), different from the device's value
VALUES: dict[str, tuple[float, str]] = {
    "angular_misalignment": (0.05, "add"),
    "phase_drift": (0.2, "add"),
    "coupler_split_error": (30e-9, "add"),
    "waveguide_loss": (3.0, "add"),
    "absorption": (3.0, "add"),
    "source_efficiency": (0.4, "set"),
    "source_g2": (0.05, "set"),
    "source_dephasing": (1e9, "add"),
    "spectral_mismatch": (1e9, "add"),
    "photon_bandwidth": (3e9, "set"),
    "timing_offset": (30e-12, "add"),
    "detector_efficiency": (0.5, "set"),
    "dark_count": (1e5, "add"),
    "dead_time": (1e-7, "set"),
    "jitter": (1e-10, "add"),
    "switch_extinction": (3.0, "set"),
    "delay_line_loss": (1e-3, "add"),
    "decoder_latency": (5e-6, "set"),
}
TARGETS = [
    (e.name, t.component_type, level)
    for e in EFFECTS.values()
    for t in {t.component_type: t for t in e.targets}.values()
    for level in MODEL_REGISTRY[t.component_type].fidelity_levels
]


def _action(rd: RealizedDevice, cid: str) -> dict[str, Any]:
    """元件模型在名義環境下的作用 / the action of the component model in the nominal environment."""
    env = EnvironmentModel.from_device(rd).nominal()
    act = build_component(rd, cid).derive_dynamics(component_params(rd, cid), env, 925e-9)
    values = {f.name: getattr(act, f.name) for f in dataclasses.fields(act)}
    return {k: v.tobytes() if isinstance(v, np.ndarray) else repr(v) for k, v in values.items()}


def test_r2_e_01_every_component_effect_has_a_value() -> None:
    assert set(VALUES) == {e.name for e in EFFECTS.values() if e.environment_key is None}


@pytest.mark.parametrize(("effect", "ctype", "level"), TARGETS)
def test_r2_e_01_injection_acts_or_is_refused(effect: str, ctype: str, level: str) -> None:
    """效果 × 型別 × 層級：不是改變元件模型的作用，就是 EXP-E001 / every effect × type × level either changes
    the action of the component model or raises EXP-E001."""
    device, cid = PARTS[ctype]
    dev = load_device(device_path(device), preset="literature_2026", overrides={f"{cid}.fidelity": level})
    base = VirtualBackend(dev, seed=0)
    value, mode = VALUES[effect]
    exp = Experiment(base)
    if EFFECTS[effect].target_for(ctype, level) is None:
        with pytest.raises(ExperimentError, match="EXP-E001") as err:
            exp.inject(cid, effect, value, mode=mode)  # type: ignore[arg-type]
        assert level in str(err.value)
        # 拒絕是對的：直接改該參數也不會改變作用 / rightly refused: changing the parameters directly
        # does not change the action either
        rd = base.realized
        for t in EFFECTS[effect].targets:
            if t.component_type == ctype and t.encoding == "identity":
                moved = rd.with_injections({f"{cid}.{t.param}": 0.5 * value})
                assert _action(moved, cid) == _action(rd, cid)
        return
    exp.inject(cid, effect, value, mode=mode)  # type: ignore[arg-type]
    assert _action(exp.realized(), cid) != _action(base.realized, cid)


def test_r2_e_01_ideal_device_refuses_detector_faults() -> None:
    """稽核的例子：ideal 預設的探測器沒有效率與暗計數 / the audited case: ideal detectors have neither."""
    b = VirtualBackend(load_device(device_path("p1_single_qubit"), preset="ideal"), seed=0)
    for effect, value in (("detector_efficiency", 0.1), ("dark_count", 1e8)):
        with pytest.raises(ExperimentError, match="EXP-E001"):
            b.experiment().inject("*", effect, value, mode="set")
        with pytest.raises(ExperimentError, match="EXP-E001"):
            b.experiment().sweep("*", effect, [value])


def test_r2_e_01_environment_effects_need_a_part_that_feels_them() -> None:
    chip = VirtualBackend(load_device(device_path("p1_single_qubit"), preset="literature_2026"), seed=0)
    with pytest.raises(ExperimentError, match="EXP-E001"):  # 晶片上沒有自由空間或光纖光路 / no such path
        chip.experiment().inject("environment", "vibration_amplitude", 5e-9)
    ideal = VirtualBackend(load_device(device_path("p1_single_qubit"), preset="ideal"), seed=0)
    with pytest.raises(ExperimentError, match="EXP-E001"):
        ideal.experiment().set_temperature(310.0, "chip")


@pytest.mark.parametrize(
    ("device", "cid", "angles"),
    [
        ("p1_calibration_bench", "dc_h", ("coupling_angle",)),
        ("p1_small", "mzi_q0", ("coupler_a.coupling_angle", "coupler_b.coupling_angle")),
    ],
)
def test_r2_e_01_measured_coupler_angle_shadows_the_gap(
    device: str, cid: str, angles: tuple[str, ...]
) -> None:
    """耦合角已量測時模型不讀 gap：EXP-E004，而不是靜默無效 / with a measured coupling angle the model does
    not read the gap: EXP-E004 instead of nothing."""
    b = VirtualBackend(load_device(device_path(device), preset="literature_2026"), seed=0)
    entry = {
        "value": 0.8,
        "unit": "rad",
        "uncertainty": 0.01,
        "calibrated_at": "2026-12-01T00:00:00Z",
        "routine": "test",
    }
    cal = Overlay(
        layer="calibration",
        entries={f"{cid}.{a}": entry for a in angles},
        design_hash=b.realized.device.design_hash(),
        applies_to_instance=None,
        source="<test>",
        extra={},
    )
    measured = b.with_realized(b.realized.with_calibration(cal))
    with pytest.raises(ExperimentError, match="EXP-E004"):
        measured.experiment().inject(cid, "coupler_split_error", 30e-9)


def test_r2_e_07_phase_drift_and_chip_temperature_commute() -> None:
    """phase_drift 是疊加在晶片溫度上的局部溫升：順序不影響結果 / phase drift is a local rise on top of the
    chip temperature, so the order of the calls does not matter."""
    b = VirtualBackend(load_device(device_path("p1_small"), preset="literature_2026"), seed=1)
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    t0 = EnvironmentModel.from_device(b.realized).nominal().scalar("chip_temperature", 0.0)

    drift = b.experiment().inject("mzi_q0", "phase_drift", 0.05)
    rise = drift.realized().resolve("mzi_q0.temperature").value_si - t0
    drift_then_t = b.experiment().inject("mzi_q0", "phase_drift", 0.05).set_temperature(t0 + 2.0, "chip")
    t_then_drift = b.experiment().set_temperature(t0 + 2.0, "chip").inject("mzi_q0", "phase_drift", 0.05)
    for exp in (drift_then_t, t_then_drift):
        assert exp.realized().resolve("mzi_q0.temperature").value_si == pytest.approx(t0 + 2.0 + rise)
    p = drift_then_t.backend_for().exact(qc)
    assert p == t_then_drift.backend_for().exact(qc)
    assert abs(p["0"] - drift.backend_for().exact(qc)["0"]) > 0.01
    # manifest 仍依呼叫順序列出 / the manifest keeps the order of the calls
    assert [i.effect for i in drift_then_t.injections] == ["phase_drift", "temperature:chip"]

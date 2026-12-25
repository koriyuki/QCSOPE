"""AC-13.1：§18 每個效果都只修改物理參數（以 provenance 差異驗證），不修改結果。

AC-13.1: every §18 effect changes physical parameters only (verified by a provenance diff), never
results.
"""

from __future__ import annotations

import ast
import math
from functools import cache
from pathlib import Path

import pytest

from qcsope.backends import VirtualBackend
from qcsope.experiment import EFFECTS, Experiment, ExperimentError
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.physics.env_model import EnvironmentModel

ROOT = Path(__file__).resolve().parents[2]

# 效果 → (裝置, 元件, 值, 單位, mode) / effect → (device, component, value, unit, mode)
CASES: dict[str, tuple[str, str, float, str | None, str]] = {
    "angular_misalignment": ("b1_polarization", "hwp0", 1.0, "deg", "add"),
    "phase_drift": ("p1_small", "mzi_q0", 0.05, "rad", "add"),
    "coupler_split_error": ("p1_calibration_bench", "dc_h", 10.0, "nm", "add"),
    "waveguide_loss": ("p1_single_qubit", "rail0", 1.0, "dB/cm", "add"),
    "absorption": ("p1_single_qubit", "waveguide", 0.5, "dB/cm", "add"),
    "source_efficiency": ("p1_single_qubit", "qd0", 0.9, None, "scale"),
    "source_g2": ("p1_single_qubit", "qd0", 0.05, None, "set"),
    "source_dephasing": ("p1_single_qubit", "qd0", 0.1, "1/ns", "add"),
    "spectral_mismatch": ("p1_calibration_bench", "qd_h2", 2.0, "GHz", "add"),
    "photon_bandwidth": ("p1_single_qubit", "qd0", 2.0, "GHz", "set"),
    "timing_offset": ("p1_calibration_bench", "path_h1", 30.0, "ps", "set"),
    "detector_efficiency": ("p1_single_qubit", "det_r0", 0.8, None, "scale"),
    "dark_count": ("p1_single_qubit", "*", 1000.0, "Hz", "add"),
    "dead_time": ("p1_single_qubit", "det_r0", 10.0, "ns", "add"),
    "jitter": ("p1_single_qubit", "snspd", 20.0, "ps", "add"),
    "switch_extinction": ("p2_fbqc_small", "sw_proto", -5.0, "dB", "add"),
    "delay_line_loss": ("p2_fbqc_small", "fiber_delay_line", 2.0, None, "scale"),
    "decoder_latency": ("p2_fbqc_small", "fpga0", 200.0, "ns", "add"),
    "vibration_amplitude": ("b1_polarization", "environment", 5.0, "nm", "add"),
}


#: 只有 L2 探測器有 dead time；裝置檔的探測器是 L1（E-01：在 L1 注入是 EXP-E001）/ only an L2 detector has a
#: dead time, and the device files use L1 (E-01: injecting at L1 is EXP-E001)
FIDELITY = {"dead_time": (("det_r0.fidelity", "L2"),)}


@cache
def _backend(name: str, overrides: tuple[tuple[str, str], ...] = ()) -> VirtualBackend:
    return VirtualBackend(
        load_device(device_path(name), preset="literature_2026", overrides=dict(overrides)), seed=0
    )


def test_every_effect_has_a_case() -> None:
    assert set(CASES) == set(EFFECTS)


@pytest.mark.parametrize("effect", sorted(CASES))
def test_ac_13_1_effect_changes_physics_only(effect: str) -> None:
    dev, comp, value, unit, mode = CASES[effect]
    b = _backend(dev, FIDELITY.get(effect, ()))
    base = b.realized
    exp = Experiment(b).inject(comp, effect, value, unit, mode)  # type: ignore[arg-type]
    rd = exp.realized()
    changes = exp.changes()
    assert changes, effect
    for c in changes:
        assert c.after_layer in ("experiment", "design"), c
        assert c.before is None or not math.isclose(c.before, c.after, rel_tol=1e-12), c
    # 只有實體改變：設計與控制系統的模型不變 / only the instance changes: design and control model are kept
    assert rd.hash() != base.hash()
    assert rd.device.hash() == base.device.hash()
    assert rd.known().hash() == base.known().hash()
    assert exp.backend_for().model.hash() == b.model.hash()
    fields = rd.manifest_fields()
    inj = fields["device"]["injections"]  # spec §18 位置 / location (SPEC-API-009)
    assert inj["params"] or inj["environment"]
    assert "injections" not in fields
    # 參數確實進入物理層 / the parameter really reaches the physics layer
    for c in changes:
        if c.path.startswith("environment."):
            key = c.path.split(".", 1)[1]
            if key == "vibration_amplitude":
                env = EnvironmentModel.from_device(rd)
                assert env.std("vibration_displacement") == c.after
            else:
                assert EnvironmentModel.from_device(rd).nominal().scalar(key, -1.0) == c.after
        else:
            assert rd.resolve(c.path).value_si == c.after
            assert rd.resolve(c.path).source_layer == "experiment"


def test_ac_13_1_temperatures_and_cryo() -> None:
    b = _backend("p1_small")
    exp = Experiment(b).set_temperature(300.0, "chip").set_temperature(295.0, "room")
    exp.set_temperature(8.0, "cryo_epsilon")
    env = EnvironmentModel.from_device(exp.realized()).nominal()
    assert env.scalar("chip_temperature", 0) == 300.0
    assert env.scalar("air_temperature", 0) == 295.0
    assert env.scalar("cryo_temperature", 0) == 8.0
    paths = {c.path for c in exp.changes()}
    assert {"environment.chip_temperature", "environment.cryo_temperature", "cryo0.epsilon"} <= paths
    with pytest.raises(ExperimentError):
        exp.set_temperature(1.0, "basement")  # type: ignore[arg-type]


def test_ac_13_1_result_comes_from_the_injected_device_only() -> None:
    """實驗的結果 = 直接以注入後實體執行的結果：實驗模式本身不碰計數 / results equal a direct run on
    the injected instance; experiment mode never touches counts."""
    b = VirtualBackend(load_device(device_path("p1_single_qubit"), preset="literature_2026"), seed=3)
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    exp = (
        Experiment(b)
        .inject("*", "dark_count", 1e6, "Hz")
        .inject("det_r0", "detector_efficiency", 0.7, mode="scale")
    )
    res = exp.run(qc, 3000, seed=5)
    direct = b.with_realized(exp.realized()).run(qc, 3000, seed=5).result()
    assert res.counts == direct.counts  # type: ignore[union-attr]
    assert res.shot_classes == direct.shot_classes  # type: ignore[union-attr]
    base = b.run(qc, 3000, seed=5).result()
    assert res.counts != base.counts  # type: ignore[union-attr]
    m = res.manifest["experiment"]  # type: ignore[union-attr]
    assert [i["effect"] for i in m["injections"]] == ["dark_count", "detector_efficiency"]
    assert {c["path"] for c in m["param_changes"]} >= {"det_r0.dark_count_rate", "det_r0.system_efficiency"}
    assert res.manifest["device"]["injections"]  # type: ignore[union-attr]
    units = {c["path"]: c["unit"] for c in m["param_changes"]}  # spec §18 ``unit``（SPEC-API-009）
    assert units["det_r0.dark_count_rate"] == "s^-1"
    assert units["det_r0.system_efficiency"] == "1"


def test_ac_13_1_sweep_and_reset() -> None:
    b = _backend("p1_single_qubit")
    qc = QuantumCircuit(1, 1)
    qc.measure(0, 0)
    sw = Experiment(b).sweep("det_r0", "detector_efficiency", [0.9, 0.5, 0.1]).run(qc, 2000, seed=1)
    acc = sw.metric(lambda r: r.accepted_fraction)  # type: ignore[union-attr]
    assert acc[0] > acc[1] > acc[2]
    assert [c[0].after for c in sw.changes] == [0.9, 0.5, 0.1]  # type: ignore[union-attr]
    exp = Experiment(b).inject("qd0", "source_dephasing", 1e9)
    exp.reset()
    assert exp.realized().hash() == b.realized.hash()
    assert b.experiment().realized().hash() == b.realized.hash()


def test_ac_13_1_errors() -> None:
    b = _backend("p1_single_qubit")
    exp = Experiment(b)
    with pytest.raises(ExperimentError, match="EXP-E001"):
        exp.inject("qd0", "no_such_effect", 1.0)
    with pytest.raises(ExperimentError, match="EXP-E001"):
        exp.inject("det_r0", "angular_misalignment", 1.0)
    with pytest.raises(ExperimentError, match="EXP-E001"):
        exp.inject("qd0", "vibration_amplitude", 1.0)
    with pytest.raises(ExperimentError, match="EXP-E003"):
        exp.inject("qd0", "photon_bandwidth", -1.0, mode="set").realized()


def test_ac_13_1_experiment_never_writes_result_fields() -> None:
    """AST：qcsope.experiment 只寫入 ``manifest``，從不指派 Result 的其他欄位 / the experiment package
    assigns no result field other than its manifest entry."""
    forbidden = {"counts", "decoded", "events", "weights", "shot_classes", "probabilities"}
    for path in (ROOT / "qcsope" / "experiment").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, ast.AugAssign | ast.AnnAssign):
                targets = [node.target]
            for t in targets:
                base = t.value if isinstance(t, ast.Subscript) else t
                if isinstance(base, ast.Attribute):
                    assert base.attr not in forbidden, f"{path.name}:{node.lineno}"

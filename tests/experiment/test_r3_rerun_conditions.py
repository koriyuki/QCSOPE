"""R3：存檔後或由 Result 重跑的分析，必須在原本執行的條件下進行（實體、控制模型、覆寫、注入、固定環境）。

R3: analyses that run again, from a saved bundle or from a Result, must use the conditions of the run: its
instance, control model, overrides, injected faults and fixed environment.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.analysis.noise_budget import group_overrides, ideal_settings
from qcsope.analysis.what_if import bundle_what_if, load_bundle_run
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.environment import EnvironmentSample
from qcsope.results import Result

SMALL = Path(__file__).resolve().parents[2] / "devices/photonic/p1_small.qhdl.yaml"


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.rz(0.7, 0)
    qc.h(0)
    qc.measure(0, 0)
    return qc


def _p0(r: Result) -> float:
    return float(r.probabilities(include_rejected=True).get("0", 0.0))


def _warm(b: VirtualBackend) -> EnvironmentSample:
    nominal = EnvironmentModel.from_device(b.realized).nominal()
    return EnvironmentSample({**nominal.values, "chip_temperature": np.array([323.15])}, (9,))


def _case(name: str) -> tuple[VirtualBackend, ExecutionSettings | None]:
    b = VirtualBackend(SMALL, seed=4, fabrication="known" if name == "known" else "sampled")
    if name == "overrides":
        return b, ExecutionSettings(overrides={"det_q0_r0": {"system_efficiency": 0.5}})
    if name == "fidelity":
        return b, ExecutionSettings(fidelity={"det_q0_r0": "L0", "mzi_q0": "L1"})
    if name == "environment":
        return b, ExecutionSettings(environment=_warm(b))
    if name == "injection":
        return b.with_realized(b.realized.with_injections({"det_q0_r0.system_efficiency": 0.4})), None
    return b, None


@pytest.mark.parametrize("name", ["plain", "known", "overrides", "fidelity", "environment", "injection"])
def test_r3_16_what_if_starts_from_the_run(name: str, tmp_path: Path) -> None:
    b, settings = _case(name)
    prog = b.compile(_circuit())
    res = b.run(prog, shots=500, settings=settings).result()
    res.save(tmp_path / "run")
    want = b.exact(prog, settings, settings.environment if settings else None)
    got = bundle_what_if(tmp_path / "run", {}, metric_key="0")
    assert got["baseline"]["value"] == pytest.approx(want["0"], abs=1e-12)
    assert load_bundle_run(tmp_path / "run").manifest["realized_hash"] == b.realized.hash()
    if name == "plain":  # 預設的執行不需要額外的狀態 / a default run needs no extra state
        assert not {"instance_state", "control_state", "run_settings"} & set(res.manifest)


def test_r3_16_bundle_keeps_the_calibrated_control_model(tmp_path: Path) -> None:
    b = VirtualBackend(SMALL, seed=4)
    assert b.calibrate(["mzi_fringe"]).results
    prog = b.compile(_circuit())
    b.run(prog, shots=200).result().save(tmp_path / "run")
    run = load_bundle_run(tmp_path / "run")
    assert run.backend.model.hash() == b.model.hash()
    assert run.backend.exact(run.program) == pytest.approx(b.exact(prog), abs=1e-12)


def test_r3_16_a_bundle_of_another_instance_is_refused(tmp_path: Path) -> None:
    """舊的 bundle 沒有記下換過的實體：拒絕，而不是默默分析別的裝置 / an old bundle that does not record its replaced
    instance is refused instead of silently analysing another device."""
    b, _ = _case("known")
    b.run(_circuit(), shots=100).result().save(tmp_path / "run")
    path = tmp_path / "run" / "manifest.json"
    man = json.loads(path.read_text("utf-8"))
    del man["instance_state"]
    path.write_text(json.dumps(man), "utf-8")
    with pytest.raises(ValueError, match="differs from the one that ran"):
        load_bundle_run(tmp_path / "run")


@pytest.mark.parametrize("name", ["overrides", "fidelity", "environment", "injection"])
def test_r3_17_noise_budget_of_a_result_has_its_conditions(name: str) -> None:
    b, settings = _case(name)
    prog = b.compile(_circuit())
    res = b.run(prog, shots=200, settings=settings).result()
    nb = res.noise_budget(metric=_p0, shots=None, groups=["detector_efficiency"])
    want = b.exact(prog, settings, settings.environment if settings else None)
    assert nb.total.value == pytest.approx(want["0"], abs=1e-12)


def test_r3_17_tomography_of_a_result_has_its_conditions() -> None:
    """以很差的相移器執行時，層析也要看到 / tomography sees the faulty part of the run."""
    b = VirtualBackend(SMALL, seed=4, fabrication="known")
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    bad = ExecutionSettings(overrides={"mzi_q0": {"internal_phase.offset": 0.6}})
    rho = [b.run(qc, shots=100, settings=s).result().tomography("state", shots=None).rho for s in (None, bad)]
    assert np.abs(rho[0] - rho[1]).max() > 0.05


def test_r3_18_model_uncertainty_keeps_faults_and_overrides() -> None:
    b, _ = _case("injection")
    other = b._instance(77)
    assert other.realized.resolve("det_q0_r0.system_efficiency").value_si == 0.4
    plain = VirtualBackend(SMALL, seed=4)._instance(77).realized
    path = "mzi_q0.coupler_gap_deviation"
    assert (
        other.realized.resolve(path).value_si == plain.resolve(path).value_si
    )  # 製程仍重新抽樣 / still sampled
    assert other.realized.resolve(path).value_si != b.realized.resolve(path).value_si


def test_r3_13_ideal_drift_keeps_the_other_ideal_groups() -> None:
    """environment_drift 的固定環境屬於理想化後的裝置 / the fixed environment is the idealized device's."""
    b = VirtualBackend(SMALL, seed=4)
    rd = b.realized.with_injections({"qd0.stark_tuning_residual": 2.0e8})
    s = ideal_settings(rd, ["distinguishability", "environment_drift"])
    assert s.environment is not None
    fixed = s.environment.key()
    clean = rd.with_run_overrides(s.overrides)
    assert fixed == EnvironmentModel.from_device(clean).nominal().key()


@pytest.mark.parametrize(
    ("group", "path"),
    [
        ("distinguishability", "qd0.stark_tuning_residual"),
        ("jitter_and_deadtime", "tagger0.jitter_rms"),
        ("waveguide_loss", "wg_003.absorption"),
    ],
)
def test_r3_13_noise_groups_cover_every_cause(group: str, path: str) -> None:
    cid, param = path.split(".", 1)
    rd = VirtualBackend(SMALL, seed=4).realized.with_run_overrides({cid: {param: 1e-10}})
    ov: Any = group_overrides(rd, group)
    assert ov[cid][param] == 0.0

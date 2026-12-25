"""QEC-01、04、09 與 UI-24、25：T3 的 noise budget、邏輯模型的 run bundle 與引數檢查。

QEC-01, 04, 09 and UI-24, 25: the noise budget at T3, the run bundles of a logical model and its
argument checks.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from fbqc_helpers import P2

from qcsope.analysis import noise_budget
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.t3 import logical_model_for
from qcsope.compiler import CompileOptions, QECOptions
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.logical import LogicalErrorModel, build_logical_error_model
from qcsope.physics.env_model import EnvironmentModel
from qcsope.qec.experiment import device_qec_model
from qcsope.results import Result

ABOVE = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.97}


def _hh() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.h(0)
    qc.measure(0, 0)
    return qc


def _p0(r: Result) -> float:
    return r.probabilities().get("0", 0.0)


def _backend(run_dir: Path, preset: str = "ideal") -> VirtualBackend:
    return VirtualBackend(P2, preset=preset, tier="T3", qec=QECOptions(d=2, shots=20, run_dir=str(run_dir)))


# ------------------------------------------------------------------------------------- QEC-01
def _check(nb: Any) -> None:
    assert "environment_drift" in nb.contributions
    assert "T3" in nb.excluded["fusion_failure"]
    assert "fusion_failure" not in nb.contributions
    assert 0.0 <= nb.ideal.value <= 1.0


def test_bug_qec_01_environment_drift_works_at_t3(tmp_path: Path) -> None:
    _check(
        noise_budget(_backend(tmp_path), _hh(), _p0, shots=50, groups=["environment_drift", "fusion_failure"])
    )


@pytest.mark.slow
def test_bug_qec_01_default_groups_work_at_t3(tmp_path: Path) -> None:
    _check(noise_budget(_backend(tmp_path, "literature_2026"), _hh(), _p0, shots=50))


def test_bug_qec_01_a_fixed_environment_removes_the_drift(tmp_path: Path) -> None:
    b = _backend(tmp_path)
    env = EnvironmentModel.from_device(b.realized).nominal()
    res = b.run(_hh(), 20, 0, settings=ExecutionSettings(environment=env)).result()
    assert "environment" in res.manifest["execution_settings"]
    fixed = b.logical_error_model(environment=env)
    assert b.logical_error_model(environment=env) is fixed  # 快取 / cached
    assert b.logical_error_model() is not fixed


@pytest.mark.parametrize("tier", ["T3", "T1"])
def test_bug_qec_01_exact_probabilities_need_a_t0_program(tier: str, tmp_path: Path) -> None:
    """``shots=None`` 在抽樣的路線上曾是 AttributeError / used to be an AttributeError."""
    if tier == "T3":
        b = _backend(tmp_path)
        program: Any = _hh()
    else:
        b = VirtualBackend(P2, preset="ideal")
        program = b.compile(_hh(), CompileOptions(route="mbqc", multiplexing=4))
    with pytest.raises(BackendError, match="give a number of shots") as err:
        noise_budget(b, program, _p0, shots=None, groups=["dark_counts"])
    assert err.value.code == "BACK-E003"


def test_bug_qec_01_a_supplied_model_refuses_a_fixed_environment() -> None:
    b = VirtualBackend(P2, preset="ideal", tier="T3", logical_error_model=LogicalErrorModel.ideal(3))
    env = EnvironmentModel.from_device(b.realized).nominal()
    with pytest.raises(BackendError, match="BACK-E003"):
        b.logical_error_model(environment=env)


# ------------------------------------------------------------------------------------- QEC-04
@cache
def _above() -> Any:
    return load_device(P2, preset="ideal", overrides=ABOVE).realize(1)


def _bundles(root: Path) -> dict[str, bytes]:
    """bundle 檔案 → 內容 / bundle file → content."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.glob("*/qec/*.json")}


def test_bug_qec_04_different_models_never_share_a_bundle(tmp_path: Path) -> None:
    rd = _above()
    opts = QECOptions(d=2, shots=40, run_dir=str(tmp_path))
    det = {c: {"system_efficiency": 1.0} for c in rd.device.components if c.startswith("bf_d")}
    nominal = logical_model_for(rd, opts)
    before = _bundles(tmp_path)
    variants = [
        logical_model_for(rd, opts, det),
        logical_model_for(rd, opts, None, EnvironmentModel.from_device(rd).nominal()),
        build_logical_error_model(rd, 2, shots=40, resource="ring6", run_dir=tmp_path),
    ]
    models = [nominal, *variants[::2]]
    ids = [i for m in models for i in m.derived_from]
    assert len(ids) == len(set(ids))
    assert {k: v for k, v in _bundles(tmp_path).items() if k in before} == before
    man = json.loads((tmp_path / variants[0].derived_from[0] / "manifest.json").read_text(encoding="utf-8"))
    assert man["execution_settings"]["overrides"] == det
    # 同樣的輸入得到同樣的 id / equal inputs give equal ids
    assert logical_model_for(rd, opts).derived_from == nominal.derived_from


# ------------------------------------------------------------------------------------- QEC-09、15
@pytest.mark.parametrize(
    ("kw", "match"),
    [
        ({"decoder": "foo"}, "unknown decoder"),
        ({"distillation": "foo"}, "unknown distillation"),
        ({"shots": 0}, "shots must be a positive integer"),
    ],
)
def test_bug_qec_09_logical_model_arguments_are_checked(
    kw: dict[str, Any], match: str, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match=match):
        build_logical_error_model(_above(), 2, **{"shots": 5, "run_dir": tmp_path, **kw})


# ------------------------------------------------------------------------------------- UI-24, UI-25
@pytest.mark.parametrize("epsilon", [-1e-3, 0.0, 1.0, float("nan")])
def test_bug_ui_25_synthesis_epsilon_must_be_an_error_rate(epsilon: float, tmp_path: Path) -> None:
    rd = load_device(P2, preset="ideal").realize(0)
    with pytest.raises(ValueError, match="synthesis_epsilon"):
        build_logical_error_model(rd, 2, shots=5, run_dir=tmp_path, synthesis_epsilon=epsilon)
    qc = QuantumCircuit(1, 1).rz(0.3, 0).measure(0, 0)
    opts = QECOptions(d=2, shots=5, run_dir=str(tmp_path), synthesis_epsilon=epsilon)
    with pytest.raises(ValueError, match="epsilon"):
        VirtualBackend(P2, preset="ideal", tier="T3", qec=opts).run(qc, 5)
    assert list(tmp_path.iterdir()) == []


def test_bug_ui_24_unknown_fusion_kind_lists_the_modules(tmp_path: Path) -> None:
    rd = load_device(P2, preset="ideal").realize(0)
    with pytest.raises(ValueError, match=r"no fusion module .bogus. \(available: .*II_boosted"):
        build_logical_error_model(rd, 2, shots=5, run_dir=tmp_path, fusion_kind="bogus")
    with pytest.raises(ValueError, match="no fusion module 'bogus'"):
        device_qec_model(rd, fusion_kind="bogus")

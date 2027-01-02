"""R2 I-07（spec §18）：E1–E8 的指標經 ``VirtualBackend`` 由引擎算出；例外只有標明的元件模型性質（E7 的 M）與
記憶實驗（E8，T2 引擎）。

R2 I-07 (spec §18): the metrics of E1–E8 come from the engines through ``VirtualBackend``; the only exceptions
are the labelled component-model property (the M of E7) and the memory experiment (E8, the T2 engine).
"""

from __future__ import annotations

import ast
import traceback
from pathlib import Path
from typing import Any

import pytest

from qcsope.backends import VirtualBackend
from qcsope.engines.t1 import T1Engine
from qcsope.experiment import presets
from qcsope.experiment.presets import PRESETS, run_preset

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "qcsope" / "experiment" / "presets.py"

#: 每個 preset 只跑一點 / one point of each preset
ONE_POINT: dict[str, dict[str, Any]] = {
    "E1": {"offsets_k": (1.0,)},
    "E2": {"angles_deg": (1.0,)},
    "E3": {"alphas_db_cm": (1.0,)},
    "E4": {"bandwidths_thz": (1.0,), "points": 5},
    "E5": {"rates_hz": (1e5,)},
    "E6": {"delays_ps": (50.0,), "shots": 200},
    "E7": {"epsilons_k": (5.0,), "hom_shots": 200, "grover_shots": 0},
    "E8": {"latencies_us": (0.2,), "shots": 64},
}


class _EngineReachedError(Exception):
    """引擎被呼叫 / the engine was called."""


def _stop(*args: object, **kwargs: object) -> None:
    raise _EngineReachedError


def _files(e: BaseException) -> set[str]:
    return {Path(f.filename).relative_to(ROOT).as_posix() for f in traceback.extract_tb(e.__traceback__)
            if Path(f.filename).is_relative_to(ROOT)}  # fmt: skip


@pytest.mark.platform_b1
@pytest.mark.parametrize("pid", [p for p in PRESETS if p != "E8"])
def test_r2_i_07_t0_presets_reach_the_engine_through_virtual_backend(
    pid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from qcsope.backends import executor

    monkeypatch.setattr(executor, "detector_occupations", _stop)
    with pytest.raises(_EngineReachedError) as e:
        run_preset(pid, **ONE_POINT[pid])
    files = _files(e.value)
    assert "qcsope/backends/virtual.py" in files
    assert "qcsope/backends/lab.py" not in files


def test_r2_i_07_grover_of_e7_reaches_t1_through_virtual_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(T1Engine, "run_pattern", _stop)
    monkeypatch.setattr(presets, "_hom_bench_visibility", lambda *a: (0.9, 0.01))  # T0 已另測 / T0: see above
    with pytest.raises(_EngineReachedError) as e:
        run_preset("E7", epsilons_k=(5.0,), grover_shots=1)
    assert "qcsope/backends/virtual.py" in _files(e.value)


def test_r2_i_07_e8_runs_t2_on_the_inputs_of_the_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    from qcsope.qec import experiment

    asked: list[VirtualBackend] = []
    original = VirtualBackend.module_instruments

    def spy(self: VirtualBackend) -> Any:
        asked.append(self)
        return original(self)

    monkeypatch.setattr(VirtualBackend, "module_instruments", spy)
    monkeypatch.setattr(experiment, "build_stim_circuit", _stop)
    with pytest.raises(_EngineReachedError):
        run_preset("E8", **ONE_POINT["E8"])
    assert asked


def test_r2_i_07_the_only_model_property_is_labelled() -> None:
    r = run_preset("E7", **ONE_POINT["E7"])
    assert r.model_properties == ("indistinguishability_M",)
    assert r.to_json()["model_properties"] == ["indistinguishability_M"]
    assert set(r.model_properties) < set(r.metrics)
    r = run_preset("E6", **ONE_POINT["E6"])
    assert r.model_properties == ()


def _calls(tree: ast.AST) -> set[str]:
    return {n.func.id if isinstance(n.func, ast.Name) else n.func.attr for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name | ast.Attribute)}  # fmt: skip


def test_r2_i_07_component_models_feed_labelled_metrics_only() -> None:
    """AST：元件模型只在 ``_qd_properties`` 內求值，用到它的 preset 必須標明 ``model_properties``；preset 不直接匯入
    引擎或模擬實驗室 / AST: component models are evaluated in ``_qd_properties`` only, a preset that uses it labels
    ``model_properties``, and no preset imports an engine or the simulated lab."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    model_calls = {"build_component", "component_params", "properties"}
    assert {f.name for f in functions if _calls(f) & model_calls} == {"_qd_properties"}
    users = [f for f in functions if "_qd_properties" in _calls(f)]
    assert [f.name for f in users] == ["e7_cryo_epsilon"]
    labels = {n.value for f in users for n in ast.walk(f)
              if isinstance(n, ast.Constant) and isinstance(n.value, str)}  # fmt: skip
    assert "indistinguishability_M" in labels
    imported = {
        f"{n.module}.{a.name}" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names
    }
    assert not [m for m in imported if m.startswith("qcsope.engines") or (m.endswith(("Lab", "RealBackend"))
                and not m.endswith("MemoryLab"))]  # fmt: skip

"""SPEC-EXP-004（spec §13.3、§17）與 SPEC-ENG-012（spec §13.3、§21.1）。

* ``VirtualBackend`` 執行 ``MBQCProgram`` 時必須套用 ``ExecutionSettings``（overrides、固定環境），
  不支援的欄位明確報錯；否則 FBQC 的 noise budget 全部歸零。
* 任何可執行的程式（電路、已編譯程式、PIR）與 ``RealBackend`` 的結果都帶 ``Result.origin``，
  ``save()`` 寫出裝置與電路檔，``compile_options`` 記錄實際的編譯選項（SPEC-API-009）。

``VirtualBackend`` applies ``ExecutionSettings`` to ``MBQCProgram`` runs (unsupported fields raise);
every runnable and ``RealBackend`` results carry ``Result.origin``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cp3_helpers import P1, circuit
from fbqc_helpers import p2_backend

from qcsope.algorithms import grover
from qcsope.analysis import applicable_groups
from qcsope.analysis.noise_budget import ideal_settings
from qcsope.backends import ExecutionSettings, MockLab, RealBackend, VirtualBackend
from qcsope.compiler.compile import CompileOptions
from qcsope.errors import BackendError
from qcsope.hardware import load_device


@pytest.fixture(scope="module")
def fbqc() -> tuple[VirtualBackend, Any]:
    vb = p2_backend("literature_2026", seed=3)
    return vb, vb.compile(grover(2, "11"), CompileOptions(multiplexing=64))


def test_spec_eng_010_mbqc_chunks_do_not_depend_on_worker_count(fbqc: tuple[VirtualBackend, Any]) -> None:
    """區塊在本程序或 spawn worker 執行結果逐位元相同：每個區塊都從新的環境串流開始（spec §12.2）。
    Chunks give bit-identical results in-process and in spawned workers: every chunk starts a fresh
    environment stream."""
    vb, prog = fbqc
    saved = vb.workers
    try:
        vb.workers = 1
        one = vb.run(prog, 200, seed=5).result()
        vb.workers = 2
        two = vb.run(prog, 200, seed=5).result()
    finally:
        vb.workers = saved
    assert one.probabilities() == two.probabilities()
    assert one.accepted_fraction == two.accepted_fraction


def test_spec_exp_004_mbqc_run_applies_execution_settings(fbqc: tuple[VirtualBackend, Any]) -> None:
    vb, prog = fbqc
    full = vb.run(prog, 200, seed=1).result()
    same = vb.run(prog, 200, seed=1, settings=ExecutionSettings()).result()
    assert full.probabilities() == same.probabilities()
    rd = vb.realized
    ideal = vb.run(prog, 200, seed=1, settings=ideal_settings(rd, applicable_groups(rd))).result()
    assert ideal.probabilities() == pytest.approx({"11": 1.0}, abs=1e-9)
    assert full.probabilities()["11"] < 0.97  # 完整模型有誤差 / the full model has errors
    assert ideal.manifest["execution_settings"]["fixed_environment"] is True
    assert ideal.manifest["execution_settings"]["overrides"]
    for bad in (ExecutionSettings(fidelity={"qd_gen": "L0"}), ExecutionSettings(max_source_occupation=1)):
        with pytest.raises(BackendError) as e:
            vb.run(prog, 10, seed=1, settings=bad)
        assert e.value.code == "BACK-E003"


def test_spec_exp_004_mbqc_result_noise_budget_is_not_zero(fbqc: tuple[VirtualBackend, Any]) -> None:
    vb, prog = fbqc
    res = vb.run(prog, 150, seed=2).result()
    assert res.origin is not None
    assert res.origin.program is prog
    nb = res.noise_budget(
        metric=lambda r: float(r.probabilities().get("11", 0.0)),  # P(11 | accepted)
        groups=("distinguishability", "environment_drift"),
    )
    assert nb.ideal.value > nb.total.value + 0.02
    assert any(abs(e.value) > 0.0 for e in nb.contributions.values())


def test_spec_eng_012_origin_for_compiled_programs_and_pir(tmp_path: Path) -> None:
    vb = VirtualBackend(load_device(P1, preset="literature_2026"), seed=0)
    qc = circuit(("ry", (0.6,)))
    prog = vb.compile(qc, CompileOptions(detection_window_s=2e-9))
    for runnable in (qc, prog, prog.physical_ir):
        res = vb.run(runnable, 300, seed=4).result()
        assert res.origin is not None, type(runnable)
        assert res.origin.program is runnable
    res = vb.run(prog, 300, seed=4).result()
    assert res.manifest["compile_options"]["detection_window_s"] == 2e-9
    assert vb.run(qc, 10).result().manifest["compile_options"]["optimization_level"] == 1
    tomo = res.tomography("state", shots=None)
    assert tomo is not None
    out = res.save(tmp_path / "run")
    for name in ("device.qhdl.yaml", "realized_device.json", "circuit.json"):
        assert (out / name).is_file(), name
    pir_res = vb.run(prog.physical_ir, 50, seed=4).result()
    assert pir_res.origin is not None
    assert pir_res.origin.circuit is None
    with pytest.raises(ValueError, match="PIR"):
        pir_res.tomography("state")


def test_spec_eng_012_real_backend_results_have_an_origin(tmp_path: Path) -> None:
    device = load_device(P1, preset="literature_2026")
    rb = RealBackend(device, MockLab(device, seed=3).drivers, seed=3)
    qc = circuit(("ry", (0.4,)))
    res = rb.run(qc, 200).result()
    assert res.origin is not None
    assert res.origin.backend is rb
    assert isinstance(res.origin.noise_backend, VirtualBackend)  # 數位分身 / the digital twin
    nb = res.noise_budget(shots=None, groups=("phase_error",))
    assert "digital twin" in nb.metric
    out = res.save(tmp_path / "lab")
    assert (out / "circuit.json").is_file()
    assert json.loads((out / "results.json").read_text(encoding="utf-8"))["estimates"]
    # 真實機器的實體未知：realized_device.json 寫數位分身的控制模型並標明角色 / the real machine's
    # instance is unknown: realized_device.json holds the twin's control model, marked as such
    rd_json = json.loads((out / "realized_device.json").read_text(encoding="utf-8"))
    assert rd_json["role"] == "control_model"
    assert rd_json["schema"] == "qcsope.realized_device/0.1"
    # 精確 tomography 只有模擬器能做：明確報 BACK-E003，不是 AttributeError / exact tomography needs a
    # simulator: a clear BACK-E003, not an AttributeError
    with pytest.raises(BackendError) as e:
        res.tomography("state", shots=None)
    assert e.value.code == "BACK-E003"
    assert res.tomography("state", shots=200) is not None


def test_spec_eng_012_resumable_results_have_origin_and_rerun(tmp_path: Path) -> None:
    from qcsope.backends.longrun import resume, run_resumable

    vb = p2_backend("ideal", seed=2)
    qc = grover(2, "11")
    opts = CompileOptions(multiplexing=64)
    out = tmp_path / "job"
    assert run_resumable(vb, qc, 8, out, seed=1, options=opts, chunk_shots=4, stop_after_chunks=1) is None
    res = resume(out)
    assert res is not None
    assert res.origin is not None
    assert res.origin.circuit is not None
    assert res.origin.shots == 8
    assert res.rerun is not None
    full = run_resumable(vb, qc, 4, tmp_path / "job2", seed=1, options=opts, chunk_shots=4)
    assert full is not None
    assert full.origin is not None
    assert full.origin.backend is vb
    saved = full.save(tmp_path / "bundle")
    assert json.loads((saved / "realized_device.json").read_text(encoding="utf-8"))["role"] == "instance"

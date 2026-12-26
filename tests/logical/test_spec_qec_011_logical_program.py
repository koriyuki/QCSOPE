"""SPEC-QEC-011／ENG-021／EXP-006：``LogicalProgram`` 在 T3 執行 P2 的 Solovay–Kitaev 電路、有
``trace()`` 與 ``rerun``；T3 結果的 ``resources`` 是邏輯資源報告；T3 不靜默丟棄 ExecutionSettings。

SPEC-QEC-011 / ENG-021 / EXP-006: a ``LogicalProgram`` runs P2's Solovay–Kitaev circuit at T3 and has
``trace()`` and ``rerun``; a T3 result's ``resources`` is the logical resource report; T3 never
silently drops ExecutionSettings (spec §9.5, §10.1, §13.3, §15, §17).
"""

from __future__ import annotations

import pytest
from logical_helpers import SHOTS, device, model, run_dir, t3_backend

import qcsope.backends.t3 as t3_mod
from qcsope.backends import ExecutionSettings
from qcsope.compiler import CompileOptions, LogicalProgram, QECOptions
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.logical import LogicalResourceReport


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="qec011")
    qc.h(0)
    qc.rz(0.3, 0)  # Solovay–Kitaev
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _prog(*, supplied: bool = True) -> tuple[object, LogicalProgram]:
    be = t3_backend(supplied=supplied)
    assert be.qec is not None
    prog = be.compile(_circuit(), CompileOptions(qec=be.qec))
    assert isinstance(prog, LogicalProgram)
    return be, prog


def test_spec_qec_011_t3_runs_the_synthesized_clifford_t_circuit() -> None:
    be, prog = _prog()
    res = be.run(prog, 200, seed=3).result()  # type: ignore[attr-defined]
    # 執行的 T 數就是 P2 的 T 數（以前以 3 log2(1/ε) 公式另算）/ the run's T count is P2's
    assert res.manifest["resources"]["t_count"] == prog.summary()["t_count"] == prog.clifford_t.t_count
    syn = res.manifest["synthesis"]
    assert syn["method"] == "solovay_kitaev"
    assert syn["t_count"] == prog.clifford_t.t_count
    assert syn["synthesis_error"] == prog.clifford_t.synthesis_error
    # 原始 op 對應：每個降階操作都指回邏輯電路 / every lowered op maps back to the logical circuit
    low, origin = t3_mod.lowered(prog.ir, prog.clifford_t)
    assert len(origin) == len(low.ops)
    assert set(origin) <= set(range(len(prog.ir.ops)))
    assert origin == tuple(sorted(origin))


def test_spec_eng_021_t3_resources_are_the_logical_report() -> None:
    be, prog = _prog()
    res = be.run(prog, 50, seed=1).result()  # type: ignore[attr-defined]
    rep = res.resources
    assert isinstance(rep, LogicalResourceReport)
    assert rep.to_json() == res.manifest["resources"]
    assert rep.logical_qubits == 2
    assert rep.photons > 0
    assert rep.fusions > 0
    assert rep.resource_states > 0
    assert rep.machine_time_s > 0
    assert rep.t_count == prog.clifford_t.t_count
    # 純 T3 後端（電路）同樣 / the plain T3 backend (circuits) too
    r2 = t3_backend().run(_circuit(), 50, seed=1).result()
    assert isinstance(r2.resources, LogicalResourceReport)
    assert r2.resources.photons > 0


def test_spec_qec_011_logical_program_trace_expands_to_t0() -> None:
    _be, prog = _prog()
    tr = prog.trace(2)  # cx
    assert tr.logical_op_index == 2
    assert tr.logical_op == "cx"
    steps = tr.approximations
    # 從 T0 一路接到 T3，最後一步是邏輯通道（spec §9.5 規則 3）/ contiguous from T0 to T3, ending in
    # the logical channel
    assert steps[0].from_tier == "T0"
    assert steps[-1].to_tier == "T3"
    assert steps[-1].method == "logical_channel"
    order = ["T0", "T1", "T2", "T3"]
    assert all(order.index(a.to_tier) >= order.index(a.from_tier) for a in steps)
    assert {a.to_tier for a in steps} >= {"T1", "T2", "T3"}
    assert tr.components
    assert tr.instrument_hashes
    with pytest.raises(LookupError):
        prog.trace(99)


def test_spec_qec_011_logical_runs_have_rerun_on_fresh_instances(monkeypatch: pytest.MonkeyPatch) -> None:
    be, prog = _prog(supplied=False)
    seen: list[object] = []

    def fake(rd: object, qec: QECOptions, overrides: object = None, *, known: object) -> object:
        seen.append(rd)
        return model()

    monkeypatch.setattr(t3_mod, "logical_model_for", fake)
    res = be.run(prog, 20, seed=1).result()  # type: ignore[attr-defined]
    assert res.rerun is not None
    assert seen == [be.realized]  # type: ignore[attr-defined]
    seen.clear()
    r5 = res.rerun(5)
    # 另一個實體推導自己的邏輯錯誤模型，不沿用名目實體的快取 / the other instance derives its own model
    assert len(seen) == 1
    assert seen[0] is not be.realized  # type: ignore[attr-defined]
    assert sum(r5.counts.values()) == 20
    r_t3 = be.run(_circuit(), 20, seed=1).result()  # type: ignore[attr-defined]
    assert r_t3.rerun is not None


def test_spec_exp_006_t3_applies_overrides_and_rejects_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    be, prog = _prog(supplied=False)
    got: list[object] = []

    def fake(rd: object, qec: QECOptions, overrides: object = None, *, known: object) -> object:
        got.append(overrides)
        return model()

    monkeypatch.setattr(t3_mod, "logical_model_for", fake)
    ov = {"bf_d10": {"system_efficiency": 1.0}}
    res = be.run(prog, 20, seed=1, settings=ExecutionSettings(overrides=ov)).result()  # type: ignore[attr-defined]
    assert got == [ov]
    assert res.manifest["execution_settings"] == {"overrides": ov}
    for bad in (ExecutionSettings(fidelity={"bf_d10": "L0"}), ExecutionSettings(spectral_bins=4)):
        with pytest.raises(BackendError) as ei:
            be.run(prog, 20, seed=1, settings=bad)  # type: ignore[attr-defined]
        assert ei.value.code == "BACK-E003"


def test_spec_qec_011_compile_logical_keeps_compile_model() -> None:
    from qcsope.compiler import compile

    rd = device().realize(1)
    prog = compile(_circuit(), rd, CompileOptions(qec=QECOptions(d=3, shots=SHOTS, run_dir=run_dir())))
    assert isinstance(prog, LogicalProgram)
    assert prog.model is not None
    assert prog.model.instance_id != rd.instance_id  # 已知模型，不是實體 / the known model


def test_spec_api_018_t3_circuit_run_records_backend_qec() -> None:
    be = t3_backend()
    res = be.run(_circuit(), 20, seed=1).result()
    assert res.manifest["compile_options"]["qec"]["d"] == be.qec.d  # type: ignore[union-attr]
    assert res.manifest["compile_options"]["qec"]["shots"] == SHOTS

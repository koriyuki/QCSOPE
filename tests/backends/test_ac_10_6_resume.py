"""AC-10.6：中斷續跑，同 seed 時與一次跑完位元相同（spec §12.2、§21.1 progress.json）。

AC-10.6: an interrupted run resumed from its bundle is bit-identical to an uninterrupted run with the
same seed.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import p2_backend

from qcsope.algorithms import shor_circuit
from qcsope.backends import VirtualBackend, resume, run_resumable
from qcsope.backends.longrun import merge_t1_results, read_progress, t1_from_json, t1_to_json
from qcsope.cli import main
from qcsope.compiler.compile import CompileOptions
from qcsope.errors import BackendError
from qcsope.frontend import LogicalIR

OPTS = CompileOptions(multiplexing=64)


@cache
def _vb() -> VirtualBackend:
    return p2_backend("ideal", seed=3)  # type: ignore[no-any-return]


def _qc() -> LogicalIR:
    return shor_circuit(15, 7, "compiled").to_ir()


def _same(a: object, b: object) -> None:
    ra, rb = a, b
    assert ra is not None
    assert rb is not None
    assert ra.counts == rb.counts  # type: ignore[attr-defined]
    assert ra.weights == rb.weights  # type: ignore[attr-defined]
    assert ra.shot_classes == rb.shot_classes  # type: ignore[attr-defined]
    for k in ("accepted_fraction", "accepted_fraction_sigma", "effective_samples", "presurvival"):
        assert ra.manifest[k] == rb.manifest[k], k  # type: ignore[attr-defined]


def test_ac_10_6_resume_at_half_is_bit_identical(tmp_path: Path) -> None:
    full = run_resumable(_vb(), _qc(), 24, tmp_path / "full", seed=5, options=OPTS, chunk_shots=4)
    assert full is not None
    assert full.manifest["resumable"] is True
    assert full.manifest["chunks"] == 6
    assert full.manifest["resumed"] is False
    # 在 50 % 時中斷 / interrupt at 50 %
    part = run_resumable(
        _vb(), _qc(), 24, tmp_path / "cut", seed=5, options=OPTS, chunk_shots=4, stop_after_chunks=3
    )
    assert part is None
    prog = read_progress(tmp_path / "cut")
    assert prog["status"] == "interrupted"
    assert prog["chunks_done"] == 3
    assert prog["chunks_total"] == 6
    assert prog["shots_done"] == 12
    job = json.loads((tmp_path / "cut" / "job.json").read_text("utf-8"))
    assert job["schema"] == "qcsope.job/0.1"
    assert job["seed"] == 5
    res = resume(tmp_path / "cut")
    assert res is not None
    assert res.manifest["resumed"] is True
    assert read_progress(tmp_path / "cut")["status"] == "done"
    _same(full, res)


def test_ac_10_6_resume_twice_and_cli(tmp_path: Path) -> None:
    """中斷兩次再以 CLI 完成，並寫出 run bundle / interrupt twice, finish through the CLI."""
    ref = run_resumable(_vb(), _qc(), 10, tmp_path / "ref", seed=8, options=OPTS, chunk_shots=3)
    b = tmp_path / "runs" / "shor-run"
    assert (
        run_resumable(_vb(), _qc(), 10, b, seed=8, options=OPTS, chunk_shots=3, stop_after_chunks=1) is None
    )
    assert resume(b, stop_after_chunks=1) is None
    assert read_progress(b)["chunks_done"] == 2
    assert main(["resume", str(b)]) == 0
    manifest = json.loads((b / "manifest.json").read_text("utf-8"))
    results = json.loads((b / "results.json").read_text("utf-8"))
    assert manifest["compiled_with_known_answer"] is True
    assert manifest["resumed"] is True
    assert ref is not None
    assert results["counts"] == ref.counts


def test_ac_10_6_same_seed_is_deterministic(tmp_path: Path) -> None:
    """同 seed、同區塊大小 → 位元相同（區塊大小寫入 job.json，續跑沿用）。
    Same seed and chunk size → bit-identical (the chunk size is stored in job.json for resuming)."""
    a = run_resumable(_vb(), _qc(), 8, tmp_path / "a", seed=1, options=OPTS, chunk_shots=4)
    b = run_resumable(_vb(), _qc(), 8, tmp_path / "b", seed=1, options=OPTS, chunk_shots=4)
    assert a is not None
    assert b is not None
    assert a.counts == b.counts
    assert a.weights == b.weights


def test_t1_json_round_trip_and_merge() -> None:
    res = _vb().run_t1(_vb().compile(_qc(), OPTS), 3, 2, condition_on_fusions=True)
    back = t1_from_json(json.loads(json.dumps(t1_to_json(res))))
    assert back.counts == res.counts
    assert back.weights == res.weights
    assert back.presurvival == res.presurvival
    m = merge_t1_results([back, back])
    assert m.shots == 2 * res.shots
    assert m.accepted_fraction == pytest.approx(res.accepted_fraction)
    with pytest.raises(ValueError, match="no chunks"):
        merge_t1_results([])


def test_resume_rejects_bad_inputs(tmp_path: Path) -> None:
    with pytest.raises(BackendError, match=r"job\.json"):
        resume(tmp_path)
    with pytest.raises(BackendError, match="positive"):
        run_resumable(_vb(), _qc(), 0, tmp_path / "x")
    # 改過的 job：PIR 不同 → 拒絕續跑 / a tampered job: the PIR differs → refused
    assert (
        run_resumable(
            _vb(), _qc(), 4, tmp_path / "t", seed=1, options=OPTS, chunk_shots=2, stop_after_chunks=1
        )
        is None
    )
    job_path = tmp_path / "t" / "job.json"
    job = json.loads(job_path.read_text("utf-8"))
    job["pir_sha256"] = "0" * 64
    job_path.write_text(json.dumps(job), "utf-8")
    with pytest.raises(BackendError, match="PIR"):
        resume(tmp_path / "t")


def test_logical_ir_from_json_round_trip() -> None:
    ir = shor_circuit(15, 7, "iterative").to_ir()
    back = LogicalIR.from_json(json.loads(ir.dumps()))
    assert back == ir
    assert back.metadata == ir.metadata


def test_log_domain_weights_survive_underflow() -> None:
    """約 2000 個 fusion 的權重乘積會下溢；以 e^scale 為單位儲存，對數接受率仍正確，合併時換單位。
    Products over ~2000 fusions underflow; weights are stored in units of e^scale, the log accepted
    fraction stays exact, and merging converts units."""
    from qcsope.engines.t1 import T1Result

    a = T1Result(
        {"0": 1, "1": 1}, 4, {}, 3, (), 0.0, {"0": 1.0, "1": 0.5}, 1.25, {"0": 1.0, "1": 0.25}, -800.0, -900.0
    )
    b = T1Result({"0": 1}, 2, {}, 3, (), 0.0, {"0": 1.0}, 1.0, {"0": 1.0}, -800.0, -901.0)
    assert a.accepted_fraction == 0.0  # 浮點下溢 / float underflow
    assert a.log_accepted_fraction() == pytest.approx(-1700.0 + np.log(1.5 / 4))
    assert a.conditional(["0"])[0] == pytest.approx(1.0 / 1.5)
    m = merge_t1_results([a, b])
    assert m.log_weight_scale == -900.0
    assert m.weights is not None
    assert m.weights["0"] == pytest.approx(1.0 + np.exp(-1.0))
    assert m.log_accepted_fraction() == pytest.approx(-1700.0 + np.log((1.5 + np.exp(-1.0)) / 6))
    back = t1_from_json(json.loads(json.dumps(t1_to_json(m))))
    assert back.log_weight_scale == m.log_weight_scale
    assert back.log_presurvival == m.log_presurvival


def test_spec_eng_010_t1_chunks_run_in_worker_processes(tmp_path: Path) -> None:
    """T1／長時間執行的區塊可在 spawn worker 中平行執行；結果與 worker 數無關（位元相同，spec §12.2）。
    T1 / long-run chunks run in spawned worker processes; the result does not depend on the number of
    workers (bit-identical)."""
    import qcsope.backends.longrun as lr

    serial = run_resumable(_vb(), _qc(), 12, tmp_path / "serial", seed=4, options=OPTS, chunk_shots=4)
    calls: list[int] = []
    orig = lr.resolve_workers

    def spy(workers, n_jobs, first_s):  # type: ignore[no-untyped-def]
        calls.append(orig(workers, n_jobs, first_s))
        return calls[-1]

    vb2 = replace_workers(_vb(), 2)
    lr.resolve_workers = spy  # type: ignore[assignment]
    try:
        par = run_resumable(vb2, _qc(), 12, tmp_path / "par", seed=4, options=OPTS, chunk_shots=4)
    finally:
        lr.resolve_workers = orig  # type: ignore[assignment]
    assert calls == [2]  # 兩個剩餘區塊交給 2 個 worker / the two remaining chunks went to 2 workers
    _same(serial, par)


def replace_workers(vb: VirtualBackend, workers: int) -> VirtualBackend:
    """同一個裝置實體、不同 worker 數的後端 / the same instance with another worker count."""
    import copy

    out = copy.copy(vb)
    out.workers = workers
    return out


def test_spec_eng_016_settings_runs_are_checkpointed_and_resume(tmp_path: Path) -> None:
    """帶 ``ExecutionSettings`` 的 T1 執行也走可續跑的區塊串流：settings 記在 job.json，中斷後續跑與
    一次跑完位元相同，且與 ``VirtualBackend.run(settings=)`` 相同（spec §12.2）。
    T1 runs with ``ExecutionSettings`` use the resumable chunk streams too: the settings go into
    job.json, a resumed run is bit-identical to an uninterrupted one and to ``run(settings=)``."""
    from qcsope.backends.executor import ExecutionSettings

    st = ExecutionSettings(overrides={"fz_d1a": {"system_efficiency": 1.0}})
    vb = _vb()
    assert "fz_d1a" in vb.device.components
    full = run_resumable(vb, _qc(), 12, tmp_path / "full", seed=6, options=OPTS, chunk_shots=4, settings=st)
    b = tmp_path / "part"
    assert (
        run_resumable(vb, _qc(), 12, b, seed=6, options=OPTS, chunk_shots=4, settings=st, stop_after_chunks=1)
        is None
    )
    job = json.loads((b / "job.json").read_text("utf-8"))
    assert job["settings"]["overrides"] == {"fz_d1a": {"system_efficiency": 1.0}}
    _same(full, resume(b))
    assert full is not None
    assert full.manifest["execution_settings"]["overrides"] == {"fz_d1a": {"system_efficiency": 1.0}}

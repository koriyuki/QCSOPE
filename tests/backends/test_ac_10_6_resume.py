"""AC-10.6：中斷續跑，同 seed 時與一次跑完位元相同（spec §12.2、§21.1 progress.json）。

AC-10.6: an interrupted run resumed from its bundle is bit-identical to an uninterrupted run with the
same seed.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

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

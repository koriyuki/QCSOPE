"""E-06：可續跑執行與檢查點 bundle 的 manifest 也記錄編譯選項（spec §21.1）。

E-06: the manifests of resumable runs and of checkpoint bundles record the compile options (spec §21.1).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fbqc_helpers import bell, p2_backend

from qcsope.analysis.what_if import load_bundle_run
from qcsope.backends.longrun import resume, run_resumable
from qcsope.compiler.compile import CompileOptions

OPTS = CompileOptions(multiplexing=64)


def _saved(bundle: Path) -> object:
    return json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))["compile_options"]


def test_r2_e_06_resumable_and_resumed_runs(tmp_path: Path) -> None:
    b = p2_backend("ideal")
    want = b.run(b.compile(bell(), OPTS), 50, seed=1).result().manifest["compile_options"]
    assert want == OPTS.to_json()
    whole = run_resumable(b, bell(), 100, tmp_path / "a", options=OPTS, chunk_shots=50)
    assert whole is not None
    assert whole.manifest["compile_options"] == want == _saved(tmp_path / "a")
    assert (
        run_resumable(b, bell(), 100, tmp_path / "b", options=OPTS, chunk_shots=50, stop_after_chunks=1)
        is None
    )
    done = resume(tmp_path / "b")
    assert done is not None
    assert done.manifest["compile_options"] == want == _saved(tmp_path / "b")
    # 由 bundle 重跑（qcsope budget）得到同一個程式 / a re-run from the bundle compiles the same program
    assert load_bundle_run(tmp_path / "b").program.multiplexing == 64


def test_r2_e_06_automatic_checkpoint_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QCSOPE_RUNS_DIR", str(tmp_path))
    b = p2_backend("ideal")
    b.checkpoint_every_s = 1e-9
    r = b.run(b.compile(bell(), OPTS), 130, seed=1).result()
    (bundle,) = tmp_path.iterdir()
    assert _saved(bundle) == r.manifest["compile_options"] == OPTS.to_json()

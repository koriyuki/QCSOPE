"""SPEC-ENG-016：``VirtualBackend.run()`` 依 ``checkpoint_every_s`` 存檔、續跑帶 calibration、
``TimingController`` 回到 spec §12.3 的四個抽象方法。

SPEC-ENG-016: ``VirtualBackend.run()`` checkpoints every ``checkpoint_every_s``, resumable runs keep
calibration overlays, and ``TimingController`` is back to the four abstract methods of spec §12.3.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from fbqc_helpers import bell, p2_backend

from qcsope.backends import resume, run_resumable
from qcsope.backends.drivers import TimingController
from qcsope.backends.longrun import RUN_CHUNK_SHOTS, read_progress, runs_dir
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.pir import PhysicalIR
from qcsope.compiler.schedule import FFRule
from qcsope.hardware.overlays import Overlay

OPTS = CompileOptions(multiplexing=4)


def test_spec_eng_016_timing_controller_abc() -> None:
    assert TimingController.__abstractmethods__ == frozenset(
        {"configure_sequence", "load_feedforward", "trigger", "synchronize"}
    )

    class Minimal(TimingController):
        def configure_sequence(self, pir: PhysicalIR) -> None:
            del pir

        def load_feedforward(self, rules: Sequence[FFRule]) -> None:
            del rules

        def trigger(self, n_shots: int = 1) -> None:
            del n_shots

        def synchronize(self) -> None:
            pass

    t = Minimal()  # 只實作 spec 的四個方法即可建立 / the four spec methods suffice
    ident: Mapping[str, str] = t.identify()
    assert ident == {"lab": "Minimal"}
    t.wait(0.0)


def test_spec_eng_016_run_writes_checkpoints(tmp_path: Path) -> None:
    vb = p2_backend("ideal", seed=2)
    prog = vb.compile(bell(), OPTS)
    shots = 2 * RUN_CHUNK_SHOTS + 5
    # 預設間隔（600 s）下短的執行不寫檔 / a short run writes nothing at the default interval
    before = set(runs_dir().iterdir()) if runs_dir().exists() else set()
    quiet = vb.run(prog, shots, seed=4).result()
    assert "checkpoint_bundle" not in quiet.manifest
    assert (set(runs_dir().iterdir()) if runs_dir().exists() else set()) == before
    # 間隔 0：每個區塊後都存檔，bundle 可以續跑 / interval 0: a checkpoint after every chunk
    vb.checkpoint_every_s = 0.0
    res = vb.run(prog, shots, seed=4).result()
    bundle = Path(res.manifest["checkpoint_bundle"])
    assert bundle.parent == runs_dir()
    assert os.environ["QCSOPE_RUNS_DIR"] == str(runs_dir())  # 測試用暫存目錄 / temp dir in tests
    prog_doc = read_progress(bundle)
    assert prog_doc["status"] == "done"
    assert prog_doc["chunks_done"] == 3
    assert json.loads((bundle / "job.json").read_text("utf-8"))["chunk_shots"] == RUN_CHUNK_SHOTS
    # 與不存檔的執行、以及 run_resumable 位元相同 / bit-identical to the quiet run and run_resumable
    assert res.counts == quiet.counts
    ref = run_resumable(
        vb, bell(), shots, tmp_path / "ref", seed=4, options=OPTS, chunk_shots=RUN_CHUNK_SHOTS
    )
    assert ref is not None
    assert ref.counts == res.counts
    again = resume(bundle)
    assert again is not None
    assert again.counts == res.counts


def test_spec_eng_016_resumable_keeps_calibration(tmp_path: Path) -> None:
    vb = p2_backend("ideal", seed=2)
    entry = {"value": 0.2, "uncertainty": 0.01, "calibrated_at": "2026-12-01T00:00:00Z", "routine": "test"}
    ov = Overlay("calibration", {"fz_d1a.system_efficiency": entry}, source="<test>")
    vb._calibration = (ov,)
    vb.configure(vb.device)
    assert vb.realized.resolve("fz_d1a.system_efficiency").value_si == 0.2
    full = run_resumable(vb, bell(), 12, tmp_path / "full", seed=3, options=OPTS, chunk_shots=4)
    cut = run_resumable(
        vb, bell(), 12, tmp_path / "cut", seed=3, options=OPTS, chunk_shots=4, stop_after_chunks=1
    )
    assert cut is None
    job = json.loads((tmp_path / "cut" / "job.json").read_text("utf-8"))
    assert job["backend"]["calibration"][0]["entries"] == {"fz_d1a.system_efficiency": entry}
    res = resume(tmp_path / "cut")
    assert full is not None
    assert res is not None
    assert res.counts == full.counts
    assert res.manifest["accepted_fraction"] == full.manifest["accepted_fraction"]

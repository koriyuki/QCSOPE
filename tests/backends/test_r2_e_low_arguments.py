"""R2-E-10、E-11、E-15、E-16、E-17、E-19：後端的引數、工作編號、實驗室與 worker。

R2-E-10, E-11, E-15, E-16, E-17, E-19: backend arguments, job ids, labs and workers.
"""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import bell, p2_device

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.executor import spawned
from qcsope.backends.lab import SimulatedLab
from qcsope.backends.longrun import resume, run_resumable
from qcsope.backends.mocklab import MockLab
from qcsope.backends.real import RealBackend
from qcsope.calibration.session import LabSession
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.qec import memory_experiment
from qcsope.results.events import CAUSE_UNKNOWN

ROOT = Path(__file__).resolve().parents[2]
P1 = ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml"
BENCH = ROOT / "devices/photonic/p1_lab_bench.qhdl.yaml"
H = QuantumCircuit(1, 1, name="h").h(0).measure(0, 0)
NAN = float("nan")


def _refused(fn: Any, word: str) -> None:
    with pytest.raises(BackendError, match=word) as err:
        fn()
    assert err.value.code == "BACK-E003"


# ------------------------------------------------------------------------------------- E-10
def test_r2_e_10_job_ids_differ() -> None:
    b = VirtualBackend(P1, preset="ideal")
    assert len({b.run(H, 1).id for _ in range(20)}) == 20


# ------------------------------------------------------------------------------------- E-11
def test_r2_e_11_real_backend_takes_a_mock_lab() -> None:
    """spec §12.4：``RealBackend(device, drivers=MockLab(...))``；後端只留下驅動 / the backend keeps the
    drivers only."""
    dev = load_device(BENCH, preset="literature_2026")
    lab = MockLab(dev, seed=1)
    b = RealBackend(dev, drivers=lab)
    assert b.drivers is lab.drivers
    assert not any(v is lab for v in vars(b).values())
    assert b.run(H, 50).result().manifest["source"] == "mocklab"
    for bad in (None, object(), "MockLab"):
        _refused(lambda bad=bad: RealBackend(dev, drivers=bad), "DriverSet")


# ------------------------------------------------------------------------------------- E-15
def test_r2_e_15_drivers_do_not_tell_the_cause_of_a_click() -> None:
    dev = load_device(BENCH, preset="literature_2026")
    for lab in (MockLab(dev, seed=1), SimulatedLab(dev.realize(0))):
        b = RealBackend(dev, lab.drivers)
        res = b.run(H, 2000).result()
        assert res.events is not None
        assert len(res.events) > 0
        for tags in (lab.drivers.detectors.get_timestamps(), res.events):
            assert set(tags.true_cause.tolist()) == {CAUSE_UNKNOWN}
        assert res.accepted_fraction > 0.0  # 解碼不需要它 / decoding does not need it


# ------------------------------------------------------------------------------------- E-16
def test_r2_e_16_argument_order_of_the_spec() -> None:
    """spec §12.2：device、preset、tier、seed、workers、cache_dir、checkpoint_every_s；其餘只能用關鍵字 / the rest is
    keyword-only."""
    params = list(inspect.signature(VirtualBackend).parameters.values())
    order = [p.name for p in params if p.kind is p.POSITIONAL_OR_KEYWORD]
    assert order == ["device", "preset", "tier", "seed", "workers", "cache_dir", "checkpoint_every_s"]
    assert {p.name for p in params if p.kind is p.KEYWORD_ONLY} == {
        "env_batches", "keep_events", "fabrication", "calibration", "sampling", "qec", "logical_error_model",
    }  # fmt: skip
    b = VirtualBackend(P1, "ideal", "auto", 3, 2, False, 30.0)
    assert (b.seed, b.workers, b.cache_dir, b.checkpoint_every_s, b.env_batches) == (3, 2, False, 30.0, 16)


@pytest.mark.parametrize(
    ("name", "bad"),
    [
        *(("sampling", v) for v in ("bogus", None)),
        *(("fabrication", v) for v in ("bogus", "")),
        *(("env_batches", v) for v in (0, -1, 2.5, True, "4")),
        *(("checkpoint_every_s", v) for v in (NAN, -1.0, "60", None)),
        *(("seed", v) for v in (1.7, True, "1", -1, NAN)),
    ],
)
def test_r2_e_16_bad_options_are_refused(name: str, bad: Any) -> None:
    _refused(lambda: VirtualBackend(P1, preset="ideal", **{name: bad}), name)


def test_r2_e_16_settings_with_no_environment_batch_are_refused() -> None:
    b = VirtualBackend(P1, preset="ideal")
    _refused(lambda: b.run(H, 5, settings=ExecutionSettings(env_batches=0)), "env_batches")
    assert VirtualBackend(P1, preset="ideal", checkpoint_every_s=float("inf")).run(H, 5).result().n_shots == 5


# ------------------------------------------------------------------------------------- E-17
@pytest.mark.parametrize("shots", [4.9, "8", True, 0, -3, NAN])
def test_r2_e_17_shots_are_not_coerced(shots: Any, tmp_path: Path) -> None:
    dev = load_device(BENCH, preset="literature_2026")
    _refused(lambda: RealBackend(dev, MockLab(dev)).run(H, shots), "shots")
    t1 = VirtualBackend(p2_device("ideal").device, tier="T1")
    _refused(lambda: run_resumable(t1, bell(), shots, tmp_path / "r"), "shots")
    _refused(lambda: run_resumable(t1, bell(), 8, tmp_path / "r", chunk_shots=shots), "chunk_shots")
    assert not (tmp_path / "r").exists()


@pytest.mark.parametrize("seed", [1.7, "1", True, -1])
def test_r2_e_17_seeds_are_not_coerced(seed: Any, tmp_path: Path) -> None:
    dev = load_device(BENCH, preset="literature_2026")
    lab = MockLab(dev)
    _refused(lambda: RealBackend(dev, lab, seed=seed), "seed")
    _refused(lambda: RealBackend(dev, lab).run(H, 5, seed), "seed")
    _refused(lambda: VirtualBackend(P1, preset="ideal").run(H, 5, seed), "seed")
    _refused(lambda: MockLab(dev, seed=seed), "seed")
    t1 = VirtualBackend(p2_device("ideal").device, tier="T1")
    _refused(lambda: run_resumable(t1, bell(), 8, tmp_path / "r", seed=seed), "seed")
    assert not (tmp_path / "r").exists()


def test_r2_e_17_numpy_integers_still_work(tmp_path: Path) -> None:
    b = VirtualBackend(P1, preset="ideal", seed=np.int64(3))  # type: ignore[arg-type]
    a = b.run(H, np.int32(20), np.uint8(4)).result()  # type: ignore[arg-type]
    assert a.counts == b.run(H, 20, 4).result().counts
    _refused(lambda: resume(tmp_path, checkpoint_every_s=NAN), "checkpoint_every_s")


@pytest.mark.parametrize("bad", [1.7, "1", True, -1])
def test_r2_e_17_other_entry_points_do_not_coerce_either(bad: Any) -> None:
    dev = load_device(BENCH, preset="literature_2026")
    rd = dev.realize(0)
    _refused(lambda: SimulatedLab(rd, seed=bad), "seed")
    lab = SimulatedLab(rd)
    _refused(lambda: LabSession(lab.drivers, rd.known()).measure(["qd0"], ["spd_t"], {}, bad), "shots")
    fbqc = p2_device("ideal")
    with pytest.raises(ValueError, match="shots"):
        memory_experiment(fbqc, 3, 3, bad)
    with pytest.raises(ValueError, match="seed"):
        memory_experiment(fbqc, 3, 3, 4, seed=bad)
    with pytest.raises(ValueError, match="seed"):
        dev.realize(bad)
    res = VirtualBackend(P1, preset="ideal").run(H, 5).result()
    with pytest.raises(ValueError, match="n_ensemble"):
        res.model_uncertainty(bad)
    with pytest.raises(ValueError, match="seed"):
        res.model_uncertainty(2, seed=bad)
    with pytest.raises(ValueError, match="seed"):
        res.tomography("state", shots=None, seed=bad)


# ------------------------------------------------------------------------------------- E-19
def test_r2_e_19_an_interrupt_does_not_wait_for_the_workers() -> None:
    """Ctrl-C：不等 worker 做完已取走的工作（否則這裡要等一小時）/ the jobs that the workers have already taken are
    dropped; waiting for them would take an hour here."""

    def interrupted() -> None:
        with spawned(2) as run_all:
            for _ in run_all(time.sleep, [0, 3600, 3600, 3600, 3600]):
                raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        interrupted()


SCRIPT = f"""
import sys
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
{{guard}}
    print("start", file=sys.stderr)
    b = VirtualBackend({str(P1)!r}, preset="literature_2026", workers=2)
    print(b.run(QuantumCircuit(1, 1).h(0).measure(0, 0), 64).result().n_shots)
"""


def _script(tmp_path: Path, guard: str) -> subprocess.CompletedProcess[str]:
    f = tmp_path / "script.py"
    f.write_text(SCRIPT.format(guard=guard), encoding="utf-8")
    path = os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])
    env = {**os.environ, "PYTHONPATH": path, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, str(f)], capture_output=True, encoding="utf-8", env=env, cwd=tmp_path, timeout=300
    )


def test_r2_e_19_an_unguarded_script_gets_one_error(tmp_path: Path) -> None:
    """以前每個 worker 都重跑腳本、結束、再被取代，永遠不停 / workers used to re-run the script, die and be replaced
    without end."""
    out = _script(tmp_path, "if True:")
    assert out.returncode == 1
    assert out.stderr.count("start") == 1
    assert out.stderr.count("Traceback") == 1
    assert "ValueError" in out.stderr
    assert "__main__" in out.stderr


def test_r2_e_19_a_guarded_script_runs(tmp_path: Path) -> None:
    out = _script(tmp_path, "if __name__ == '__main__':")
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["64"]


def test_r2_e_19_workers_that_die_end_the_run_with_one_error(tmp_path: Path) -> None:
    """有保護、但在保護之外執行的腳本：worker 一啟動就結束 / a script with a guard that runs outside it: the
    workers die at once."""
    out = _script(tmp_path, "if __name__ == '__main__':\n    pass\nif True:")
    assert out.returncode == 1
    assert "BACK-E003" in out.stderr
    assert "a parallel worker ended before finishing its work" in out.stderr

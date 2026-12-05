"""SPEC-ENG-010（spec §12.2）：``VirtualBackend`` 的 ``workers``（multiprocessing）與 ``cache_dir``。

SPEC-ENG-010 (spec §12.2): ``VirtualBackend`` ``workers`` (multiprocessing) and ``cache_dir``.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from qcsope.backends import VirtualBackend
from qcsope.backends.executor import resolve_workers
from qcsope.frontend import QuantumCircuit

P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"


def _qc() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.ry(1.1, 0)
    qc.measure(0, 0)
    return qc


def test_spec_eng_010_results_do_not_depend_on_workers() -> None:
    serial = VirtualBackend(P1, seed=3, env_batches=4, workers=1).run(_qc(), 3000).result()
    parallel = VirtualBackend(P1, seed=3, env_batches=4, workers=2).run(_qc(), 3000).result()
    assert serial.manifest["env_batches"] == 4  # 確實有多個獨立批次 / there really are several batches
    assert serial.events is not None
    assert parallel.events is not None
    for f in ("shot", "detector", "t_click_s", "true_cause"):
        np.testing.assert_array_equal(getattr(serial.events, f), getattr(parallel.events, f))
    assert serial.counts == parallel.counts


def test_spec_eng_010_resolve_workers() -> None:
    assert resolve_workers("auto", 8, 0.01) == 1  # 太快：不值得 spawn / too fast to be worth spawning
    assert resolve_workers("auto", 8, 10.0) >= 1
    assert resolve_workers(4, 2, 0.0) == 2  # 不超過批數 / never more than the batches
    for bad in (0, -1, 1.5, True):
        with pytest.raises(ValueError, match="workers"):
            resolve_workers(bad, 4, 0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="workers"):
        VirtualBackend(P1, workers=0)


def test_spec_eng_010_cache_dir_caches_channel_extraction(tmp_path: Path) -> None:
    b = VirtualBackend(P1, seed=0, cache_dir=tmp_path)
    first = b.extract_measurement(_qc())
    assert len(list(tmp_path.iterdir())) == 1
    hit = VirtualBackend(P1, seed=0, cache_dir=tmp_path).extract_measurement(_qc())
    assert hit.instrument_hash() == first.instrument_hash()
    assert len(list(tmp_path.iterdir())) == 1
    p2 = VirtualBackend("devices/photonic/p2_fbqc_small.qhdl.yaml", cache_dir=tmp_path)
    assert p2.module_instruments().cache_dir == tmp_path

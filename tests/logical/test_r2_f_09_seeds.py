"""R2 F-09（spec §6.6、§16.2）：不同 seed 的執行彼此獨立；子執行不再用 ``seed + k``。

R2 F-09 (spec §6.6, §16.2): runs with different seeds are independent; sub-runs no longer use ``seed + k``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from qcsope.algorithms import shor_factor
from qcsope.analysis import tomography
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.results import DecodedShots, Result
from qcsope.rng import child_seed


class _Res:
    def __init__(self) -> None:
        self.counts = {"000": 4}  # x = 0 永遠分解不了 / x = 0 never factors
        self.manifest: dict[str, Any] = {}

    def probabilities(self) -> dict[str, float]:
        return {"000": 1.0}


class _Job:
    def result(self) -> _Res:
        return _Res()


class _Recorder:
    """記錄每次執行的 seed / records the seed of every run."""

    def __init__(self) -> None:
        self.seeds: list[int] = []

    def compile(self, qc: Any, options: Any = None) -> Any:
        return qc

    def run(self, prog: Any, shots: int, seed: int) -> _Job:
        self.seeds.append(seed)
        return _Job()


def _shor(seed: int) -> list[int]:
    b = _Recorder()
    shor_factor(b, 15, 7, max_runs=6, shots_per_run=4, variant="textbook", seed=seed)
    return b.seeds


def _state(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], list[int]]:
    from qcsope.backends import VirtualBackend
    from qcsope.frontend import QuantumCircuit

    backend = VirtualBackend(load_device(device_path("p1_single_qubit"), preset="literature_2026"))
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)

    def seeds(seed: int) -> list[int]:
        got: list[int] = []

        def p0(b: Any, prog: Any, shots: Any, s: int, settings: Any) -> tuple[float, float, int]:
            got.append(s)
            return 0.5, 1.0, 100

        monkeypatch.setattr(tomography, "_p0", p0)
        tomography.state_tomography(backend, qc, shots=100, seed=seed)
        return got

    return seeds


def _ensemble(seed: int) -> list[int]:
    got: list[int] = []

    shots = DecodedShots(np.zeros(4, dtype=np.int8), np.zeros((4, 1), dtype=np.int8))

    def rerun(s: int) -> Result:
        got.append(s)
        return Result(shots, {})

    Result(shots, {}, rerun=rerun).model_uncertainty(5, seed=seed)
    return got


def test_r2_f_09_child_seeds_are_reproducible_distinct_and_exact_in_json() -> None:
    seeds = {(s, k): child_seed(s, 7, k) for s in range(40) for k in range(40)}
    assert seeds == {(s, k): child_seed(s, 7, k) for s in range(40) for k in range(40)}
    assert len(set(seeds.values())) == len(seeds)
    assert child_seed(3, 7, 1) != child_seed(3, 8, 1)
    assert all(isinstance(v, int) and 0 <= v < 2**53 for v in seeds.values())


@pytest.mark.parametrize("what", ["shor", "tomography", "model_uncertainty"])
def test_r2_f_09_neighbouring_seeds_share_no_sub_run(what: str, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = {"shor": _shor, "model_uncertainty": _ensemble}.get(what) or _state(monkeypatch)
    per_seed = [runs(s) for s in range(5)]
    assert all(len(set(x)) == len(x) > 1 for x in per_seed)
    flat = [s for x in per_seed for s in x]
    assert len(set(flat)) == len(flat)
    assert runs(2) == per_seed[2]  # 同一 seed 可重現 / one seed is reproducible

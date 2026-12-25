"""C-10：T3 支援 16 個邏輯 qubit（spec §4.3），shot 分批使記憶體不隨 shot 數增加 / T3 runs 16 logical qubits
(spec §4.3) and batches its shots, so that the memory does not grow with their number."""

from __future__ import annotations

import math
import tracemalloc

import numpy as np
import pytest

from qcsope.engines.t3 import engine as t3
from qcsope.engines.t3.engine import T3Engine
from qcsope.engines.t3.pauli import PauliChannel
from qcsope.errors import SimulationError
from qcsope.frontend import QuantumCircuit

#: 位元翻轉機率 / bit-flip probability
P_X = 0.2


def _flip() -> PauliChannel:
    return PauliChannel(1, np.array([1.0 - P_X, P_X, 0.0, 0.0]))


def test_r2_c_10_sixteen_logical_qubits() -> None:
    """Bernstein–Vazirani：15 位元的秘密以機率 1 讀出；130 個 shot 分成兩批 / the 15-bit secret is read with
    certainty; the 130 shots take two batches."""
    secret = 0b101100111000101
    n = 16
    qc = QuantumCircuit(n, n)
    qc.x(n - 1)
    for q in range(n):
        qc.h(q)
    for q in range(n - 1):
        if secret >> q & 1:
            qc.cx(q, n - 1)
    for q in range(n - 1):
        qc.h(q)
        qc.measure(q, q)
    assert 1 < 130 / (t3.MAX_AMPLITUDES >> n) <= 2
    bits = T3Engine(np.random.default_rng(1)).run(qc.to_ir(), 130).bits
    assert bits.shape == (130, n)
    want = [secret >> q & 1 for q in range(n - 1)]
    assert np.all(bits[:, :-1] == want)


def test_r2_c_10_more_qubits_are_a_coded_error() -> None:
    qc = QuantumCircuit(17, 1).h(0).measure(0, 0)
    with pytest.raises(SimulationError) as e:
        T3Engine(np.random.default_rng(1)).run(qc.to_ir(), 1)
    assert e.value.code == "SIM-E003"


def test_r2_c_10_batches_keep_bits_and_events_together(monkeypatch: pytest.MonkeyPatch) -> None:
    """|00⟩ 只受 X 錯誤：每個 shot 的讀數之和 = 抽到的錯誤數，分批後仍逐 shot 對齊，且翻轉率為 p /
    |00⟩ under X errors only: each shot's bit sum equals its number of errors, also across batches, and
    the flip rate is p."""
    monkeypatch.setattr(t3, "MAX_AMPLITUDES", 4 * 37)  # 每批 37 個 shot / 37 shots per batch
    qc = QuantumCircuit(2, 2).measure(0, 0).measure(1, 1)
    shots = 5000
    run = T3Engine(np.random.default_rng(3)).run(qc.to_ir(), shots, lambda _i, op: [(op.qubits, _flip())])
    assert run.bits.shape == (shots, 2)
    assert np.array_equal(run.bits.sum(axis=1), run.error_events)
    sigma = math.sqrt(P_X * (1.0 - P_X) / (2 * shots))
    assert abs(run.bits.mean() - P_X) < 4.0 * sigma
    # 各批使用不同的亂數 / the batches use different random numbers
    assert not np.array_equal(run.bits[:37], run.bits[37:74])


def test_r2_c_10_no_shots_give_empty_arrays() -> None:
    qc = QuantumCircuit(3, 3).h(0).cx(0, 1).measure(0, 0).measure(1, 1)
    none = T3Engine(np.random.default_rng(5)).run(qc.to_ir(), 0)
    assert none.bits.shape == (0, 3)
    assert none.error_events.shape == (0,)


def test_r2_c_10_memory_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """10 個 qubit、4096 shot 不分批需要 64 MiB；上限 2^18 個振幅（4 MiB）時尖峰不超過其四倍 / 10 qubits and
    4096 shots take 64 MiB at once; with a cap of 2^18 amplitudes (4 MiB) the peak stays below four times
    that."""
    cap = 1 << 18
    monkeypatch.setattr(t3, "MAX_AMPLITUDES", cap)
    qc = QuantumCircuit(10, 10)
    for q in range(10):
        qc.h(q)
    qc.cx(0, 9).cz(3, 4)
    for q in range(10):
        qc.measure(q, q)
    ir = qc.to_ir()
    engine = T3Engine(np.random.default_rng(7))
    engine.run(ir, 1)  # 暖機：快取的矩陣 / warm-up: cached matrices
    tracemalloc.start()
    try:
        engine.run(ir, 4096, lambda _i, op: [((q,), _flip()) for q in op.qubits])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 4 * 16 * cap

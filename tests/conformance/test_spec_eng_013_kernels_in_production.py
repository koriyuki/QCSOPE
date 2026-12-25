"""SPEC-ENG-013（AUDIT-0003）：§8.6 的每個 kernel 都在生產路徑上被呼叫。

SPEC-ENG-013 (AUDIT-0003): every §8.6 kernel is called on a production path. Each test spies on
``qcsope.kernels.kernel`` inside the engine module and runs that engine.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

import qcsope.kernels as kernels


def _spy(monkeypatch: pytest.MonkeyPatch, module: Any) -> Counter[str]:
    calls: Counter[str] = Counter()
    real: Callable[[str], Any] = kernels.kernel

    def wrapped(name: str) -> Any:
        calls[name] += 1
        return real(name)

    monkeypatch.setattr(module, "kernel", wrapped)
    return calls


def test_spec_eng_013_t3_uses_sv_apply_kernels(monkeypatch: pytest.MonkeyPatch) -> None:
    import qcsope.engines.t3.engine as t3
    from qcsope.frontend import QuantumCircuit

    calls = _spy(monkeypatch, t3)
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    run = t3.T3Engine(np.random.default_rng(1)).run(qc.to_ir(), 37)  # 37 = 32 + 4 + 1 個區塊 / blocks
    assert calls["sv_apply_1q"] >= 1
    assert calls["sv_apply_2q"] >= 1
    assert set(map(tuple, run.bits.tolist())) <= {(0, 0), (1, 1)}
    assert 0 < run.bits[:, 0].sum() < 37


def test_spec_eng_013_t3_kernels_match_tensordot() -> None:
    from qcsope.engines.t3.engine import T3Engine
    from qcsope.gatedefs import gate_matrix

    rng = np.random.default_rng(3)
    psi = rng.normal(size=(5, 2, 2, 2)) + 1j * rng.normal(size=(5, 2, 2, 2))
    u = np.linalg.qr(rng.normal(size=(2, 2)) + 1j * rng.normal(size=(2, 2)))[0]
    ref = np.moveaxis(np.tensordot(u, psi, axes=([1], [2])), 0, 2)
    assert np.allclose(T3Engine._apply_1q(psi.copy(), 1, u), ref, atol=1e-12)
    cx = gate_matrix("cx").reshape(2, 2, 2, 2)
    ref2 = np.moveaxis(np.tensordot(cx, psi, axes=([2, 3], [3, 1])), (0, 1), (3, 1))
    assert np.allclose(T3Engine._apply_2q(psi.copy(), 2, 0, gate_matrix("cx")), ref2, atol=1e-12)


def test_spec_eng_013_t1_uses_sv_kernels(monkeypatch: pytest.MonkeyPatch) -> None:
    import qcsope.engines.t1.engine as t1
    from qcsope.engines.t1.engine import T1Engine, TrajectoryState

    calls = _spy(monkeypatch, t1)

    class Instr:
        def __init__(self, outcomes: dict[str, tuple[np.ndarray, ...]]) -> None:
            self.outcomes = outcomes
            self.erasure_outcomes: frozenset[str] = frozenset()
            self.classical_bits: dict[str, tuple[int, ...]] = {}

    s = np.sqrt(0.5)
    z_meas = Instr(
        {"0": (np.array([[1.0, 0.0]], dtype=complex),), "1": (np.array([[0.0, 1.0]], dtype=complex),)}
    )
    keep = Instr({"ok": (np.eye(2, dtype=complex),)})
    keep2 = Instr({"ok": (np.eye(4, dtype=complex),)})
    eng = T1Engine(8, np.random.default_rng(0))
    psi = np.array([s, 0, 0, s], dtype=complex)  # Bell 態 / Bell state on (5, 6)
    eng.state = TrajectoryState(psi, (5, 6), frozenset())
    eng.apply_instrument((5,), keep)  # type: ignore[arg-type]
    eng.apply_instrument((5, 6), keep2)  # type: ignore[arg-type]
    out = eng.apply_instrument((5,), z_meas)  # type: ignore[arg-type]
    assert eng.state.labels == (6,)
    expect = np.array([1.0, 0.0]) if out.label == "0" else np.array([0.0, 1.0])
    assert np.allclose(np.abs(eng.state.psi), expect)  # 與 5 的結果相關 / correlated with qubit 5
    eng._drop(6)
    assert eng.state.labels == ()
    assert calls["sv_apply_1q"] == 1
    assert calls["sv_apply_2q"] == 1
    assert calls["sv_measure_project"] == 2


def test_spec_eng_013_t2_noise_uses_frame_inject(monkeypatch: pytest.MonkeyPatch) -> None:
    import qcsope.engines.t2.frame as t2

    calls = _spy(monkeypatch, t2)
    sim = t2.FrameSimulator(3, 4000)
    rng = np.random.default_rng(5)
    sim.inject_pauli(np.array([0, 0, 1]), np.array([0.1, 0.1, 0.0]), 0.0, 0.0, rng)
    sim.inject_erasure(np.array([2]), np.array([0.25]), rng)
    assert calls["frame_inject"] == 2  # 每次注入一次查詢 / one lookup per injection
    x = t2.unpack_bits(sim.fx, 4000)
    # 兩次 10 % X 疊加：1 − (0.9² + 0.1²) = 0.18 / two 10 % X flips compose to 0.18
    assert abs(x[0].mean() - 0.18) < 4 * np.sqrt(0.18 * 0.82 / 4000)
    assert not x[1].any()
    assert abs(sim.erased_mask(np.array([2]))[0].mean() - 0.25) < 4 * np.sqrt(0.25 * 0.75 / 4000)
    # 不存在的 shot 位元保持 0 / padding bits stay 0
    assert not (sim.fx & ~sim._valid).any()


def test_spec_eng_013_uf_decoder_correction_comes_from_kernel(monkeypatch: pytest.MonkeyPatch) -> None:
    import qcsope.qec.decoders as dec
    from qcsope.qec import planar_code_graph

    calls = _spy(monkeypatch, dec)
    g = planar_code_graph(5)
    rng = np.random.default_rng(2)
    for _ in range(20):
        flips = rng.random(g.n_edges) < 0.04
        erased = rng.random(g.n_edges) < 0.05
        flips |= erased & (rng.random(g.n_edges) < 0.5)
        syn = g.syndrome(flips[None, :])[0]
        if not syn.any():
            continue
        d = dec.UnionFindDecoder()
        corr = d.decode(g, syn, erased)
        assert np.array_equal(g.syndrome((flips ^ corr)[None, :])[0], np.zeros_like(syn))
        assert d.last_stats.growth_steps >= 0
    assert calls["uf_decode"] >= 1

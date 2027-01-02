"""記憶實驗的 Stim 電路（spec §8.4 規則 1–3、§14.2、§23.6 PR-2）與逐群組抽樣的 ``LatticeErrorModel.sample``
給出相同的分佈 / the Stim circuits of a memory experiment (spec §8.4 rules 1–3, §14.2, §23.6 PR-2) give the
distribution of the group-by-group ``LatticeErrorModel.sample``.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from conftest import near_threshold_device, pump_drift_device

from qcsope.engines.t2 import unpack_bits
from qcsope.qec import build_fbqc_lattice, device_qec_model, lattice_model
from qcsope.qec.errors import CorrelatedErrorGroup, LatticeErrorModel
from qcsope.qec.experiment import _memory_batches, build_stim_circuit
from qcsope.rng import make_generator

LAT = build_fbqc_lattice(3, 3, "ring6")
CUTS = [0, 1, 2]
SHOTS = 60_000


def _fast(lem: LatticeErrorModel, seed: int, shots: int = SHOTS) -> np.ndarray:
    parts = [
        unpack_bits(np.concatenate([*p, *d]), n).T
        for n, p, d in _memory_batches(LAT, lem, shots, make_generator(seed), CUTS)
    ]
    return np.concatenate(parts)


def _reference(lem: LatticeErrorModel, seed: int) -> np.ndarray:
    ep, fp, ed, fd = lem.sample(SHOTS, make_generator(seed))
    p, d = LAT.primal, LAT.dual
    return np.concatenate(
        [p.syndrome(fp), ep, p.logical_flips(fp, CUTS), d.syndrome(fd), ed, d.logical_flips(fd, CUTS)], axis=1
    )


def _groups(kind: str) -> LatticeErrorModel:
    """彼此重疊、各種效應的人工群組 / artificial groups with every effect, overlapping each other."""
    base = lattice_model(LAT, device_qec_model(near_threshold_device()), 0.0)
    if kind == "large_unit":  # 單元太大，走 LatticeErrorModel.sample / too large a unit: sampled directly
        units = np.repeat(np.arange(6), 10)
        return replace(base, groups=(CorrelatedErrorGroup(np.arange(60), 0.3, "erase", "t", 0.4, units),))
    triples = np.repeat(np.arange(20), 3)
    return replace(
        base,
        groups=(
            CorrelatedErrorGroup(np.arange(60), 0.3, "erase_or_flip", "t", 0.4, triples),
            CorrelatedErrorGroup(np.arange(40, 100), 1.0, "erase", "t", np.linspace(0, 1, 20), triples),
            CorrelatedErrorGroup(np.arange(7), 0.25, "flip", "t"),
            CorrelatedErrorGroup(np.arange(100, 160), 1.0, "flip", "t", 0.1, np.repeat(np.arange(30), 2)),
            CorrelatedErrorGroup(np.arange(150, 200), 0.5, "flip", "t", 0.2),
            CorrelatedErrorGroup(np.array([5]), 0.5, "erase_or_flip", "t", 0.5),
        ),
    )


def _model(kind: str) -> LatticeErrorModel:
    if kind in ("groups", "large_unit"):
        return _groups(kind)
    drift = lattice_model(LAT, device_qec_model(pump_drift_device(near_threshold=True)), 0.0)
    assert drift.groups
    return {"drift": drift, "iid": drift.iid_model(), "erasure_groups": drift.with_erasure_groups()}[kind]


def _check_same_moments(a: np.ndarray, b: np.ndarray) -> None:
    """兩組樣本的每個位元與每對位元同時為 1 的機率相同 / in two sets of samples every bit, and every pair of bits, is 1
    equally often."""
    ma, mb = (a.T @ a) / SHOTS, (b.T @ b) / SHOTS  # 對角線 = 平均 / the diagonal holds the means
    p = (ma + mb) / 2
    often = np.triu(p * SHOTS > 20)
    z = (ma - mb)[often] / np.sqrt(2 * p * (1 - p) / SHOTS + 1e-30)[often]
    assert np.max(np.abs(z)) < 6.0  # 約 7 萬個比較 / about 70,000 comparisons
    assert np.std(z) == pytest.approx(1.0, abs=0.1)


@pytest.mark.parametrize("kind", ["drift", "iid", "erasure_groups", "groups", "large_unit"])
@pytest.mark.filterwarnings("ignore:pump_power_factor")
def test_spec_23_6_circuit_has_the_distribution_of_the_error_model(kind: str) -> None:
    """每個位元的平均、每一對位元的共變異（含切面與 erasure 旗標），以及每個 shot 的總 erasure 數的變異數。
    The mean of every bit, the second moment of every pair of bits (cuts and erasure flags included), and the
    variance of the erasures per shot."""
    lem = _model(kind)
    a, b = (f(lem, s).astype(np.float32) for f, s in ((_fast, 1), (_reference, 2)))
    _check_same_moments(a, b)
    n_p, e_p = LAT.primal.n_nodes, LAT.primal.n_edges
    lost = slice(n_p, n_p + e_p)
    va, vb = a[:, lost].sum(axis=1).var(), b[:, lost].sum(axis=1).var()
    assert va == pytest.approx(vb, rel=0.05)


def test_spec_23_6_circuit_runs_on_the_detector_sampler() -> None:
    """電路是一般的 Stim 電路，Stim 的 ``compile_detector_sampler`` 抽出相同的分佈。QCSOPE 自己用 ``FlipSimulator``：
    它直接給出以 shot 封裝的位元，解碼不必再轉置。
    The circuit is an ordinary Stim circuit, for which Stim's ``compile_detector_sampler`` draws the same distribution.
    QCSOPE itself uses ``FlipSimulator``, which packs the bits by shot, so that decoding needs no transposition."""
    lem = lattice_model(LAT, device_qec_model(near_threshold_device()), 0.0)
    circuit = build_stim_circuit(LAT, lem, CUTS)
    assert not circuit.events
    det, obs = circuit.base.compile_detector_sampler(seed=3).sample(SHOTS, separate_observables=True)
    n_p, n, e_p, k = LAT.primal.n_nodes, LAT.primal.n_nodes + LAT.dual.n_nodes, LAT.primal.n_edges, len(CUTS)
    columns = [det[:, :n_p], det[:, n : n + e_p], obs[:, :k], det[:, n_p:n], det[:, n + e_p :], obs[:, k:]]
    _check_same_moments(np.concatenate(columns, axis=1).astype(np.float32), _fast(lem, 1).astype(np.float32))


def test_spec_23_6_drift_events_stay_whole_shot_events() -> None:
    """共用原因保留為事件電路，不寫成獨立錯誤 / a shared cause stays an event, never independent errors."""
    with pytest.warns(RuntimeWarning, match="pump_power_factor"):
        lem = lattice_model(LAT, device_qec_model(pump_drift_device(0.11, near_threshold=True)), 0.0)
    (group,) = [g for g in lem.groups if g.cause == "env:pump_power_factor"]
    circuit = build_stim_circuit(LAT, lem)
    assert [p for p, _ in circuit.events] == [group.p_event]
    assert build_stim_circuit(LAT, lem.iid_model()).events == ()


def test_spec_23_6_circuit_sampling_is_reproducible() -> None:
    lem = _groups("groups")
    a, b, c = (_fast(lem, s, 500) for s in (4, 4, 5))
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_spec_23_6_large_erasing_units_are_refused() -> None:
    with pytest.raises(ValueError, match="more than 4 edges"):
        build_stim_circuit(LAT, _groups("large_unit"))

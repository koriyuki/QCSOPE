"""C-05：不可能存在的光子態、機率與視窗要報錯（spec §8.1、§8.4、§9.2）/ impossible photon states,
probabilities and windows are errors."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from qcsope.channels import extract_instrument, extract_preparation
from qcsope.engines.t0.fock import FockEngine, MixedInput, internal_coordinates
from qcsope.engines.t0.network import LinearOpticalNetwork
from qcsope.engines.t2.frame import FrameSimulator
from qcsope.hardware import RealizedDevice, load_device
from qcsope.physics.base import DetectorPOVM
from qcsope.rng import make_generator

ROOT = Path(__file__).parents[2]
BAD_GRAMS = {
    "overlap > 1": [[1, 2], [2, 1]],
    "norm 2": [[2, 0], [0, 1]],
    "not Hermitian": [[1, 1j], [1j, 1]],
    "zero norm": [[0, 0], [0, 0]],
    "NaN": [[1, float("nan")], [float("nan"), 1]],
}


@pytest.fixture(scope="module")
def device() -> RealizedDevice:
    return load_device(ROOT / "devices/photonic/p1_primitives.qhdl.yaml", preset="ideal").realize(0)


def _beamsplitter() -> LinearOpticalNetwork:
    s = np.array([[1, 1], [1, -1]], dtype=complex) / np.sqrt(2)
    return LinearOpticalNetwork(s, ("a", "b"), ("c", "d"))


PHOTONS = (np.array([1, 0], dtype=complex), np.array([0, 1], dtype=complex))


@pytest.mark.parametrize("name", list(BAD_GRAMS))
def test_r2_c_05_impossible_gram_matrices_are_rejected(name: str, device: RealizedDevice) -> None:
    g = np.array(BAD_GRAMS[name], dtype=complex)
    with pytest.raises(ValueError, match="Gram"):
        extract_instrument(device, "fusion_II", input_gram=g, cache_dir=False)
    with pytest.raises(ValueError, match="Gram"):
        FockEngine().output_distribution(_beamsplitter(), PHOTONS, gram=g)
    with pytest.raises(ValueError, match="Gram"):
        FockEngine().output_distribution(_beamsplitter(), [MixedInput(1.0, PHOTONS, g)])


def test_r2_c_05_three_photons_need_a_psd_gram() -> None:
    """兩兩重疊都合法，但三者一起不可能：1 與 2、2 與 3 相同而 1 與 3 正交 / pairwise fine, jointly
    impossible: 1 = 2 and 2 = 3 but 1 ⊥ 3 (eigenvalue 1 − √2)."""
    g = np.array([[1, 1, 0], [1, 1, 1], [0, 1, 1]], dtype=complex)
    assert np.linalg.eigvalsh(g)[0] == pytest.approx(1 - np.sqrt(2))
    with pytest.raises(ValueError, match="semidefinite"):
        internal_coordinates(g)


@pytest.mark.parametrize("overlap", [1.0, 0.8, 0.5j, 0.0])
def test_r2_c_05_possible_gram_matrices_give_the_hom_law(overlap: complex) -> None:
    """合法的 Gram：平衡分光器的符合機率 = (1 − |g|²)/2 / legal ones follow Hong–Ou–Mandel."""
    g = np.array([[1, overlap], [np.conj(overlap), 1]], dtype=complex)
    dist = FockEngine().output_distribution(_beamsplitter(), PHOTONS, gram=g)
    assert dist.get((1, 1), 0.0) == pytest.approx((1 - abs(overlap) ** 2) / 2, abs=1e-12)


def test_r2_c_05_a_gram_of_the_wrong_size_is_rejected(device: RealizedDevice) -> None:
    with pytest.raises(ValueError, match="shape"):
        FockEngine().output_distribution(_beamsplitter(), PHOTONS, gram=np.eye(3, dtype=complex))
    with pytest.raises(ValueError, match="input_gram"):
        extract_instrument(device, "fusion_II", input_gram=np.eye(3, dtype=complex), cache_dir=False)


def test_r2_c_05_boosted_fusion_needs_the_ancillas_overlaps(device: RealizedDevice) -> None:
    """輔助光子不可能同時與兩個不同的輸入光子完全相同：只給 2×2 時報錯；給完整且合法的 6×6 時可用 / the
    ancilla photons cannot equal two different input photons: a 2×2 matrix is refused, the full 6×6 works."""
    g = 0.5
    two = np.array([[1, g], [g, 1]], dtype=complex)
    with pytest.raises(ValueError, match="ancilla"):
        extract_instrument(device, "fusion_II_boosted_evl", input_gram=two, cache_dir=False)
    same = extract_instrument(
        device, "fusion_II_boosted_evl", input_gram=np.ones((2, 2), dtype=complex), cache_dir=False
    )
    plain = extract_instrument(device, "fusion_II_boosted_evl", cache_dir=False)
    # 輔助光子與第一個輸入光子相同、與第二個重疊 g / ancillas equal the first input and overlap the second by g
    xi = np.array([[1, g, 1, 1, 1, 1], [0, np.sqrt(1 - g**2), 0, 0, 0, 0]], dtype=complex)
    full = extract_instrument(device, "fusion_II_boosted_evl", input_gram=xi.conj().T @ xi, cache_dir=False)

    def success(instr: object) -> float:
        p = 0.0
        for lab, ks in instr.outcomes.items():  # type: ignore[attr-defined]
            if lab.startswith("success"):
                p += sum(float(np.vdot(k, k).real) for k in ks) / 4.0
        return p

    assert success(same) == pytest.approx(success(plain), abs=1e-12)
    assert success(plain) == pytest.approx(0.75, abs=1e-9)  # Ewert–van Loock
    assert full.tp_error() < 1e-9
    assert 0.0 < success(full) < 1.0


@pytest.mark.parametrize("window", [-1.0, float("nan"), float("inf")])
def test_r2_c_05_detection_windows_must_be_times(window: float, device: RealizedDevice) -> None:
    with pytest.raises(ValueError, match="window"):
        extract_instrument(device, "fusion_II", window_s=window, cache_dir=False)
    with pytest.raises(ValueError, match="window"):
        extract_preparation(device, "bell_pair_heralded", window_s=window, cache_dir=False)
    with pytest.raises(ValueError, match="window"):
        DetectorPOVM(0.9, 100.0, 0.0, "d", "L1", ()).dark_probability(window)


@pytest.mark.parametrize("weight", [-1.1, 2.1, float("nan")])
def test_r2_c_05_mixture_weights_are_probabilities(weight: float) -> None:
    """[-1, 2] 是交換重疊 E 與 1 − E 的範圍（B-02）/ [-1, 2] is the range of E and 1 - E (B-02)."""
    with pytest.raises(ValueError, match="weight"):
        MixedInput(weight, PHOTONS)
    with pytest.raises(ValueError, match="negative probability"):
        FockEngine().mixed_output_distribution(_beamsplitter(), [MixedInput(-0.1, PHOTONS)])
    with pytest.raises(ValueError, match="sum"):
        FockEngine().output_distribution(
            _beamsplitter(), [MixedInput(0.7, PHOTONS), MixedInput(0.7, PHOTONS)]
        )


@pytest.mark.parametrize(
    "probs", [(-0.1, 0, 0, 0), (0, 0, 0, 1.1), (0.7, 0.7, 0.7, 0), (float("nan"), 0, 0, 0)]
)
def test_r2_c_05_frame_simulator_probabilities(probs: tuple[float, ...]) -> None:
    sim, rng = FrameSimulator(2, 64), make_generator(1)
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        sim.inject(np.array([0]), np.array([probs]), rng)
    if probs[3]:
        with pytest.raises(ValueError, match=r"\[0, 1\]"):
            sim.inject_erasure(np.array([0]), np.array([probs[3]]), rng)
    assert not sim.fx.any()
    assert not sim.erased.any()


def test_r2_c_05_frame_simulator_group_and_joint_probabilities() -> None:
    sim, rng = FrameSimulator(2, 64), make_generator(1)
    one = np.zeros((1, 3, 3))
    one[0, 0, 0] = 0.5  # 總和 0.5：剩下的一半會變成雙重 erasure / the missing half became a double erasure
    with pytest.raises(ValueError, match="sum to 1"):
        sim.inject_joint(np.array([0]), np.array([1]), one, rng)
    q, u = np.array([0, 1]), np.array([0, 0])
    with pytest.raises(ValueError, match="p_event"):
        sim.inject_group(q, -0.5, u, np.array([1.0]), "erase", rng)
    with pytest.raises(ValueError, match="p_unit"):
        sim.inject_group(q, 0.5, u, np.array([2.0]), "erase", rng)

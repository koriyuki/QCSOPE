"""T0 光子引擎（spec §8.1）：永久式 kernel、HOM、損耗、截斷與光路組裝。

T0 photon engine (spec §8.1): permanent kernels, HOM, loss, truncation and network assembly.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from cp3_helpers import backend, h_circuit

from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput, occupation_inputs
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.errors import SimulationError
from qcsope.kernels import get_kernel, permanent_glynn, permanent_ryser
from qcsope.physics.env_model import EnvironmentModel

S2 = 1 / math.sqrt(2)
BS = np.array([[S2, 1j * S2], [1j * S2, S2]], dtype=np.complex128)


def _net(s: np.ndarray) -> LinearOpticalNetwork:
    m_out, m_in = s.shape
    return LinearOpticalNetwork(s, tuple(f"i{k}" for k in range(m_in)), tuple(f"o{k}" for k in range(m_out)))


@pytest.mark.parametrize("n", [0, 1, 2, 3, 4, 5, 7, 9, 13])
def test_glynn_matches_ryser(n: int) -> None:
    rng = np.random.default_rng(n)
    a = rng.normal(size=(n, n)) + 1j * rng.normal(size=(n, n))
    ref = permanent_ryser(a)
    assert abs(permanent_glynn(a) - ref) <= 1e-10 * max(1.0, abs(ref))


def test_permanent_known_values() -> None:
    assert permanent_glynn(np.ones((3, 3), dtype=complex)) == pytest.approx(6.0)
    assert permanent_glynn(np.eye(4, dtype=complex)) == pytest.approx(1.0)
    assert get_kernel("permanent_glynn", backend="numpy") is permanent_glynn


def test_hong_ou_mandel_dip() -> None:
    """兩個相同光子進 50:50：P(1,1) = 0、P(2,0) = P(0,2) = ½ / HOM bunching."""
    eye = np.eye(2, dtype=np.complex128)
    dist = FockEngine().output_distribution(_net(BS), [eye[0], eye[1]])
    assert dist.get((1, 1), 0.0) == pytest.approx(0.0, abs=1e-15)
    assert dist[(2, 0)] == pytest.approx(0.5, abs=1e-14)
    assert dist[(0, 2)] == pytest.approx(0.5, abs=1e-14)


def test_single_photon_loss_is_traced_out() -> None:
    t = 0.6
    s = math.sqrt(t) * BS
    dist = FockEngine().output_distribution(_net(s), [np.array([1, 0], dtype=np.complex128)])
    assert dist[(0, 0)] == pytest.approx(1 - t, abs=1e-14)
    assert dist[(1, 0)] == pytest.approx(t / 2, abs=1e-14)
    assert dist[(0, 1)] == pytest.approx(t / 2, abs=1e-14)
    assert sum(dist.values()) == pytest.approx(1.0, abs=1e-14)


def test_two_photon_loss_distribution() -> None:
    """兩光子同模態、透射 t：P(n) 為 Binomial(2, t) / two photons, transmission t: binomial."""
    t = 0.7
    s = np.array([[math.sqrt(t)]], dtype=np.complex128)
    v = np.array([1], dtype=np.complex128)
    dist = FockEngine().output_distribution(_net(s), [v, v])
    assert dist[(2,)] == pytest.approx(t * t, abs=1e-14)
    assert dist[(1,)] == pytest.approx(2 * t * (1 - t), abs=1e-14)
    assert dist[(0,)] == pytest.approx((1 - t) ** 2, abs=1e-14)


def test_mixed_inputs_and_truncation() -> None:
    eng = FockEngine(max_photons=2, w_min=1e-6)
    vecs = [np.array([1, 0], dtype=np.complex128)]
    inputs = occupation_inputs({(0,): 0.3, (1,): 0.7 - 1e-7, (2,): 1e-7}, vecs)
    dist, trunc = eng.mixed_output_distribution(_net(BS), inputs)
    assert trunc == pytest.approx(1e-7)
    assert sum(dist.values()) == pytest.approx(1 - 1e-7, abs=1e-14)
    with pytest.raises(SimulationError) as exc:
        FockEngine(max_photons=1).output_distribution(_net(BS), [vecs[0], vecs[0]])
    assert exc.value.code == "SIM-E001"
    assert isinstance(inputs[0], MixedInput)


@pytest.mark.platform_p1
def test_network_assembly_follows_device_graph() -> None:
    """裝置光路：光源 → 光纖 → demux → rail → MZI → 探測器；延遲含 1 m 光纖 / delays include the fibre."""
    b = backend("p1", seed=1)
    prog = b.compile(h_circuit())
    from qcsope.backends.executor import pir_runtime

    rd = b.realized
    nb = NetworkBuilder(
        rd, pir_runtime(rd, prog.physical_ir), EnvironmentModel.from_device(rd).nominal(), 925e-9
    )
    net = nb.network([PortMode("qd0.out")])
    assert set(net.modes_out) == {"det_r0", "det_r1"}
    total = float(np.sum(np.abs(net.S) ** 2))
    assert 0.5 < total < 1.0  # 有損 / lossy
    assert all(4.8e-9 < d < 6e-9 for d in net.delays_s)  # ≈ 1 m 光纖 + 晶片 / ≈ 1 m fibre + chip


def _haar(m: int, rng: np.random.Generator) -> np.ndarray:
    z = (rng.normal(size=(m, m)) + 1j * rng.normal(size=(m, m))) / math.sqrt(2)
    q, r = np.linalg.qr(z)
    return q * (np.diag(r) / np.abs(np.diag(r)))


def test_fock_disconnected_blocks_match_weakly_coupled_network() -> None:
    """CP14：互不相連的子光路分開計算（含損耗與部分可區分光子），與極弱耦合的整體計算一致。
    CP14: disconnected sub-networks solved separately match a weakly coupled full solve."""
    rng = np.random.default_rng(14)
    a, b = 0.9 * _haar(3, rng), 0.8 * _haar(2, rng)
    s = np.zeros((5, 5), dtype=np.complex128)
    s[:3, :3], s[3:, 3:] = a, b
    eye = np.eye(5, dtype=np.complex128)
    photons = [eye[0], eye[1], eye[3], eye[4]]
    gram = np.eye(4, dtype=np.complex128)
    gram[0, 1] = gram[1, 0] = 0.7
    gram[2, 3] = gram[3, 2] = 0.5
    eng = FockEngine()
    split = eng.output_distribution(_net(s), photons, gram)
    eps = 1e-7
    s2 = s.copy()
    s2[0, 4] = s2[4, 0] = eps
    full = eng.output_distribution(_net(s2), photons, gram)
    keys = set(split) | set(full)
    assert max(abs(split.get(k, 0.0) - full.get(k, 0.0)) for k in keys) < 1e-5
    # 區塊分解不可繞過整體的光子數上限（SPEC-ENG-011, §8.1）/ blocks must not bypass the
    # whole-network photon cap
    small = FockEngine(max_photons=2)
    with pytest.raises(SimulationError) as e:
        small.output_distribution(_net(s), photons, gram)
    assert e.value.code == "SIM-E001"


def test_spec_eng_008_output_distribution_accepts_mixed_inputs() -> None:
    """spec §8.1：``output_distribution(net, inputs: Sequence[MixedInput])``；HOM 部分可區分時
    P(1,1) = (1 − M)/2，機率總和 = 1 − 截斷權重 / the spec signature; HOM with overlap M."""
    eye = np.eye(2, dtype=np.complex128)
    m = 0.8
    g = np.array([[1.0, math.sqrt(m)], [math.sqrt(m), 1.0]], dtype=np.complex128)
    eng = FockEngine(w_min=1e-3)
    mix = [MixedInput(0.9995, (eye[0], eye[1]), g), MixedInput(5e-4, (eye[0], eye[0]))]
    dist = eng.output_distribution(_net(BS), mix)
    assert dist[(1, 1)] == pytest.approx(0.9995 * (1 - m) / 2, abs=1e-12)
    assert sum(dist.values()) == pytest.approx(1.0 - 5e-4, abs=1e-12)  # 1 − 截斷 / 1 − truncated
    assert dist == eng.mixed_output_distribution(_net(BS), mix)[0]
    with pytest.raises(ValueError, match="mix"):
        eng.output_distribution(_net(BS), [mix[0], eye[0]])  # type: ignore[list-item]

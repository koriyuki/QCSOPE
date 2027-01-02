"""AC-11.1：T2 tableau 與 Pauli-frame 模擬器（spec §8.4）/ T2 tableau and frame tests.

Tableau 與小型狀態向量模擬比對（隨機 Clifford 電路，n ≤ 8，以 ``qcsope.gatedefs`` 的理想矩陣為
參考，只在本測試中）；frame 模擬與 tableau 在相同雜訊下統計一致。
Tableau vs a small state-vector simulation (random Clifford circuits, n ≤ 8, reference matrices from
``qcsope.gatedefs`` in this test only); frame vs tableau statistics under identical noise.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.engines.t2 import FrameSimulator, PauliString, Tableau, pack_bits, unpack_bits
from qcsope.gatedefs import gate_matrix
from qcsope.validation.ideal import ideal_cz

GATES_1 = ("h", "s", "sdg", "x", "y", "z")
GATES_2 = ("cx", "cz")


def _matrix(name: str) -> np.ndarray:
    if name == "cz":
        return ideal_cz()
    if name == "cx":
        ih = np.kron(np.eye(2), gate_matrix("h"))
        return ih @ ideal_cz() @ ih
    return gate_matrix(name)


def _apply_sv(psi: np.ndarray, name: str, qs: tuple[int, ...], n: int) -> np.ndarray:
    u = _matrix(name)
    t = psi.reshape((2,) * n)
    k = len(qs)
    t = np.tensordot(u.reshape((2,) * (2 * k)), t, axes=(list(range(k, 2 * k)), list(qs)))
    return np.moveaxis(t, list(range(k)), list(qs)).reshape(-1)


def _pauli_matrix(p: PauliString) -> np.ndarray:
    mats = {
        "I": np.eye(2),
        "X": np.array([[0, 1], [1, 0]]),
        "Z": np.diag([1, -1]),
        "Y": np.array([[0, -1j], [1j, 0]]),
    }
    out = np.array([[1.0 + 0j]])
    for c in str(p)[1:]:
        out = np.kron(out, mats[c])
    return (-1 if p.sign else 1) * out


def _random_circuit(n: int, depth: int, rng: np.random.Generator) -> list[tuple[str, tuple[int, ...]]]:
    ops = []
    for _ in range(depth):
        if n > 1 and rng.random() < 0.4:
            a, b = rng.choice(n, 2, replace=False)
            ops.append((str(rng.choice(GATES_2)), (int(a), int(b))))
        else:
            ops.append((str(rng.choice(GATES_1)), (int(rng.integers(n)),)))
    return ops


@pytest.mark.parametrize("n", [1, 2, 3, 5, 8])
def test_ac_11_1_tableau_matches_statevector(n: int) -> None:
    """每個 stabilizer 生成元都使狀態向量不變（+1 本徵），且量測的確定性與期望值一致。
    Every stabilizer generator fixes the state vector, and Pauli expectation values agree."""
    rng = np.random.default_rng(100 + n)
    for _ in range(6):
        ops = _random_circuit(n, 6 * n, rng)
        tab = Tableau(n)
        psi = np.zeros(2**n, dtype=complex)
        psi[0] = 1.0
        for name, qs in ops:
            tab.apply(name, qs)
            psi = _apply_sv(psi, name, qs, n)
        for g in tab.stabilizers():
            assert np.allclose(_pauli_matrix(g) @ psi, psi, atol=1e-9)
        for _ in range(10):
            letters = "".join(rng.choice(list("IXYZ"), n))
            p = PauliString.from_str(letters)
            ev = float(np.real(psi.conj() @ _pauli_matrix(p) @ psi))
            if tab.is_deterministic(p):
                bit = tab.copy().measure_pauli(p)
                assert ev == pytest.approx(1 - 2 * bit, abs=1e-9)
            else:
                assert abs(ev) < 1e-9


def test_ac_11_1_tableau_measurement_collapse_and_statistics() -> None:
    """GHZ-4：Z 結果完全相關、X⊗4 確定為 +1；隨機結果約各半 / GHZ-4 correlations."""
    rng = np.random.default_rng(7)
    ones = 0
    for _ in range(400):
        t = Tableau(4)
        t.h(0)
        for q in range(3):
            t.cx(q, q + 1)
        assert t.measure_pauli(PauliString.from_str("XXXX"), rng) == 0
        bits = [t.measure_z(q, rng) for q in range(4)]
        assert len(set(bits)) == 1
        ones += bits[0]
    assert 160 < ones < 240


def test_ac_11_1_pack_roundtrip() -> None:
    rng = np.random.default_rng(3)
    for shots in (1, 63, 64, 65, 200):
        b = rng.random((3, shots)) < 0.5
        assert np.array_equal(unpack_bits(pack_bits(b), shots), b)


def test_ac_11_1_frame_matches_tableau_under_noise() -> None:
    """相同雜訊（製備後的 Pauli + 量測前 erasure）下，frame 與 tableau 的 ZZ 奇偶翻轉率與相關一致。
    Identical noise: ZZ-parity flip rates and their correlations agree between frame and tableau."""
    n, shots = 5, 3000
    p_x, p_y, p_z, p_e = 0.05, 0.02, 0.03, 0.04
    rng = np.random.default_rng(11)
    circuit = [("h", (0,))] + [("cx", (q, q + 1)) for q in range(n - 1)] + [("s", (2,)), ("sdg", (2,))]
    # frame
    sim = FrameSimulator(n, shots)
    q = np.arange(n)
    sim.inject_pauli(q, np.full(n, p_x), np.full(n, p_y), np.full(n, p_z), rng)
    for name, qs in circuit:
        sim.apply(name, qs)
    sim.inject_erasure(q, np.full(n, p_e), rng)
    flips = sim.measure(q, "Z", rng)
    par_frame = flips[:-1] ^ flips[1:]
    # tableau：每個 shot 有雜訊的完整模擬 / full noisy shots
    par_tab = np.zeros((n - 1, 1000), dtype=bool)
    for s in range(1000):
        t = Tableau(n)
        u = rng.random(n)
        for k in range(n):
            if u[k] < p_x:
                t.x_gate(k)
            elif u[k] < p_x + p_y:
                t.y_gate(k)
            elif u[k] < p_x + p_y + p_z:
                t.z_gate(k)
        for name, qs in circuit:
            t.apply(name, qs)
        for k in np.flatnonzero(rng.random(n) < p_e):
            r = int(rng.integers(4))
            if r & 1:
                t.x_gate(int(k))
            if r & 2:
                t.z_gate(int(k))
        bits = np.array([t.measure_z(k, rng) for k in range(n)], dtype=bool)
        par_tab[:, s] = bits[:-1] ^ bits[1:]  # 無雜訊時 GHZ 的 ZZ 奇偶為 0 / zero without noise
    for k in range(n - 1):
        a, b = par_frame[k].mean(), par_tab[k].mean()
        se = np.sqrt(a * (1 - a) / shots + b * (1 - b) / 1000)
        assert abs(a - b) < 4 * se, (k, a, b)
    # 相鄰奇偶的相關（同一個 X 錯誤翻轉兩個）/ adjacent parities are correlated by one X error
    ca = np.mean(par_frame[0] & par_frame[1])
    cb = np.mean(par_tab[0] & par_tab[1])
    assert abs(ca - cb) < 4 * np.sqrt(ca * (1 - ca) / shots + cb * (1 - cb) / 1000) + 1e-3


def test_spec_23_6_t2_noise_injection() -> None:
    """重複的 qubit 依序疊加；不存在的 shot 位元保持 0；只用到的 Generator 決定結果 / repeated qubits compose,
    bits beyond the shots stay 0, and the given Generator alone fixes the result."""
    shots = 4001

    def run(seed: int) -> FrameSimulator:
        sim, rng = FrameSimulator(3, shots), np.random.default_rng(seed)
        sim.inject_pauli(np.array([0, 0, 1]), np.array([0.1, 0.1, 0.0]), 0.0, 0.0, rng)
        sim.inject_erasure(np.array([2]), np.array([0.25]), rng)
        return sim

    sim = run(5)
    x = unpack_bits(sim.fx, shots)
    # 兩次 10 % X 疊加：1 − (0.9² + 0.1²) = 0.18 / two 10 % X flips compose to 0.18
    assert abs(x[0].mean() - 0.18) < 4 * np.sqrt(0.18 * 0.82 / shots)
    assert not x[1].any()
    assert abs(sim.erased_mask(np.array([2]))[0].mean() - 0.25) < 4 * np.sqrt(0.25 * 0.75 / shots)
    padding = ~pack_bits(np.ones(shots, dtype=bool))
    assert not ((sim.fx | sim.fz | sim.erased) & padding).any()
    same, other = run(5), run(6)
    assert np.array_equal(sim.fx, same.fx)
    assert np.array_equal(sim.erased, same.erased)
    assert not np.array_equal(sim.fx, other.fx)


@pytest.mark.parametrize("how", ["inject", "mask", "joint"])
def test_spec_23_6_erased_qubits_carry_a_uniform_pauli(how: str) -> None:
    """三種抹除方式都給被抹除的 qubit 均勻的 I、X、Y、Z，且兩次抹除仍是抹除 / every way of erasing leaves a
    uniform I, X, Y, Z on the erased qubits, and erased twice stays erased."""
    shots, q = 20_000, np.array([0])
    sim, rng = FrameSimulator(1, shots), np.random.default_rng(3)
    for _ in range(2):
        if how == "inject":
            sim.inject_erasure(q, np.array([0.5]), rng)
        elif how == "mask":
            sim.erase_mask(q, rng.random((1, shots)) < 0.5, rng)
        else:
            table = np.zeros((1, 3, 3))
            table[0, 0, 0] = table[0, 2, 0] = 0.5
            sim.inject_joint(q, np.array([-1]), table, rng)
    hit = sim.erased_mask(q)[0]
    assert abs(hit.mean() - 0.75) < 4 * np.sqrt(0.75 * 0.25 / shots)
    kind = (unpack_bits(sim.fx, shots)[0] + 2 * unpack_bits(sim.fz, shots)[0])[hit]
    share = np.bincount(kind, minlength=4) / hit.sum()
    assert np.max(np.abs(share - 0.25)) < 4 * np.sqrt(0.25 * 0.75 / hit.sum())
    assert not unpack_bits(sim.fx | sim.fz, shots)[0][~hit].any()


def test_spec_23_6_t2_rejects_bad_qubits() -> None:
    t, sim = Tableau(2), FrameSimulator(2, 8)
    with pytest.raises(IndexError):
        t.h(2)
    with pytest.raises(ValueError, match="distinct"):
        t.cz(1, 1)
    with pytest.raises(ValueError, match="unsupported"):
        t.apply("t", (0,))
    with pytest.raises(IndexError):
        sim.apply("h", (-1,))
    with pytest.raises(ValueError, match="unsupported"):
        sim.apply("t", (0,))
    with pytest.raises(ValueError, match="15/16"):
        sim.depolarize2(0, 1, 0.95, np.random.default_rng(0))

"""AC-08.3：T1 qubit 軌跡引擎（spec §8.3）。

AC-08.3: the T1 qubit trajectory engine (spec §8.3).

1. 軌跡平均 = 密度矩陣：隨機混合態 + 隨機破壞性 POVM，結果分布與條件態都與密度矩陣計算一致（3σ）。
   Trajectory average = density matrix: for a random mixed state and random destructive POVMs, the
   outcome distribution and the conditional state agree with the density-matrix calculation (3σ).
2. Erasure 傳遞：假預告的 qubit 被標記，後續 instrument 回報 erasure，pattern 中止為 erasure 類。
   Erasure propagates: falsely heralded qubits are flagged, later instruments report erasure, and the
   pattern aborts with an erasure reason.
3. 超過 max_live → SIM-E003（不會悄悄截斷）。
   Exceeding max_live raises SIM-E003 (never silently truncating).
4. 非破壞性 instrument（1→1、2→2）與密度矩陣一致；狀態為 1 維 psi 並帶 Pauli frame（SPEC-ENG-014）。
   Non-destructive instruments (1→1, 2→2) agree with the density matrix; the state is a 1-D psi
   carrying a Pauli frame.

此目錄在 QCSOPE_FORBID_IDEAL=1 下執行：測試只用自己寫的隨機 Kraus 算子，不用理想閘。
This directory runs under QCSOPE_FORBID_IDEAL=1: the test only uses its own random Kraus operators.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from qcsope.engines.t1 import ExecutablePattern, FuseStep, MeasStep, PrepStep, T1Engine
from qcsope.errors import SimulationError

C = NDArray[np.complex128]


@dataclass(frozen=True)
class Prep:
    herald_prob: float
    false_herald_fraction: float
    state_given_herald: C


@dataclass(frozen=True)
class Instr:
    outcomes: dict[str, tuple[C, ...]]
    erasure_outcomes: frozenset[str] = frozenset()
    classical_bits: dict[str, tuple[int, ...]] = field(default_factory=dict)


def _random_rho(rng: np.random.Generator, dim: int, rank: int) -> C:
    a = rng.normal(size=(dim, rank)) + 1j * rng.normal(size=(dim, rank))
    rho = a @ a.conj().T
    return np.asarray(rho / np.trace(rho), dtype=np.complex128)


def _random_povm(rng: np.random.Generator, n_out: int) -> Instr:
    """隨機破壞性 POVM：K_i 為 1×2 列向量，Σ K_i†K_i = I / random destructive POVM."""
    a = rng.normal(size=(2 * n_out, 2)) + 1j * rng.normal(size=(2 * n_out, 2))
    q, _ = np.linalg.qr(a)  # 欄正交 → 列堆疊構成等距 / orthonormal columns: rows form an isometry
    rows = [q[i : i + 1, :].astype(np.complex128) for i in range(2 * n_out)]
    outs = {f"o{j}": (rows[2 * j], rows[2 * j + 1]) for j in range(n_out)}
    return Instr(outs, classical_bits={f"o{j}": (j % 2,) for j in range(n_out)})


def _dm_joint(rho: C, m0: Instr, m1: Instr) -> dict[tuple[str, str], float]:
    out = {}
    for a, ka in m0.outcomes.items():
        for b, kb in m1.outcomes.items():
            out[(a, b)] = float(
                sum(np.trace(np.kron(x, y) @ rho @ np.kron(x, y).conj().T).real for x in ka for y in kb)
            )
    return out


def test_ac_08_3_trajectory_average_equals_density_matrix() -> None:
    rng = np.random.default_rng(83)
    rho = _random_rho(rng, 4, 3)
    m0, m1 = _random_povm(rng, 3), _random_povm(rng, 2)
    prep = Prep(1.0, 0.0, rho)
    exact = _dm_joint(rho, m0, m1)
    assert sum(exact.values()) == pytest.approx(1.0, abs=1e-12)
    eng = T1Engine(rng=np.random.default_rng(1))
    n = 20000
    counts: dict[tuple[str, str], int] = {}
    # 條件態：量 qubit 0 得 o0 後 qubit 1 的平均密度矩陣 / conditional state of qubit 1 given o0
    cond_sum = np.zeros((2, 2), dtype=np.complex128)
    n_cond = 0
    for _ in range(n):
        eng.reset()
        assert eng.prepare((0, 1), prep) == 1
        a = eng.apply_instrument((0,), m0)
        if a.label == "o0":
            v = eng.state.psi.reshape(2)
            cond_sum += np.outer(v, v.conj())
            n_cond += 1
        b = eng.apply_instrument((1,), m1)
        counts[(a.label, b.label)] = counts.get((a.label, b.label), 0) + 1
    for k, p in exact.items():
        sigma = math.sqrt(p * (1 - p) / n)
        assert abs(counts.get(k, 0) / n - p) < 3 * sigma + 1e-12, (k, counts.get(k, 0) / n, p)
    # 密度矩陣的條件態 / the density-matrix conditional state
    m = sum(np.kron(k.conj().T @ k, np.eye(2)) for k in m0.outcomes["o0"])
    num = sum(
        np.einsum("ij,jk,kl->il", np.kron(k, np.eye(2)), rho, np.kron(k, np.eye(2)).conj().T)
        for k in m0.outcomes["o0"]
    )
    p0 = float(np.trace(m @ rho).real)
    cond_exact = num / p0
    sigma = 1.0 / math.sqrt(n_cond)  # 每個矩陣元的標準差上界 / per-element bound
    assert np.max(np.abs(cond_sum / n_cond - cond_exact)) < 3 * sigma
    assert n_cond / n == pytest.approx(p0, abs=3 * math.sqrt(p0 * (1 - p0) / n))


def test_ac_08_3_erasure_flags_and_propagates() -> None:
    eng = T1Engine(rng=np.random.default_rng(2))
    psi = np.zeros((4, 4), dtype=np.complex128)
    psi[0, 0] = psi[0, 3] = psi[3, 0] = psi[3, 3] = 0.5
    assert eng.prepare((0, 1), Prep(1.0, 1.0, psi)) == 1
    assert eng.state.erased == {0, 1}
    z = Instr(
        {"0": (np.array([[1, 0]], dtype=np.complex128),), "1": (np.array([[0, 1]], dtype=np.complex128),)}
    )
    out = eng.apply_instrument((0,), z)
    assert out.erased
    assert out.label == "erased"
    assert 0 not in eng.state.labels
    assert eng.state.labels == (1,)
    # 無預告：不加入任何 qubit / no herald adds nothing
    eng.reset()
    assert eng.prepare((5,), Prep(0.0, 0.0, np.eye(2, dtype=np.complex128) / 2)) == 0
    assert eng.state.n_live == 0


def _bell_prep() -> Prep:
    v = np.zeros(4, dtype=np.complex128)
    v[0] = v[3] = 1 / math.sqrt(2)
    return Prep(1.0, 0.0, np.outer(v, v.conj()))


def test_ac_08_3_pattern_aborts_on_erasure() -> None:
    z = Instr(
        {
            "0": (np.array([[1, 0]], dtype=np.complex128) * math.sqrt(0.7),),
            "1": (np.array([[0, 1]], dtype=np.complex128) * math.sqrt(0.7),),
            "lost": (np.array([[1, 0]], dtype=np.complex128) * math.sqrt(0.3),
                     np.array([[0, 1]], dtype=np.complex128) * math.sqrt(0.3)),
        },
        frozenset({"lost"}),
        {"0": (0,), "1": (1,)},
    )  # fmt: skip

    def meas(_module: str, _angle: float, _env: Any, _copy: int) -> Instr:
        return z

    # 完全 erasure 的 TP instrument（Σ K†K = I，SIM-E004 檢查）/ a TP total-erasure instrument
    fuse_erase = Instr(
        {"erased": tuple(np.eye(4, dtype=np.complex128)[i : i + 1] for i in range(4))}, frozenset({"erased"})
    )
    steps = (
        PrepStep((0, 1), "bell", 1.0, (0.0, 0.0)),
        MeasStep(0, "mz", "Z", 0.0, (), (), 0, "m0", 0, 0),
        MeasStep(1, "mz", "Z", 0.0, (), (), 0, "m1", 1, 0),
    )
    pat = ExecutablePattern(steps, 2, lambda _k, _e: _bell_prep(), lambda _k, _e: fuse_erase, meas)
    n = 4000
    res = T1Engine(rng=np.random.default_rng(3)).run_pattern(pat, n)
    p_ok = 0.7 * 0.7
    assert set(res.counts) <= {"00", "11"}
    assert res.accepted / n == pytest.approx(p_ok, abs=3 * math.sqrt(p_ok * (1 - p_ok) / n))
    assert res.aborts["measurement_erased"] == n - res.accepted
    # fusion erasure / fusion 的 erasure
    pat2 = ExecutablePattern(
        (PrepStep((0, 1), "bell", 1.0, (0.0, 0.0)), FuseStep((0, 1), "f", ("fx", "fz"))),
        0, lambda _k, _e: _bell_prep(), lambda _k, _e: fuse_erase, meas,
    )  # fmt: skip
    res2 = T1Engine(rng=np.random.default_rng(4)).run_pattern(pat2, 50)
    assert res2.aborts == {"fusion_erased": 50}
    # 預先抽樣的損耗 / pre-sampled loss
    lossy = ExecutablePattern(
        (PrepStep((0, 1), "bell", 0.5, (0.2, 0.0)), *steps[1:]), 2, lambda _k, _e: _bell_prep(),
        lambda _k, _e: fuse_erase, meas,
    )  # fmt: skip
    res3 = T1Engine(rng=np.random.default_rng(5)).run_pattern(lossy, n)
    assert (
        res3.aborts["herald"] + res3.aborts["loss"] + res3.aborts.get("measurement_erased", 0) + res3.accepted
        == n
    )
    cond = T1Engine(rng=np.random.default_rng(6)).run_pattern(lossy, n, condition_on_heralds=True)
    assert cond.presurvival == pytest.approx(0.5 * 0.8)
    assert cond.accepted_fraction == pytest.approx(0.4 * p_ok, abs=4 * cond.accepted_fraction_sigma())


def test_ac_08_3_max_live_raises_sim_e003() -> None:
    eng = T1Engine(max_live=3, rng=np.random.default_rng(0))
    one = Prep(1.0, 0.0, np.array([[1, 0], [0, 0]], dtype=np.complex128))
    for q in range(3):
        eng.prepare((q,), one)
    with pytest.raises(SimulationError) as exc:
        eng.prepare((3,), one)
    assert exc.value.code == "SIM-E003"
    assert eng.state.n_live == 3


def _random_channel_instrument(rng: np.random.Generator, n: int, n_out: int) -> Instr:
    """隨機非破壞性 instrument：K_i 為 2^n × 2^n，Σ K_i†K_i = I（每個結果兩個 Kraus）/ random
    non-destructive instrument with 2^n × 2^n Kraus operators."""
    d = 2**n
    a = rng.normal(size=(2 * n_out * d, d)) + 1j * rng.normal(size=(2 * n_out * d, d))
    q, _ = np.linalg.qr(a)
    ks = [q[i * d : (i + 1) * d, :].astype(np.complex128) for i in range(2 * n_out)]
    return Instr({f"o{j}": (ks[2 * j], ks[2 * j + 1]) for j in range(n_out)})


@pytest.mark.parametrize("n", [1, 2])
def test_ac_08_3_non_destructive_instrument_matches_density_matrix(n: int) -> None:
    """非破壞性 instrument（1→1、2→2，SPEC-ENG-014）：結果機率與條件態（含旁觀 qubit）的軌跡平均等於
    密度矩陣計算（3σ）；輸出 qubit 保持活著，沿用原 id。
    Non-destructive instruments (1→1, 2→2): outcome probabilities and conditional states (with a
    spectator qubit) averaged over trajectories equal the density-matrix result (3σ); output qubits
    stay live under their ids."""
    rng = np.random.default_rng(80 + n)
    d = 2 ** (n + 1)
    rho = _random_rho(rng, d, 3)  # qubit 0..n-1 被量測，最後一個為旁觀者 / last qubit is a spectator
    instr = _random_channel_instrument(rng, n, 2)
    eye = np.eye(2, dtype=np.complex128)
    exact_p: dict[str, float] = {}
    exact_rho: dict[str, C] = {}
    for lab, ks in instr.outcomes.items():
        r = sum(np.kron(k, eye) @ rho @ np.kron(k, eye).conj().T for k in ks)
        exact_p[lab] = float(np.trace(r).real)
        exact_rho[lab] = r / exact_p[lab]
    shots = 4000
    counts = dict.fromkeys(instr.outcomes, 0)
    acc = {lab: np.zeros((d, d), dtype=np.complex128) for lab in instr.outcomes}
    eng = T1Engine(rng=np.random.default_rng(7))
    qubits = tuple(range(n + 1))
    for _ in range(shots):
        eng.reset()
        eng.prepare(qubits, Prep(1.0, 0.0, rho))
        out = eng.apply_instrument(tuple(range(n)), instr)
        st = eng.state
        assert st.psi.ndim == 1
        assert st.psi.shape == (2**st.n_live,)
        assert sorted(st.labels) == list(qubits)
        perm = [st.labels.index(q) for q in qubits]
        v = np.transpose(st.tensor(), perm).reshape(-1)
        counts[out.label] += 1
        acc[out.label] += np.outer(v, v.conj())
    for lab in instr.outcomes:
        p = exact_p[lab]
        assert abs(counts[lab] / shots - p) < 3 * math.sqrt(p * (1 - p) / shots) + 1e-9
        avg = acc[lab] / counts[lab]
        assert np.abs(avg - exact_rho[lab]).max() < 4 / math.sqrt(counts[lab])


def test_ac_08_3_non_destructive_erasure_flags_outputs_and_bad_shapes_raise() -> None:
    """非破壞性 erasure 結果把輸出 qubit 標為 erased；形狀不合的 Kraus 為 ValueError（不是 SIM-E004）。
    A non-destructive erasure outcome flags its outputs; Kraus of the wrong shape raise ValueError."""
    eng = T1Engine(rng=np.random.default_rng(0))
    eng.prepare((0,), Prep(1.0, 0.0, np.eye(2, dtype=np.complex128) / 2))
    lost = Instr({"lost": (np.eye(2, dtype=np.complex128),)}, erasure_outcomes=frozenset({"lost"}))
    out = eng.apply_instrument((0,), lost)
    assert out.erased
    assert 0 in eng.state.erased
    assert eng.state.labels == (0,)
    eng.reset()
    eng.prepare((0,), Prep(1.0, 0.0, np.eye(2, dtype=np.complex128) / 2))
    bad = Instr({"x": (np.ones((3, 2), dtype=np.complex128),)})
    with pytest.raises(ValueError, match="Kraus"):
        eng.apply_instrument((0,), bad)


def test_ac_08_3_purification_cache_checks_identity() -> None:
    """純化快取以 id 為鍵但比對物件身分：同一 id 的不同製備不會拿到舊的分解（SPEC-ENG-014）。
    The purification cache is keyed by id but identity-checked: a different preparation under the
    same id never gets the stale decomposition."""
    eng = T1Engine(rng=np.random.default_rng(0))
    zero = Prep(1.0, 0.0, np.diag([1.0, 0.0]).astype(np.complex128))
    one = Prep(1.0, 0.0, np.diag([0.0, 1.0]).astype(np.complex128))
    w, v = eng._purification(zero)
    # 模擬 id 被回收：把 zero 的分解放在 one 的 id 下 / simulate a recycled id
    eng._purif[id(one)] = (zero, w, v)
    eng.prepare((0,), one)
    assert abs(eng.state.psi[1]) == pytest.approx(1.0)


def test_spec_eng_014_apply_instrument_checks_cp_tni_and_tp() -> None:
    """SPEC-ENG-014（spec §9.2）：T1 作用 instrument 前檢查每個結果 CP-TNI 與整體 TP，違反時 SIM-E004。
    T1 checks per-outcome CP-TNI and whole-instrument TP before applying, else SIM-E004."""
    good = _random_povm(np.random.default_rng(4), 3)
    eng = T1Engine(rng=np.random.default_rng(0))
    zero = Prep(1.0, 0.0, np.diag([1.0, 0.0]).astype(np.complex128))
    assert eng.prepare((0,), zero) == 1
    eng.apply_instrument((0,), good)  # TP：通過 / passes
    # 不 TP（總和 0.9 I）/ not TP
    lossy = Instr({k: tuple(m * math.sqrt(0.9) for m in v) for k, v in good.outcomes.items()})
    # 單一結果的 effect 超過 I / one outcome's effect exceeds I
    big = Instr(
        {
            "a": (np.array([[1.2, 0.0]], dtype=np.complex128),),
            "b": (np.array([[0.0, 1.0]], dtype=np.complex128),),
        }
    )
    for bad in (lossy, big):
        e = T1Engine(rng=np.random.default_rng(0))
        e.prepare((0,), zero)
        with pytest.raises(SimulationError, match="SIM-E004"):
            e.apply_instrument((0,), bad)

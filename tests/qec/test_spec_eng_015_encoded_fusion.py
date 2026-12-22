"""SPEC-ENG-015（spec §9.4 ``encoded_fusion_22``、§14.2）：(2,2) Shor 編碼 fusion 由物理 fusion instrument
組合。

1. 組合（密度矩陣、同記錄合併）與獨立的逐 Kraus 純態列舉完全一致。
2. 物理 fusion 與輸入無關（只有預告的 erasure）時，與古典列舉 :func:`encoded22` 完全一致（含損耗）。
3. 真實的 type-II fusion 只在 ZZ 奇宇稱成功：同一區塊的兩個物理 fusion 的成敗完全相關（Z1Z2 是穩定子），
   古典 i.i.d. 列舉看不到這個關聯；晶格模型採用組合結果。

1. The composition (density matrix, records merged) equals an independent pure-state enumeration
   over every Kraus operator.
2. For an input-independent physical fusion (heralded erasure only) it equals the classical
   enumeration :func:`encoded22` exactly, loss included.
3. A real type-II fusion succeeds only on odd ZZ parity, so the two physical fusions of a block
   succeed or fail together (Z1Z2 is a stabilizer); the i.i.d. enumeration misses this and the
   lattice model uses the composition.
"""

from __future__ import annotations

import itertools
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from qcsope.channels import extract_instrument
from qcsope.channels.extraction import Instrument, Provenance
from qcsope.hardware import load_device
from qcsope.qec import build_fbqc_lattice
from qcsope.qec.errors import (
    _encoded_basis,
    _photon_flip_joint,
    _record_of,
    _xor_conv,
    encoded22,
    encoded_fusion_22,
    fusion_outcome_model,
    lattice_error_model,
)

P1 = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_primitives.qhdl.yaml"
S = 1 / np.sqrt(2)


@cache
def _fusion(name: str) -> Instrument:
    return extract_instrument(load_device(P1, preset="ideal").realize(seed=0), name, cache_dir=False)


def _bell(xx: int, zz: int) -> np.ndarray:
    v = np.zeros(4, dtype=np.complex128)
    v[zz] = S
    v[2 + (1 ^ zz)] = (-1) ** xx * S
    return v


def _erasing(p: float) -> Instrument:
    """輸入無關：機率 p 預告 erasure，否則完美 Bell 量測 / input-independent heralded erasure."""
    out = {
        f"success_xx{a}_zz{b}": (np.sqrt(1 - p) * _bell(a, b).conj()[None, :],)
        for a, b in itertools.product((0, 1), repeat=2)
    }
    out["erased"] = tuple(np.sqrt(p) * np.eye(4, dtype=np.complex128)[i][None, :] for i in range(4))
    return Instrument(
        2, 0, out, frozenset({"erased"}), {k: () for k in out}, Provenance("t", (), {}, {}, {}, "0", 0)
    )


def _brute(instr: Instrument, bx: int, bz: int) -> np.ndarray:
    code = _encoded_basis()
    psi = S * (np.kron(code[0], code[bz]) + (-1) ** bx * np.kron(code[1], code[1 ^ bz]))
    p = np.zeros((9, 9, 9, 9))

    def go(state: np.ndarray, recs: tuple[int, ...], w: float) -> None:
        if len(recs) == 4:
            p[recs] += w
            return
        n = state.ndim
        t = np.moveaxis(state, [0, n // 2], [0, 1]).reshape(4, -1)
        for lab, ks in instr.outcomes.items():
            x, z = _record_of(lab)
            for k in ks:
                post = (k @ t).reshape((2,) * (n - 2))
                q = float(np.vdot(post, post).real)
                if q > 1e-15:
                    go(post / np.sqrt(q), (*recs, 3 * x + z), w * q)

    go(psi.reshape((2,) * 8), (), 1.0)
    return p


@pytest.mark.parametrize("name", ["fusion_II", "fusion_II_boosted"])
def test_spec_eng_015_composition_matches_kraus_enumeration(name: str) -> None:
    instr = _fusion(name)
    comp = encoded_fusion_22(instr, randomize_failure_basis=False)
    for i, (bx, bz) in enumerate(itertools.product((0, 1), repeat=2)):
        np.testing.assert_allclose(comp.p0[i], _brute(instr, bx, bz), atol=1e-12)
        assert comp.p0[i].sum() == pytest.approx(1.0, abs=1e-9)


@pytest.mark.parametrize("eta", [(1.0, 1.0), (0.95, 0.9)])
def test_spec_eng_015_input_independent_fusion_equals_classical(eta: tuple[float, float]) -> None:
    instr = _erasing(0.1)
    comp = encoded_fusion_22(instr).joint(eta)
    phys = fusion_outcome_model(instr).with_photon_loss(eta).symmetrized()
    ref = encoded22(phys).symmetrized().joint
    np.testing.assert_allclose(0.5 * (comp + comp.T), ref, atol=1e-12)
    # 製備的 Pauli 錯誤（X、Z 對稱時與 XOR 合成一致）/ preparation Paulis (symmetric X, Z)
    pp = (0.01, 0.003, 0.01)
    q = _photon_flip_joint(*pp)
    comp = encoded_fusion_22(instr, pp).joint(eta)
    ref = encoded22(phys.with_flips(_xor_conv(q, q)).symmetrized()).symmetrized().joint
    np.testing.assert_allclose(0.5 * (comp + comp.T), ref, atol=1e-12)


def test_spec_eng_015_type_ii_block_correlation_is_kept() -> None:
    instr = _fusion("fusion_II")
    comp = encoded_fusion_22(instr, randomize_failure_basis=False)
    # 區塊 1 的兩個物理 fusion：一個成功另一個必成功 / within block 1 both succeed or both fail
    p = comp.p0.sum(axis=0) / 4
    succ = np.array([r % 3 != 2 and r // 3 != 2 for r in range(9)])
    both = p[np.ix_(succ, succ)].sum()
    one = p[np.ix_(succ, ~succ)].sum() + p[np.ix_(~succ, succ)].sum()
    assert both == pytest.approx(0.5, abs=1e-9)
    assert one == pytest.approx(0.0, abs=1e-12)
    # 晶格模型使用組合結果（追溯步驟 T1 → T2）/ the lattice model uses the composition
    lat = build_fbqc_lattice(2, 2, "ring6_encoded22")
    fm = fusion_outcome_model(instr)
    lem = lattice_error_model(lat, fm)
    assert any(s.method == "encoded_fusion_22" and s.from_tier == "T1" for s in lem.trace)
    j = encoded_fusion_22(instr).joint()
    np.testing.assert_allclose(lem.joint[0], 0.5 * (j + j.T), atol=1e-12)
    assert lem.joint[0][2].sum() < encoded22(fm.symmetrized()).symmetrized().joint[2].sum() - 0.1


@pytest.mark.parametrize("name", ["fusion_II", "fusion_II_boosted"])
def test_spec_eng_015_encoded_fusion_is_an_instrument(name: str) -> None:
    """spec §9.4：``encoded_fusion_22`` 是 Instrument(2→0)（composed, T1）；CP-TNI 且 TP，邏輯 Bell 態
    上的讀值分佈與記錄表 ``p0`` 一致 / the encoded fusion is an Instrument(2→0) consistent with p0."""
    instr = _fusion(name)
    pp = (0.002, 0.001, 0.003)
    comp = encoded_fusion_22(instr, pp)
    ins = comp.instrument()
    assert (ins.n_qubits_in, ins.n_qubits_out) == (2, 0)
    assert ins.tp_error() < 1e-9
    assert all(ins.max_effect_eigenvalue(m) <= 1 + 1e-9 for m in ins.outcomes)
    assert ins.approximations[-1].method == "instrument_composition"
    # 邏輯空間的基底是 |ab⟩（a, b = 邏輯 0/1），_bell 給同一基底的 Bell 態 / logical basis |ab⟩
    for i, (bx, bz) in enumerate(itertools.product((0, 1), repeat=2)):
        v = _bell(bx, bz)
        rho = np.outer(v, v.conj())
        # 讀值正確（= (bx, bz)）的機率 = 記錄表中邏輯讀值無錯的機率 / probability of reading (bx, bz)
        p_ok = ins.probability(f"XX={bx},ZZ={bz}", rho)
        p_any = sum(ins.probability(m, rho) for m in ins.outcomes)
        assert p_any == pytest.approx(1.0, abs=1e-9)
        assert comp.p0[i].sum() == pytest.approx(1.0, abs=1e-9)
        assert 0.0 < p_ok <= 1.0
    # 平均後的 (OK/FLIP/ERASE) 聯合分佈與 joint() 一致 / averaged joint agrees with joint()
    j = comp.joint()
    avg = np.zeros((3, 3))
    for bx, bz in itertools.product((0, 1), repeat=2):
        v = _bell(bx, bz)
        rho = np.outer(v, v.conj())
        for m in ins.outcomes:
            xs, zs = m[3], m[-1]
            sx = 2 if xs == "e" else int(xs) ^ bx
            sz = 2 if zs == "e" else int(zs) ^ bz
            avg[sx, sz] += 0.25 * ins.probability(m, rho)
    np.testing.assert_allclose(avg, j, atol=1e-9)

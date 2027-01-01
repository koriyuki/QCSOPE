"""Stim 配接層對替換前的自寫 tableau、frame 與符號表（spec §23.6 規則 2、3）。
The Stim adapters against the in-house tableau, frames and symbolic table they replaced (§23.6 rules 2, 3).

``stabilizer_be0f5ff.json`` 由 main@be0f5ff 的程式以相同的隨機電路產生：每個電路一個雜湊，內容為量測結果
與標準形的穩定子（或 frame 位元、符號表的答案）。這些輸出都是確定的，所以必須完全相同。
The file was made by the code of main@be0f5ff on the same random circuits: one hash per circuit over the
measured bits and the canonical stabilizers (or the frame bits, or the symbolic table's answers). All of
these are deterministic, so they must be identical.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from qcsope.compiler.stabilizer import Pauli, SymbolicTableau
from qcsope.engines.t2 import FrameSimulator, PauliString, Tableau

OLD = Path(__file__).parent / "stabilizer_be0f5ff.json"
CIRCUITS = {"tableau": 1000, "symbolic": 1000, "frame": 200}


def _digest(parts: list[str]) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


def _random_pauli(rng: np.random.Generator, n: int) -> str:
    return "".join("IXYZ"[k] for k in rng.integers(0, 4, n))


def _canonical(rows: list[PauliString]) -> list[str]:
    """GF(2) 消去後的生成元（最簡列階梯形，含正負號）/ the generators in reduced row-echelon form with
    signs, computed here independently of both implementations."""
    n = rows[0].n
    bits = np.array([np.concatenate([g.x, g.z]) for g in rows], dtype=np.int64)
    sign = np.array([g.sign for g in rows], dtype=np.int64)

    def multiply(i: int, k: int) -> None:
        x1, z1, x2, z2 = bits[k, :n], bits[k, n:], bits[i, :n], bits[i, n:]
        # i 的冪次：P_k · P_i / power of i of the product P_k · P_i
        g = np.where(
            (x1 == 1) & (z1 == 1),
            z2 - x2,
            np.where(x1 == 1, z2 * (2 * x2 - 1), np.where(z1 == 1, x2 * (1 - 2 * z2), 0)),
        )
        total = int(2 * sign[i] + 2 * sign[k] + g.sum()) % 4
        assert total % 2 == 0
        sign[i] = total // 2
        bits[i] ^= bits[k]

    r = 0
    for c in range(2 * n):
        hit = np.flatnonzero(bits[r:, c]) + r
        if not hit.size:
            continue
        k = int(hit[0])
        bits[[r, k]], sign[[r, k]] = bits[[k, r]], sign[[k, r]]
        for i in np.flatnonzero(bits[:, c]).tolist():
            if i != r:
                multiply(i, r)
        r += 1
        if r == len(rows):
            break
    return [f"{s}{''.join(map(str, b))}" for s, b in zip(sign, bits, strict=True)]


def tableau_digest(seed: int) -> str:
    """H/S/S†/X/Y/Z/CX/CZ 與一般 Pauli 量測的隨機電路 / random Cliffords with Pauli measurements."""
    rng = np.random.default_rng([1, seed])
    n = int(rng.integers(1, 9))
    t, coins, bits = Tableau(n), np.random.default_rng([2, seed]), []
    for _ in range(int(rng.integers(5, 8 * n + 6))):
        u = rng.random()
        if u < 0.5 or n == 1:
            t.apply(["h", "s", "sdg", "x", "y", "z"][int(rng.integers(6))], (int(rng.integers(n)),))
        elif u < 0.85:
            a, b = (int(v) for v in rng.permutation(n)[:2])
            t.apply("cx" if u < 0.68 else "cz", (a, b))
        else:
            p = PauliString.from_str(("-" if rng.random() < 0.5 else "+") + _random_pauli(rng, n))
            bits.append(f"{int(t.is_deterministic(p))}{t.measure_pauli(p, coins)}")
    return _digest([" ".join(bits), *_canonical(t.stabilizers())])


def symbolic_digest(seed: int) -> str:
    """量測變數的符號正負號，含錯誤的情形 / symbolic signs over outcome variables, errors included."""
    rng = np.random.default_rng([3, seed])
    n = int(rng.integers(1, 11))
    t, out = SymbolicTableau(), []

    def ops() -> list[tuple[int, str]]:
        return [(q, c) for q, c in enumerate(_random_pauli(rng, n)) if c != "I" and rng.random() < 0.6]

    for q in range(n):
        t.add(Pauli.of([(q, "XYZ"[int(rng.integers(3))])]))
    known: list[Pauli] = []
    for k in range(int(rng.integers(0, 3 * n + 1))):
        p = Pauli.of(ops())
        named = rng.random() < 0.7
        bit = int(rng.integers(2))
        try:
            t.measure(p, f"m{k}" if named else bit)
            out.append("ok")
            known.append(p)
        except ValueError as e:
            out.append(str(e))
    for p in [*known, *(Pauli.of(ops()) for _ in range(10)), *(Pauli.of([(q, "Z")]) for q in range(n))]:
        try:
            out.append(str(t.sign_of(p)))
        except ValueError as e:
            out.append(str(e))
    return _digest(out)


def frame_digest(seed: int) -> str:
    """給定的 Pauli 遮罩經隨機 Clifford 傳遞後的 X、Z frame / X and Z frames of given Pauli masks."""
    rng = np.random.default_rng([4, seed])
    n, shots = int(rng.integers(2, 9)), int(rng.choice([1, 63, 64, 65, 300]))
    sim = FrameSimulator(n, shots)
    for _ in range(int(rng.integers(5, 40))):
        u = rng.random()
        if u < 0.3:
            q = rng.integers(0, n, 3)  # 可重複 / may repeat
            x, z = rng.random((2, 3, shots)) < 0.3
            sim.inject_pauli_mask(q, x, z)
        elif u < 0.6:
            sim.apply(["h", "s", "sdg", "x", "y", "z", "i"][int(rng.integers(7))], (int(rng.integers(n)),))
        else:
            a, b = (int(v) for v in rng.permutation(n)[:2])
            sim.apply("cx" if u < 0.8 else "cz", (a, b))
    flips = sim.measure(np.arange(n), "".join(rng.choice(["X", "Z"], n)))
    return _digest(
        [np.asarray(v).astype("<u8").tobytes().hex() for v in (sim.fx, sim.fz)]
        + [np.packbits(flips).tobytes().hex()]
    )


DIGESTS = {"tableau": tableau_digest, "symbolic": symbolic_digest, "frame": frame_digest}


@pytest.mark.parametrize("kind", list(CIRCUITS))
def test_spec_23_6_deterministic_outputs_equal_the_old_code(kind: str) -> None:
    want = json.loads(OLD.read_text(encoding="utf-8"))[kind]
    assert len(want) == CIRCUITS[kind]
    got = [DIGESTS[kind](s) for s in range(CIRCUITS[kind])]
    assert [s for s, (a, b) in enumerate(zip(got, want, strict=True)) if a != b] == []

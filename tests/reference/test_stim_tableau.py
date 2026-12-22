"""參考交叉驗證：自寫的 Aaronson–Gottesman tableau 對 Stim（spec §8.4、§23.2；選配，缺套件時 skip）。

Reference cross-check: the in-house Aaronson–Gottesman tableau against Stim (spec §8.4, §23.2;
optional, skipped when the package is absent). Random Clifford circuits with mid-circuit Z
measurements (Stim is post-selected on our outcome) must give the same stabilizer group and the same
deterministic measurement results.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.engines.t2.tableau import PauliString, Tableau

stim = pytest.importorskip("stim")

_ONE_Q = ("h", "s", "sdg", "x_gate", "y_gate", "z_gate")
_STIM_1Q = {"h": "H", "s": "S", "sdg": "S_DAG", "x_gate": "X", "y_gate": "Y", "z_gate": "Z"}


def _canonical(gens: list[str]) -> list[str]:
    tab = stim.Tableau.from_stabilizers([stim.PauliString(g) for g in gens])
    return [str(p) for p in tab.to_stabilizers(canonicalize=True)]


@pytest.mark.parametrize("seed", range(12))
def test_reference_tableau_matches_stim(seed: int) -> None:
    rng = np.random.default_rng(seed)
    n = int(rng.integers(2, 9))  # n ≤ 8（spec §8.4）
    ours = Tableau(n)
    ref = stim.TableauSimulator()
    ref.set_num_qubits(n)
    meas = np.random.default_rng(seed + 100)
    for _ in range(12 * n):
        r = rng.random()
        if r < 0.55:
            g = _ONE_Q[int(rng.integers(len(_ONE_Q)))]
            q = int(rng.integers(n))
            ours.apply({"x_gate": "x", "y_gate": "y", "z_gate": "z"}.get(g, g), (q,))
            ref.do(stim.Circuit(f"{_STIM_1Q[g]} {q}"))
        elif r < 0.9:
            a, b = (int(v) for v in rng.choice(n, 2, replace=False))
            name = "cx" if r < 0.75 else "cz"
            ours.apply(name, (a, b))
            ref.do(stim.Circuit(f"{name.upper()} {a} {b}"))
        else:
            q = int(rng.integers(n))
            det = ref.peek_z(q)  # ±1 確定、0 隨機 / ±1 deterministic, 0 random
            bit = ours.measure_z(q, meas)
            if det != 0:
                assert bit == int(det == -1)
            ref.postselect_z(q, desired_value=bool(bit))
    got = _canonical([str(p) for p in ours.stabilizers()])
    want = [str(p) for p in ref.canonical_stabilizers()]
    assert got == want
    for q in range(n):
        z = PauliString.of(n, [(q, "Z")])
        assert ours.is_deterministic(z) == (ref.peek_z(q) != 0)

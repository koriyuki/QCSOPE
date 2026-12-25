"""D-03（第二輪）：P2 用最短的 J 序列（spec §10.3：Rz(α) = J(0) J(α)、Rx(β) = J(β) J(0)）。

D-03 (round 2): P2 uses the shortest run of J's (spec §10.3: Rz(α) = J(0) J(α), Rx(β) = J(β) J(0)). An X
rotation used to cost three J's: three more photonic nodes and feed-forward measurements.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from fbqc_helpers import p2_cached

from qcsope.compiler import CompileOptions, compile
from qcsope.compiler.angles import Rotation
from qcsope.compiler.native import decompose, rotation_to_j
from qcsope.compiler.pattern import build_pattern, needs_feedforward
from qcsope.frontend import QuantumCircuit
from qcsope.validation import ideal_output_state
from qcsope.validation.ideal import circuit_unitary
from qcsope.validation.pattern import equal_up_to_phase, native_state, native_unitary

#: spec §10.3 的驗證容差 / the validation tolerance of spec §10.3
TOL = 1e-10
PI = math.pi

# 閘序列 → 最短的 J 數。1 個 J 為 H·Rz(a)；2 個為 Rx(b)·Rz(a)（含純 X、純 Z 旋轉）；其他要 3 個 /
# gates → the shortest number of J's. One J is H·Rz(a), two are Rx(b)·Rz(a) (pure X and Z rotations
# included), everything else takes three
FORMS: dict[str, tuple[list[tuple[str, tuple[float, ...]]], int]] = {
    "identity": ([("h", ()), ("h", ())], 0),
    "h": ([("h", ())], 1),
    "rz_then_h": ([("rz", (0.7,)), ("h", ())], 1),
    "ry_half_pi": ([("ry", (PI / 2,))], 1),  # Ry(π/2) = H·Z
    "x": ([("x", ())], 2),
    "y": ([("y", ())], 2),
    "z": ([("z", ())], 2),
    "t": ([("t", ())], 2),
    "rx": ([("rx", (0.4,))], 2),
    "rx_negative": ([("rx", (-2.9,))], 2),
    "rx_tiny": ([("rx", (1e-7,))], 2),
    "rz": ([("rz", (-1.3,))], 2),
    "h_rz_h": ([("h", ()), ("rz", (0.4,)), ("h", ())], 2),  # = Rx(0.4)
    "rz_then_rx": ([("rz", (0.3,)), ("rx", (2.5,))], 2),
    "z_then_rx": ([("z", ()), ("rx", (PI - 0.2,))], 2),
    "rx_then_rz": ([("rx", (0.4,)), ("rz", (0.3,))], 3),
    "ry": ([("ry", (0.7,))], 3),
    "u": ([("u", (0.7, 0.4, -1.1))], 3),
}


def _circuit(gates: list[tuple[str, tuple[float, ...]]]) -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    for name, params in gates:
        getattr(qc, name)(*params, 0)
    return qc


@pytest.mark.parametrize("name", list(FORMS))
def test_r2_d_03_each_form_is_shortest_and_exact(name: str) -> None:
    gates, n_j = FORMS[name]
    qc = _circuit(gates)
    nir = decompose(qc, prepare_zero=False)
    assert nir.count("J") == n_j
    assert equal_up_to_phase(native_unitary(nir), circuit_unitary(qc.to_ir())) < TOL
    # 接在初始的 J(0) 之後也不超過 3 個 / never more than three behind the initial J(0) either
    prepared = decompose(qc)
    assert prepared.count("J") <= 3
    assert equal_up_to_phase(native_state(prepared), ideal_output_state(qc.to_ir())) < TOL


def test_r2_d_03_grid_of_rotations() -> None:
    """特殊角附近（條件的邊界）的么正矩陣都正確 / exact next to the special angles, where the forms meet."""
    h = np.array([[1, 1], [1, -1]]) / math.sqrt(2)
    special = (0.0, PI / 2, PI, -PI / 2, 0.3, 1e-6, 1e-9, 1e-11, 1e-13, PI - 1e-9)

    def rot(axis: tuple[float, float, float], a: float) -> Rotation:
        return Rotation.axis_angle(*axis, a)

    for a in special:
        for b in special:
            for c in special:
                r = rot((0, 0, 1), a).then(rot((1, 0, 0), b)).then(rot((0, 0, 1), c))
                want = np.array([[r.w - 1j * r.z, -r.y - 1j * r.x], [r.y - 1j * r.x, r.w + 1j * r.z]])
                got = np.eye(2, dtype=complex)
                for angle in rotation_to_j(r):
                    got = h @ np.diag([np.exp(-0.5j * angle), np.exp(0.5j * angle)]) @ got
                assert equal_up_to_phase(got, want) < TOL, (a, b, c)


def test_r2_d_03_x_rotations_need_no_extra_nodes_or_feedforward() -> None:
    # rx：|+⟩ –J(0.4)– 輸出 / rx: |+⟩ –J(0.4)– output
    one = build_pattern(decompose(QuantumCircuit(1).rx(0.4, 0).measure_all()))
    assert (len(one.nodes), sum(map(needs_feedforward, one.nodes.values()))) == (2, 0)
    # 每條線：rx（1 個 J）、CZ、rx（2 個 J）→ 4 個節點；只有第二個 rx 的角度有 X 依賴 / each wire: rx (one
    # J), CZ, rx (two J's) → four nodes; only the second rx's angle has an X dependency
    qc = QuantumCircuit(2).rx(0.4, 0).rx(0.7, 1).cz(0, 1).rx(0.3, 0).rx(0.2, 1).measure_all()
    two = build_pattern(decompose(qc))
    assert (len(two.nodes), sum(map(needs_feedforward, two.nodes.values()))) == (8, 2)


def test_r2_d_03_rx_compiles_with_the_default_options() -> None:
    """以前是 COMP-E030（最佳成功率 0.316 < 0.5）/ used to be COMP-E030 (best success 0.316 < 0.5)."""
    prog = compile(
        QuantumCircuit(1).rx(0.4, 0).measure_all(), p2_cached(), CompileOptions(route="mbqc")
    )
    assert prog.predicted_shot_success >= 0.5

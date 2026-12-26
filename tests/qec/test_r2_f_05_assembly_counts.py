"""R2-F-05：資源估計包含 6-ring 的組裝；模型沒有涵蓋的部分寫在報告、警告與 trace。

R2-F-05: the resource estimate includes the assembly of the 6-rings, and the report, the warnings and the
trace say what the model leaves out.

以前每個 6-ring 只算 2 個 GHZ-3（324 / 3 = 108），且沒有計入組裝的 fusion。這裡用獨立的 GF(2) stabilizer
計算證明所需的數目，不用本程式的公式。
It used to count two GHZ-3 states per 6-ring (324 / 3 = 108) and no assembly fusions. An independent GF(2)
stabilizer calculation, not our formula, shows here how many are needed.
"""

from __future__ import annotations

import numpy as np
import pytest
from conftest import near_threshold_device
from numpy.typing import NDArray

from qcsope.compiler.fusion import build_fusion_network
from qcsope.compiler.pattern import MeasurementPattern, PatternNode
from qcsope.frontend import QuantumCircuit
from qcsope.logical import LogicalErrorModel
from qcsope.logical.model import PatchCost
from qcsope.qec import build_fbqc_lattice, device_qec_model, lattice_model
from qcsope.qec.errors import ASSEMBLY_ASSUMED_IDEAL, ASSEMBLY_ASSUMED_IDEAL_EN
from qcsope.results.resources import LogicalResourceReport

GF2 = NDArray[np.uint8]


# ------------------------------------------------------------------- GF(2) stabilizer 計算 / calculus
def _row(n: int, x: tuple[int, ...] = (), z: tuple[int, ...] = ()) -> GF2:
    """Pauli 算符（忽略正負號）/ a Pauli operator, sign ignored: (x | z)."""
    out = np.zeros(2 * n, dtype=np.uint8)
    out[list(x)] ^= 1
    out[[n + q for q in z]] ^= 1
    return out


def _rank(m: GF2) -> int:
    m, r = m.copy(), 0
    for c in range(m.shape[1]):
        hit = np.flatnonzero(m[r:, c])
        if hit.size == 0:
            continue
        m[[r, r + hit[0]]] = m[[r + hit[0], r]]
        for i in np.flatnonzero(m[:, c]):
            if i != r:
                m[i] ^= m[r]
        r += 1
        if r == m.shape[0]:
            break
    return r


def _kernel(m: GF2) -> GF2:
    """左零空間：k 使 k·m = 0 / the left null space of m."""
    rows, cols = m.shape
    a = np.hstack([m.copy(), np.eye(rows, dtype=np.uint8)])
    r = 0
    for c in range(cols):
        hit = np.flatnonzero(a[r:, c])
        if hit.size == 0:
            continue
        a[[r, r + hit[0]]] = a[[r + hit[0], r]]
        for i in np.flatnonzero(a[:, c]):
            if i != r:
                a[i] ^= a[r]
        r += 1
        if r == rows:
            break
    return a[r:, cols:]


def _after_measuring(stab: GF2, measured: GF2, qubits: tuple[int, ...]) -> GF2:
    """量測後其餘 qubit 的 stabilizer：與所有量測對易、且可用量測算符消去 ``qubits`` 上作用的元素。
    Stabilizers of the other qubits after the measurements: the elements that commute with all of them and
    whose action on ``qubits`` the measured operators cancel."""
    n = stab.shape[1] // 2
    omega = np.hstack([measured[:, n:], measured[:, :n]])
    keep = (_kernel((stab @ omega.T % 2).astype(np.uint8)) @ stab % 2).astype(np.uint8)
    both = np.vstack([keep, measured])
    cols = [*qubits, *(n + q for q in qubits)]
    k = _kernel(both[:, cols])
    out = (k @ both % 2).astype(np.uint8)
    assert not out[:, cols].any()
    return out


class _Assembly:
    """GHZ-3 態與 type-II fusion 組成的網路 / a network of GHZ-3 states and type-II fusions."""

    def __init__(self, n_ghz: int) -> None:
        self.n = 3 * n_ghz
        self.stab: list[GF2] = []
        self.measured: list[GF2] = []
        self.fused: list[int] = []

    def ghz(self, i: int, colour: str) -> tuple[int, int, int]:
        """|000⟩ + |111⟩（colour Z）或其三個 qubit 都加 H 的態（colour X）/ the GHZ state, or with H on all."""
        q = (3 * i, 3 * i + 1, 3 * i + 2)
        xxx, zz = [q], [(q[0], q[1]), (q[1], q[2])]
        self.stab += [_row(self.n, x=s) if colour == "Z" else _row(self.n, z=s) for s in xxx]
        self.stab += [_row(self.n, z=s) if colour == "Z" else _row(self.n, x=s) for s in zz]
        return q

    def fuse(self, a: int, b: int, hadamard: bool = False) -> None:
        """Bell 量測 XX、ZZ；``hadamard``：先在 b 上作用 H / a Bell measurement, optionally with H on b."""
        n = self.n
        if hadamard:
            self.measured += [_row(n, x=(a,), z=(b,)), _row(n, x=(b,), z=(a,))]
        else:
            self.measured += [_row(n, x=(a, b)), _row(n, z=(a, b))]
        self.fused += [a, b]

    def result(self) -> GF2:
        assert len(set(self.fused)) == len(self.fused)
        assert len(self.stab) == self.n
        return _after_measuring(np.array(self.stab), np.array(self.measured), tuple(self.fused))


def _same_state(got: GF2, target: GF2, n_left: int) -> bool:
    """stabilizer 群相同（忽略正負號），且是 ``n_left`` 個 qubit 的純態 / the same stabilizer group up to signs, of
    a pure state of ``n_left`` qubits."""
    return _rank(got) == _rank(target) == _rank(np.vstack([got, target])) == n_left


def test_r2_f_05_six_ghz_states_and_six_fusions_make_a_6_ring() -> None:
    net = _Assembly(6)
    qs = [net.ghz(i, "Z") for i in range(6)]
    for i in range(6):
        net.fuse(qs[i][2], qs[(i + 1) % 6][1], hadamard=True)
    ring = [q[0] for q in qs]
    target = np.array([_row(net.n, x=(ring[i],), z=(ring[i - 1], ring[(i + 1) % 6])) for i in range(6)])
    assert _same_state(net.result(), target, 6)
    # 任何數目：3k − 2f 個光子留下 6 個，且連通並閉合一個環需要 f ≥ k → k ≥ 6 / any number k of GHZ-3 states
    # with f fusions leaves 3k − 2f photons, and joining them into one loop takes f ≥ k, hence k ≥ 6
    counts = [(k, f) for k in range(1, 12) for f in range(k, 18) if 3 * k - 2 * f == 6]
    assert min(k for k, _ in counts) == 6


def test_r2_f_05_the_encoded_6_ring_takes_24_ghz_states_and_24_fusions() -> None:
    """(2,2) Shor 碼：每個環上的 qubit 用 1 個 GHZ-3（兩條環邊與碼）加 3 個組成碼樹，樹內 3 個 fusion / per ring
    qubit one GHZ-3 (two ring links and the code) plus three for the code tree, with three fusions in it."""
    net = _Assembly(24)
    blocks, links = [], []
    for i in range(6):
        node = net.ghz(4 * i, "Z")
        top = net.ghz(4 * i + 1, "Z")
        left, right = net.ghz(4 * i + 2, "X"), net.ghz(4 * i + 3, "X")
        net.fuse(node[0], top[0])
        net.fuse(top[1], left[0])
        net.fuse(top[2], right[0])
        links.append((node[1], node[2]))
        blocks.append((left[1], left[2], right[1], right[2]))
    for i in range(6):
        net.fuse(links[i][1], links[(i + 1) % 6][0], hadamard=True)
    n = net.n
    rows = []
    for i, (a, b, c, d) in enumerate(blocks):
        # 碼的 stabilizer：XX 在每對之內、ZZZZ；邏輯 Z = ZZ（一對）、邏輯 X = XX（每對各一個）/ code
        # stabilizers: XX inside each pair and ZZZZ; logical Z = ZZ on a pair, logical X = X on one of each
        rows += [_row(n, x=(a, b)), _row(n, x=(c, d)), _row(n, z=(a, b, c, d))]
        left, right = blocks[i - 1], blocks[(i + 1) % 6]
        rows.append(_row(n, x=(a, c), z=(left[0], left[1], right[0], right[1])))
    assert _same_state(net.result(), np.array(rows), 24)


def _ring_pattern(m: int) -> MeasurementPattern:
    nodes = {i: PatternNode(i, "Z", 0.0, frozenset(), frozenset(), True, True, i, clbit=i) for i in range(m)}
    edges = frozenset((min(i, (i + 1) % m), max(i, (i + 1) % m)) for i in range(m))
    frame = {i: (frozenset[int](), frozenset[int]()) for i in range(m)}
    return MeasurementPattern(nodes, edges, tuple(range(m)), frame, {i: i for i in range(m)}, m, m, True)


def test_r2_f_05_the_lattice_counts_agree_with_the_compiler() -> None:
    net = build_fusion_network(_ring_pattern(6))
    lat = build_fbqc_lattice(3, 3, "ring6")
    assert lat.n_resource_states == 54  # 3 × 3 × 3 晶胞，各 2 個環 / cells of two rings each
    assert lat.n_ghz3 == 54 * len(net.resource_states) == 324
    assert lat.n_assembly_fusions == 54 * len(net.fusions) == 324
    enc = build_fbqc_lattice(3, 3, "ring6_encoded22")
    assert (enc.n_ghz3, enc.n_assembly_fusions) == (54 * 24, 54 * 24)


@pytest.mark.parametrize("resource", ["ring6", "ring6_encoded22", "rhg"])
def test_r2_f_05_photons_are_conserved(resource: str) -> None:
    """GHZ-3 的每個光子恰好被一個 fusion 或一次量測消耗 / one fusion or measurement consumes each photon."""
    lat = build_fbqc_lattice(3, 4, resource)  # type: ignore[arg-type]
    assert 3 * lat.n_ghz3 == 2 * lat.n_assembly_fusions + lat.n_photons


def test_r2_f_05_patch_cost_counts_assembly_and_attempts() -> None:
    c = PatchCost.of(build_fbqc_lattice(3, 3, "ring6"), 146)
    assert (c.resource_states, c.ghz3_states, c.assembly_fusions) == (54, 324, 324)
    assert c.fusions == 324 + 162  # 組裝 + 晶格 / assembly + lattice
    assert c.photons == 2 * c.fusions == 972
    assert c.generators == 324 // 3 * 146  # 每層同時運作 / at work in each layer
    # 每次嘗試 6 個光子，成功時留下 3 個（spec §10.2）；boosted fusion 另有 4 個輔助光子 / six photons per
    # attempt, three remain; a boosted fusion adds four ancilla photons
    assert c.photons_generated("II") == 6 * 146 * 324
    assert c.photons_generated("II_boosted") == 6 * 146 * 324 + 4 * 486


def test_r2_f_05_report_and_warnings_say_what_is_missing() -> None:
    m = LogicalErrorModel.ideal(3)
    rep = m.logical_resources(QuantumCircuit(2).h(0).cx(0, 1).to_ir())
    assert rep.not_modelled == (ASSEMBLY_ASSUMED_IDEAL,)
    assert rep.assembly_fusions == rep.ghz3_states == rep.photons / 3 > 0
    assert LogicalResourceReport.from_json(rep.to_json()) == rep
    assert m.warnings() == ()  # 理想模型沒有物理假設可說明 / the ideal model has no physics to qualify


def test_r2_f_05_reports_from_older_bundles_load() -> None:
    old = {
        "logical_qubits": 1, "peak_patches": 1, "cycles": 1.0, "machine_time_s": 1.0, "photons": 324.0,
        "photons_generated": 1.0, "fusions": 162.0, "resource_states": 54.0, "sources": 1, "t_count": 0,
        "magic_states": 0.0, "distillation": "none",
    }  # fmt: skip
    rep = LogicalResourceReport.from_json(old)
    assert (rep.ghz3_states, rep.assembly_fusions, rep.not_modelled) == (None, None, ())
    with pytest.raises(KeyError):
        LogicalResourceReport.from_json({k: v for k, v in old.items() if k != "photons"})


def test_r2_f_05_the_trace_says_that_assembly_is_assumed_ideal() -> None:
    mdl = device_qec_model(near_threshold_device())
    for resource in ("ring6_encoded22", "rhg"):
        lem = lattice_model(build_fbqc_lattice(2, 2, resource), mdl)  # type: ignore[arg-type]
        (step,) = [s for s in lem.trace if s.method == "syndrome_graph_model"]
        assert ASSEMBLY_ASSUMED_IDEAL_EN in step.justification
        assert "folded" not in step.justification
        assert ("6-ring" in step.justification) == (resource != "rhg")

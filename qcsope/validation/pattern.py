"""驗證層：原生指令與 MBQC 圖樣的理想模擬（spec §10.3、§10.4 MUST 測試）。

Validation layer: ideal simulation of native ops and MBQC patterns (spec §10.3, §10.4 MUST tests).
這裡使用理想矩陣（J、CZ、XY 平面投影），只供驗證；物理層與編譯器不得匯入本模組。
Ideal matrices (J, CZ, XY-plane projectors) are used here for validation only; the physics layer and
the compiler must not import this module.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from qcsope.compiler.native import NativeLogicalIR
from qcsope.compiler.pattern import MeasurementPattern
from qcsope.rng import make_generator
from qcsope.validation.ideal import _embed

__all__ = ["equal_up_to_phase", "j_matrix", "native_state", "native_unitary", "simulate_pattern_ideal"]

ComplexMatrix = NDArray[np.complex128]
_S2 = 2**-0.5


_H = np.array([[1, 1], [1, -1]], dtype=np.complex128) * _S2


def j_matrix(alpha: float) -> ComplexMatrix:
    """J(α) = H·diag(1, e^{iα})."""
    return np.array([[1, np.exp(1j * alpha)], [1, -np.exp(1j * alpha)]], dtype=np.complex128) * _S2


def native_unitary(nir: NativeLogicalIR) -> ComplexMatrix:
    """原生指令的么正矩陣，qubit 0 為最高位；MZ 不作用，MX = H·MZ 作用 H / unitary of the native ops
    (MZ ignored; MX = H·MZ contributes its H)."""
    n = nir.n_qubits
    u = np.eye(2**n, dtype=np.complex128)
    cz = np.diag([1, 1, 1, -1]).astype(np.complex128)
    for op in nir.ops:
        if op.kind == "J":
            u = _embed(j_matrix(op.angle), op.qubits, n) @ u
        elif op.kind == "CZ":
            u = _embed(cz, op.qubits, n) @ u
        elif op.kind == "MX":
            u = _embed(_H, op.qubits, n) @ u
    return u


def native_state(nir: NativeLogicalIR) -> NDArray[np.complex128]:
    """``prepare_zero`` 的原生指令作用在 |+…+⟩ 上的輸出態 / output state on |+…+⟩."""
    n = nir.n_qubits
    plus = np.full(2**n, 2 ** (-n / 2), dtype=np.complex128)
    return native_unitary(nir) @ plus


def equal_up_to_phase(a: NDArray[np.complex128], b: NDArray[np.complex128]) -> float:
    """min_φ ‖a − e^{iφ} b‖_max / distance up to a global phase."""
    k = int(np.argmax(np.abs(b)))
    if abs(b.flat[k]) < 1e-14:
        return float(np.max(np.abs(a - b)))
    ph = a.flat[k] / b.flat[k]
    ph = ph / abs(ph) if abs(ph) > 1e-14 else np.complex128(1.0)
    return float(np.max(np.abs(a - ph * b)))


class _Tensor:
    """以活著的 qubit 為軸的態向量 / state tensor over live qubits."""

    def __init__(self, psi: NDArray[np.complex128], labels: list[int]) -> None:
        self.psi = psi.reshape((2,) * len(labels)) if labels else psi.reshape(())
        self.labels = labels

    def add_plus(self, q: int) -> None:
        self.psi = np.multiply.outer(self.psi, np.array([_S2, _S2], dtype=np.complex128))
        self.labels.append(q)

    def cz(self, a: int, b: int) -> None:
        ia, ib = self.labels.index(a), self.labels.index(b)
        idx: list[slice | int] = [slice(None)] * len(self.labels)
        idx[ia] = 1
        idx[ib] = 1
        self.psi[tuple(idx)] *= -1

    def project(self, q: int, bra: NDArray[np.complex128]) -> None:
        i = self.labels.index(q)
        self.psi = np.tensordot(bra, self.psi, axes=([0], [i]))
        self.labels.pop(i)

    def apply(self, q: int, m: ComplexMatrix) -> None:
        i = self.labels.index(q)
        self.psi = np.moveaxis(np.tensordot(m, self.psi, axes=([1], [i])), 0, i)

    def vector(self, order: list[int]) -> NDArray[np.complex128]:
        perm = [self.labels.index(q) for q in order]
        return np.asarray(np.transpose(self.psi, perm).reshape(-1), dtype=np.complex128)


def _run(
    p: MeasurementPattern, psi_in: NDArray[np.complex128], outcomes: dict[int, int]
) -> NDArray[np.complex128]:
    """固定結果分支下的線性映射（未正規化）/ the linear map of one outcome branch (unnormalized)."""
    inputs = list(p.inputs)
    st = _Tensor(psi_in.copy(), list(inputs))
    nb = {v: p.neighbours(v) for v in p.nodes}
    alive: set[int] = set(inputs)
    done_edges: set[tuple[int, int]] = set()
    signals: dict[int, int] = {}
    order = list(p.measurement_order)
    pos = 0

    def try_measure() -> None:
        nonlocal pos
        while pos < len(order):
            u = order[pos]
            if not all(v in alive or v in signals for v in nb[u]) or u not in alive:
                return
            node = p.nodes[u]
            th = node.adapted_angle(signals)
            s = outcomes[u]
            bra = np.array([1.0, (-1) ** s * np.exp(-1j * th)], dtype=np.complex128) * _S2
            st.project(u, bra)
            alive.discard(u)
            signals[u] = s
            pos += 1

    for v in sorted(p.nodes):
        if v not in alive:
            st.add_plus(v)
            alive.add(v)
        for w in nb[v]:
            e = (min(v, w), max(v, w))
            if w in alive and e not in done_edges:
                st.cz(v, w)
                done_edges.add(e)
        try_measure()
    try_measure()
    assert pos == len(order), "pattern could not be fully measured / 圖樣無法完成量測"
    outs = [p.outputs[w] for w in range(p.n_qubits)]
    x_ = np.array([[0, 1], [1, 0]], dtype=np.complex128)
    z_ = np.diag([1, -1]).astype(np.complex128)
    for w, q in enumerate(outs):
        fx, fz = p.output_frame[w]
        if sum(signals[d] for d in fz) & 1:
            st.apply(q, z_)
        if sum(signals[d] for d in fx) & 1:
            st.apply(q, x_)
        if p.nodes[q].plane == "X":
            # X 量測 = H 後量 Z：與 native_unitary 的 MX 約定相同 / X measurement = H then Z, as MX
            # in native_unitary
            st.apply(q, _H)
    return st.vector(outs)


def simulate_pattern_ideal(p: MeasurementPattern, rng: np.random.Generator | None = None) -> ComplexMatrix:
    """理想圖樣模擬（驗證用）/ ideal pattern simulation (validation only).

    隨機選一個結果分支（每個 XY 量測的結果機率皆為 1/2，與輸入無關），以修正後的線性映射回傳：
    開放輸入時為 2^n × 2^n 么正矩陣，``prepare_zero`` 時為輸出態向量（形狀 (2^n, 1)）。
    Picks a random outcome branch (each XY outcome has probability 1/2 regardless of input) and
    returns the corrected linear map: the 2^n × 2^n unitary for open inputs, or the output state
    (shape (2^n, 1)) when inputs are prepared.
    """
    g = rng if rng is not None else make_generator(0)
    outcomes = {u: int(g.integers(2)) for u in p.measurement_order}
    scale = math.sqrt(2.0) ** len(p.measurement_order)
    k = len(p.inputs)
    cols = []
    for b in range(2**k):
        e = np.zeros(2**k, dtype=np.complex128)
        e[b] = 1.0
        cols.append(_run(p, e, outcomes) * scale)
    return np.stack(cols, axis=1)

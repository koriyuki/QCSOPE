"""單 qubit 態與過程斷層掃描（MLE）/ single-qubit state and process tomography with MLE.

* 態 / state：量測基底 Z、X（``h``）、Y（``sdg``、``h``），以 Hradil 的 RρR 迭代求最大概似 ρ。
* 過程 / process：準備 |0⟩、|1⟩、|+⟩、|+i⟩（I、X、H、H·S）× 三個量測基底；以 Ježek–Fiurášek–Hradil
  迭代求 Choi 矩陣（保持 TP）。
* 機率只用 accepted shot（erasure 後選擇）：dual-rail 的遺失是 heralded，被丟棄的 shot 不進入態估計，
  其比例另行回報。
  Only accepted shots are used (post-selected on no erasure): dual-rail loss is heralded, so discarded
  shots do not enter the state estimate; their fraction is reported separately.

``shots=None`` 時使用後端的精確機率（無抽樣誤差）/ ``shots=None`` uses the backend's exact
probabilities.

參考 / references: Hradil, PRA 55, R1561 (1997); Ježek, Fiurášek & Hradil, PRA 68, 012305 (2003).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from qcsope.backends import VirtualBackend
from qcsope.backends.executor import ExecutionSettings
from qcsope.errors import BackendError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.frontend.ir import LogicalOp
from qcsope.results.result import platform_label_for, register_analysis

__all__ = [
    "ProcessTomographyResult",
    "StateTomographyResult",
    "mle_process",
    "mle_state",
    "process_fidelity",
    "process_tomography",
    "state_fidelity",
    "state_tomography",
]

ComplexArray = NDArray[np.complex128]

_I = np.eye(2, dtype=np.complex128)
_X = np.array([[0, 1], [1, 0]], dtype=np.complex128)
_Y = np.array([[0, -1j], [1j, 0]], dtype=np.complex128)
_Z = np.array([[1, 0], [0, -1]], dtype=np.complex128)
_S2 = 2**-0.5

# 量測基底：(名稱, 基底轉換閘, bit 0 與 bit 1 對應的投影態) / bases: name, basis-change gates, eigenstates
BASES: tuple[tuple[str, tuple[str, ...], tuple[ComplexArray, ComplexArray]], ...] = (
    ("Z", (), (np.array([1, 0], dtype=np.complex128), np.array([0, 1], dtype=np.complex128))),
    ("X", ("h",), (np.array([_S2, _S2], dtype=np.complex128), np.array([_S2, -_S2], dtype=np.complex128))),
    (
        "Y",
        ("sdg", "h"),
        (np.array([_S2, 1j * _S2], dtype=np.complex128), np.array([_S2, -1j * _S2], dtype=np.complex128)),
    ),
)
# 準備：(名稱, 閘, 態) / preparations: name, gates, state
PREPS: tuple[tuple[str, tuple[str, ...], ComplexArray], ...] = (
    ("0", (), np.array([1, 0], dtype=np.complex128)),
    ("1", ("x",), np.array([0, 1], dtype=np.complex128)),
    ("+", ("h",), np.array([_S2, _S2], dtype=np.complex128)),
    ("+i", ("h", "s"), np.array([_S2, 1j * _S2], dtype=np.complex128)),
)


@dataclass(frozen=True, slots=True)
class StateTomographyResult:
    """態斷層掃描結果 / state tomography result.

    Attributes:
        rho: MLE 密度矩陣 / MLE density matrix.
        frequencies: 基底 → P(0) 的估計 / basis → estimated P(0).
        accepted_fraction: 基底 → 被接受的比例 / basis → accepted fraction.
    """

    rho: ComplexArray
    frequencies: Mapping[str, float]
    accepted_fraction: Mapping[str, float]
    shots: int | None
    #: B1 驗證平台的標示（spec §5.3.1）/ the B1 validation-bench label
    platform_label: str | None = None

    @property
    def bloch(self) -> NDArray[np.float64]:
        return np.array([np.trace(self.rho @ p).real for p in (_X, _Y, _Z)])


@dataclass(frozen=True, slots=True)
class ProcessTomographyResult:
    """過程斷層掃描結果 / process tomography result.

    Attributes:
        choi: Choi 矩陣 J = Σ |i⟩⟨j| ⊗ E(|i⟩⟨j|)，Tr J = 2 / Choi matrix with trace 2.
    """

    choi: ComplexArray
    frequencies: Mapping[tuple[str, str], float] = field(default_factory=dict)
    shots: int | None = None
    #: B1 驗證平台的標示（spec §5.3.1）/ the B1 validation-bench label
    platform_label: str | None = None


def _body(circuit: QuantumCircuit | LogicalIR) -> list[LogicalOp]:
    """去掉末端量測的電路；斷層掃描會自行加上量測基底 / the circuit without its final measurements (the
    tomography appends its own measurement bases).

    Raises:
        ValueError: 多於一個 qubit、古典控制的閘，或量測之後還有操作（去掉量測會改變電路）/ more than one
            qubit, classically controlled gates, or operations after a measurement (dropping the
            measurement would change the circuit).
    """
    ir = circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit
    if ir.n_qubits != 1:
        raise ValueError("tomography supports single-qubit circuits only / 僅支援單 qubit 電路")
    out: list[LogicalOp] = []
    measured = False
    for op in ir.ops:
        if op.name == "barrier":
            continue
        if op.condition is not None:
            raise ValueError(
                f"斷層掃描不支援古典控制的操作（{op.name}）：各量測基底的電路沒有該古典位元 / tomography does not "
                f"support classically controlled operations ({op.name}): its circuits lack that classical bit"
            )
        if op.name == "measure":
            measured = True
        elif measured:
            raise ValueError(
                f"斷層掃描不支援中途量測：量測之後還有 {op.name} / tomography does not support mid-circuit "
                f"measurement: {op.name} follows a measurement"
            )
        else:
            out.append(op)
    return out


def _circuit(ops: Sequence[LogicalOp], extra: Sequence[str], name: str) -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name=name)
    for op in ops:
        qc.append(op.name, op.qubits, op.params)
    for g in extra:
        qc.append(g, (0,))
    qc.measure(0, 0)
    return qc


def _p0(
    backend: VirtualBackend,
    qc: QuantumCircuit,
    shots: int | None,
    seed: int,
    settings: ExecutionSettings | None = None,
) -> tuple[float, float, int]:
    """(P(0 | accepted), accepted fraction, accepted count) / P(0) among accepted shots."""
    if shots is None:
        ex = backend.exact(qc, settings)
        acc = ex.get("0", 0.0) + ex.get("1", 0.0)
        return (ex.get("0", 0.0) / acc if acc > 0 else 0.5), acc, 0
    res = backend.run(qc, shots=shots, seed=seed).result()
    c = res.counts
    n = c.get("0", 0) + c.get("1", 0)
    return (c.get("0", 0) / n if n else 0.5), res.accepted_fraction, n


def mle_state(
    projectors: Sequence[ComplexArray], counts: Sequence[float], n_iter: int = 2000, tol: float = 1e-13
) -> ComplexArray:
    """Hradil RρR 迭代 / Hradil's RρR iteration.

    Args:
        projectors: 量測投影 Π_k / measurement projectors.
        counts: 對應的頻率或次數 / frequencies or counts.
    """
    rho = np.eye(2, dtype=np.complex128) / 2
    f = np.asarray(counts, dtype=float)
    for _ in range(n_iter):
        p = np.array([max(np.trace(pk @ rho).real, 1e-300) for pk in projectors])
        r = sum((fk / pk_) * pk for fk, pk_, pk in zip(f, p, projectors, strict=True))
        new = r @ rho @ r
        new = new / np.trace(new).real
        if np.max(np.abs(new - rho)) < tol:
            rho = new
            break
        rho = new
    out: ComplexArray = 0.5 * (rho + rho.conj().T)
    return out


def state_tomography(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    shots: int | None = None,
    seed: int = 0,
    settings: ExecutionSettings | None = None,
) -> StateTomographyResult:
    """單 qubit 態斷層掃描 / single-qubit state tomography.

    ``settings`` 傳給精確執行（例如 ``ExecutionSettings(spectral_bins=K)``）/ passed to the exact run.
    """
    body = _body(circuit)
    projectors: list[ComplexArray] = []
    weights: list[float] = []
    freqs: dict[str, float] = {}
    accf: dict[str, float] = {}
    for k, (name, gates, (e0, e1)) in enumerate(BASES):
        p0, acc, n = _p0(backend, _circuit(body, gates, f"tomo_{name}"), shots, seed + k, settings)
        freqs[name], accf[name] = p0, acc
        w = n if shots is not None else 1.0
        projectors += [np.outer(e0, e0.conj()), np.outer(e1, e1.conj())]
        weights += [w * p0, w * (1.0 - p0)]
    # 線性反演在物理（|r| ≤ 1）時即為 MLE；否則以 RρR 迭代 / linear inversion is the MLE when physical
    r = np.array([2.0 * freqs[b] - 1.0 for b in ("X", "Y", "Z")])
    norm = float(np.linalg.norm(r))
    if norm <= 1.0 + 1e-9:  # 含捨入誤差 / allow round-off
        r = r / max(norm, 1.0)
        rho = 0.5 * (_I + r[0] * _X + r[1] * _Y + r[2] * _Z)
    else:
        rho = mle_state(projectors, weights)
    return StateTomographyResult(rho, freqs, accf, shots, platform_label_for(backend.platform))


def state_fidelity(rho: ComplexArray, psi: ComplexArray) -> float:
    """⟨ψ|ρ|ψ⟩."""
    return float(np.real(psi.conj() @ rho @ psi))


def mle_process(
    data: Sequence[tuple[ComplexArray, ComplexArray, float]], n_iter: int = 5000, tol: float = 1e-12
) -> ComplexArray:
    """Ježek–Fiurášek–Hradil 迭代：資料 (輸入態 ρ_in, 投影 Π, 頻率 f)。
    JFH iteration on data (input state, projector, frequency).

    p = Tr[J (ρ_inᵀ ⊗ Π)]；K = Σ (f/p) ρ_inᵀ ⊗ Π；λ = (Tr_out[K J K])^{1/2}；J ← λ⁻¹ K J K λ⁻¹（TP）。
    """
    d = 2
    ops: list[ComplexArray] = [np.asarray(np.kron(r.T, pi), dtype=np.complex128) for r, pi, _ in data]
    f = np.array([fk for _, _, fk in data])
    lin = _linear_choi(ops, f, d)
    if lin is not None:
        return lin
    j = np.eye(d * d, dtype=np.complex128) / d
    for _ in range(n_iter):
        p = np.array([max(np.trace(j @ o).real, 1e-300) for o in ops])
        k = sum((fk / pk) * o for fk, pk, o in zip(f, p, ops, strict=True))
        kjk = k @ j @ k
        lam2 = np.trace(kjk.reshape(d, d, d, d), axis1=1, axis2=3)  # Tr_out
        w, v = np.linalg.eigh(0.5 * (lam2 + lam2.conj().T))
        lam_inv = (v * (1.0 / np.sqrt(np.clip(w, 1e-300, None)))) @ v.conj().T
        li = np.kron(lam_inv, np.eye(d))
        new = li @ kjk @ li
        if np.max(np.abs(new - j)) < tol:
            j = new
            break
        j = new
    out: ComplexArray = 0.5 * (j + j.conj().T)
    return out


def _linear_choi(ops: Sequence[ComplexArray], f: NDArray[np.float64], d: int) -> ComplexArray | None:
    """以最小平方線性反演 J（每組 (準備, 基底) 的頻率先正規化）；若 CP 且 TP 即為 MLE，否則回傳 None。
    Least-squares linear inversion of J; returned only when it is CP and TP (then it is the MLE)."""
    n = d * d
    basis: list[ComplexArray] = []
    for a in range(n):
        for b in range(n):
            m = np.zeros((n, n), dtype=np.complex128)
            if a == b:
                m[a, a] = 1.0
            elif a < b:
                m[a, b] = m[b, a] = 2**-0.5
            else:
                m[a, b], m[b, a] = 1j * 2**-0.5, -1j * 2**-0.5
            basis.append(m)
    fn = f.copy()
    for k in range(0, len(fn) - 1, 2):  # 每對 (bit 0, bit 1) 正規化 / normalize each outcome pair
        tot = fn[k] + fn[k + 1]
        if tot > 0:
            fn[k : k + 2] /= tot
    a_mat = np.array([[np.trace(b @ o).real for b in basis] for o in ops])
    coef, *_ = np.linalg.lstsq(a_mat, fn, rcond=None)
    acc: ComplexArray = np.zeros((n, n), dtype=np.complex128)
    for c, bm in zip(coef, basis, strict=True):
        acc = acc + c * bm
    choi: ComplexArray = 0.5 * (acc + acc.conj().T)
    tp = np.trace(choi.reshape(d, d, d, d), axis1=1, axis2=3)
    if float(np.min(np.linalg.eigvalsh(choi))) >= -1e-12 and float(np.max(np.abs(tp - np.eye(d)))) < 1e-9:
        return choi
    return None


def process_tomography(
    backend: VirtualBackend, circuit: QuantumCircuit, shots: int | None = None, seed: int = 0
) -> ProcessTomographyResult:
    """單 qubit 過程斷層掃描（4 準備 × 3 基底）/ single-qubit process tomography."""
    body = _body(circuit)
    data: list[tuple[ComplexArray, ComplexArray, float]] = []
    freqs: dict[tuple[str, str], float] = {}
    k = 0
    for pname, pgates, psi in PREPS:
        rho_in = np.outer(psi, psi.conj())
        prep_ops = [LogicalOp(g, (0,)) for g in pgates]
        for bname, bgates, (e0, e1) in BASES:
            qc = _circuit([*prep_ops, *body], bgates, f"ptomo_{pname}_{bname}")
            p0, _, n = _p0(backend, qc, shots, seed + k)
            k += 1
            freqs[(pname, bname)] = p0
            w = n if shots is not None else 1.0
            data.append((rho_in, np.outer(e0, e0.conj()), w * p0))
            data.append((rho_in, np.outer(e1, e1.conj()), w * (1.0 - p0)))
    return ProcessTomographyResult(mle_process(data), freqs, shots, platform_label_for(backend.platform))


def process_fidelity(choi: ComplexArray, unitary: ComplexArray) -> float:
    """與么正 U 的過程 fidelity F = ⟨⟨U|J|U⟩⟩ / d²（J 的跡為 d）/ process fidelity with a unitary."""
    d = unitary.shape[0]
    vec = np.zeros(d * d, dtype=np.complex128)
    for i in range(d):
        e = np.zeros(d, dtype=np.complex128)
        e[i] = 1.0
        vec += np.kron(e, unitary @ e)
    return float(np.real(vec.conj() @ choi @ vec)) / float(d**2)


def _result_tomography(
    backend: VirtualBackend, circuit: QuantumCircuit, kind: str, shots: int | None, seed: int
) -> StateTomographyResult | ProcessTomographyResult:
    """``Result.tomography`` 的實作 / implementation behind ``Result.tomography``.

    Raises:
        BackendError: BACK-E003：要求精確機率（``shots=None``）但後端不是模擬器（例如真實機器）/
            exact probabilities requested from a backend that is not a simulator (e.g. a real machine).
    """
    if shots is None and not isinstance(backend, VirtualBackend):
        raise BackendError(
            "BACK-E003",
            f"精確機率（shots=None）只有模擬後端有；{type(backend).__name__} 需要給定 shots",
            f"exact probabilities (shots=None) exist only on a simulator; {type(backend).__name__} needs shots",
            "給定 shots，或在數位分身（RealBackend.twin()）上做精確 tomography",
            "pass shots, or run exact tomography on the digital twin (RealBackend.twin())",
        )
    if kind == "state":
        return state_tomography(backend, circuit, shots, seed)
    return process_tomography(backend, circuit, shots, seed)


register_analysis("tomography", _result_tomography)

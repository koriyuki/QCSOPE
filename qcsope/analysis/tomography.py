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

光學 / optics：編譯器把直接路徑的整個電路合成為旋轉元件的「一組」設定，所以閘與斷層掃描自己的閘一起編譯時，
量到的不是使用者的閘（例如 H 接 X 基底的 H 會抵消成恆等）。模擬的 T0 直接路徑因此分開編譯：裝置的旋轉元件只做
電路本身，斷層掃描的部分由另一組校正好的同型元件（:class:`~qcsope.backends.executor.ReferenceOptics`）
完成。``optics`` 記錄哪一部分有自己的光學：

* ``"analysis"``：量測基底（態；dual-rail 的過程）。dual-rail 的 MZI 相位在輸出側，只能由 |0⟩ 準備態，不能對任意
  輸入態做閘，所以過程斷層掃描時裝置合成「製備 + 閘」。
* ``"preparation"``：輸入態（偏振的過程）。波片能對任意輸入態做「閘 + 量測基底」，裝置因此只合成這一段。
* ``"merged"``：沒有。真實機器與 FBQC（T1）沒有第二組元件，全部一起編譯，結果描述合併後的設定。

The compiler turns the whole circuit of the direct path into *one* setting of the rotator, so compiling the
gate together with the tomography's own gates measures something other than the user's gate (H followed by the
H of the X basis cancels to the identity). On the simulated T0 direct path they are therefore compiled
separately: the device's rotator carries the circuit alone, and a second, calibrated set of the same parts
(:class:`~qcsope.backends.executor.ReferenceOptics`) does the tomography's part.
``optics`` says which part has optics of its own:

* ``"analysis"``: the measurement basis (states; dual-rail processes). A dual-rail MZI has its phase on the
  output side: it prepares states from |0⟩ but cannot apply the gate to an arbitrary input, so in a process
  tomography the device is set to "preparation + gate".
* ``"preparation"``: the input state (polarization processes). Wave plates can apply "gate + measurement basis"
  to any input, and the device is set to just that.
* ``"merged"``: none. A real machine and the FBQC route (T1) have no second set; everything is compiled
  together and the result describes the merged settings.

參考 / references: Hradil, PRA 55, R1561 (1997); Ježek, Fiurášek & Hradil, PRA 68, 012305 (2003).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from qcsope.backends import VirtualBackend
from qcsope.backends.executor import ExecutionSettings, ReferenceOptics
from qcsope.compiler.compile import CompiledProgram, compile_readout
from qcsope.compiler.layout import rotator_modes
from qcsope.errors import BackendError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.frontend.ir import LogicalOp
from qcsope.results.result import platform_label_for, register_analysis
from qcsope.rng import child_seed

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
#: 斷層掃描各設定的 seed 串流 / the seed stream of the settings of a tomography
_STREAM = 1017

Optics = Literal["analysis", "preparation", "merged"]

_I = np.eye(2, dtype=np.complex128)
_X = np.array([[0, 1], [1, 0]], dtype=np.complex128)
_Y = np.array([[0, -1j], [1j, 0]], dtype=np.complex128)
_Z = np.array([[1, 0], [0, -1]], dtype=np.complex128)
_S2 = 2**-0.5
#: 迭代起點混入的最大混合成分 / the share of the maximally mixed point in an iteration's start
_FULL_RANK = 1e-9
#: 機率的下限（捨入誤差的大小）：f/p 不會因 p 的捨入而爆掉 / the floor of a probability, about its round-off, so
#: that f/p does not blow up when p rounds to zero
_P_FLOOR = 1e-15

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
        accepted_fraction: 基底 → 被接受的比例（含分析光學的損耗）/ basis → accepted fraction (with the loss
            of the analysis optics).
        optics: 哪一部分有自己的光學，見模組說明 / the part with optics of its own, see the module docstring.
    """

    rho: ComplexArray
    frequencies: Mapping[str, float]
    accepted_fraction: Mapping[str, float]
    shots: int | None
    #: B1 驗證平台的標示（spec §5.3.1）/ the B1 validation-bench label
    platform_label: str | None = None
    optics: Optics = "merged"

    @property
    def bloch(self) -> NDArray[np.float64]:
        return np.array([np.trace(self.rho @ p).real for p in (_X, _Y, _Z)])


@dataclass(frozen=True, slots=True)
class ProcessTomographyResult:
    """過程斷層掃描結果 / process tomography result.

    Attributes:
        choi: Choi 矩陣 J = Σ |i⟩⟨j| ⊗ E(|i⟩⟨j|)，Tr J = 2 / Choi matrix with trace 2.
        optics: 哪一部分有自己的光學，見模組說明 / the part with optics of its own, see the module docstring.
    """

    choi: ComplexArray
    frequencies: Mapping[tuple[str, str], float] = field(default_factory=dict)
    shots: int | None = None
    #: B1 驗證平台的標示（spec §5.3.1）/ the B1 validation-bench label
    platform_label: str | None = None
    optics: Optics = "merged"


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


def _direct_program(backend: VirtualBackend, body: Sequence[LogicalOp]) -> CompiledProgram | None:
    """模擬的 T0 直接路徑上的程式；其他情形為 None（不能插入另一組旋轉元件）/ the program on a simulated T0
    direct path; None elsewhere, where no second set of rotator parts can be put in."""
    if not isinstance(backend, VirtualBackend) or backend.architecture != "photonic" or backend.tier != "T0":
        return None
    prog = backend.compile(_circuit(body, (), "tomo"))
    return prog if isinstance(prog, CompiledProgram) else None


def _reference(
    backend: VirtualBackend,
    prog: CompiledProgram,
    settings: ExecutionSettings | None,
    part: Literal["analysis", "preparation"],
) -> ExecutionSettings:
    """以 ``prog`` 的旋轉設定作為參考光學的執行設定 / execution settings with the rotator setting of ``prog``
    on the reference optics."""
    controls = {f"{c}.{f}": float(v) for c, f, v, _ in prog.synthesis.settings}
    exits = rotator_modes(backend.realized, prog.layout)
    ref = ReferenceOptics(backend.model, controls, prog.layout.rail_ports, exits, part == "preparation")
    return replace(settings or ExecutionSettings(env_batches=backend.env_batches), reference=ref)


def _analyses(
    backend: VirtualBackend, gate: CompiledProgram, settings: ExecutionSettings | None
) -> dict[str, ExecutionSettings]:
    """每個量測基底的分析光學 / the analysis optics of each measurement basis.

    反向放置的元件以 Sᵀ 作用：|⟨0|Sᵀ|ψ⟩|² = |⟨(S|0⟩)*|ψ⟩|²，所以要讓 |e0⟩ 到 bit 0，就設定成由 |0⟩ 準備它的
    共軛態（光源偏振為 V 時，改由 V 準備 |e1⟩ 的共軛態）。
    Mirrored parts act with Sᵀ: |⟨0|Sᵀ|ψ⟩|² = |⟨(S|0⟩)*|ψ⟩|², so |e0⟩ reaches bit 0 with the setting that
    prepares its complex conjugate from |0⟩ (with a V-polarized source: the conjugate of |e1⟩ from V).
    """
    out = {}
    for name, _, states in BASES:
        a, b = states[1 if gate.layout.source_pol == "V" else 0].conj()
        theta = 2.0 * math.atan2(abs(b), abs(a))
        phi = float(np.angle(b) - np.angle(a)) if abs(a) > 0 and abs(b) > 0 else 0.0
        prep = backend.compile(_circuit([LogicalOp("u", (0,), (theta, phi, 0.0))], (), f"analysis_{name}"))
        assert isinstance(prep, CompiledProgram)
        out[name] = _reference(backend, prep, settings, "analysis")
    return out


def _p0(
    backend: VirtualBackend,
    qc: QuantumCircuit | CompiledProgram,
    shots: int | None,
    seed: int,
    settings: ExecutionSettings | None = None,
) -> tuple[float, float, int]:
    """(P(0 | accepted), accepted fraction, accepted count) / P(0) among accepted shots."""
    if shots is None:
        ex = backend.exact(qc, settings)
        acc = ex.get("0", 0.0) + ex.get("1", 0.0)
        return (ex.get("0", 0.0) / acc if acc > 0 else 0.5), acc, 0
    # settings 只有模擬後端有 / only simulated backends take settings
    extra: dict[str, Any] = {} if settings is None else {"settings": settings}
    res = backend.run(qc, shots=shots, seed=seed, **extra).result()
    c = res.counts
    n = c.get("0", 0) + c.get("1", 0)
    return (c.get("0", 0) / n if n else 0.5), res.accepted_fraction, n


def _iterate(
    step: Callable[[ComplexArray], ComplexArray], start: ComplexArray, n_iter: int, tol: float
) -> ComplexArray:
    """重複 ``step`` 直到變化小於 ``tol`` / repeat ``step`` until the change is below ``tol``."""
    x = start
    for _ in range(n_iter):
        new = step(x)
        done = bool(np.max(np.abs(new - x)) < tol)
        x = new
        if done:
            break
    out: ComplexArray = 0.5 * (x + x.conj().T)
    return out


def _likeliest(
    found: Sequence[ComplexArray], ops: Sequence[ComplexArray], f: NDArray[np.float64]
) -> ComplexArray:
    """概似最大者 / the one with the largest likelihood Σ f ln Tr(X O)."""

    def log_likelihood(x: ComplexArray) -> float:
        return float(
            sum(fk * math.log(max(np.trace(x @ o).real, _P_FLOOR)) for fk, o in zip(f, ops, strict=True))
        )

    return max(found, key=log_likelihood)


def mle_state(
    projectors: Sequence[ComplexArray],
    counts: Sequence[float],
    n_iter: int = 2000,
    tol: float = 1e-13,
    guess: ComplexArray | None = None,
) -> ComplexArray:
    """Hradil RρR 迭代 / Hradil's RρR iteration.

    由 I/2 出發時，最大值若在純態邊界附近，收斂只以 1/k 進行（2000 次後仍差約 10⁻⁴）；所以也由 ``guess`` 出發，並取
    概似較大者（最大值唯一）。From I/2 the convergence is only like 1/k when the maximum lies near the
    pure-state boundary (still about 10⁻⁴ off after 2000 steps); the iteration therefore also starts from
    ``guess`` and the likelier result is returned (the maximum is unique).

    Args:
        projectors: 量測投影 Π_k / measurement projectors.
        counts: 對應的頻率或次數 / frequencies or counts.
        guess: 接近最大值的密度矩陣（例如投影後的線性反演）/ a density matrix near the maximum, e.g. the
            projected linear inversion.
    """
    f = np.clip(np.asarray(counts, dtype=float), 0.0, None)  # 1 − P 的捨入可為負 / 1 − P may round below 0
    mixed: ComplexArray = np.eye(2, dtype=np.complex128) / 2

    def step(rho: ComplexArray) -> ComplexArray:
        p = np.array([max(np.trace(pk @ rho).real, _P_FLOOR) for pk in projectors])
        r = sum((fk / pk_) * pk for fk, pk_, pk in zip(f, p, projectors, strict=True))
        new = r @ rho @ r
        return np.asarray(new / np.trace(new).real, dtype=np.complex128)

    # 迭代保持秩，所以滿秩混合極少量 / the iteration keeps the rank, so mix in a trace of full rank
    starts = [mixed] if guess is None else [mixed, (1.0 - _FULL_RANK) * guess + _FULL_RANK * mixed]
    return _likeliest([_iterate(step, x, n_iter, tol) for x in starts], projectors, f)


def state_tomography(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    shots: int | None = None,
    seed: int = 0,
    settings: ExecutionSettings | None = None,
) -> StateTomographyResult:
    """單 qubit 態斷層掃描（光學見模組說明）/ single-qubit state tomography (optics: module docstring).

    Args:
        settings: 每次執行的設定，精確與抽樣皆適用（例如 ``ExecutionSettings(spectral_bins=K)``）/ settings of
            every run, exact or sampled.
    """
    body = _body(circuit)
    gate = _direct_program(backend, body)
    analysis = {} if gate is None else _analyses(backend, gate, settings)
    projectors: list[ComplexArray] = []
    weights: list[float] = []
    freqs: dict[str, float] = {}
    accf: dict[str, float] = {}
    for k, (name, gates, (e0, e1)) in enumerate(BASES):
        if gate is not None:
            p0, acc, n = _p0(backend, gate, shots, child_seed(seed, _STREAM, k), analysis[name])
        else:
            p0, acc, n = _p0(
                backend, _circuit(body, gates, f"tomo_{name}"), shots, child_seed(seed, _STREAM, k), settings
            )
        freqs[name], accf[name] = p0, acc
        w = n if shots is not None else 1.0
        projectors += [np.outer(e0, e0.conj()), np.outer(e1, e1.conj())]
        weights += [w * p0, w * (1.0 - p0)]
    # 線性反演在物理（|r| ≤ 1）時即為 MLE；否則以 RρR 迭代 / linear inversion is the MLE when physical
    r = np.array([2.0 * freqs[b] - 1.0 for b in ("X", "Y", "Z")])
    norm = float(np.linalg.norm(r))
    r = r / max(norm, 1.0)
    rho = 0.5 * (_I + r[0] * _X + r[1] * _Y + r[2] * _Z)
    if norm > 1.0 + 1e-9:  # 含捨入誤差 / allow round-off
        rho = mle_state(projectors, weights, guess=rho)
    label = platform_label_for(backend.platform)
    return StateTomographyResult(rho, freqs, accf, shots, label, "merged" if gate is None else "analysis")


def state_fidelity(rho: ComplexArray, psi: ComplexArray) -> float:
    """⟨ψ|ρ|ψ⟩."""
    return float(np.real(psi.conj() @ rho @ psi))


def mle_process(
    data: Sequence[tuple[ComplexArray, ComplexArray, float]], n_iter: int = 5000, tol: float = 1e-12
) -> ComplexArray:
    """Ježek–Fiurášek–Hradil 迭代：資料 (輸入態 ρ_in, 投影 Π, 頻率 f)。
    JFH iteration on data (input state, projector, frequency).

    p = Tr[J (ρ_inᵀ ⊗ Π)]；K = Σ (f/p) ρ_inᵀ ⊗ Π；λ = (Tr_out[K J K])^{1/2}；J ← λ⁻¹ K J K λ⁻¹（TP）。
    線性反演若 CP 即為 MLE；否則由 I/2 與投影後的線性反演出發，取概似較大者（理由同 :func:`mle_state`）。
    A CP linear inversion is the MLE; otherwise the iteration starts from I/2 and from the projected linear
    inversion, and the likelier result is returned (for the reason given in :func:`mle_state`).
    """
    d = 2
    ops: list[ComplexArray] = [np.asarray(np.kron(r.T, pi), dtype=np.complex128) for r, pi, _ in data]
    f = np.array([max(fk, 0.0) for _, _, fk in data])  # 1 − P 的捨入可為負 / 1 − P may round below 0
    lin = _linear_choi(ops, f, d)
    w, v = np.linalg.eigh(lin)
    if float(w[0]) >= -1e-12 and float(np.max(np.abs(_trace_out(lin, d) - np.eye(d)))) < 1e-9:
        return lin

    def step(j: ComplexArray) -> ComplexArray:
        p = np.array([max(np.trace(j @ o).real, _P_FLOOR) for o in ops])
        k = sum((fk / pk) * o for fk, pk, o in zip(f, p, ops, strict=True))
        return _trace_preserving(np.asarray(k @ j @ k, dtype=np.complex128), d)

    mixed: ComplexArray = np.eye(d * d, dtype=np.complex128) / d
    near = np.asarray((v * np.clip(w, 0.0, None)) @ v.conj().T, dtype=np.complex128)
    near = _trace_preserving((1.0 - _FULL_RANK) * near + _FULL_RANK * mixed, d)
    return _likeliest([_iterate(step, x, n_iter, tol) for x in (mixed, near)], ops, f)


def _trace_out(j: ComplexArray, d: int) -> ComplexArray:
    """Tr_out J."""
    return np.asarray(np.trace(j.reshape(d, d, d, d), axis1=1, axis2=3), dtype=np.complex128)


def _trace_preserving(j: ComplexArray, d: int) -> ComplexArray:
    """λ⁻¹ J λ⁻¹，λ = (Tr_out J)^{1/2}：使 Tr_out J = 1 / makes Tr_out J the identity."""
    lam2 = _trace_out(j, d)
    w, v = np.linalg.eigh(0.5 * (lam2 + lam2.conj().T))
    lam_inv = (v * (1.0 / np.sqrt(np.clip(w, 1e-300, None)))) @ v.conj().T
    li = np.kron(lam_inv, np.eye(d))
    return np.asarray(li @ j @ li, dtype=np.complex128)


def _linear_choi(ops: Sequence[ComplexArray], f: NDArray[np.float64], d: int) -> ComplexArray:
    """以最小平方線性反演 J（每組 (準備, 基底) 的頻率先正規化）；不保證 CP。
    Least-squares linear inversion of J (each pair of frequencies normalized first); not necessarily CP."""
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
    out: ComplexArray = 0.5 * (acc + acc.conj().T)
    return out


def process_tomography(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    shots: int | None = None,
    seed: int = 0,
    settings: ExecutionSettings | None = None,
) -> ProcessTomographyResult:
    """單 qubit 過程斷層掃描（4 準備 × 3 基底；光學見模組說明，``settings`` 同 :func:`state_tomography`）/
    single-qubit process tomography (4 preparations × 3 bases; optics: module docstring, ``settings`` as for
    :func:`state_tomography`)."""
    body = _body(circuit)
    direct = _direct_program(backend, body)
    optics: Optics = "merged"
    if direct is not None:
        optics = "preparation" if direct.layout.encoding == "polarization" else "analysis"
    analysis = _analyses(backend, direct, settings) if direct is not None and optics == "analysis" else {}
    readouts: dict[str, CompiledProgram] = {}
    if optics == "preparation":
        for bname, bgates, _ in BASES:
            readouts[bname] = compile_readout(_circuit(body, bgates, f"ptomo_{bname}"), backend.model)
    data: list[tuple[ComplexArray, ComplexArray, float]] = []
    freqs: dict[tuple[str, str], float] = {}
    k = 0
    for pname, pgates, psi in PREPS:
        rho_in = np.outer(psi, psi.conj())
        prep_ops = [LogicalOp(g, (0,)) for g in pgates]
        # 裝置與參考光學各自的程式 / the programs of the device and of the reference optics
        prog = _direct_program(backend, [*prep_ops, *body] if optics == "analysis" else prep_ops)
        for bname, bgates, (e0, e1) in BASES:
            qc: QuantumCircuit | CompiledProgram
            if prog is None:
                qc, s = _circuit([*prep_ops, *body], bgates, f"ptomo_{pname}_{bname}"), settings
            elif optics == "analysis":
                qc, s = prog, analysis[bname]
            else:
                qc, s = readouts[bname], _reference(backend, prog, settings, "preparation")
            p0, _, n = _p0(backend, qc, shots, child_seed(seed, _STREAM, k), s)
            k += 1
            freqs[(pname, bname)] = p0
            w = n if shots is not None else 1.0
            data.append((rho_in, np.outer(e0, e0.conj()), w * p0))
            data.append((rho_in, np.outer(e1, e1.conj()), w * (1.0 - p0)))
    label = platform_label_for(backend.platform)
    return ProcessTomographyResult(mle_process(data), freqs, shots, label, optics)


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

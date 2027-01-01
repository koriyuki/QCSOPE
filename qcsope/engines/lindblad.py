"""物質系統的主方程式積分（spec §5.5、§6.5 ``Hamiltonian``；CP15），由 QuTiP 5 計算（§23.6）。

Master-equation integration for matter systems (spec §5.5, the §6.5 ``Hamiltonian`` action; CP15), computed by
QuTiP 5 (§23.6).

    dρ/dt = −i[H(t), ρ] + Σ_k (L_k ρ L_k† − ½{L_k† L_k, ρ})          （ħ = 1，角頻率 / angular frequency）

分段常數的 H(t)：呼叫端給出 (H_j, Δt_j) 序列（通常是脈衝包絡在時間步中點的取樣）。
Piecewise-constant H(t): the caller supplies (H_j, Δt_j) steps (typically the pulse envelope sampled at mid-step).

* 沒有 Lindblad 算符：每步 exp(−iHΔt)（Hermitian 特徵分解，精確）/ no jump operators: exact
  exp(−iHΔt) per step via the Hermitian eigendecomposition.
* 有 Lindblad 算符且 d ≤ ``SUPEROP_MAX_DIM``：每步取 QuTiP Liouvillian 的矩陣指數（精確）/ with jump
  operators and small d: the exact exponential of QuTiP's Liouvillian per step.
* 較大的系統：每步以 QuTiP 的自適應解算器積分 / larger systems: QuTiP's adaptive solver per step.

spec §8.2 的一般介面 / the general spec §8.2 interface:

* :func:`mesolve`：H 可為常數矩陣或 ``Callable[[t], H]``。``"rk45"`` 為 QuTiP 的自適應 Runge–Kutta（Verner
  法）；``"expm_piecewise"`` 在常數 H 時為精確的 Liouvillian 指數，時變 H 時與 ``"rk45"`` 用同一個解算器。
  H may be a matrix or ``Callable[[t], H]``. ``"rk45"`` is QuTiP's adaptive Runge–Kutta (a Verner method);
  ``"expm_piecewise"`` is the exact Liouvillian exponential for constant H, and for time-dependent H the same
  solver as ``"rk45"``.
* :func:`correlation_2op`：量子回歸定理 ⟨A(t0+τ) B(t0)⟩ = tr[A · e^{L τ}(B ρ(t0))] / quantum regression.
* 積分失敗（非有限值、步長崩潰、步數超過 ``MAX_STEPS``）拋出 SIM-E002 / integration failure raises
  SIM-E002.

QuTiP 匯入約需一秒，所以只在真正求解時載入 / importing QuTiP takes about a second, so it is loaded only when an
equation is solved.

這裡只有通用的數值方法：沒有任何架構、閘或理想矩陣。
Only generic numerics live here: no architecture, gate or ideal matrix.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from functools import lru_cache
from typing import TYPE_CHECKING, Literal

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm

from qcsope.errors import SimulationError
from qcsope.physics.master import register_propagator

if TYPE_CHECKING:
    import qutip

__all__ = [
    "MAX_STEPS",
    "SUPEROP_MAX_DIM",
    "correlation_2op",
    "evolve_density",
    "evolve_unitary",
    "liouvillian",
    "mesolve",
    "step_unitary",
]

ComplexArray = NDArray[np.complex128]
Step = tuple[ComplexArray, float]

#: 以 Liouvillian 指數積分的最大 Hilbert 維度 / largest Hilbert dimension integrated via exp(L Δt)
SUPEROP_MAX_DIM = 12
#: 兩個輸出時間之間的步數上限；超過即 SIM-E002 / step budget between two output times before SIM-E002
MAX_STEPS = 1_000_000

HamiltonianLike = Callable[[float], ComplexArray] | ComplexArray

#: 交給 QuTiP 的容差比要求的嚴格這麼多倍：它限制每步的誤差，介面承諾的是整段的誤差 / QuTiP gets tolerances
#: this much tighter than asked for: it bounds the error per step, the interface promises the error of the whole
_TIGHTER = 1e-2
#: 時變 H 的最大步長（佔整段的比例），使解算器不會跨過一個短脈衝 / largest step for time-dependent H, as a fraction
#: of the interval, so that the solver cannot step over a short pulse
_MAX_STEP = 1 / 64


def step_unitary(h: ComplexArray, dt: float) -> ComplexArray:
    """exp(−i H Δt)（H Hermitian）/ exp(−i H Δt) for Hermitian H."""
    hh = 0.5 * (h + h.conj().T)
    w, v = np.linalg.eigh(hh)
    return np.asarray((v * np.exp(-1j * w * dt)) @ v.conj().T, dtype=np.complex128)


def evolve_unitary(steps: Iterable[Step], dim: int) -> ComplexArray:
    """封閉系統的傳播子 U = Π_j exp(−i H_j Δt_j) / the closed-system propagator."""
    u = np.eye(dim, dtype=np.complex128)
    for h, dt in steps:
        u = step_unitary(h, dt) @ u
    return u


def _generator(h: ComplexArray, c_ops: Sequence[ComplexArray], fmt: str = "Dense") -> qutip.Qobj:
    """QuTiP 的 Liouvillian（列堆疊）；跳躍算符的部分在各段之間重用 / QuTiP's Liouvillian (column-stacked); the
    parts of the jump operators are reused between segments."""
    import qutip

    ham = np.asarray(h, dtype=np.complex128)
    out = qutip.liouvillian(qutip.Qobj(ham).to(fmt))
    for c in c_ops:
        out = out + _dissipator(np.asarray(c, dtype=np.complex128).tobytes(), ham.shape[0], fmt)
    return out


@lru_cache(maxsize=32)
def _dissipator(c_op: bytes, d: int, fmt: str) -> qutip.Qobj:
    import qutip

    return qutip.lindblad_dissipator(
        qutip.Qobj(np.frombuffer(c_op, dtype=np.complex128).reshape(d, d)).to(fmt)
    )


def liouvillian(
    h: ComplexArray, c_ops: Sequence[ComplexArray], order: Literal["F", "C"] = "F"
) -> ComplexArray:
    """Liouvillian；``order="F"`` 作用在列堆疊 vec(ρ)（QuTiP 的慣例），``"C"`` 作用在列優先展平的 ρ /
    the Liouvillian for the column-stacked (``"F"``, QuTiP's convention) or the row-major (``"C"``) vec(ρ).
    """
    if (
        len(h) == 1
    ):  # 單一能階沒有動力學，QuTiP 也不接受 / a single level has no dynamics, and QuTiP refuses it
        return np.zeros((1, 1), dtype=np.complex128)
    full = np.asarray(_generator(h, c_ops).full(), dtype=np.complex128)
    return full if order == "F" else _row_major(full)


def _row_major(sup: ComplexArray) -> ComplexArray:
    """把作用在列堆疊 vec(ρ) 的矩陣改成作用在列優先的 / column-stacked superoperator to row-major."""
    d = round(sup.shape[0] ** 0.5)
    return np.ascontiguousarray(sup.reshape(d, d, d, d).transpose(1, 0, 3, 2).reshape(d * d, d * d))


def segment_propagator(h: ComplexArray, c_ops: Sequence[ComplexArray], dt: float) -> ComplexArray:
    """常數 H 一段 Δt 的傳播子 exp(L Δt)，作用在列優先（C 順序）展平的 ρ 上（物理模型經
    :mod:`qcsope.physics.master` 使用）/ the propagator of one constant-H segment on the row-major
    flattened ρ (used by physics models through :mod:`qcsope.physics.master`).
    """
    return _row_major(_segment(h, c_ops, dt))


def _segment(h: ComplexArray, c_ops: Sequence[ComplexArray], dt: float) -> ComplexArray:
    """作用在列堆疊 vec(ρ) 的 exp(L Δt) / exp(L Δt) on the column-stacked vec(ρ)."""
    return _finite(np.asarray(expm(float(dt) * liouvillian(h, c_ops)), dtype=np.complex128))


register_propagator(segment_propagator)


def evolve_density(
    rho: ComplexArray,
    steps: Iterable[Step],
    c_ops: Sequence[ComplexArray] = (),
    max_substep: float | None = None,
) -> ComplexArray:
    """把密度矩陣沿分段常數的 H 積分 / integrate a density matrix along piecewise-constant H.

    Args:
        rho: 初始 ρ / initial state.
        steps: (H_j, Δt_j)。
        c_ops: Lindblad 算符（含 √γ）/ jump operators (√γ included).
        max_substep: d > ``SUPEROP_MAX_DIM`` 時解算器的步長上限（秒；預設由容差決定）/ cap on the solver's
            steps for d > ``SUPEROP_MAX_DIM`` (default: set by the tolerances).

    Raises:
        SimulationError: SIM-E002，積分失敗或數值溢位 / the integration failed or the numbers overflowed.
    """
    out = np.array(rho, dtype=np.complex128, copy=True)
    d = out.shape[0]
    cs = [np.asarray(c, dtype=np.complex128) for c in c_ops]
    for h, dt in steps:
        if dt <= 0.0:
            continue
        if not cs:
            u = step_unitary(h, dt)
            out = u @ out @ u.conj().T
        elif d <= SUPEROP_MAX_DIM:
            out = _apply(_segment(h, cs, dt), out)
        else:
            cap = 0.0 if max_substep is None else max_substep / dt
            out = _solve(h, out, cs, np.array([0.0, dt]), 1e-9, 1e-11, cap)[-1]
        out = 0.5 * (out + out.conj().T)
    return np.asarray(out, dtype=np.complex128)


def _apply(p: ComplexArray, rho: ComplexArray) -> ComplexArray:
    """p · vec(ρ)（列堆疊）/ on the column-stacked vec(ρ)."""
    return np.asarray((p @ rho.reshape(-1, order="F")).reshape(rho.shape, order="F"), dtype=np.complex128)


# -- spec §8.2 ----------------------------------------------------------------------------------
def _fail(zh: str, en: str, hint_zh: str, hint_en: str) -> SimulationError:
    return SimulationError(
        "SIM-E002",
        f"主方程式積分失敗：{zh}",
        f"master-equation integration failed: {en}",
        hint_zh,
        hint_en,
    )


def _overflow() -> SimulationError:
    return _fail(
        "結果出現非有限值",
        "the result is not finite",
        "確認 H 與跳躍算符以 s⁻¹ 為單位（跳躍算符為 √γ·L），沒有溢位",
        "give H in rad/s and the jump operators as √γ·L with γ in 1/s, small enough not to overflow",
    )


def _finite(out: ComplexArray) -> ComplexArray:
    """``out`` 本身；數值溢位時為 SIM-E002 / ``out`` itself, or SIM-E002 when the numbers have overflowed."""
    if not np.all(np.isfinite(out)):
        raise _overflow()
    return out


def _h_at(h: HamiltonianLike, t: float) -> ComplexArray:
    m = np.asarray(h(t) if callable(h) else h, dtype=np.complex128)
    if not np.all(np.isfinite(m)):
        raise _fail(
            f"H(t = {t:.6g}) 含非有限值",
            f"H(t = {t:.6g}) is not finite",
            "檢查 H(t) 在這個時間的除以零或溢位，並確認單位是 rad/s",
            "look for a division by zero or an overflow in H(t) at this time, and give it in rad/s",
        )
    if np.max(np.abs(m - m.conj().T), initial=0.0) > 1e-9 * np.max(np.abs(m), initial=0.0):
        raise _fail(
            f"H(t = {t:.6g}) 不是 Hermitian",
            f"H(t = {t:.6g}) is not Hermitian",
            "檢查 H(t) 是否漏了共軛項（h.c.）；耗散請寫成跳躍算符",
            "look for a missing conjugate term (h.c.) in H(t); write dissipation as jump operators",
        )
    return m


def _check_inputs(rho0: ComplexArray, cs: ComplexArray, t_eval: NDArray[np.float64]) -> None:
    d = rho0.shape[0]
    if rho0.ndim != 2 or rho0.shape != (d, d) or (cs.size and cs.shape[1:] != (d, d)):
        raise ValueError(f"ρ0 與 c_ops 須為 d×d / rho0 and c_ops must be d×d (got {rho0.shape}, {cs.shape})")
    if (
        t_eval.ndim != 1
        or t_eval.size == 0
        or np.any(np.diff(t_eval) < 0.0)
        or not np.all(np.isfinite(t_eval))
    ):
        raise ValueError("t_eval 須為遞增的有限時間 / t_eval must be finite and non-decreasing")


def _solve(
    h: HamiltonianLike,
    y0: ComplexArray,
    cs: Sequence[ComplexArray],
    t: NDArray[np.float64],
    rtol: float,
    atol: float,
    max_step: float = 0.0,
) -> ComplexArray:
    """以 QuTiP 的自適應解算器推進；``max_step`` 是整段的比例，0 為不限 / propagate with QuTiP's adaptive solver;
    ``max_step`` is a fraction of the interval, 0 for no limit."""
    import qutip
    from qutip.solver.integrator import IntegratorException

    # 時間以整段長度為單位：QuTiP 的部分門檻是絕對值，不能依賴呼叫端用秒或皮秒 / time in units of the interval:
    # some of QuTiP's thresholds are absolute and must not depend on the caller's time unit
    t0, span = float(t[0]), float(t[-1] - t[0])
    out = np.empty((t.size, *y0.shape), dtype=np.complex128)
    out[:] = y0
    if span <= 0.0 or len(y0) == 1:
        return out
    options = {
        "method": "vern9",
        "rtol": max(rtol * _TIGHTER, 1e-13),
        "atol": max(atol * _TIGHTER, 1e-15),
        "nsteps": MAX_STEPS,
        "max_step": max_step or (_MAX_STEP if callable(h) else 0.0),
        "progress_bar": "",
        "store_states": True,
        "normalize_output": False,
    }

    def at(s: float) -> qutip.Qobj:  # d² × d² 的 Liouvillian 很稀疏 / the d² × d² Liouvillian is sparse
        return _generator(_h_at(h, t0 + s * span), cs, "CSR") * span

    times, back = np.unique((t - t0) / span, return_inverse=True)
    try:
        # QuTiP 預設會刪去稀疏矩陣中 < 1e-14 的元素；很小的物理速率不能被刪 / by default QuTiP drops sparse
        # elements below 1e-14; small physical rates must stay
        with qutip.CoreOptions(auto_tidyup=False):
            generator = qutip.QobjEvo(at) if callable(h) else at(0.0)
            states = qutip.MESolver(generator, options=options).run(qutip.Qobj(y0), times).states
    except IntegratorException as exc:
        raise _fail(
            f"QuTiP：{exc}",
            f"QuTiP: {exc}",
            "H(t) 有跳變或極陡的脈衝邊緣時，在該時間切成兩段；否則縮短積分區間、放寬 rtol 與 atol，或以旋轉座標系"
            "消去快速振盪",
            "split the integration where H(t) jumps or has a very steep pulse edge; otherwise shorten the "
            "interval, loosen rtol and atol, or remove fast oscillations with a rotating frame",
        ) from exc
    except TypeError as exc:
        # QuTiP < 5.4 在數值溢位時拋出這個例外 / what QuTiP < 5.4 raises when the numbers overflow
        if not str(exc).startswith("Cannot convert 'complex'"):
            raise
        raise _overflow() from exc
    out[:] = np.array([s.full() for s in states])[back]
    return _finite(out)


def _propagate(
    h: HamiltonianLike,
    y0: ComplexArray,
    cs: ComplexArray,
    t_eval: NDArray[np.float64],
    method: Literal["rk45", "expm_piecewise"],
    rtol: float,
    atol: float,
) -> ComplexArray:
    """把任意 d×d 算符沿 e^{L t} 推進（ρ 或量子回歸的 Bρ）/ propagate any d×d operator."""
    if method not in ("rk45", "expm_piecewise"):
        raise ValueError(f"未知方法 / unknown method {method!r}")
    if method == "rk45" or callable(h):
        return _solve(h, y0, list(cs), t_eval, rtol, atol)
    out = np.empty((t_eval.size, *y0.shape), dtype=np.complex128)
    out[0] = y0
    h0 = _h_at(h, float(t_eval[0]))
    for i, dt in enumerate(np.diff(t_eval), start=1):
        out[i] = _apply(_segment(h0, list(cs), float(dt)), out[i - 1])
    return out


def mesolve(
    H: HamiltonianLike,  # noqa: N803 - spec §8.2 名稱 / spec §8.2 name
    rho0: ComplexArray,
    c_ops: Sequence[ComplexArray],
    t_eval: NDArray[np.float64],
    method: Literal["rk45", "expm_piecewise"] = "rk45",
    rtol: float = 1e-8,
    atol: float = 1e-10,
) -> ComplexArray:
    """Lindblad 主方程式（spec §8.2）/ the Lindblad master equation.

    Args:
        H: 常數 Hamiltonian，或 ``t ↦ H(t)``（角頻率，ħ = 1）/ constant H or ``t ↦ H(t)``.
        rho0: ``t_eval[0]`` 時的 ρ / ρ at ``t_eval[0]``.
        c_ops: Lindblad 算符（含 √γ）/ jump operators (√γ included).
        t_eval: 遞增的輸出時間 / non-decreasing output times.
        method: ``"rk45"``（自適應）或 ``"expm_piecewise"``（常數 H 精確）/ adaptive, or exact for constant H.
        rtol, atol: 逐元素容差 / element-wise tolerances.

    Returns:
        ``complex128[len(t_eval), d, d]``。

    Raises:
        SimulationError: SIM-E002，積分失敗 / integration failed.
    """
    r0 = np.asarray(rho0, dtype=np.complex128)
    cs = np.asarray(list(c_ops), dtype=np.complex128).reshape(-1, *r0.shape)
    t = np.asarray(t_eval, dtype=np.float64)
    _check_inputs(r0, cs, t)
    out = _propagate(H, r0, cs, t, method, rtol, atol)
    _check_output(out, r0, rtol, atol)
    return out


def _check_output(out: ComplexArray, rho0: ComplexArray, rtol: float, atol: float) -> None:
    """輸出檢查（spec §8.2）：trace 保持、Hermitian、正定（最小特徵值 ≥ −容差），否則 SIM-E002。容差
    隨積分容差放大（預設 rtol 1e-8 → 1e-6）。
    Output check: trace preserved, Hermitian and positive (min eigenvalue ≥ −tol), else SIM-E002; the
    tolerance scales with the integration tolerances (1e-6 at the default rtol 1e-8)."""
    tol = max(1e-6, 100.0 * rtol, 100.0 * atol)
    tr0 = complex(np.trace(rho0))
    tr = np.trace(out, axis1=1, axis2=2)
    dev = float(np.max(np.abs(tr - tr0))) if tr.size else 0.0
    herm = float(np.max(np.abs(out - np.conj(np.swapaxes(out, 1, 2))))) if out.size else 0.0
    lam = (
        float(np.min(np.linalg.eigvalsh(0.5 * (out + np.conj(np.swapaxes(out, 1, 2)))))) if out.size else 0.0
    )
    scale = max(1.0, abs(tr0))
    if dev > tol * scale or herm > tol * scale or lam < -tol * scale:
        raise _fail(
            f"輸出 ρ(t) 不是密度矩陣（trace 偏差 {dev:.3g}、非 Hermitian {herm:.3g}、最小特徵值 {lam:.3g}）",
            f"output rho(t) is not a density matrix (trace deviation {dev:.3g}, non-Hermitian {herm:.3g}, "
            f"min eigenvalue {lam:.3g})",
            "給 Hermitian、半正定的初態與 Hermitian 的 H；兩者都正確時收緊 rtol 與 atol",
            "start from a Hermitian, positive state and use a Hermitian H; if both hold, tighten rtol and "
            "atol",
        )


def correlation_2op(
    H: HamiltonianLike,  # noqa: N803 - spec §8.2 名稱 / spec §8.2 name
    rho0: ComplexArray,
    c_ops: Sequence[ComplexArray],
    A: ComplexArray,  # noqa: N803
    B: ComplexArray,  # noqa: N803
    taus: NDArray[np.float64],
    t0: float,
) -> NDArray[np.complex128]:
    """雙時關聯 ⟨A(t0 + τ) B(t0)⟩（量子回歸定理）/ two-time correlation (quantum regression).

    ρ0 為 t = 0 的狀態；先演化到 t0，再把 B ρ(t0) 以同一個 Liouvillian 推進 τ，取 tr[A ·]。
    ρ0 is the state at t = 0; it is evolved to t0, then B ρ(t0) is propagated by τ with the same
    Liouvillian and traced against A.

    Args:
        taus: 遞增、非負的延遲；τ = 0 可包含 / non-decreasing, non-negative delays.
        t0: B 作用的時間（≥ 0）/ time at which B acts.

    Raises:
        SimulationError: SIM-E002，積分失敗 / integration failed.
    """
    r0 = np.asarray(rho0, dtype=np.complex128)
    cs = np.asarray(list(c_ops), dtype=np.complex128).reshape(-1, *r0.shape)
    tau = np.asarray(taus, dtype=np.float64)
    if t0 < 0.0 or tau.size == 0 or tau[0] < 0.0:
        raise ValueError("t0 與 τ 須非負 / t0 and taus must be non-negative")
    _check_inputs(r0, cs, tau)
    rho_t0 = _propagate(H, r0, cs, np.array([0.0, t0]), "rk45", 1e-8, 1e-10)[-1] if t0 > 0.0 else r0
    times = np.concatenate(([t0], t0 + tau))
    ops = _propagate(H, np.asarray(B, dtype=np.complex128) @ rho_t0, cs, times, "rk45", 1e-8, 1e-10)[1:]
    a = np.asarray(A, dtype=np.complex128)
    return np.asarray(np.einsum("ij,tji->t", a, ops), dtype=np.complex128)

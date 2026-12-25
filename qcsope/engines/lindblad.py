"""物質系統的主方程式積分（spec §5.5、§6.5 ``Hamiltonian``；CP15）。

Master-equation integration for matter systems (spec §5.5, the §6.5 ``Hamiltonian`` action; CP15).

    dρ/dt = −i[H(t), ρ] + Σ_k (L_k ρ L_k† − ½{L_k† L_k, ρ})          （ħ = 1，角頻率 / angular frequency）

H(t) 以分段常數近似：呼叫端給出 (H_j, Δt_j) 序列（通常是脈衝包絡在時間步中點的取樣）。
H(t) is piecewise constant: the caller supplies (H_j, Δt_j) steps (typically the pulse envelope
sampled at mid-step).

* 沒有 Lindblad 算符：每步 exp(−iHΔt)（Hermitian 特徵分解，精確）/ no jump operators: exact
  exp(−iHΔt) per step via the Hermitian eigendecomposition.
* 有 Lindblad 算符且 d ≤ ``SUPEROP_MAX_DIM``：每步取 Liouvillian 的矩陣指數（精確，對分段常數 H）/
  with jump operators and small d: the exact exponential of the Liouvillian per step.
* 較大的系統：每步 4 階 Runge–Kutta 子步 / larger systems: 4th-order Runge–Kutta sub-steps.

spec §8.2 的一般介面 / the general spec §8.2 interface:

* :func:`mesolve`：H 可為常數矩陣或 ``Callable[[t], H]``。``"rk45"`` 為 Dormand–Prince 5(4) 自適應步長
  （誤差 ≤ atol + rtol·|ρ|，逐元素）；``"expm_piecewise"`` 為分段 Liouvillian 指數（常數 H 精確；時變 H 用 4 階
  commutator-free Magnus 片段，自適應片長）。H 為 time-dependent 時兩者都收斂到真解。
  ``"rk45"`` is adaptive Dormand–Prince 5(4) (element-wise error ≤ atol + rtol·|ρ|);
  ``"expm_piecewise"`` is piecewise Liouvillian exponentials (exact for constant H; 4th-order
  commutator-free Magnus pieces with adaptive length for time-dependent H).
* :func:`correlation_2op`：量子回歸定理 ⟨A(t0+τ) B(t0)⟩ = tr[A · e^{L τ}(B ρ(t0))] / quantum regression.
* 積分失敗（非有限值、步長崩潰、步數超過 ``MAX_STEPS``）拋出 SIM-E002 / integration failure raises
  SIM-E002.

這裡只有通用的數值方法：沒有任何架構、閘或理想矩陣。
Only generic numerics live here: no architecture, gate or ideal matrix.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm

from qcsope.errors import SimulationError
from qcsope.kernels import kernel
from qcsope.physics.master import register_propagator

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
#: 每次 :func:`mesolve` 呼叫的步數上限；超過即 SIM-E002 / step budget per call before SIM-E002
MAX_STEPS = 1_000_000

HamiltonianLike = Callable[[float], ComplexArray] | ComplexArray

# Dormand–Prince 5(4) 係數 / Dormand–Prince 5(4) tableau (Dormand & Prince, J. Comput. Appl. Math. 6, 19, 1980)
_DP_C = (0.0, 1 / 5, 3 / 10, 4 / 5, 8 / 9, 1.0, 1.0)
_DP_A = (
    (),
    (1 / 5,),
    (3 / 40, 9 / 40),
    (44 / 45, -56 / 15, 32 / 9),
    (19372 / 6561, -25360 / 2187, 64448 / 6561, -212 / 729),
    (9017 / 3168, -355 / 33, 46732 / 5247, 49 / 176, -5103 / 18656),
    (35 / 384, 0.0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84),
)
_DP_B5 = (35 / 384, 0.0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84, 0.0)
_DP_B4 = (5179 / 57600, 0.0, 7571 / 16695, 393 / 640, -92097 / 339200, 187 / 2100, 1 / 40)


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


def liouvillian(
    h: ComplexArray, c_ops: Sequence[ComplexArray], order: Literal["F", "C"] = "F"
) -> ComplexArray:
    """Liouvillian；``order="F"`` 作用在列堆疊 vec(ρ)（vec(AρB) = (Bᵀ ⊗ A) vec(ρ)），``"C"`` 作用在列優先
    展平的 ρ（vec(AρB) = (A ⊗ Bᵀ) vec(ρ)）/ the Liouvillian for the column-stacked (``"F"``) or the
    row-major (``"C"``) vec(ρ).
    """
    d = h.shape[0]
    eye = np.eye(d, dtype=np.complex128)

    def sup(a: ComplexArray, b: ComplexArray) -> ComplexArray:  # vec(a ρ b)
        return np.asarray(np.kron(b.T, a) if order == "F" else np.kron(a, b.T), dtype=np.complex128)

    out = -1j * (sup(h, eye) - sup(eye, h))
    for c in c_ops:
        cdc = c.conj().T @ c
        out += sup(c, c.conj().T) - 0.5 * sup(cdc, eye) - 0.5 * sup(eye, cdc)
    return np.asarray(out, dtype=np.complex128)


def segment_propagator(h: ComplexArray, c_ops: Sequence[ComplexArray], dt: float) -> ComplexArray:
    """常數 H 一段 Δt 的傳播子 exp(L Δt)，作用在列優先（C 順序）展平的 ρ 上（物理模型經
    :mod:`qcsope.physics.master` 使用）/ the propagator of one constant-H segment on the row-major
    flattened ρ (used by physics models through :mod:`qcsope.physics.master`).

    """
    lc = liouvillian(
        np.asarray(h, dtype=np.complex128), [np.asarray(c, dtype=np.complex128) for c in c_ops], "C"
    )
    return np.asarray(expm(lc * float(dt)), dtype=np.complex128)


register_propagator(segment_propagator)


def _drho(rho: ComplexArray, h: ComplexArray, c_ops: ComplexArray) -> ComplexArray:
    return np.asarray(kernel("lindblad_rhs")(rho, h, c_ops), dtype=np.complex128)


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
        max_substep: RK4 子步上限（秒；預設由 ‖H‖ 決定）/ RK4 sub-step cap (default from ‖H‖).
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
            p = expm(liouvillian(h, cs) * dt)
            out = (p @ out.reshape(-1, order="F")).reshape(d, d, order="F")
        else:
            scale = float(np.max(np.abs(np.linalg.eigvalsh(0.5 * (h + h.conj().T))))) + sum(
                float(np.linalg.norm(c, 2)) ** 2 for c in cs
            )
            cap = max_substep if max_substep is not None else 0.05 / max(scale, 1e-300)
            n = max(1, math.ceil(dt / cap))
            sub = dt / n
            stack = np.asarray(cs, dtype=np.complex128).reshape(len(cs), d, d)
            for _ in range(n):
                k1 = _drho(out, h, stack)
                k2 = _drho(out + 0.5 * sub * k1, h, stack)
                k3 = _drho(out + 0.5 * sub * k2, h, stack)
                k4 = _drho(out + sub * k3, h, stack)
                out = out + (sub / 6.0) * (k1 + 2 * k2 + 2 * k3 + k4)
        out = 0.5 * (out + out.conj().T)
    return np.asarray(out, dtype=np.complex128)


# -- spec §8.2 ----------------------------------------------------------------------------------
def _fail(zh: str, en: str, hint_zh: str, hint_en: str) -> SimulationError:
    return SimulationError(
        "SIM-E002",
        f"主方程式積分失敗：{zh}",
        f"master-equation integration failed: {en}",
        hint_zh,
        hint_en,
    )


def _h_at(h: HamiltonianLike, t: float) -> ComplexArray:
    m = np.asarray(h(t) if callable(h) else h, dtype=np.complex128)
    if not np.all(np.isfinite(m)):
        raise _fail(
            f"H(t = {t:.6g}) 含非有限值",
            f"H(t = {t:.6g}) is not finite",
            "檢查 H(t) 在這個時間的除以零或溢位，並確認單位是 rad/s",
            "look for a division by zero or an overflow in H(t) at this time, and give it in rad/s",
        )
    return m


def _scale(h: ComplexArray, cs: ComplexArray) -> float:
    """Liouvillian 範數的上界（步長初值）/ a bound on the Liouvillian norm (initial step)."""
    return float(np.linalg.norm(h, 2)) + sum(float(np.linalg.norm(c, 2)) ** 2 for c in cs) + 1e-300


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


def _too_small(step: float, t: float, t0: float, t1: float) -> bool:
    """步長是否已無法前進：相對於區段長度與 t 的浮點間距，與時間單位無關；剛好走到 t1 的最後一步不算 /
    whether a step can no longer advance, relative to the segment length and the float spacing at t, so
    the time unit does not matter; the last step, which lands on t1, is always allowed."""
    if not math.isfinite(step):
        return True
    return step < t1 - t and step <= max(1e-14 * (t1 - t0), 4.0 * math.ulp(t))


def _first_step(h: float, t0: float, t1: float) -> float:
    """區段的起始步長：前一區段的步長可能被它的終點截短 / a segment's first step: the previous one may
    have been cut short by its end point."""
    return max(h, 1e-6 * (t1 - t0))


def _rk45_segment(
    y: ComplexArray,
    t0: float,
    t1: float,
    h: HamiltonianLike,
    cs: ComplexArray,
    rtol: float,
    atol: float,
    state: dict[str, float],
) -> ComplexArray:
    """Dormand–Prince 5(4) 由 t0 積分到 t1（剛好落在 t1）/ integrate from t0 to exactly t1."""
    t = t0
    step = _first_step(state["h"], t0, t1)
    while t < t1:
        step = min(step, t1 - t)
        if _too_small(step, t, t0, t1):
            raise _fail(
                f"步長在 t = {t:.6g} 崩潰",
                f"step size collapsed at t = {t:.6g}",
                "H(t) 在此有跳變或極陡的脈衝邊緣；在該時間切成兩段積分，或加寬邊緣",
                "H(t) jumps or has a very steep pulse edge here; split the integration at this time, or "
                "widen the edge",
            )
        k: list[ComplexArray] = []
        for i in range(7):
            yi = y
            for a, kj in zip(_DP_A[i], k, strict=False):
                yi = yi + step * a * kj
            k.append(kernel("lindblad_rhs")(yi, _h_at(h, t + _DP_C[i] * step), cs))
        y5 = y + step * sum(b * kj for b, kj in zip(_DP_B5, k, strict=True))
        y4 = y + step * sum(b * kj for b, kj in zip(_DP_B4, k, strict=True))
        if not np.all(np.isfinite(y5)):
            raise _fail(
                f"ρ 在 t = {t:.6g} 出現非有限值",
                f"rho is not finite at t = {t:.6g}",
                "確認 H 與跳躍算符以 s⁻¹ 為單位（跳躍算符為 √γ·L），沒有溢位",
                "give H in rad/s and the jump operators as √γ·L with γ in 1/s, small enough not to overflow",
            )
        tol = atol + rtol * np.maximum(np.abs(y), np.abs(y5))
        err = float(np.max(np.abs(y5 - y4) / tol))
        state["steps"] += 1
        if state["steps"] > MAX_STEPS:
            raise _fail(
                f"超過 {MAX_STEPS} 步",
                f"more than {MAX_STEPS} steps",
                "縮短積分區間、放寬 rtol 與 atol，或以旋轉座標系消去快速振盪",
                "shorten the time interval, loosen rtol and atol, or remove fast oscillations with a "
                "rotating frame",
            )
        if err <= 1.0:
            t = t1 if step >= t1 - t else t + step
            y = y5
        step *= min(5.0, max(0.2, 0.9 * (err if err > 0.0 else 1e-10) ** -0.2))
    state["h"] = step
    return y


def _expm_step(y: ComplexArray, h: ComplexArray, cs: ComplexArray, dt: float) -> ComplexArray:
    d = y.shape[0]
    p = expm(liouvillian(h, list(cs)) * dt)
    return np.asarray((p @ y.reshape(-1, order="F")).reshape(d, d, order="F"), dtype=np.complex128)


_SQ3 = math.sqrt(3.0)
#: 4 階 commutator-free Magnus 係數（Blanes & Moan 2006）/ 4th-order commutator-free Magnus weights
_CF4 = ((3 - 2 * _SQ3) / 12, (3 + 2 * _SQ3) / 12)
_GAUSS = (0.5 - _SQ3 / 6, 0.5 + _SQ3 / 6)


def _cf4_step(y: ComplexArray, h: HamiltonianLike, cs: ComplexArray, a: float, dt: float) -> ComplexArray:
    """一個 CF4 步：exp(Δt(α₁L₁ + α₂L₂)) · exp(Δt(α₂L₁ + α₁L₂))，L_i 取在 Gauss 點。
    One CF4 step with the Liouvillians L_i at the two Gauss points."""
    l1, l2 = (liouvillian(_h_at(h, a + g * dt), list(cs)) for g in _GAUSS)
    a1, a2 = _CF4
    vec = y.reshape(-1, order="F")
    vec = expm(dt * (a2 * l1 + a1 * l2)) @ vec
    vec = expm(dt * (a1 * l1 + a2 * l2)) @ vec
    return np.asarray(vec.reshape(y.shape, order="F"), dtype=np.complex128)


def _expm_segment(
    y: ComplexArray,
    t0: float,
    t1: float,
    h: HamiltonianLike,
    cs: ComplexArray,
    rtol: float,
    atol: float,
    state: dict[str, float],
) -> ComplexArray:
    """分段 Liouvillian 指數 / piecewise Liouvillian exponentials.

    常數 H：一個精確的 exp(LΔt)。時變 H：4 階 commutator-free Magnus 片段（每片兩個指數，H 取在
    Gauss 點），以一步／兩個半步之差（每單位時間）自適應選片長，接受時取 Richardson 值
    (16·半步 − 一步)/15。
    Constant H: one exact exp(LΔt). Time-dependent H: 4th-order commutator-free Magnus pieces (two
    exponentials per piece, H at the Gauss points); the piece length adapts on the one-step vs
    two-half-step difference per unit time, and an accepted piece takes the Richardson value
    (16·half − whole)/15.
    """
    if t1 <= t0:
        return y
    if not callable(h):
        state["steps"] += 1
        return _expm_step(y, _h_at(h, t0), cs, t1 - t0)
    t = t0
    dt = _first_step(state["h"], t0, t1)
    while t < t1:
        dt = min(dt, t1 - t)
        if _too_small(dt, t, t0, t1):
            raise _fail(
                f"片長在 t = {t:.6g} 崩潰",
                f"piece length collapsed at t = {t:.6g}",
                "H(t) 在此有跳變或極陡的脈衝邊緣；在該時間切成兩段積分，或加寬邊緣",
                "H(t) jumps or has a very steep pulse edge here; split the integration at this time, or "
                "widen the edge",
            )
        whole = _cf4_step(y, h, cs, t, dt)
        half = _cf4_step(_cf4_step(y, h, cs, t, 0.5 * dt), h, cs, t + 0.5 * dt, 0.5 * dt)
        state["steps"] += 3
        if state["steps"] > MAX_STEPS:
            raise _fail(
                f"超過 {MAX_STEPS} 步",
                f"more than {MAX_STEPS} steps",
                "縮短積分區間、放寬 rtol 與 atol，或以旋轉座標系消去快速振盪",
                "shorten the time interval, loosen rtol and atol, or remove fast oscillations with a "
                "rotating frame",
            )
        if not np.all(np.isfinite(half)):
            raise _fail(
                f"ρ 在 t = {t:.6g} 出現非有限值",
                f"rho is not finite at t = {t:.6g}",
                "確認 H 與跳躍算符以 s⁻¹ 為單位（跳躍算符為 √γ·L），沒有溢位",
                "give H in rad/s and the jump operators as √γ·L with γ in 1/s, small enough not to overflow",
            )
        # 每單位時間的誤差控制，使累積誤差 ≲ 容差 / error per unit time, so the total stays ≲ tol
        tol = (atol + rtol * np.maximum(np.abs(whole), np.abs(half))) * (dt / (t1 - t0))
        err = float(np.max(np.abs(whole - half) / tol))
        if err <= 1.0:
            t = t1 if dt >= t1 - t else t + dt
            y = (16.0 * half - whole) / 15.0
        dt *= min(5.0, max(0.2, 0.9 * (err if err > 0.0 else 1e-10) ** -0.25))
    state["h"] = dt
    return y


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
    y = np.array(y0, dtype=np.complex128, copy=True)
    out = np.empty((t_eval.size, *y.shape), dtype=np.complex128)
    out[0] = y
    state = {"h": 0.1 / _scale(_h_at(h, float(t_eval[0])), cs), "steps": 0.0}
    segment = _rk45_segment if method == "rk45" else _expm_segment
    for i in range(1, t_eval.size):
        y = segment(y, float(t_eval[i - 1]), float(t_eval[i]), h, cs, rtol, atol, state)
        out[i] = y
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
        method: ``"rk45"``（自適應）或 ``"expm_piecewise"`` / adaptive RK45 or piecewise expm.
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

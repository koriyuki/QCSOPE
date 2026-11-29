"""控制合成 P5（spec §10.7）：以控制系統所知的模型反解元件控制量。

Control synthesis P5 (spec §10.7): invert the model the control system knows for component controls.

流程：粗網格（等同 L1 解析反解的穩健版本）→ 以 Levenberg–Marquardt 在同一模型上精修，使模型預測的
輸出態與目標 Bloch 向量一致；殘差（預測的不忠實度）寫入程式。模型由已知裝置（設計 + 量測 + 校正，
不含虛擬製程抽樣）推導，因此在真實（模擬的）裝置上會留下製程誤差。
Coarse grid (a robust form of the analytic L1 inverse) → Levenberg–Marquardt refinement on the same
model so the predicted output state matches the target Bloch vector; the residual is written into
the program. The model comes from the known device (design + measurements + calibration, no virtual
fabrication samples), so fabrication error remains on the simulated "real" device.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import least_squares

from qcsope.errors import CompileError
from qcsope.hardware import RealizedDevice, ResolvedParam
from qcsope.physics import NOMINAL_ENVIRONMENT, EnvironmentSample, build_component, component_params
from qcsope.physics.base import ModeTransfer

__all__ = ["SynthesisResult", "bloch_vector", "synthesize_mzi", "synthesize_waveplates", "target_vector"]

TOLERANCE = 1e-6  # 視為「精確達到」/ treated as exactly reached
MAX_RESIDUAL = 0.05  # 超過即 COMP-E050；之間為物理限制（例如有限消光比）/ above → COMP-E050
Mode = Literal["prepare", "measure"]


@dataclass(frozen=True, slots=True)
class SynthesisResult:
    """合成結果 / synthesis result.

    Attributes:
        settings: (元件, 欄位, 值, 單位) / (component, field, value, unit).
        residual: 預測 Bloch 向量與目標的距離 / Bloch-vector distance of the prediction.
        predicted_p1: 模型預測的 P(1) / predicted P(1).
    """

    settings: tuple[tuple[str, str, float, str], ...]
    residual: float
    predicted_p1: float


def target_vector(theta: float, phi: float) -> NDArray[np.float64]:
    """Bloch 向量 / Bloch vector."""
    return np.array([math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi), math.cos(theta)])


def bloch_vector(a0: complex, a1: complex) -> NDArray[np.float64]:
    """單光子雙模態 (a0, a1) 的 Bloch 向量（已正規化）/ Bloch vector of a normalized two-mode state."""
    n = abs(a0) ** 2 + abs(a1) ** 2
    if n <= 0.0:
        return np.zeros(3)
    c = np.conj(a0) * a1 / n
    return np.array([2 * c.real, 2 * c.imag, (abs(a0) ** 2 - abs(a1) ** 2) / n])


def _param(cid: str, name: str, value: float) -> ResolvedParam:
    return ResolvedParam(f"{cid}.{name}", float(value), None, "runtime", "synthesis")


def _solve(
    predict: Callable[[NDArray[np.float64]], NDArray[np.float64]],
    target: NDArray[np.float64],
    grids: list[NDArray[np.float64]],
    bounds: tuple[list[float], list[float]],
    cost: Callable[[NDArray[np.float64]], float] | None = None,
) -> tuple[NDArray[np.float64], float]:
    """粗網格 + LM 精修；多個解時取 ``cost`` 最小者（例如最低加熱功率）。
    Coarse grid + LM refinement; among several solutions the lowest ``cost`` wins (e.g. least power)."""
    pts = np.stack(np.meshgrid(*grids, indexing="ij"), axis=-1).reshape(-1, len(grids))
    resid = np.array([float(np.linalg.norm(predict(x0) - target)) for x0 in pts])
    order = np.argsort(resid)[:8]
    best_x: NDArray[np.float64] = pts[order[0]]
    best_r, best_c = math.inf, math.inf
    for idx in order:

        def fun(x: NDArray[np.float64]) -> NDArray[np.float64]:
            return predict(x) - target

        res = least_squares(fun, pts[idx], bounds=bounds, xtol=1e-15, ftol=1e-15, gtol=1e-15)
        x = np.asarray(res.x, dtype=float)
        r = float(np.linalg.norm(predict(x) - target))
        c = cost(x) if cost is not None else 0.0
        ok, best_ok = r <= TOLERANCE, best_r <= TOLERANCE
        if (ok and (not best_ok or c < best_c - 1e-12)) or (not ok and not best_ok and r < best_r):
            best_x, best_r, best_c = x, r, c
    return best_x, best_r


def synthesize_mzi(
    known: RealizedDevice,
    mzi_id: str,
    theta: float,
    phi: float,
    wavelength_m: float,
    power_range: tuple[float, float],
    env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    mode: Mode = "prepare",
    max_residual: float = MAX_RESIDUAL,
) -> SynthesisResult:
    """dual-rail 旋轉：光子由 in0 進入時，使 MZI 輸出態的 Bloch 向量為 (θ, φ)。
    Dual-rail rotation: with the photon entering in0, make the MZI output state's Bloch vector (θ, φ).

    ``mode="measure"`` 時改為使「被送到 out0（bit 0）的輸入態」為 (θ, φ)，即 W†|0⟩ ∝ conj(S 第 0 列)。
    With ``mode="measure"`` the input state routed to out0 (bit 0) is made (θ, φ): W†|0⟩ ∝ conj(row 0).

    Raises:
        CompileError: COMP-E050，未收斂或超出致動器範圍（例如 dn/dT = 0）/ no convergence or out of range.
    """
    model = build_component(known, mzi_id)
    base = component_params(known, mzi_id)
    lo, hi = power_range

    def predict(x: NDArray[np.float64]) -> NDArray[np.float64]:
        p = dict(base)
        p["internal_phase.power"] = _param(mzi_id, "internal_phase.power", x[0])
        p["external_phase.power"] = _param(mzi_id, "external_phase.power", x[1])
        p.pop("internal_phase.target", None)
        p.pop("external_phase.target", None)
        act = model.derive_dynamics(p, env, wavelength_m)
        assert isinstance(act, ModeTransfer)
        m = act.matrix
        if mode == "measure":
            return bloch_vector(complex(np.conj(m[0, 0])), complex(np.conj(m[0, 1])))
        return bloch_vector(complex(m[0, 0]), complex(m[1, 0]))

    target = target_vector(theta, phi)
    g = np.linspace(lo, hi, 61)
    x, resid = _solve(
        predict, target, [g, np.linspace(lo, hi, 25)], ([lo, lo], [hi, hi]), cost=lambda x: float(x.sum())
    )
    _check(resid, mzi_id, max_residual)
    v = predict(x)
    return SynthesisResult(
        (
            (mzi_id, "internal_phase.power", float(x[0]), "W"),
            (mzi_id, "external_phase.power", float(x[1]), "W"),
        ),
        resid,
        float((1.0 - v[2]) / 2.0),
    )


def synthesize_waveplates(
    known: RealizedDevice,
    plates: tuple[str, ...],
    input_pol: str,
    theta: float,
    phi: float,
    wavelength_m: float,
    env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    mode: Mode = "prepare",
    max_residual: float = MAX_RESIDUAL,
) -> SynthesisResult:
    """偏振旋轉：使波片序列的輸出偏振態 Bloch 向量為 (θ, φ)（|0⟩ = H）。
    Polarization rotation: make the plates' output polarization have Bloch vector (θ, φ), |0⟩ = H.
    ``mode="measure"``：使被 PBS 透射（bit 0）的輸入偏振為 (θ, φ) / the input polarization sent to
    bit 0 is made (θ, φ).

    Raises:
        CompileError: COMP-E050。
    """
    models = [build_component(known, cid) for cid in plates]
    bases = [component_params(known, cid) for cid in plates]
    psi_in = np.array([1.0, 0.0] if input_pol == "H" else [0.0, 1.0], dtype=complex)

    def predict(x: NDArray[np.float64]) -> NDArray[np.float64]:
        jones = np.eye(2, dtype=complex)
        for k, (m, b) in enumerate(zip(models, bases, strict=True)):
            p = dict(b)
            p["fast_axis_angle"] = _param(plates[k], "fast_axis_angle", x[k])
            act = m.derive_dynamics(p, env, wavelength_m)
            assert isinstance(act, ModeTransfer)
            jones = act.matrix @ jones
        if mode == "measure":
            return bloch_vector(complex(np.conj(jones[0, 0])), complex(np.conj(jones[0, 1])))
        psi = jones @ psi_in
        return bloch_vector(complex(psi[0]), complex(psi[1]))

    target = target_vector(theta, phi)
    n = len(plates)
    grids = [np.linspace(0.0, math.pi, 37 if n <= 2 else 13) for _ in range(n)]
    x, resid = _solve(predict, target, grids, ([-math.tau] * n, [math.tau] * n))
    _check(resid, ",".join(plates), max_residual)
    x = np.mod(x, math.pi)  # 波片角度以 π 為週期 / wave-plate angles are π-periodic
    v = predict(x)
    return SynthesisResult(
        tuple((cid, "fast_axis_angle", float(x[k]), "rad") for k, cid in enumerate(plates)),
        resid,
        float((1.0 - v[2]) / 2.0),
    )


def _check(resid: float, who: str, max_residual: float) -> None:
    """殘差 ≤ max_residual 時接受（殘差寫入程式，代表元件的物理極限，例如耦合器失衡造成的有限消光比）。
    Accept residuals up to ``max_residual`` (recorded in the program; they are physical limits such as
    the finite extinction ratio of imbalanced couplers)."""
    if not math.isfinite(resid) or resid > max_residual:
        raise CompileError(
            "COMP-E050",
            f"{who} 的控制合成未收斂（殘差 {resid:.3g}）：在致動器範圍內無法達到目標",
            f"control synthesis for {who} did not converge (residual {resid:.3g}): target unreachable within actuator range",
            "檢查 dn/dT、加熱器 R_th、致動器範圍或波片厚度",
            "check dn/dT, heater R_th, the actuator range or wave-plate thickness",
        )

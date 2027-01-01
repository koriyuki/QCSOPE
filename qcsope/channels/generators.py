"""可插拔的資源態產生器（spec §5.1 選配、CP14 AC-14.3）。

Pluggable resource-state generators (spec §5.1 optional, CP14 AC-14.3).

裝置的 ``fbqc.generators`` 項目可以用 ``plugin`` 取代 ``primitive``；:class:`~qcsope.compiler.modules.ModuleInstruments`
會呼叫此處註冊的函式取得 :class:`~qcsope.channels.primitives.PreparationInstrument`。外部套件以
:func:`register_generator` 加入自己的產生器。
A device's ``fbqc.generators`` entry may name a ``plugin`` instead of a ``primitive``; the module
instruments call the function registered here. External packages add generators with
:func:`register_generator`.

內建 / built in:

* ``qd_spin_cluster`` — Lindner–Rudolph 自旋–光子線性 cluster（:mod:`qcsope.physics.sources.spin_cluster`）。
  光子收集效率取自裝置中光源元件的發射機率；精度層級跟隨該元件（L0 → 理想協定）。局部 Pauli 框架與
  自旋量測的副產物由 L0 名義版本決定（與預告產生器的修正表相同的作法），之後套用到每個精度層級。
  Lindner–Rudolph spin–photon linear cluster. The collection efficiency comes from the device's
  source component; the fidelity level follows that component (L0 → ideal protocol). The local
  Pauli frame and the spin-measurement byproducts are fixed from the L0 nominal version (as for
  the heralded generators' correction tables) and applied at every fidelity level.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.channels.extraction import Provenance
from qcsope.channels.primitives import PreparationInstrument
from qcsope.engines.t0.network import NetworkBuilder
from qcsope.hardware import RealizedDevice
from qcsope.physics.base import SourceEmission
from qcsope.physics.environment import NOMINAL_ENVIRONMENT, EnvironmentSample
from qcsope.physics.models import source_wavelength
from qcsope.physics.sources.spin_cluster import SpinClusterParams, spin_cluster_state
from qcsope.provenance.trace import ApproximationStep
from qcsope.provenance.version import qcsope_version
from qcsope.units import parse_quantity

__all__ = ["GENERATOR_PLUGINS", "linear_cluster_target", "register_generator", "resource_state"]

ComplexArray = NDArray[np.complex128]
Generator = Callable[[RealizedDevice, Mapping[str, Any], EnvironmentSample], PreparationInstrument]

#: 名稱 → 產生器 / name → generator
GENERATOR_PLUGINS: dict[str, Generator] = {}


def register_generator(name: str) -> Callable[[Generator], Generator]:
    """註冊資源態產生器插件 / register a resource-state generator plugin."""

    def deco(fn: Generator) -> Generator:
        GENERATOR_PLUGINS[name] = fn
        return fn

    return deco


def resource_state(
    rd: RealizedDevice,
    plugin: str,
    config: Mapping[str, Any] | None = None,
    env: EnvironmentSample = NOMINAL_ENVIRONMENT,
) -> PreparationInstrument:
    """以插件產生資源態 / produce a resource state with a plugin.

    Raises:
        KeyError: 未註冊的插件 / unknown plugin.
    """
    if plugin not in GENERATOR_PLUGINS:
        raise KeyError(f"unknown generator plugin {plugin!r} / 未註冊的產生器插件")
    return GENERATOR_PLUGINS[plugin](rd, dict(config or {}), env)


def linear_cluster_target(n: int) -> ComplexArray:
    """n qubit 線性 cluster（標籤語意，供解碼表使用）：Σ_b (−1)^{Σ b_i b_{i+1}} |b⟩ / 2^{n/2}。
    The n-qubit linear cluster (label semantics, for the correction table)."""
    v = np.full(2**n, 2.0 ** (-n / 2), dtype=np.complex128)
    for i in range(2**n):
        b = [(i >> (n - 1 - j)) & 1 for j in range(n)]
        if sum(b[j] * b[j + 1] for j in range(n - 1)) % 2:
            v[i] = -v[i]
    return v


_PAULI = (
    np.eye(2, dtype=np.complex128),
    np.array([[0, 1], [1, 0]], dtype=np.complex128),
    np.array([[1, 0], [0, -1]], dtype=np.complex128),
    np.array([[0, 1], [-1, 0]], dtype=np.complex128),  # XZ
)


def _pauli_frame(rho: ComplexArray, target: ComplexArray, n: int) -> tuple[ComplexArray, float]:
    """L0 態到目標的最佳局部 Pauli 修正（標籤重新命名）/ the best local Pauli relabelling."""
    best, best_f = np.eye(2**n, dtype=np.complex128), -1.0
    for combo in itertools.product(range(4), repeat=n):
        c: ComplexArray = np.ones((1, 1), dtype=np.complex128)
        for k in combo:
            c = np.asarray(np.kron(c, _PAULI[k]), dtype=np.complex128)
        f = float(np.real(target.conj() @ c @ rho @ c.conj().T @ target))
        if f > best_f + 1e-12:
            best, best_f = c, f
    return best, best_f


#: ``qd_spin_cluster`` 的數值設定：預設值（SI）與維度 / numeric settings: SI default and dimension
_SPIN_CLUSTER_NUMBERS: Mapping[str, tuple[float, str]] = {
    "larmor_period_s": (1e-9, "time"),
    "t2_star_s": (20e-9, "time"),
    "rotation_angle_std": (0.02, "angle"),
    "branching_error": (0.01, "dimensionless"),
}


def _spin_cluster_config(config: Mapping[str, Any]) -> dict[str, float]:
    """檢查並換算設定：``{value, unit}`` 依單位轉 SI，純數字視為 SI；未知 key 拒絕 / validate and convert:
    ``{value, unit}`` by its unit, a bare number is SI, unknown keys are rejected."""
    known = ("source", "n_photons", *_SPIN_CLUSTER_NUMBERS)
    unknown = sorted(str(k) for k in config if k not in known)
    if unknown:
        raise ValueError(
            f"qd_spin_cluster 沒有設定 {', '.join(unknown)}；可用 {', '.join(known)} / "
            f"qd_spin_cluster has no setting {', '.join(unknown)}; known settings: {', '.join(known)}"
        )
    out: dict[str, float] = {}
    for key, (default, dim) in _SPIN_CLUSTER_NUMBERS.items():
        v = config.get(key, default)
        x = parse_quantity(v, dim) if isinstance(v, Mapping) else float(v)
        if not (0.0 <= x <= (1.0 if key == "branching_error" else math.inf)) or (x == 0.0 and dim == "time"):
            raise ValueError(f"qd_spin_cluster {key}={v!r} 超出物理範圍 / is outside its physical range")
        out[key] = x
    return out


@register_generator("qd_spin_cluster")
def qd_spin_cluster(
    rd: RealizedDevice, config: Mapping[str, Any], env: EnvironmentSample
) -> PreparationInstrument:
    """Lindner–Rudolph 線性 cluster 產生器 / Lindner–Rudolph linear-cluster generator.

    config（純數字為 SI，或 ``{value, unit}``；未知 key 報 ValueError）/ config keys (bare numbers in SI, or
    ``{value, unit}``; unknown keys raise ValueError): ``source``（量子點元件 / QD component, default ``qd_gen``）、``n_photons``
    （3）、``larmor_period_s``（1e-9）、``t2_star_s``（20e-9 [verify]）、``rotation_angle_std``（0.02 rad
    [verify]）、``branching_error``（0.01 [verify]）。
    """
    num = _spin_cluster_config(config)
    src = str(config.get("source", "qd_gen"))
    n = int(config.get("n_photons", 3))
    nb = NetworkBuilder(rd, rd.device.runtime_state(), env, source_wavelength(rd, src))
    em = nb.action(src)
    if not isinstance(em, SourceEmission):
        raise TypeError(f"{src} is not a source / 不是光源")
    fid = nb.model(src).fidelity
    eta = sum(p for occ, p in em.distribution.items() if sum(occ) >= 1)
    params = SpinClusterParams(
        n,
        num["larmor_period_s"],
        num["t2_star_s"],
        num["rotation_angle_std"],
        num["branching_error"],
        eta,
        "L0" if fid == "L0" else "L1",
    )
    ideal = SpinClusterParams(n, params.larmor_period_s, fidelity="L0")
    target = linear_cluster_target(n)
    (r0_up, r0_dn), _, _ = spin_cluster_state(ideal)
    c_up, _ = _pauli_frame(r0_up, target, n)
    c_dn, _ = _pauli_frame(r0_dn, target, n)
    (r_up, r_dn), (p_up, p_dn), p_collect = spin_cluster_state(params)
    rho = p_up * (c_up @ r_up @ c_up.conj().T) + p_dn * (c_dn @ r_dn @ c_dn.conj().T)
    rho = np.asarray(rho / np.trace(rho).real, dtype=np.complex128)
    prov = Provenance(
        rd.hash(),
        (src,),
        {k: num.get(k, float(n)) for k in config if k != "source"},
        {src: fid},
        {"qd_spin_cluster": "1"},
        qcsope_version(),
        0,
    )
    return PreparationInstrument(
        n,
        p_collect,
        rho,
        0.0,
        prov,
        effects_included=params.effects(),
        name="qd_spin_cluster",
        approximations=(
            ApproximationStep(
                "T0",
                "T1",
                "spin_cluster_extraction",
                ("internal_spectral_modes", "fine_grained_timing_correlations"),
                None,
                justification=(
                    "each photon is one time-bin qubit (spectral envelope and emission-time jitter dropped); "
                    "the spin is measured and its Pauli frame applied exactly"
                ),
            ),
        ),
    )

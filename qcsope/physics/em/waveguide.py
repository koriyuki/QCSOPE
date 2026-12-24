"""波導元件模型（spec §7.2）/ waveguide component model (spec §7.2).

* L0：理想（無損、無相位）/ ideal (lossless, no phase).
* L1：n_eff(λ) = n0 + s (λ − λ0) + c (λ − λ0)²（使用者係數；未提供時以 L2 求得 n0）、損耗 α、
  熱光 dn/dT（核心材料）。φ = 2π n_eff L / λ，t = exp(−αL/2)（α = loss + absorption），τ_g = n_g L / c。
  user polynomial (falls back to L2 for n0), loss α, thermo-optic shift of the core material.
* L2：Sellmeier + 有效折射率法，含溫度 / Sellmeier + effective-index method with temperature.
* L3：2D 有限差分模式求解 / 2D finite-difference mode solve.

參數名（元件或 ``cross_section`` template）/ parameters (component or its ``cross_section``
template): ``length``, ``width``, ``height``, ``loss``, ``absorption``, ``n_eff``, ``n_eff_slope``,
``n_eff_curvature``, ``reference_wavelength``；設定 / settings: ``core``, ``cladding``.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import C_LIGHT, T_REF_K, ModeTransfer, ParamMap, PhysicalComponent
from qcsope.physics.em.geometry import ChannelGeometry, dispersion_numeric, eim_neff, fd_neff, fd_padding
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.materials import get_material

__all__ = ["Waveguide", "waveguide_neff"]

_GEOM_DOMAIN = {"width": (300e-9, 3e-6), "height": (100e-9, 2e-6), "wavelength": (400e-9, 2.0e-6)}


def _pick(params: ParamMap, name: str, prefix: str = "cross_section") -> float | None:
    if name in params:
        return params[name].value_si
    key = f"{prefix}.{name}"
    return params[key].value_si if key in params else None


def _pick_setting(settings: dict[str, str] | object, name: str, prefix: str = "cross_section") -> str | None:
    assert isinstance(settings, dict)
    val = settings.get(name) or settings.get(f"{prefix}.{name}")
    return str(val) if val is not None else None


def waveguide_neff(
    fidelity: str,
    params: ParamMap,
    settings: dict[str, str],
    wavelength_m: float,
    temperature_k: float,
    prefix: str = "cross_section",
    padding_m: float | None = None,
) -> float:
    """依精度層級計算 n_eff（供波導、MZI 臂、耦合器共用）/ n_eff per fidelity (shared helper).

    ``padding_m``：L3 網格的留白；對 λ 差分時固定為中心波長的 :func:`fd_padding` / L3 grid padding, held at
    the centre wavelength's :func:`fd_padding` when differentiating in λ.

    Raises:
        PhysicsError: PHYS-E001，缺少幾何或材料 / missing geometry or materials.
    """
    n0 = _pick(params, "n_eff", prefix)
    if fidelity == "L1" and n0 is not None:
        lam0 = _pick(params, "reference_wavelength", prefix) or wavelength_m
        s = _pick(params, "n_eff_slope", prefix) or 0.0
        c = _pick(params, "n_eff_curvature", prefix) or 0.0
        dl = wavelength_m - lam0
        core = _pick_setting(settings, "core", prefix)
        dndt = get_material(core).dn_dT() if core is not None else 0.0
        return n0 + s * dl + c * dl * dl + dndt * (temperature_k - T_REF_K)
    geom = channel_geometry(params, settings, prefix)
    t = temperature_k if fidelity != "L1" else None
    if fidelity == "L3":
        return fd_neff(geom, wavelength_m, t, padding_m=padding_m)
    n = eim_neff(geom, wavelength_m, t)
    if fidelity == "L1":
        n += get_material(geom.core).dn_dT() * (temperature_k - T_REF_K)
    return n


def channel_geometry(
    params: ParamMap, settings: dict[str, str], prefix: str = "cross_section"
) -> ChannelGeometry:
    """由參數組出 ``ChannelGeometry`` / build a ``ChannelGeometry`` from parameters."""
    width = _pick(params, "width", prefix)
    height = _pick(params, "height", prefix)
    core = _pick_setting(settings, "core", prefix)
    clad = _pick_setting(settings, "cladding", prefix)
    missing = [
        n for n, v in (("width", width), ("height", height), ("core", core), ("cladding", clad)) if v is None
    ]
    if missing:
        raise PhysicsError(
            "PHYS-E001",
            f"波導模式求解需要 {missing}（直接給或經 {prefix} template）",
            f"the waveguide mode solve needs {missing} (directly or via the {prefix} template)",
            "或在 L1 提供 n_eff",
            "or provide n_eff at L1",
        )
    assert width is not None
    assert height is not None
    assert core is not None
    assert clad is not None
    return ChannelGeometry(width, height, core, clad)


class Waveguide(PhysicalComponent):
    """單模波導 / single-mode waveguide."""

    type_name: ClassVar[str] = "waveguide"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2", "L3")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("waveguide_loss", "material_absorption", "temperature_drift"),
        "L2": (
            "waveguide_loss",
            "material_absorption",
            "material_dispersion",
            "temperature_drift",
            "fab_variation",
        ),
        "L3": (
            "waveguide_loss",
            "material_absorption",
            "material_dispersion",
            "temperature_drift",
            "fab_variation",
        ),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("理想無損波導",), assumptions_en=("ideal lossless waveguide",)),
        "L1": ValidityDomain(
            ranges={"temperature": (200.0, 400.0)},
            assumptions_zh=("二次 n_eff(λ) 近似", "單模"),
            assumptions_en=("quadratic n_eff(λ)", "single mode"),
            neglected_effects=("surface_scattering",),
            references=("SnyderLove1983",),
        ),
        "L2": ValidityDomain(
            ranges={**_GEOM_DOMAIN, "temperature": (200.0, 400.0)},
            assumptions_zh=("有效折射率法", "quasi-TE 基模"),
            assumptions_en=("effective-index method", "quasi-TE fundamental mode"),
            neglected_effects=("surface_scattering",),
            references=("Luke2015", "SnyderLove1983"),
        ),
        "L3": ValidityDomain(
            ranges={**_GEOM_DOMAIN, "temperature": (200.0, 400.0)},
            assumptions_zh=("半向量近似", "沿傳播方向不變"),
            assumptions_en=("semi-vectorial approximation", "invariant along propagation"),
            neglected_effects=("surface_scattering",),
            references=("Luke2015",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("waveguide_loss", "absorption", "timing_offset")

    def n_eff(
        self,
        params: ParamMap,
        env: EnvironmentSample,
        wavelength_m: float,
        padding_m: float | None = None,
    ) -> float:
        """有效折射率（``padding_m`` 見 :func:`waveguide_neff`）/ effective index."""
        return waveguide_neff(
            self.fidelity,
            params,
            dict(self.settings),
            wavelength_m,
            self.temperature(params, env),
            padding_m=padding_m,
        )

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        if self.fidelity == "L0":
            return self._transfer(np.array([[1.0 + 0j]]), ("in",), ("out",), wavelength_m)
        length = self._get(params, "length")
        # α = 散射等傳播損耗 + 材料吸收 / propagation loss plus material absorption
        alpha = (_pick(params, "loss") or 0.0) + (_pick(params, "absorption") or 0.0)
        neff = self.n_eff(params, env, wavelength_m)
        pad = fd_padding(wavelength_m)
        ng, beta2 = dispersion_numeric(lambda lam: self.n_eff(params, env, lam, pad), wavelength_m)
        phase = 2.0 * math.pi * neff * length / wavelength_m
        amp = math.exp(-alpha * length / 2.0)
        return self._transfer(
            np.array([[amp * np.exp(1j * phase)]]),
            ("in",),
            ("out",),
            wavelength_m,
            ng * length / C_LIGHT,
            beta2 * length,
        )

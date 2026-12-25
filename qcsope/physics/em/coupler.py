"""定向耦合器（spec §7.3）/ directional coupler (spec §7.3).

::

    L1:     κ = κ0 · exp(−(gap − gap0)/d_decay) · (λ/λ0)^p        （擬合參數 / fit parameters）
    L2/L3:  κ = (π/λ)(n_even − n_odd)       （L2：EIM + 1D FD 超模；L3：2D 半向量 FD 超模
                                             L2: EIM + 1D FD supermodes; L3: 2D semi-vectorial FD）
    θ = κ L + θ_bend
    S_dc = t_dc · [[cos θ, i sin θ], [i sin θ, cos θ]]

L1 未提供擬合參數時，由 L2 超模求解在名義 gap 與波長附近自動擬合（κ0、d_decay、p）。
校正值 ``coupling_angle`` 存在時直接使用（calibration ≻ design，spec §6.3）。
If the L1 fit parameters are absent they are fitted automatically from the L2 supermode solve
around the nominal gap and wavelength. A calibrated ``coupling_angle`` is used directly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError
from qcsope.hardware.registry import ValidityDomain
from qcsope.physics.base import ModeTransfer, ParamMap, PhysicalComponent, overrides_model
from qcsope.physics.em.geometry import ChannelGeometry, coupler_supermodes, coupler_supermodes_fd
from qcsope.physics.environment import EnvironmentSample

__all__ = [
    "CouplerFit",
    "DirectionalCoupler",
    "coupler_fit_from_supermodes",
    "coupler_matrix",
    "coupler_theta",
]


@dataclass(frozen=True, slots=True)
class CouplerFit:
    """L1 耦合係數擬合 / L1 coupling-coefficient fit (κ0 in 1/m, lengths in m)."""

    kappa0: float
    gap0: float
    decay_length: float
    wavelength0: float
    exponent: float = 0.0

    def kappa(self, gap_m: float, wavelength_m: float) -> float:
        """κ(gap, λ)."""
        scale = math.pow(wavelength_m / self.wavelength0, self.exponent)
        return self.kappa0 * math.exp(-(gap_m - self.gap0) / self.decay_length) * scale


def _kappa_l2(geom: ChannelGeometry, gap: float, lam: float, temperature_k: float | None) -> float:
    n_even, n_odd = coupler_supermodes(geom, gap, lam, temperature_k)
    return math.pi / lam * (n_even - n_odd)


def _kappa_l3(geom: ChannelGeometry, gap: float, lam: float, temperature_k: float | None) -> float:
    n_even, n_odd = coupler_supermodes_fd(geom, gap, lam, temperature_k)
    return math.pi / lam * (n_even - n_odd)


def coupler_fit_from_supermodes(geom: ChannelGeometry, gap0: float, wavelength0: float) -> CouplerFit:
    """以 L2 超模在 (gap0, λ0) 附近擬合 L1 參數 / fit L1 parameters from L2 supermodes near (gap0, λ0)."""
    dg = 0.05 * gap0
    k0 = _kappa_l2(geom, gap0, wavelength0, None)
    k_lo = _kappa_l2(geom, gap0 - dg, wavelength0, None)
    k_hi = _kappa_l2(geom, gap0 + dg, wavelength0, None)
    decay = 2 * dg / math.log(k_lo / k_hi)
    dl = 0.01
    k_l1 = _kappa_l2(geom, gap0, wavelength0 * (1 - dl), None)
    k_l2 = _kappa_l2(geom, gap0, wavelength0 * (1 + dl), None)
    exponent = math.log(k_l2 / k_l1) / math.log((1 + dl) / (1 - dl))
    return CouplerFit(k0, gap0, decay, wavelength0, exponent)


def coupler_theta(
    fidelity: str,
    *,
    gap_m: float,
    length_m: float,
    wavelength_m: float,
    temperature_k: float | None = None,
    geometry: ChannelGeometry | None = None,
    fit: CouplerFit | None = None,
    nominal_gap_m: float | None = None,
    bend_angle: float = 0.0,
) -> float:
    """耦合角 θ / coupling angle θ.

    Args:
        fidelity: L0（θ = π/4）、L1（擬合）、L2（EIM 超模）、L3（雙核心截面的 2D 有限差分超模）/
            L0, L1 (fit), L2 (EIM supermodes), L3 (2D FD supermodes of the two-core cross-section).
        nominal_gap_m: L1 自動擬合時的 gap0（預設為 gap_m 取到 10 nm）/ gap0 for the automatic L1
            fit (default: gap_m snapped to 10 nm).
    """
    if fidelity == "L0":
        return math.pi / 4.0
    if fidelity == "L1":
        if fit is None:
            if geometry is None:
                raise PhysicsError(
                    "PHYS-E001",
                    "L1 耦合器需要擬合參數 kappa0/kappa_gap0/decay_length，或波導幾何以自動擬合",
                    "an L1 coupler needs kappa0/kappa_gap0/decay_length, or the waveguide geometry to fit them",
                    "在 design 給這三個擬合值，或以 cross_section 指向 waveguide template；都沒有時使用 "
                    "fidelity L0",
                    "give the three fit values in design, or name a waveguide template in cross_section; "
                    "without either use fidelity L0",
                )
            # 擬合點取到 10 nm / 1 nm 網格，使製程抽樣共用同一擬合 / fit point snapped to a 10 nm / 1 nm
            # grid so fabrication samples share one fit
            gap0 = nominal_gap_m if nominal_gap_m is not None else round(gap_m / 10e-9) * 10e-9
            fit = _cached_fit(geometry, gap0, round(wavelength_m / 1e-9) * 1e-9)
        kappa = fit.kappa(gap_m, wavelength_m)
    else:
        if geometry is None:
            raise PhysicsError(
                "PHYS-E001",
                f"{fidelity} 耦合器需要波導幾何（waveguide template）",
                f"an {fidelity} coupler needs the waveguide geometry (waveguide template)",
                "以 cross_section 指向含 width、height、core 的 waveguide template，或改用有 kappa0 擬合的"
                " L1",
                "name a waveguide template with width, height and core in cross_section, or use L1 with a "
                "kappa0 fit",
            )
        solve = _kappa_l3 if fidelity == "L3" else _kappa_l2
        kappa = solve(geometry, gap_m, wavelength_m, temperature_k)
    return kappa * length_m + bend_angle


_FIT_CACHE: dict[tuple[ChannelGeometry, float, float], CouplerFit] = {}


def _cached_fit(geom: ChannelGeometry, gap0: float, lam0: float) -> CouplerFit:
    key = (geom, float(f"{gap0:.9g}"), float(f"{lam0:.9g}"))
    if key not in _FIT_CACHE:
        _FIT_CACHE[key] = coupler_fit_from_supermodes(geom, key[1], key[2])
    return _FIT_CACHE[key]


def coupler_matrix(theta: float, amplitude: float = 1.0) -> NDArray[np.complex128]:
    """S_dc = t · [[cos θ, i sin θ], [i sin θ, cos θ]]."""
    c, s = math.cos(theta), math.sin(theta)
    out: NDArray[np.complex128] = np.array([[c, 1j * s], [1j * s, c]], dtype=np.complex128) * amplitude
    return out


def fit_from_params(params: ParamMap, prefix: str = "") -> CouplerFit | None:
    """由 QHDL 參數讀 L1 擬合（全部齊備才回傳）/ read the L1 fit from QHDL parameters."""
    p = prefix
    names = ("kappa0", "kappa_gap0", "decay_length")
    if not all(f"{p}{n}" in params for n in names):
        return None
    lam0 = params[f"{p}kappa_wavelength0"].value_si if f"{p}kappa_wavelength0" in params else None
    exp_ = params[f"{p}wavelength_exponent"].value_si if f"{p}wavelength_exponent" in params else 0.0
    return CouplerFit(
        params[f"{p}kappa0"].value_si,
        params[f"{p}kappa_gap0"].value_si,
        params[f"{p}decay_length"].value_si,
        lam0 if lam0 is not None else 1.0,
        exp_ if lam0 is not None else 0.0,
    )


#: ``excess_loss`` 是量到的總額外損耗，所以耦合器內的傳播損耗不另外計算；波導 template 只提供截面 /
#: ``excess_loss`` is the measured total, so propagation loss inside the coupler is not counted again; the
#: waveguide template supplies the cross-section only
_LOSS_ZH = "excess_loss 是總額外損耗，含耦合器內的傳播損耗"
_LOSS_EN = "excess_loss is the total excess loss, including propagation inside the coupler"


class DirectionalCoupler(PhysicalComponent):
    """定向耦合器模型 / directional-coupler model."""

    type_name: ClassVar[str] = "directional_coupler"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2", "L3")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        "L1": ("coupler_imbalance", "fab_variation"),
        "L2": ("coupler_imbalance", "fab_variation", "material_dispersion", "temperature_drift"),
        "L3": ("coupler_imbalance", "fab_variation", "material_dispersion", "temperature_drift"),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(assumptions_zh=("理想 50:50",), assumptions_en=("ideal 50:50",)),
        "L1": ValidityDomain(
            ranges={"gap": (100e-9, 1.5e-6)},
            assumptions_zh=("指數 κ(gap) 擬合", _LOSS_ZH),
            assumptions_en=("exponential κ(gap) fit", _LOSS_EN),
            references=("Yariv1973",),
        ),
        "L2": ValidityDomain(
            ranges={"gap": (100e-9, 1.5e-6), "wavelength": (400e-9, 2.0e-6)},
            assumptions_zh=("弱耦合耦合模理論", "有效折射率法超模", _LOSS_ZH),
            assumptions_en=("weak-coupling coupled-mode theory", "effective-index supermodes", _LOSS_EN),
            references=("Yariv1973",),
        ),
        "L3": ValidityDomain(
            ranges={"gap": (100e-9, 1.5e-6), "wavelength": (400e-9, 2.0e-6)},
            assumptions_zh=(
                "耦合模理論",
                "2D 半向量有限差分超模（quasi-TE）",
                "忽略彎曲段（θ_bend）以外的過渡區",
                _LOSS_ZH,
            ),
            assumptions_en=(
                "coupled-mode theory",
                "2D semi-vectorial finite-difference supermodes (quasi-TE)",
                "transitions beyond θ_bend neglected",
                _LOSS_EN,
            ),
            references=("Yariv1973",),
        ),
    }
    failure_modes_: ClassVar[tuple[str, ...]] = ("coupler_split_error",)

    def theta(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        """耦合角（calibration ≻ 模型）/ coupling angle (calibration ≻ model)."""
        if self.fidelity == "L0":
            return math.pi / 4.0
        cal = params.get("coupling_angle")
        if cal is not None and overrides_model(cal):
            return cal.value_si
        geom = _geometry_or_none(params, dict(self.settings), "waveguide.")
        return coupler_theta(
            self.fidelity,
            gap_m=self._get(params, "gap"),
            length_m=self._get(params, "length"),
            wavelength_m=wavelength_m,
            temperature_k=self.temperature(params, env),
            geometry=geom,
            fit=fit_from_params(params),
            bend_angle=self._opt(params, "bend_angle") or 0.0,
        )

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        theta = self.theta(params, env, wavelength_m)
        il_db = 0.0 if self.fidelity == "L0" else (self._opt(params, "excess_loss") or 0.0)
        amp = 10.0 ** (-il_db / 20.0)
        return self._transfer(coupler_matrix(theta, amp), ("in0", "in1"), ("out0", "out1"), wavelength_m)


def _geometry_or_none(params: ParamMap, settings: dict[str, str], prefix: str) -> ChannelGeometry | None:
    def val(n: str) -> float | None:
        for key in (f"{prefix}{n}", n):
            if key in params:
                return params[key].value_si
        return None

    def txt(n: str) -> str | None:
        return settings.get(f"{prefix}{n}") or settings.get(n)

    w, h, core, clad = val("width"), val("height"), txt("core"), txt("cladding")
    if w is None or h is None or core is None or clad is None:
        return None
    return ChannelGeometry(w, h, core, clad)

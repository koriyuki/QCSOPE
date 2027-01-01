"""Sellmeier 色散、熱光係數與群折射率（spec §7.1）。

Sellmeier dispersion, thermo-optic coefficients and group index (spec §7.1).

::

    n²(λ) = A + Σ_i B_i λ² / (λ² − C_i) − D λ²      (form "sellmeier", λ in µm)
    n²(λ) = A + Σ_i B_i / (λ² − C_i) − D λ²         (form "pole", e.g. KTP, Kato 2002)
    n(λ, T) = n(λ, T0) + (dn/dT)(T − T0)
    n_g(λ) = n − λ dn/dλ                              (dn/dλ from the analytic derivative)

所有函式輸入輸出均為 SI（公尺、K）；係數表在 ``data/materials.yaml``。純函式，不含亂數，
可移植到 C++/Mojo。
Inputs and outputs are SI (metres, K); coefficients live in ``data/materials.yaml``. Pure
functions without randomness, portable to C++/Mojo.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import Path
from typing import Literal

import numpy as np

from qcsope.errors import PhysicsError
from qcsope.hardware.yamlio import safe_load
from qcsope.kernels import kernel

__all__ = [
    "AIR",
    "MATERIALS_FILE",
    "DispersionAxis",
    "Material",
    "air_index",
    "get_material",
    "group_index",
    "material_names",
    "refractive_index",
]

_DATA = Path(__file__).resolve().parent / "data" / "materials.yaml"
#: 材料資料檔 / the material data file
MATERIALS_FILE = _DATA
_UM = 1e-6


@lru_cache(maxsize=4096)
def _kernel_n(lam_um: float, b: tuple[float, ...], c: tuple[float, ...]) -> float:
    """sellmeier_n kernel 的 √(1 + Σ)；同一批波長會在每個元件與每次實驗重複查詢，所以快取 / √(1 + Σ) from the
    sellmeier_n kernel, cached: every component and every run asks for the same few wavelengths."""
    return float(kernel("sellmeier_n")(np.array([lam_um]), np.array(b), np.array(c))[0])


@dataclass(frozen=True, slots=True)
class DispersionAxis:
    """一個偏振軸的色散模型 / dispersion model of one polarization axis.

    Attributes:
        form: ``"sellmeier"`` 或 ``"pole"``。
        a: 常數項 A / constant term A.
        b: 各項強度 B_i / term strengths B_i.
        c: 各項極點 C_i（µm²）/ term poles C_i (µm²).
        d: 紅外修正 D（µm⁻²）/ infrared term D (µm⁻²).
        range_m: 係數有效的波長範圍（m）/ wavelength range where the fit holds (m).
        dn_dT: 熱光係數（1/K）/ thermo-optic coefficient (1/K).
        t0_k: 係數的參考溫度 / reference temperature of the coefficients.
        verified: 係數已與文獻核對 / coefficients checked against the source.
    """

    form: Literal["sellmeier", "pole"]
    a: float
    b: tuple[float, ...]
    c: tuple[float, ...]
    d: float
    range_m: tuple[float, float]
    dn_dT: float
    t0_k: float
    verified: bool

    def n_squared(self, lam_um: float) -> float:
        """n²(λ)，λ 以 µm 表示 / n²(λ) with λ in µm."""
        l2 = lam_um * lam_um
        if self.form == "sellmeier" and self.b:
            nk = _kernel_n(lam_um, self.b, self.c)
            if math.isfinite(nk):
                return nk * nk - 1.0 + self.a - self.d * l2
        acc = self.a - self.d * l2
        for b_i, c_i in zip(self.b, self.c, strict=True):
            acc += b_i * l2 / (l2 - c_i) if self.form == "sellmeier" else b_i / (l2 - c_i)
        return acc

    def dn2_dlam(self, lam_um: float) -> float:
        """d(n²)/dλ（1/µm）的解析式 / analytic d(n²)/dλ in 1/µm."""
        l2 = lam_um * lam_um
        acc = -2.0 * self.d * lam_um
        for b_i, c_i in zip(self.b, self.c, strict=True):
            denom = (l2 - c_i) ** 2
            acc += (-2.0 * b_i * c_i * lam_um if self.form == "sellmeier" else -2.0 * b_i * lam_um) / denom
        return acc


@dataclass(frozen=True, slots=True)
class Material:
    """材料：一個或多個偏振軸 / a material with one or more polarization axes."""

    name: str
    description: str
    reference: str
    axes: Mapping[str, DispersionAxis]
    #: Rayleigh 散射係數 A（dB/km·µm⁴），0 = 未知 / Rayleigh coefficient A (dB/km·µm⁴), 0 = unknown
    rayleigh_db_km_um4: float = 0.0

    def rayleigh_attenuation(self, wavelength_m: float) -> float:
        """本徵 Rayleigh 散射的功率衰減 α = A/λ⁴（1/m）/ intrinsic Rayleigh power attenuation (1/m)."""
        lam_um = wavelength_m / _UM
        db_per_m = self.rayleigh_db_km_um4 / lam_um**4 / 1000.0
        return db_per_m * math.log(10.0) / 10.0

    def axis(self, axis: str | None) -> DispersionAxis:
        """取得偏振軸；等向材料可省略 / get an axis; may be omitted for isotropic materials."""
        key = axis if axis is not None else ("iso" if "iso" in self.axes else "")
        if key not in self.axes:
            raise PhysicsError(
                "PHYS-E002",
                f"材料 {self.name} 沒有偏振軸 '{axis}'（可用：{sorted(self.axes)}）",
                f"material {self.name} has no axis '{axis}' (available: {sorted(self.axes)})",
                "雙折射材料要指定列出的偏振軸之一；等向材料省略 axis",
                "name one of the listed axes for a birefringent material, and omit axis for an isotropic one",
            )
        return self.axes[key]

    def n(self, wavelength_m: float, temperature_k: float | None = None, axis: str | None = None) -> float:
        """折射率 n(λ, T) / refractive index n(λ, T)."""
        ax = self.axis(axis)
        n2 = ax.n_squared(wavelength_m / _UM)
        if n2 <= 0.0:
            raise PhysicsError(
                "PHYS-E004",
                f"{self.name} 在 λ = {wavelength_m:.4g} m 的 n² ≤ 0（超出色散公式範圍）",
                f"{self.name}: n² ≤ 0 at λ = {wavelength_m:.4g} m (outside the dispersion fit)",
                f"擬合範圍為 {ax.range_m[0] * 1e9:.4g}–{ax.range_m[1] * 1e9:.4g} nm；使用範圍內的波長，並確"
                "認單位是 m",
                f"the fit covers {ax.range_m[0] * 1e9:.4g}–{ax.range_m[1] * 1e9:.4g} nm; use a wavelength "
                "inside it, given in metres",
            )
        n0 = math.sqrt(n2)
        if temperature_k is None:
            return n0
        return n0 + ax.dn_dT * (temperature_k - ax.t0_k)

    def dn_dlambda(self, wavelength_m: float, axis: str | None = None) -> float:
        """dn/dλ（1/m），由解析導數 / dn/dλ in 1/m from the analytic derivative."""
        ax = self.axis(axis)
        lam_um = wavelength_m / _UM
        return ax.dn2_dlam(lam_um) / (2.0 * math.sqrt(ax.n_squared(lam_um))) / _UM

    def group_index(
        self, wavelength_m: float, temperature_k: float | None = None, axis: str | None = None
    ) -> float:
        """群折射率 n_g = n − λ dn/dλ / group index."""
        return self.n(wavelength_m, temperature_k, axis) - wavelength_m * self.dn_dlambda(wavelength_m, axis)

    def dn_dT(self, axis: str | None = None) -> float:
        """熱光係數（1/K）/ thermo-optic coefficient (1/K)."""
        return self.axis(axis).dn_dT

    def in_range(self, wavelength_m: float, axis: str | None = None) -> bool:
        """λ 是否在擬合範圍內 / whether λ is inside the fit range."""
        lo, hi = self.axis(axis).range_m
        return lo <= wavelength_m <= hi


@cache
def _materials() -> dict[str, Material]:
    raw = safe_load(_DATA.read_text(encoding="utf-8"))
    out: dict[str, Material] = {}
    for name, entry in raw.items():
        axes = {}
        for ax_name, a in entry["axes"].items():
            axes[str(ax_name)] = DispersionAxis(
                form=a["form"],
                a=float(a["A"]),
                b=tuple(float(x) for x in a["B"]),
                c=tuple(float(x) for x in a["C"]),
                d=float(a.get("D", 0.0)),
                range_m=(float(a["range_um"][0]) * _UM, float(a["range_um"][1]) * _UM),
                dn_dT=float(a["dn_dT"]),
                t0_k=float(a["T0"]),
                verified=bool(a.get("verified", False)) and bool(a.get("dn_dT_verified", False)),
            )
        out[str(name)] = Material(
            str(name),
            str(entry.get("description", "")),
            str(entry["reference"]),
            axes,
            float(entry.get("rayleigh_db_km_um4", 0.0)),
        )
    return out


def material_names() -> tuple[str, ...]:
    """可用材料（不含 air）/ available materials (excluding air)."""
    return tuple(sorted(_materials()))


def get_material(name: str) -> Material:
    """依名稱取得材料 / get a material by name.

    Raises:
        PhysicsError: PHYS-E002，未知材料 / unknown material.
    """
    mats = _materials()
    if name not in mats:
        raise PhysicsError(
            "PHYS-E002",
            f"沒有材料 '{name}' 的色散資料（可用：{sorted(mats)}）",
            f"no dispersion data for material '{name}' (available: {sorted(mats)})",
            "在 qcsope/physics/materials/data/materials.yaml 加入係數與文獻",
            "add coefficients and a reference to qcsope/physics/materials/data/materials.yaml",
        )
    return mats[name]


def refractive_index(
    material: str, wavelength_m: float, temperature_k: float | None = None, axis: str | None = None
) -> float:
    """n(λ, T) 的便利函式 / convenience wrapper for n(λ, T)."""
    return get_material(material).n(wavelength_m, temperature_k, axis)


def group_index(
    material: str, wavelength_m: float, temperature_k: float | None = None, axis: str | None = None
) -> float:
    """n_g(λ) 的便利函式 / convenience wrapper for n_g(λ)."""
    return get_material(material).group_index(wavelength_m, temperature_k, axis)


# ---------------------------------------------------------------------------- air (Ciddor 1996)
AIR = "air"
_K0, _K1, _K2, _K3 = 238.0185, 5792105.0, 57.362, 167917.0  # Ciddor 1996 eq. (1), µm⁻²
_P_STD, _T_STD, _XC_STD = 101325.0, 288.15, 450.0


# 水氣折射率（20 °C、1333 Pa）與 BIPM 飽和蒸氣壓、增強因子、壓縮因子係數（Ciddor 1996 附錄）
# water-vapour refractivity (20 °C, 1333 Pa) and the BIPM saturation-pressure, enhancement and
# compressibility coefficients (Ciddor 1996 appendix)
_W = (295.235, 2.6422, -0.032380, 0.004028)
_SVP = (1.2378847e-5, -1.9121316e-2, 33.93711047, -6.3431645e3)
_ENH = (1.00062, 3.14e-8, 5.6e-7)
_Z_A = (1.58123e-6, -2.9331e-8, 1.1043e-10)
_Z_B = (5.707e-6, -2.051e-8)
_Z_C = (1.9898e-4, -2.376e-6)
_Z_D, _Z_E = 1.83e-11, -0.765e-8
_R_GAS, _M_W = 8.314510, 0.018015


def _compressibility(p: float, t_k: float, x_w: float) -> float:
    t = t_k - 273.15
    a0, a1, a2 = _Z_A
    b0, b1 = _Z_B
    c0, c1 = _Z_C
    pt = p / t_k
    return (
        1.0
        - pt * (a0 + a1 * t + a2 * t * t + (b0 + b1 * t) * x_w + (c0 + c1 * t) * x_w * x_w)
        + pt * pt * (_Z_D + _Z_E * x_w * x_w)
    )


def _water_fraction(p: float, t_k: float, rh: float) -> float:
    """水氣莫耳分率 x_w = f · h · svp / p（BIPM）/ water-vapour mole fraction."""
    if rh <= 0.0:
        return 0.0
    a, b, c, d = _SVP
    svp = math.exp(a * t_k * t_k + b * t_k + c + d / t_k)
    t = t_k - 273.15
    f = _ENH[0] + _ENH[1] * p + _ENH[2] * t * t
    return f * rh * svp / p


def air_index(
    wavelength_m: float,
    pressure_pa: float = _P_STD,
    temperature_k: float = _T_STD,
    co2_ppm: float = _XC_STD,
    relative_humidity: float = 0.0,
) -> float:
    """空氣折射率：Ciddor (1996) 完整方程式（乾空氣 + CO₂ + 水氣、BIPM 壓縮因子；spec §7.14）。
    Air index: the full Ciddor (1996) equations (dry air with CO₂ and water vapour, BIPM
    compressibility; spec §7.14).

    Args:
        relative_humidity: 相對濕度 h ∈ [0, 1] / relative humidity.
    """
    sigma2 = (1.0 / (wavelength_m / _UM)) ** 2
    n_as_minus_1 = 1e-8 * (_K1 / (_K0 - sigma2) + _K3 / (_K2 - sigma2))
    n_axs_minus_1 = n_as_minus_1 * (1.0 + 0.534e-6 * (co2_ppm - _XC_STD))
    w0, w1, w2, w3 = _W
    n_ws_minus_1 = 1.022e-8 * (w0 + w1 * sigma2 + w2 * sigma2**2 + w3 * sigma2**3)
    m_a = 1e-3 * (28.9635 + 12.011e-6 * (co2_ppm - 400.0))  # 含 CO₂ 的乾空氣莫耳質量 / molar mass
    # 標準乾空氣（15 °C、101325 Pa）與純水氣（20 °C、1333 Pa）的密度 / reference densities
    rho_axs = _P_STD * m_a / (_compressibility(_P_STD, _T_STD, 0.0) * _R_GAS * _T_STD)
    rho_ws = 1333.0 * _M_W / (_compressibility(1333.0, 293.15, 1.0) * _R_GAS * 293.15)
    x_w = _water_fraction(pressure_pa, temperature_k, relative_humidity)
    z = _compressibility(pressure_pa, temperature_k, x_w)
    rho_a = pressure_pa * m_a * (1.0 - x_w) / (z * _R_GAS * temperature_k)
    rho_w = pressure_pa * _M_W * x_w / (z * _R_GAS * temperature_k)
    return 1.0 + (rho_a / rho_axs) * n_axs_minus_1 + (rho_w / rho_ws) * n_ws_minus_1

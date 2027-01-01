"""CP2 物理測試的共用工具 / shared helpers for the CP2 physics tests."""

from __future__ import annotations

from qcsope.hardware import ResolvedParam

SIN_WG = {"core": "Si3N4", "cladding": "SiO2"}
LAM = 925e-9


def params(layer: str = "design", **values: float) -> dict[str, ResolvedParam]:
    """以 ``__`` 代表 ``.`` 建立參數表 / build a parameter map (``__`` stands for ``.``).

    ``params(coupler_a__gap=300e-9)`` → ``{"coupler_a.gap": ResolvedParam(...)}``。
    """
    out: dict[str, ResolvedParam] = {}
    for key, val in values.items():
        path = key.replace("__", ".")
        out[path] = ResolvedParam(path, float(val), None, layer, "test")  # type: ignore[arg-type]
    return out


def merge(*maps: dict[str, ResolvedParam]) -> dict[str, ResolvedParam]:
    """合併參數表（後者優先）/ merge parameter maps (later wins)."""
    out: dict[str, ResolvedParam] = {}
    for m in maps:
        out.update(m)
    return out


# --------------------------------------------------------------------------- component catalogue
# 每個模型一組「無損」與「有損」參數，供么正／收縮測試使用。
# One lossless and one lossy parameter set per model, for the unitarity / contraction tests.
WG_GEOM = {"width": 700e-9, "height": 300e-9}
HEATER = {"length": 200e-6, "thermal_resistance": 1.0e4}


def _mzi_base() -> dict[str, float]:
    return {
        "coupler_a.gap": 300e-9,
        "coupler_a.length": 27.78e-6,
        "coupler_b.gap": 300e-9,
        "coupler_b.length": 27.78e-6,
        "waveguide.width": 700e-9,
        "waveguide.height": 300e-9,
        "arm_length": 500e-6,
        "control.internal_phase.length": 200e-6,
        "control.internal_phase.thermal_resistance": 1.0e4,
        "control.external_phase.length": 200e-6,
        "control.external_phase.thermal_resistance": 1.0e4,
        "internal_phase.power": 5e-3,
        "external_phase.power": 2e-3,
    }


MZI_SETTINGS = {"waveguide.core": "Si3N4", "waveguide.cladding": "SiO2"}
WG_SETTINGS = {"cross_section.core": "Si3N4", "cross_section.cladding": "SiO2"}
DC_SETTINGS = {"waveguide.core": "Si3N4", "waveguide.cladding": "SiO2"}


def catalogue() -> list[tuple[str, str, dict[str, str], dict[str, float], dict[str, float]]]:
    """(type, fidelity, settings, lossless values, lossy values)，涵蓋所有模型與精度層級。
    Covers every model and fidelity level."""
    wg = {"length": 1e-3, "cross_section.width": 700e-9, "cross_section.height": 300e-9}
    dc = {"gap": 300e-9, "length": 27.78e-6, "waveguide.width": 700e-9, "waveguide.height": 300e-9}
    out: list[tuple[str, str, dict[str, str], dict[str, float], dict[str, float]]] = []
    for f in ("L0", "L1", "L2", "L3"):
        out.append(("waveguide", f, WG_SETTINGS, wg, {**wg, "loss": 23.0}))
        out.append(("directional_coupler", f, DC_SETTINGS, dc, {**dc, "excess_loss": 0.2}))
        mzi = _mzi_base()
        out.append(
            ("mzi", f, MZI_SETTINGS, mzi, {**mzi, "waveguide.loss": 23.0, "coupler_a.excess_loss": 0.1})
        )
        # 矩陣取自檔案 / the matrix comes from a file
        out.append(
            ("photonic_subcircuit", f, {}, {"s_parameter_loss_scale": 0.0}, {"s_parameter_loss_scale": 1.0})
        )
    for f in ("L0", "L1", "L2"):
        ps = {**HEATER, "power": 5e-3}
        out.append(("thermo_optic_phase_shifter", f, {}, ps, ps))
        eo = {"v_pi": 2.0, "voltage": 0.7}
        out.append(("eo_phase_modulator", f, {}, eo, {**eo, "insertion_loss": 0.5}))
        sw = {"v_pi": 2.0, "voltage": 0.3, "extinction_ratio": 25.0}
        out.append(("eo_switch", f, {}, sw, {**sw, "insertion_loss": 0.5}))
        fb = {"length": 2.0}
        out.append(("fiber_delay_line", f, {}, fb, {**fb, "loss": 4.6e-4}))
        fc = {"mode_overlap_efficiency": 1.0}
        out.append(("fiber_coupler", f, {}, fc, {"mode_overlap_efficiency": 0.8}))
        fs = {"length": 0.3}
        out.append(("free_space_path", f, {}, fs, fs))
        hw = {"thickness": 45.57e-6, "fast_axis_angle": 0.3, "angle_offset": 0.01}
        out.append(("half_wave_plate", f, {"material": "alpha_quartz"}, hw, hw))
        out.append(("quarter_wave_plate", f, {"material": "alpha_quartz"}, {**hw, "thickness": 22.78e-6}, hw))
    for f in ("L0", "L1"):
        out.append(
            (
                "polarizing_beam_splitter",
                f,
                {},
                {},
                {"extinction_ratio_t": 30.0, "extinction_ratio_r": 25.0, "insertion_loss": 0.3},
            )
        )
        dm = {"n_outputs": 4.0, "route": 2.0}
        out.append(("active_demux", f, {}, dm, {**dm, "stage_loss": 0.2}))
    return out

"""S 參數檔測試的共用工具（spec §23.6 PR-7）/ shared helpers of the S-parameter tests (spec §23.6 PR-7)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.hardware import Device, RealizedDevice, device_from_mapping, load_device
from qcsope.integration import export_s_parameters
from qcsope.physics.base import C_LIGHT, ModeTransfer
from qcsope.physics.environment import NOMINAL_ENVIRONMENT
from qcsope.physics.models import build_component, component_params

LAM = 925e-9


def um(x: float) -> dict[str, Any]:
    return {"value": x, "unit": "um"}


#: 每種元件一組解析模型的設計 / an analytic design of every part
TEMPLATES: dict[str, Any] = {
    "wg": {
        "type": "waveguide",
        "width": um(0.7),
        "height": um(0.3),
        "core": "Si3N4",
        "cladding": "SiO2",
        "loss": {"value": 0.5, "unit": "dB/cm"},
    },
    "dc": {
        "type": "directional_coupler",
        "gap": um(0.3),
        "length": um(27.78),
        "waveguide": {"ref": "wg"},
        "excess_loss": {"value": 0.05, "unit": "dB"},
    },
    "heater": {
        "type": "thermo_optic_phase_shifter",
        "length": um(200),
        "material": "Si3N4",
        "thermal_resistance": {"value": 3.2e3, "unit": "K/W"},
        "time_constant": {"value": 20, "unit": "us"},
    },
}
DESIGNS: dict[str, dict[str, Any]] = {
    "waveguide": {"length": {"value": 2, "unit": "mm"}, "cross_section": {"ref": "wg"}},
    "directional_coupler": {
        "gap": um(0.3),
        "length": um(27.78),
        "waveguide": {"ref": "wg"},
        "excess_loss": {"value": 0.05, "unit": "dB"},
    },
    "mzi": {
        "coupler_a": {"ref": "dc"},
        "coupler_b": {"ref": "dc"},
        "arm_length": um(500),
        "waveguide": {"ref": "wg"},
        "control": {
            "internal_phase": {"actuator": "thermo_optic_phase_shifter", "ref": "heater"},
            "external_phase": {"actuator": "thermo_optic_phase_shifter", "ref": "heater"},
        },
    },
}


def document(*components: dict[str, Any], **templates: Any) -> dict[str, Any]:
    """一個光子裝置的 QHDL 文件 / the QHDL document of a photonic device."""
    return {
        "qhdl_version": "0.2",
        "device": {"id": "s_parameter_test", "architecture": "photonic"},
        "templates": copy.deepcopy({**TEMPLATES, **templates}),
        "components": copy.deepcopy(list(components)),
    }


def part(type_name: str, level: str = "L1", cid: str = "x", **design: Any) -> dict[str, Any]:
    return {
        "id": cid,
        "type": type_name,
        "fidelity": level,
        "design": {**DESIGNS.get(type_name, {}), **design},
    }


def load(doc: dict[str, Any], folder: Path) -> Device:
    return device_from_mapping(doc, base_dir=folder)


def act(rd: RealizedDevice, cid: str = "x", lam: float = LAM, **overrides: float) -> ModeTransfer:
    """元件在此波長的作用；``a__b`` 代表參數 ``a.b`` / the action of a component; ``a__b`` names the parameter
    ``a.b``."""
    given = {cid: {k.replace("__", "."): v for k, v in overrides.items()}}
    out = build_component(rd, cid).derive_dynamics(
        component_params(rd, cid, overrides=given), NOMINAL_ENVIRONMENT, lam
    )
    assert isinstance(out, ModeTransfer)
    return out


def bound(rd: RealizedDevice, doc: dict[str, Any], folder: Path, cid: str = "x", **sweep: Any) -> Device:
    """把元件的模型匯出成檔案，再綁定到同一份文件 / export the model of a component and bind the file to the same
    document."""
    path = export_s_parameters(rd, cid, folder / cid, **{"wavelength_m": LAM, "bandwidth_m": 4e-9, **sweep})
    new = copy.deepcopy(doc)
    for c in new["components"]:
        if c["id"] == cid:
            c["design"]["s_parameters"] = {"file": path.name}
    return load(new, folder)


def sweep(matrix: Any, points: int = 5, half_span_hz: float = 1e12) -> tuple[np.ndarray, np.ndarray]:
    """以 :data:`LAM` 為中心、與頻率無關的掃描：（頻率, 矩陣）/ a sweep around :data:`LAM` that does not depend on
    the frequency: (frequencies, matrices)."""
    f = C_LIGHT / LAM + half_span_hz * np.linspace(-1.0, 1.0, points)
    return f, np.repeat(np.asarray(matrix, dtype=complex)[None], points, axis=0)


def nodes(dev: Device, cid: str = "x") -> np.ndarray:
    """檔案取樣的波長（m）/ the sampled wavelengths of the file (m)."""
    fv = dev.components[cid].layer("design")["s_parameters"]
    assert fv.table is not None
    return np.asarray(C_LIGHT / fv.table.frequency_hz)


def p1_from_files(folder: Path, level: str = "L1") -> tuple[Device, Device]:
    """P1 沒有製程偏差、晶片在參考溫度 293.15 K 的解析模型，以及波導與 MZI 都由匯出檔描述的同一台裝置；``rail1`` 是
    ``photonic_subcircuit`` / P1 without fabrication spread and with the chip at the reference temperature of
    293.15 K: the analytic models, and the same device whose waveguides and MZI are described by exported files,
    ``rail1`` being a ``photonic_subcircuit``."""
    source = Path(__file__).resolve().parents[1] / "devices" / "photonic" / "p1_single_qubit.qhdl.yaml"
    doc = copy.deepcopy(dict(load_device(source, bind="none").raw))
    optics = [c for c in doc["components"] if c["type"] in ("waveguide", "mzi")]
    for c in optics:
        c["fidelity"] = level
        c.pop("fabrication", None)
    doc.pop("overlays", None)
    doc["environment"]["chip_temperature"]["value"] = 293.15
    analytic = load(doc, folder)
    rd = analytic.realize(seed=0)
    for c in optics:
        path = export_s_parameters(rd, c["id"], folder / c["id"], bandwidth_m=4e-9)
        c["design"]["s_parameters"] = {"file": path.name}
        if c["id"] == "rail1":
            c["type"], c["design"] = "photonic_subcircuit", {"s_parameters": {"file": path.name}}
    return analytic, load(doc, folder)


def write_snp(
    path: Path, frequency_hz: np.ndarray, s: np.ndarray, *, unit: str = "HZ", form: str = "RI", head: str = ""
) -> Path:
    """不經 scikit-rf 寫 Touchstone 1.0 檔：2 埠依 S11 S21 S12 S22，更多埠逐列，每行最多 4 組 / write a Touchstone
    1.0 file without scikit-rf: two ports in the order S11 S21 S12 S22, more ports row by row, at most four
    pairs per line."""
    scale = {"HZ": 1.0, "GHZ": 1e9, "THZ": 1e12}[unit]
    n = s.shape[1]

    def pair(z: complex) -> str:
        if form == "RI":
            return f"{z.real!r} {z.imag!r}"
        size = abs(z) if form == "MA" else 20.0 * np.log10(max(abs(z), 1e-300))
        return f"{float(size)!r} {float(np.degrees(np.angle(z)))!r}"

    lines = [*(f"! {x}" for x in head.splitlines()), f"# {unit} S {form} R 50"]
    for f, m in zip(frequency_hz, s, strict=True):
        m = np.asarray(m, dtype=complex)
        rows = [m.T.ravel()] if n <= 2 else list(m)
        text = [" ".join(pair(complex(z)) for z in r[i : i + 4]) for r in rows for i in range(0, len(r), 4)]
        lines.append(f"{float(f / scale)!r} {text[0]}")
        lines += text[1:]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path

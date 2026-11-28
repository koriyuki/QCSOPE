"""元件型別 → 物理模型的明確註冊表，以及由 ``RealizedDevice`` 建立模型（spec §6.4、§23.5）。

Explicit registry from component type to physics model, and model construction from a
``RealizedDevice`` (spec §6.4, §23.5).

註冊表是明確的字典（不使用 entry point 或動態匯入），以利 Mojo 移植。
The registry is an explicit dict (no entry points or dynamic imports) for Mojo portability.

參數鍵 / parameter keys::

    "length"                         元件自身參數 / the component's own parameter
    "coupler_a.gap"                  經 ref 的 template 參數 / template parameter via a ref
    "coupler_a.waveguide.width"      兩層 template / two template levels
    "control.internal_phase.length"  經 control ref 的致動器 template / actuator template
    "internal_phase.power"           runtime 或 calibration 參數 / runtime or calibration parameter
"""

from __future__ import annotations

from collections.abc import Mapping

from qcsope.errors import PhysicsError, QHDLError
from qcsope.hardware import RealizedDevice, ResolvedParam, RuntimeState
from qcsope.hardware.model import FieldValue, TemplateDecl
from qcsope.physics.base import PhysicalComponent
from qcsope.physics.components.demux import ActiveDemux
from qcsope.physics.components.eo import EOPhaseModulator, EOSwitch
from qcsope.physics.components.fiber import FiberCoupler, FiberDelayLine
from qcsope.physics.components.free_space import FreeSpacePath
from qcsope.physics.components.mzi import MZI
from qcsope.physics.components.pbs import PolarizingBeamSplitter
from qcsope.physics.components.phase_shifter import ThermoOpticPhaseShifter
from qcsope.physics.components.waveplate import HalfWavePlate, QuarterWavePlate
from qcsope.physics.detectors import SNSPD, SPAD
from qcsope.physics.em.coupler import DirectionalCoupler
from qcsope.physics.em.waveguide import Waveguide
from qcsope.physics.sources import QuantumDotSource, SPDCSource

__all__ = ["MODEL_REGISTRY", "build_component", "component_params", "component_settings"]

MODEL_REGISTRY: dict[str, type[PhysicalComponent]] = {
    "waveguide": Waveguide,
    "directional_coupler": DirectionalCoupler,
    "thermo_optic_phase_shifter": ThermoOpticPhaseShifter,
    "mzi": MZI,
    "eo_phase_modulator": EOPhaseModulator,
    "eo_switch": EOSwitch,
    "fiber_delay_line": FiberDelayLine,
    "fiber_coupler": FiberCoupler,
    "free_space_path": FreeSpacePath,
    "half_wave_plate": HalfWavePlate,
    "quarter_wave_plate": QuarterWavePlate,
    "polarizing_beam_splitter": PolarizingBeamSplitter,
    "active_demux": ActiveDemux,
    "qd_single_photon_source": QuantumDotSource,
    "spdc_source": SPDCSource,
    "snspd": SNSPD,
    "spad": SPAD,
}


def _template_target(fv: FieldValue) -> str | None:
    if fv.kind == "ref":
        return fv.text
    if fv.kind == "control":
        return fv.meta.get("ref")
    return None


def _walk_templates(
    rd: RealizedDevice, values: Mapping[str, FieldValue], prefix: str, depth: int
) -> list[tuple[str, FieldValue, TemplateDecl]]:
    """列出 (路徑前綴, 欄位, template)，最多兩層 / list template hops, up to two levels."""
    out: list[tuple[str, FieldValue, TemplateDecl]] = []
    if depth > 2:
        return out
    for name, fv in values.items():
        target = _template_target(fv)
        tmpl = rd.device.templates.get(target) if target is not None else None
        if tmpl is None:
            continue
        head = f"{prefix}{name}."
        out.append((head, fv, tmpl))
        out.extend(_walk_templates(rd, tmpl.values, head, depth + 1))
    return out


def component_settings(rd: RealizedDevice, component_id: str) -> dict[str, str]:
    """非數值設定（enum、string、bool）含 template / non-numeric settings including templates."""
    comp = rd.device.components[component_id]
    out: dict[str, str] = {}
    design = comp.layer("design")
    for fv in design.values():
        if fv.kind in ("enum", "string") and fv.text is not None:
            out[fv.param] = fv.text
        elif fv.kind == "bool" and fv.flag is not None:  # 布林值存成 "true"/"false" / booleans as text
            out[fv.param] = "true" if fv.flag else "false"
    for head, _, tmpl in _walk_templates(rd, design, "", 1):
        for tv in tmpl.values.values():
            if tv.kind in ("enum", "string") and tv.text is not None:
                out[f"{head}{tv.param}"] = tv.text
    return out


def component_params(
    rd: RealizedDevice, component_id: str, runtime: RuntimeState | None = None
) -> dict[str, ResolvedParam]:
    """元件的全部有效數值參數（spec §6.3 優先序）/ all effective numeric parameters of a component."""
    comp = rd.device.components[component_id]
    out: dict[str, ResolvedParam] = dict(rd.params(component_id))
    rt = runtime if runtime is not None else rd.device.runtime_state()
    prefix = f"{component_id}."
    for path in rt.snapshot():
        if path.startswith(prefix):
            out[path[len(prefix) :]] = rd.resolve(path, rt)
    for name in list(out):  # runtime 可覆蓋任何參數 / runtime may override any parameter
        if rt.has(f"{prefix}{name}"):
            out[name] = rd.resolve(f"{prefix}{name}", rt)
    for head, _, tmpl in _walk_templates(rd, comp.layer("design"), "", 1):
        for tv in tmpl.values.values():
            if tv.value_si is None:
                continue
            key = f"{head}{tv.param}"
            try:
                out[key] = rd.resolve(f"{prefix}{key}", runtime)
            except QHDLError:
                out[key] = ResolvedParam(
                    f"{prefix}{key}", tv.value_si, tv.uncertainty_si, "design", tv.source_ref
                )
    return out


def build_component(rd: RealizedDevice, component_id: str) -> PhysicalComponent:
    """依型別與精度層級建立物理模型 / build the physics model for a component.

    Raises:
        PhysicsError: PHYS-E002，此型別尚無物理模型 / no physics model for the type yet.
    """
    comp = rd.device.components[component_id]
    cls = MODEL_REGISTRY.get(comp.type)
    if cls is None:
        raise PhysicsError(
            "PHYS-E002",
            f"型別 '{comp.type}' 尚無物理模型（尚未建模）",
            f"type '{comp.type}' has no physics model yet (not modelled yet)",
        )
    return cls(component_id, comp.fidelity, component_settings(rd, component_id))

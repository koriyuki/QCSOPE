"""元件型別 → 物理模型的明確註冊表，以及由 ``RealizedDevice`` 建立模型（spec §6.4、§23.5）。

Explicit registry from component type to physics model, and model construction from a
``RealizedDevice`` (spec §6.4, §23.5).

註冊表是明確的字典，以利 Mojo 移植；plugin（spec §5.5）只在邊界由 :func:`load_model_plugins` 填入。
The registry is an explicit dict for Mojo portability; plug-ins (spec §5.5) fill it only at the
boundary, through :func:`load_model_plugins`.

參數鍵 / parameter keys::

    "length"                         元件自身參數 / the component's own parameter
    "coupler_a.gap"                  經 ref 的 template 參數 / template parameter via a ref
    "coupler_a.waveguide.width"      兩層 template / two template levels
    "control.internal_phase.length"  經 control ref 的致動器 template / actuator template
    "internal_phase.power"           runtime 或 calibration 參數 / runtime or calibration parameter
"""

from __future__ import annotations

import difflib
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import astuple, is_dataclass
from typing import Any

import numpy as np

from qcsope.errors import PhysicsError, QHDLError, choices
from qcsope.hardware import RealizedDevice, ResolvedParam, RuntimeState
from qcsope.hardware.device import overridden
from qcsope.hardware.model import FieldValue, TemplateDecl
from qcsope.hardware.registry import LAYERS, ComponentSpec, Layer, get_spec, load_plugins
from qcsope.hardware.registry.plugins import ComponentPlugin, add_unique, plugin_objects
from qcsope.hardware.s_parameters import LOSS_SCALE, bound_tables
from qcsope.physics.base import PhysicalComponent, SourceEmission
from qcsope.physics.components.demux import ActiveDemux
from qcsope.physics.components.eo import EOPhaseModulator, EOSwitch
from qcsope.physics.components.fiber import FiberCoupler, FiberDelayLine
from qcsope.physics.components.file_parts import FileWaveguide, PhotonicSubcircuit, file_model
from qcsope.physics.components.free_space import FreeSpacePath
from qcsope.physics.components.mzi import MZI
from qcsope.physics.components.pbs import PolarizingBeamSplitter
from qcsope.physics.components.phase_shifter import ThermoOpticPhaseShifter
from qcsope.physics.components.waveplate import HalfWavePlate, QuarterWavePlate
from qcsope.physics.detectors import SNSPD, SPAD
from qcsope.physics.electronics import FPGAController, RealtimeDecoder, TimeTagger
from qcsope.physics.em.coupler import DirectionalCoupler
from qcsope.physics.em.waveguide import Waveguide
from qcsope.physics.environment import NOMINAL_ENVIRONMENT, EnvironmentSample
from qcsope.physics.sources import QuantumDotSource, SPDCSource
from qcsope.physics.sources.laser import PulsedLaser
from qcsope.physics.stages import CryostatStage, RotationStage

__all__ = [
    "DEFAULT_WAVELENGTH_M",
    "MODEL_REGISTRY",
    "PHYSICS_MODELS",
    "build_component",
    "component_params",
    "component_settings",
    "excluded_effects",
    "inert_overrides",
    "load_model_plugins",
    "model_validity_warnings",
    "physics_model",
    "present_value",
    "source_wavelength",
    "validity_manifest_fields",
]

MODEL_REGISTRY: dict[str, type[PhysicalComponent]] = {
    "waveguide": Waveguide,
    "directional_coupler": DirectionalCoupler,
    "thermo_optic_phase_shifter": ThermoOpticPhaseShifter,
    "mzi": MZI,
    "photonic_subcircuit": PhotonicSubcircuit,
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
    "pulsed_laser": PulsedLaser,
    "cryostat_stage": CryostatStage,
    "rotation_stage": RotationStage,
    "snspd": SNSPD,
    "spad": SPAD,
    "time_tagger": TimeTagger,
    "fpga_controller": FPGAController,
    "realtime_decoder": RealtimeDecoder,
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
    # runtime 層的非數值設定（如 excitation.scheme）也是模型設定 / runtime non-numeric values
    # (e.g. excitation.scheme) are model settings too
    layers: tuple[Layer, ...] = ("design", "runtime")
    for layer in layers:
        for fv in comp.layer(layer).values():
            if fv.kind in ("enum", "string") and fv.text is not None:
                out[fv.param] = fv.text
            elif fv.kind == "bool" and fv.flag is not None:  # 布林值存成 "true"/"false" / booleans as text
                out[fv.param] = "true" if fv.flag else "false"
    for head, _, tmpl in _walk_templates(rd, design, "", 1):
        for tv in tmpl.values.values():
            if tv.kind in ("enum", "string") and tv.text is not None:
                out[f"{head}{tv.param}"] = tv.text
    return out


#: 參數名 → 物理範圍（SI，含端點；未宣告為 None）/ parameter → physical range (SI, inclusive; None if undeclared)
_Ranges = dict[str, tuple[float, float] | None]


def _numeric_params(spec: ComponentSpec, depth: int = 0) -> _Ranges:
    """型別的數值參數與物理範圍，含 template 欄位（``coupler_a.waveguide.loss``，最多兩層）/ a type's numeric
    parameters and their physical ranges, template fields included (two levels at most)."""
    out: _Ranges = {}
    for layer in LAYERS:
        for name, f in spec.layer_fields(layer).items():
            if f.kind == "ref":
                sub = get_spec(f.ref_type) if f.ref_type and depth < 2 else None
                if sub is not None:
                    out.update({f"{name}.{p}": r for p, r in _numeric_params(sub, depth + 1).items()})
            elif f.kind not in ("string", "enum", "bool", "component_ref", "timestamp"):
                key = f.param or name
                # 偏差欄位的範圍不是參數本身的範圍 / a deviation field's range is not the parameter's
                known = None if f.mode == "deviation" else f.physical
                out[key] = out.get(key) or known
    return out


def _device_params(rd: RealizedDevice, component_id: str) -> _Ranges:
    """元件可覆寫的參數與物理範圍：型別的欄位、裝置實際帶有的參數（plugin、runtime）、它所參照 template
    （致動器）的欄位 / the parameters of a component that can be overridden: the type's fields, those the
    device itself carries (plug-ins, runtime) and the fields of the templates (actuators) it refers to."""
    comp = rd.device.components[component_id]
    spec = get_spec(comp.type)
    out: _Ranges = dict.fromkeys(component_params(rd, component_id))
    for head, _fv, tmpl in _walk_templates(rd, comp.layer("design"), "", 1):
        if (sub := get_spec(tmpl.type)) is not None:
            out.update({f"{head}{p}": r for p, r in _numeric_params(sub).items()})
    out.update(_numeric_params(spec) if spec is not None else {})
    return out


def physical_range(rd: RealizedDevice, component_id: str, name: str) -> tuple[float, float] | None:
    """參數的物理範圍（SI，含端點）；沒有宣告時為 None / a parameter's physical range, None if undeclared."""
    return _device_params(rd, component_id).get(name)


def override_error(rd: RealizedDevice, component_id: str, names: Iterable[str]) -> str | None:
    """``component_id`` 不在裝置上、或 ``names`` 含它沒有的參數時的說明（含相近名稱）；都正確為 None。
    Why an override of ``names`` cannot act on ``component_id`` (with close matches), None when it can."""
    comp = rd.device.components.get(component_id)
    if comp is None:
        near = difflib.get_close_matches(component_id, rd.device.components, 3)
        return f"{component_id} (no such component{_near(near)})"
    known = _device_params(rd, component_id)
    bad = [n for n in names if n not in known]
    if not bad:
        return None
    return ", ".join(
        f"{component_id}.{n} ({comp.type} has no such parameter{_near(difflib.get_close_matches(n, known, 3))})"
        for n in bad
    )


def override_value_error(rd: RealizedDevice, component_id: str, params: Mapping[str, float]) -> str | None:
    """覆寫值不是有限的物理值時的說明（宣告的範圍含端點，例如 T1 = ∞）；都正確為 None。
    Why an override value is not physical (declared ranges include their end points, e.g. T1 = ∞), None
    when every value is."""
    known = _device_params(rd, component_id)
    bad = []
    for name, value in params.items():
        limits = known.get(name)
        v = float(value)
        if limits is not None and not limits[0] <= v <= limits[1]:
            low = (
                "> 0" if 0.0 < limits[0] < 1e-200 else f"≥ {limits[0]:g}"
            )  # 1e-300：嚴格大於 0 / strictly > 0
            high = "" if math.isinf(limits[1]) else f", ≤ {limits[1]:g}"
            bad.append(f"{component_id}.{name} = {v:g} (must be {low}{high})")
        elif limits is None and not math.isfinite(v):
            bad.append(f"{component_id}.{name} = {v:g} (must be finite)")
    return ", ".join(bad) or None


def inert_overrides(
    rd: RealizedDevice,
    overrides: Mapping[str, Mapping[str, float]],
    env: EnvironmentSample,
    wavelength_m: float,
    fidelity: Mapping[str, str] | None = None,
) -> tuple[str, ...]:
    """沒有作用的覆寫，每個（型別, 參數）一行警告：L0 的理想元件不讀損耗與雜訊參數，S 參數檔取代幾何參數；覆寫後
    元件作用完全不變。
    Overrides without effect, one warning line per (type, parameter): ideal parts at L0 do not read loss and
    noise parameters, and an S-parameter file replaces the geometry; the component action stays exactly the same.

    Args:
        fidelity: 單次執行的精度層級（元件 id → 層級）/ per-run fidelity levels (component id → level).
    """
    found: dict[tuple[str, str, bool], list[str]] = {}
    # 沒有覆寫、但精度層級與執行時相同的實體 / the instance without overrides, at the levels of the run
    rd = rd.before_overrides.with_run_overrides(None, {**rd.run_fidelity, **(fidelity or {})})
    for cid, given in overrides.items():
        comp = rd.device.components.get(cid)
        if comp is None:
            continue
        ideal = comp.fidelity == "L0"
        filed = bool(bound_tables(comp, rd.device.templates))
        # 沒有檔案時，檔案的損耗倍率也沒有作用 / without a file, the scale of its loss has no effect either
        names = [n for n in given if ideal or filed or n.rpartition(".")[2] == LOSS_SCALE]
        if not names:
            continue
        params = component_params(rd, cid)
        try:
            model = build_component(rd, cid)
            base = model.derive_dynamics(params, env, wavelength_m)
            for name in names:
                value = given[name]
                if name in params and params[name].value_si == float(value):
                    continue
                moved = model.derive_dynamics(
                    component_params(rd, cid, overrides={cid: {name: value}}), env, wavelength_m
                )
                if type(base) is type(moved) and _identical(_plain(base), _plain(moved)):
                    found.setdefault((comp.type, name, ideal), []).append(cid)
        except PhysicsError:
            continue  # 沒有光學模型的元件（例如電子元件）由使用它的程式讀參數 / parts without an optical model
    return tuple(
        f"[override] {t}.{name}: "
        + (
            "L0 的元件忽略這個覆寫 / parts at L0 ignore this override: "
            if ideal
            else "這個覆寫不改變元件（參數由 S 參數檔取代，或沒有檔案）/ this override changes nothing (an S-parameter "
            "file replaces the parameter, or there is none): "
        )
        + ", ".join(ids[:3])
        + (f" (+{len(ids) - 3})" if len(ids) > 3 else "")
        for (t, name, ideal), ids in sorted(found.items())
    )


def _plain(action: Any) -> Any:
    """元件作用的內容，展開成 tuple / the content of a component action as nested tuples."""
    return astuple(action) if is_dataclass(action) and not isinstance(action, type) else action


def _identical(a: Any, b: Any) -> bool:
    """兩份內容的數值是否完全相同 / whether two contents hold exactly the same numbers."""
    if type(a) is not type(b):
        return False
    if isinstance(a, np.ndarray):
        return bool(np.array_equal(a, b))
    if isinstance(a, Mapping):
        return a.keys() == b.keys() and all(_identical(a[k], b[k]) for k in a)
    if isinstance(a, tuple | list):
        return len(a) == len(b) and all(_identical(x, y) for x, y in zip(a, b, strict=True))
    return bool(a == b)


def _near(names: Sequence[str]) -> str:
    return f"; close: {', '.join(names)}" if names else ""


def component_params(
    rd: RealizedDevice,
    component_id: str,
    runtime: RuntimeState | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> dict[str, ResolvedParam]:
    """元件的全部有效數值參數（spec §6.3 優先序）/ all effective numeric parameters of a component.

    ``overrides``（元件 id → 參數 → SI 值）是單次執行的覆寫（noise budget 的理想化；spec §5.5、§17）：
    被覆寫的參數取覆寫值（``source_ref="override"``），不寫回裝置；``rd`` 自己帶的覆寫
    （:meth:`RealizedDevice.with_run_overrides`）同樣作用 / per-run overrides (component id →
    parameter → SI value): an overridden parameter takes the override value, never written back.

    L0 是理想元件規格（spec §4.4）：抽樣的製程偏差屬於較高層級，所以 L0 元件的參數取設計（已知）值 / L0 is
    the ideal spec (spec §4.4): sampled fabrication deviations belong to the higher levels, so an L0
    component takes the design (known) value.
    """
    out = _component_params(
        rd.before_overrides, component_id, runtime, rd.device.components[component_id].fidelity
    )
    given = {**rd.run_overrides.get(component_id, {}), **((overrides or {}).get(component_id) or {})}
    for name, value in given.items():
        out[name] = overridden(f"{component_id}.{name}", float(value), out.get(name))
    return out


def present_value(rd: RealizedDevice, component_id: str, param: str) -> float | None:
    """參數目前的值（SI），沒有值時為 None。由 S 參數檔描述的波導，``loss`` 是檔案在工作波長的總衰減，除非有校正值。
    The present value of a parameter (SI), None without one. For a waveguide described by an S-parameter file,
    ``loss`` is the total attenuation of the file at the working wavelength unless it is calibrated."""
    if param == "loss":
        model = build_component(rd, component_id)
        if isinstance(model, FileWaveguide):
            return model.attenuation(component_params(rd, component_id), source_wavelength(rd))
    try:
        return float(rd.resolve(f"{component_id}.{param}").value_si)
    except QHDLError:
        return None


#: 沒有光源的裝置的工作波長 / working wavelength of a device without a source
DEFAULT_WAVELENGTH_M = 925e-9
_SOURCE_TYPES = ("qd_single_photon_source", "spdc_source")


def source_wavelength(
    rd: RealizedDevice,
    source: str | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> float:
    """光源的中心波長，即光路的工作波長 / a source's centre wavelength, at which the optics work.

    ``source`` 為 None 或不在裝置中時取第一個光源（依 id 排序）；沒有光源時為 :data:`DEFAULT_WAVELENGTH_M` /
    with ``source`` None or not on the device, the first source by id; without any source,
    :data:`DEFAULT_WAVELENGTH_M`.
    """
    comps = rd.device.components
    if source is None or source not in comps:
        source = min((cid for cid, c in comps.items() if c.type in _SOURCE_TYPES), default=None)
    if source is None:
        return DEFAULT_WAVELENGTH_M
    params = component_params(rd, source, overrides=overrides)
    act = build_component(rd, source).derive_dynamics(params, NOMINAL_ENVIRONMENT, DEFAULT_WAVELENGTH_M)
    assert isinstance(act, SourceEmission)
    return float(act.wavelength_m)


def _component_params(
    rd: RealizedDevice, component_id: str, runtime: RuntimeState | None, level: str
) -> dict[str, ResolvedParam]:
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
    for head in bound_tables(comp, rd.device.templates):
        name = f"{head}{LOSS_SCALE}"  # 沒寫就是 1 / 1 unless given
        out.setdefault(name, ResolvedParam(f"{prefix}{name}", 1.0, None, "design", "default"))
    if level == "L0":
        sampled = [name for name, rp in out.items() if rp.source_layer == "fabrication_sampled"]
        known = rd.known().params(component_id) if sampled else {}
        for name in sampled:
            if name in known:
                out[name] = known[name]
            else:  # 只有偏差、沒有名義值的參數：L0 沒有偏差 / a pure deviation: none at L0
                del out[name]
    return out


#: ``qcsope.physics_models`` 的 Hamiltonian / Lindblad 模型（plugin 填入）/ plug-in physics models
PHYSICS_MODELS: dict[str, Callable[..., Any]] = {}
_PLUGINS_LOADED = False


def load_model_plugins() -> None:
    """把 plugin 的元件模型與物理模型填入明確字典（只做一次；spec §23.5 規則 3）。
    Fill the explicit dictionaries with the plug-ins' component and physics models (once)."""
    global _PLUGINS_LOADED
    if _PLUGINS_LOADED:
        return
    load_plugins()  # 規格先登錄 / specs first
    for obj in plugin_objects("qcsope.components").values():
        plugin = obj() if callable(obj) else obj
        if isinstance(plugin, ComponentPlugin):
            for name, cls in plugin.models.items():
                if not (isinstance(cls, type) and issubclass(cls, PhysicalComponent)):
                    raise TypeError(
                        f"plug-in model {name!r} is not a PhysicalComponent subclass / 不是 PhysicalComponent"
                    )
                add_unique(MODEL_REGISTRY, name, cls, "component model")
    for name, fn in plugin_objects("qcsope.physics_models").items():
        PHYSICS_MODELS.setdefault(name, fn)
    _PLUGINS_LOADED = True


def physics_model(name: str) -> Callable[..., Any]:
    """依名稱取得 plugin 的物理模型 / a plug-in physics model by name.

    Raises:
        PhysicsError: PHYS-E002，未知模型 / unknown model.
    """
    load_model_plugins()
    if name not in PHYSICS_MODELS:
        raise PhysicsError(
            "PHYS-E002",
            f"未知的物理模型 '{name}'",
            f"unknown physics model '{name}'",
            f"安裝在 qcsope.physics_models 註冊它的 plugin；目前有：{choices(PHYSICS_MODELS, name)}",
            "install the plug-in that registers it in qcsope.physics_models; now present: "
            f"{choices(PHYSICS_MODELS, name)}",
        )
    return PHYSICS_MODELS[name]


def build_component(rd: RealizedDevice, component_id: str) -> PhysicalComponent:
    """依型別與精度層級建立物理模型 / build the physics model for a component.

    Raises:
        PhysicsError: PHYS-E002，此型別尚無物理模型 / no physics model for the type yet.
    """
    comp = rd.device.components[component_id]
    cls = MODEL_REGISTRY.get(comp.type)
    if cls is None:
        load_model_plugins()
        cls = MODEL_REGISTRY.get(comp.type)
    if cls is None:
        raise PhysicsError(
            "PHYS-E002",
            f"型別 '{comp.type}' 尚無物理模型（尚未建模）",
            f"type '{comp.type}' has no physics model yet (not modelled yet)",
            f"把 {component_id} 改成有物理模型的型別，或安裝在 qcsope.components 註冊 '{comp.type}' 的 "
            "plugin",
            f"change {component_id} to a type that has a physics model, or install a plug-in that "
            f"registers '{comp.type}' in qcsope.components",
        )
    settings = component_settings(rd, component_id)
    model: PhysicalComponent = (  # 有 S 參數檔時由檔案描述 / described by its S-parameter file when it has one
        file_model(comp, rd.device.templates, settings) or cls(component_id, comp.fidelity, settings)
    )
    templates = {head: tmpl.type for head, _, tmpl in _walk_templates(rd, comp.layer("design"), "", 1)}
    model.bind(lambda: component_params(rd, component_id), templates)
    model.carried = cls.find_carried(rd.device.components, component_id)
    need = model.required_by_level.get(comp.fidelity, ())
    if need:
        have = component_params(rd, component_id)
        missing = [p for p in need if p not in have]
        if missing:
            raise PhysicsError(
                "PHYS-E001",
                f"{comp.type} '{component_id}' 的 {comp.fidelity} 模型需要參數 {', '.join(missing)}",
                f"the {comp.fidelity} {comp.type} model of '{component_id}' needs {', '.join(missing)}",
                "在 QHDL 的 design / calibration 中提供，或改用較低精度層級",
                "provide them in the QHDL design / calibration, or use a lower fidelity level",
            )
    return model


def model_validity_warnings(
    rd: RealizedDevice, wavelength_m: float | None, runtime: RuntimeState | None = None
) -> list[dict[str, str]]:
    """執行期的模型適用範圍檢查（spec §7.17 規則 2）：每個元件在其精度層級、以實際參數（含 runtime 與
    實驗注入）、名義環境與工作波長檢查 ``ValidityDomain``；超出時回傳 QHDL-W004 供 manifest 記錄。
    Run-time validity check (spec §7.17 rule 2): every component at its fidelity level, with its
    effective parameters (runtime and injections included), the nominal environment and the working
    wavelength; out-of-domain values give QHDL-W004 entries for the manifest."""
    from qcsope.physics.env_model import EnvironmentModel

    env = EnvironmentModel.from_device(rd).nominal()
    out: list[dict[str, str]] = []
    load_model_plugins()
    for cid in sorted(rd.device.components):
        if rd.device.components[cid].type not in MODEL_REGISTRY:
            continue  # 沒有物理模型（例如低溫平台只提供 ε）就沒有適用範圍 / no model, no validity domain
        model = build_component(rd, cid)
        for d in model.validity_warnings(component_params(rd, cid, runtime), env, wavelength_m):
            out.append(
                {"code": d.code, "component": cid, "message_zh": d.message_zh, "message_en": d.message_en}
            )
    return out


def validity_manifest_fields(
    rd: RealizedDevice, wavelength_m: float | None, runtime: RuntimeState | None = None
) -> dict[str, Any]:
    """manifest 的模型適用範圍欄位（spec §7.17 規則 2）：QHDL 解析期加上執行期的 QHDL-W004。
    每條執行路徑（虛擬、實驗室、T3、QEC、跨架構 plugin）都用它，所以 manifest 一定記錄。
    Manifest validity fields (spec §7.17 rule 2): parse-time plus run-time QHDL-W004. Every run path
    (virtual, lab, T3, QEC, cross-architecture plug-ins) uses it, so manifests always record them.

    Args:
        wavelength_m: 工作波長；非光學架構為 None / working wavelength; None for non-optical
            architectures.
        runtime: 執行期狀態（PIR 的控制值）/ run-time state (the PIR's control values).
    """
    runtime_warnings = model_validity_warnings(rd, wavelength_m, runtime)
    static = [d.code for d in rd.diagnostics if d.code == "QHDL-W004"]
    return {
        "model_validity_warnings": static + [w["code"] for w in runtime_warnings],
        "model_validity": runtime_warnings,
    }


def excluded_effects(
    rd: RealizedDevice, component_ids: Iterable[str], included: Iterable[str] = ()
) -> tuple[str, ...]:
    """一組元件在其精度層級「沒有」納入的物理效應（spec §9.5 trace 的 ``effects_excluded``），扣掉任何
    元件已納入的 ``included``。沒有物理模型的元件不貢獻。
    Effects the components do NOT model at their fidelity levels (``effects_excluded`` of a §9.5
    trace), minus anything in ``included``; components without a physics model contribute nothing."""
    have = set(included)
    out: list[str] = []
    for cid in component_ids:
        if cid not in rd.device.components or rd.device.components[cid].type not in MODEL_REGISTRY:
            continue
        out.extend(e for e in build_component(rd, cid).effects_excluded() if e not in have and e not in out)
    return tuple(out)

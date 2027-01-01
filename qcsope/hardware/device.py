"""``Device``、``RealizedDevice`` 與五層狀態解析（spec §6.3、§6.6、§4.5）。

``Device``, ``RealizedDevice`` and five-layer state resolution (spec §6.3, §6.6, §4.5).

有效值優先序 / effective-value precedence (spec §6.3)::

    runtime ≻ calibration ≻ instance (measured, or sampled by realize(seed)) ≻ design.nominal

Digital-twin 等級（spec §4.5）/ digital-twin level:

* ``V1``：只有 design（行內 fabrication 視為設計時的公差假設）/ design only (inline fabrication
  blocks are design-time tolerance assumptions).
* ``V2``：有零件綁定到真實資料表或 PDK 數值（spec §12.6；替代資料 ``stand_in`` 不算），或另有
  fabrication overlay 檔（製程或 PDK 資料），或描述具體實體的 instance / calibration overlay 檔（檔案沒有實測證明，不能聲稱 V3）/ parts bound to real datasheets or PDK data (spec §12.6;
  ``stand_in`` placeholder data does not count), plus fabrication overlay files, or instance /
  calibration overlay files describing a concrete part (files carry no attestation of measurement).
* ``V3``：真實硬體上量得的 calibration（``Overlay.origin == "hardware"``，或 ``TwinBuilder`` 由硬體量測
  資料寫出、附 ``attestation`` 的 overlay 檔）/ calibrations measured on real hardware (or overlay files
  written by ``TwinBuilder`` from hardware measurements, carrying an ``attestation``).
* ``V3-mock``：MockLab 的假裝 V3（``as_mock()`` 或 MockLab 上的校正）/ MockLab's pretend V3.
"""

from __future__ import annotations

import contextlib
import copy
import datetime as _dt
import hashlib
import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from scipy.special import ndtr, ndtri

from qcsope.errors import QHDLError, choices
from qcsope.hardware.binding import (
    DATA_PACK_KEY,
    bind_document,
    data_pack_summary,
    drawing_hash,
    has_real_data,
    unshare,
)
from qcsope.hardware.canonical import sha256_of
from qcsope.hardware.diagnostics import Diagnostic, DiagnosticList, QHDLValidationError
from qcsope.hardware.environment import environment_assumptions
from qcsope.hardware.fieldparse import parse_layer
from qcsope.hardware.model import (
    ComponentDecl,
    Connection,
    Distribution,
    FieldValue,
    OpticalGraph,
    TemplateDecl,
)
from qcsope.hardware.overlays import Overlay
from qcsope.hardware.qhdl_parser import (
    ParsedDocument,
    check_calibration_staleness,
    load_document,
    merge_overlay_entries,
    parse_document,
    schema_diagnostics,
    warn_replaced_values,
)
from qcsope.hardware.registry.fields import ParameterUncertainty
from qcsope.hardware.s_parameters import embed_s_parameters
from qcsope.hardware.thermal import CrosstalkLink, parse_crosstalk
from qcsope.rng import check_seed, make_generator

__all__ = [
    "DEFAULT_PRESET",
    "ENVIRONMENT_INJECTION_KEYS",
    "Device",
    "RealizedDevice",
    "ResolvedParam",
    "RuntimeState",
    "SourceLayer",
    "TwinLevel",
    "device_from_mapping",
    "load_device",
    "validate_qhdl",
]

#: 沒有指定 preset 時，後端與每個 ``qcsope`` 命令共用的預設 / the preset that the backends and every ``qcsope``
#: command use when none is given
DEFAULT_PRESET = "literature_2026"
SourceLayer = Literal[
    "design", "fabrication_sampled", "instance_measured", "calibration", "experiment", "runtime"
]
#: 帶不確定度、由 model_uncertainty 抽樣的來源層 / layers whose uncertainties model_uncertainty samples
_UNCERTAIN_LAYERS = frozenset({"design", "instance_measured", "calibration"})
#: 參數抽樣的 RNG 子流（與製程抽樣分開）/ RNG sub-stream of parameter samples (apart from fabrication)
_PARAM_SAMPLE_STREAM = 17
#: 實驗注入可設定的環境鍵（spec §18）/ environment keys an experiment may inject.
ENVIRONMENT_INJECTION_KEYS = (
    "chip_temperature",
    "air_temperature",
    "cryo_temperature",
    "vibration_amplitude",
)
TwinLevel = Literal["V1", "V2", "V3-mock", "V3"]
#: 零件綁定的解析範圍：``pack`` 明確綁定 + 作用中的資料包；``explicit`` 只有文件內的綁定；``none`` 不解析
#: what to resolve: explicit bindings plus the active data pack, only the document's own bindings, or none
BindMode = Literal["pack", "explicit", "none"]
#: 不屬於設計內容的頂層鍵（資料包的值已寫入元件；名稱本身不影響雜湊）/ top-level keys that are not design
#: content (a data pack's values are already in the components; its name does not enter the hash)
_NOT_HASHED = ("overlays", "presets", "include", DATA_PACK_KEY)
_DESIGN_COMPONENT_KEYS = ("id", "type", "design", "ports", "binding", "description")


@dataclass(frozen=True, slots=True)
class ResolvedParam:
    """一個參數的有效值與其來源層（spec §6.3）。
    Effective value of one parameter and the layer it came from (spec §6.3)."""

    path: str
    value_si: float
    uncertainty_si: float | None
    source_layer: SourceLayer
    source_ref: str
    # 校正值的 calibrated_at、routine 與校正時的 runtime 條件（spec §6.3 規則 3）/ a calibration value's
    # calibrated_at, routine and runtime conditions (spec §6.3 rule 3)
    calibration: Mapping[str, str] = field(default_factory=dict, compare=False)


def overridden(path: str, value_si: float, below: ResolvedParam | None) -> ResolvedParam:
    """單次執行的覆寫值；保留下層的來源層，元件模型因此走與原值相同的路徑 / a per-run override value. It keeps
    the source layer of the value below, so a component model takes the same path as for that value."""
    if below is None:
        return ResolvedParam(path, value_si, None, "runtime", "override")
    return replace(below, value_si=value_si, source_ref="override")


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def _stable_key(*parts: str) -> int:
    """由字串得到穩定的 spawn key（與迭代順序無關）/ stable spawn key from strings."""
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "little")


# ---------------------------------------------------------------------------- RuntimeState
class RuntimeState:
    """執行期狀態（spec §6.3 規則 4）：目前溫度、馬達位置、控制設定等。
    Runtime state (spec §6.3 rule 4): current temperatures, motor positions, control settings.

    以 ``元件.參數`` 為鍵，值為 SI；由模擬器或真實驅動更新。
    Keyed by ``component.param`` with SI values; updated by the simulator or real drivers.
    """

    def __init__(self, initial: Mapping[str, float] | None = None) -> None:
        self._values: dict[str, float] = dict(initial or {})
        self._times: dict[str, float] = dict.fromkeys(self._values, 0.0)

    def get(self, path: str) -> float:
        """取得值；不存在時拋出 KeyError / value, KeyError if absent."""
        return self._values[path]

    def has(self, path: str) -> bool:
        """是否有此路徑 / whether the path is set."""
        return path in self._values

    def set(self, path: str, value_si: float, t_s: float) -> None:
        """設定值與時間戳（秒）/ set a value with its timestamp (s)."""
        if not math.isfinite(value_si):
            raise ValueError(f"runtime value for {path} must be finite / runtime 值必須是有限值")
        self._values[path] = float(value_si)
        self._times[path] = float(t_s)

    def time_of(self, path: str) -> float:
        """最後設定時間 / last set time."""
        return self._times[path]

    def snapshot(self) -> Mapping[str, float]:
        """不可變快照 / immutable snapshot."""
        return dict(sorted(self._values.items()))


# ---------------------------------------------------------------------------- Device
class Device:
    """一份 QHDL 裝置（design + fabrication）/ a QHDL device (design + fabrication).

    以 ``load_device`` 建立。/ Create with ``load_device``.
    """

    def __init__(
        self,
        parsed: ParsedDocument,
        *,
        path: Path | None,
        base_doc: dict[str, Any],
        preset: str | None,
        overrides: Mapping[str, Any] | None,
        diagnostics: tuple[Diagnostic, ...],
    ) -> None:
        self._parsed = parsed
        self._base_doc = base_doc  # include 展開後、preset 前 / after includes, before presets
        self.path = path
        self.preset = preset
        self.overrides: Mapping[str, Any] = dict(overrides or {})
        self.diagnostics = diagnostics
        self.reference_time: _dt.datetime | None = None  # 載入時的 now / ``now`` given at load
        self.id = parsed.device_id
        self.architecture = parsed.architecture
        self.components: Mapping[str, ComponentDecl] = parsed.components
        self.templates: Mapping[str, TemplateDecl] = parsed.templates
        self.connections: tuple[Connection, ...] = tuple(parsed.connections)
        self.graph: OpticalGraph = parsed.graph
        self.f_rep_hz = parsed.f_rep_hz
        self.calibration_validity_s = parsed.calibration_validity_s
        self.fabrication_overlays: tuple[Overlay, ...] = tuple(parsed.overlays["fabrication"])
        self.instance_overlays: tuple[Overlay, ...] = tuple(parsed.overlays["instance"])
        self.calibration_overlays: tuple[Overlay, ...] = tuple(parsed.overlays["calibration"])
        # design hash 取自 preset / overrides 之前的文件：它識別「圖紙」，使實體晶片的 overlay
        # 在 what-if preset 下仍適用；device hash 則反映實際模擬的參數。
        # The design hash uses the document before presets / overrides: it identifies the drawing,
        # so a physical chip's overlays still apply under what-if presets; the device hash reflects
        # the parameters actually simulated.
        # 換資料表或 PDK 不會換掉圖紙，所以也取自套用資料包之前 / swapping datasheets or a PDK does not
        # change the drawing either, so it also predates the data pack.
        self._design_hash = drawing_hash(base_doc) or sha256_of(_design_view(base_doc))
        self._hash = sha256_of(self._hash_view())

    # -- hashing ---------------------------------------------------------------------------
    def _hash_view(self) -> dict[str, Any]:
        view = _design_view(self._parsed.raw)
        by_id = {str(c.get("id")): c for c in self._parsed.raw.get("components") or []}
        for c in view["components"]:
            src = by_id[str(c["id"])]
            c["fidelity"] = src.get("fidelity", "L1")
            if "fabrication" in src:
                c["fabrication"] = copy.deepcopy(src["fabrication"])
        return view

    def design_hash(self) -> str:
        """只含 design 層與拓樸（preset / overrides 之前）的雜湊；overlay 的
        ``applies_to.design_hash`` 與此比對。
        Hash of the design layer and topology only (before presets / overrides); overlays'
        ``applies_to.design_hash`` match it."""
        return self._design_hash

    def hash(self) -> str:
        """design + 精度層級 + fabrication 的 SHA-256（spec §6.6），含 preset / overrides。
        SHA-256 of design + fidelity levels + fabrication (spec §6.6), including presets / overrides."""
        return self._hash

    # -- derived views -----------------------------------------------------------------------
    @property
    def raw(self) -> Mapping[str, Any]:
        """套用 preset / overrides / fabrication overlay 後的文件（唯讀複本）。
        Document after preset / overrides / fabrication overlays (read-only copy)."""
        return copy.deepcopy(self._parsed.raw)

    @property
    def presets(self) -> tuple[str, ...]:
        """檔案定義的 preset / the presets the file defines."""
        return tuple(self._base_doc.get("presets") or ())

    def with_overrides(self, overrides: Mapping[str, Any]) -> Device:
        """回傳套用額外 overrides 的新裝置 / new device with extra overrides."""
        # 依序套用，所以重複的路徑要移到最後，最後一次呼叫才會生效 / overrides apply in order, so a repeated
        # path moves to the end: the last call wins over any glob given in between
        merged = {k: v for k, v in self.overrides.items() if k not in overrides}
        merged.update(overrides)
        return _build(
            copy.deepcopy(self._base_doc), self.path, self.preset, merged, self.reference_time, bind="none"
        )

    def data_pack(self) -> dict[str, Any] | None:
        """使用的資料包與零件來源摘要；沒有綁定時為 None / the data pack and part origins in use, or None."""
        return data_pack_summary(self._parsed.raw)

    def runtime_state(self) -> RuntimeState:
        """由 QHDL 中的 runtime 區塊（初始控制設定）建立 RuntimeState。
        RuntimeState seeded from the QHDL runtime blocks (initial control settings)."""
        init: dict[str, float] = {}
        for comp in self.components.values():
            for fv in comp.layer("runtime").values():
                if fv.value_si is not None:
                    init[f"{comp.id}.{fv.param}"] = fv.value_si
        return RuntimeState(init)

    def runtime_settings(self) -> dict[str, float | str | bool]:
        """QHDL runtime 區塊的全部初始設定（數值為 SI，含 ``excitation.scheme`` 這類非數值欄位）。
        ``hash()`` 依 spec §6.6 不含它們，所以快取鍵與 manifest 必須另外記錄。
        Every initial setting of the QHDL runtime blocks (SI numbers and non-numeric fields such as
        ``excitation.scheme``). ``hash()`` leaves them out (spec §6.6), so cache keys and manifests must
        record them separately."""
        out: dict[str, float | str | bool] = {}
        for comp in self.components.values():
            for fv in comp.layer("runtime").values():
                value = next((v for v in (fv.value_si, fv.text, fv.flag) if v is not None), None)
                if value is not None:
                    out[f"{comp.id}.{fv.param}"] = value
        return dict(sorted(out.items()))

    def component_stub(self) -> dict[str, Any]:
        """只含元件 id 的最小文件，供 overlay 條目分組用。
        Minimal document holding only component ids, used to group overlay entries."""
        return {"components": [{"id": cid} for cid in self.components]}

    def fidelity_levels(self) -> Mapping[str, str]:
        """元件 id → 精度層級 / component id → fidelity level."""
        return {cid: c.fidelity for cid, c in sorted(self.components.items())}

    def realize(
        self, seed: int, instance: Overlay | None = None, *, now: _dt.datetime | None = None
    ) -> RealizedDevice:
        """抽樣製程變異得到一個實體（spec §6.3 規則 2）。
        Sample fabrication variation into one physical instance (spec §6.3 rule 2).

        Args:
            seed: 決定抽樣的 seed；同 seed 必得同一實體 / same seed → same instance.
            instance: instance overlay；None 時使用 QHDL 列出的第一個（若有）/ instance overlay;
                None uses the first one listed in the QHDL file, if any. QHDL 列出的 calibration
                overlay 只套用到相符的實體 / listed calibration overlays apply only to the matching
                instance.
            now: 判斷校正過期的時間；預設為載入時的 ``now``，否則為現在 / time for staleness checks;
                defaults to the ``now`` given at load time, else the current time.
        Raises:
            QHDLValidationError: overlay 與裝置不符（E012、E013、E014），包含沒有指定 ``instance`` 時，列出的
                calibration 屬於 QHDL 沒有列出的實體 / overlay mismatch, including, without ``instance``, a
                listed calibration for an instance the QHDL file does not list.
        """
        diags = DiagnosticList()
        if instance is None:
            instance = self.instance_overlays[0] if self.instance_overlays else None
            _check_calibration_targets(self, diags)
        rd = _realize(self, seed, instance, diags)
        for cal in self.calibration_overlays:
            # 只套用屬於此實體（或未指定實體）的校正 / only calibrations for this instance (or unspecified)
            if cal.applies_to_instance in (None, rd.instance_id):
                rd = rd._with_calibration(cal, now or self.reference_time or _utcnow(), diags)
        diags.raise_if_errors()
        rd.diagnostics = (*rd.diagnostics, *diags.items)
        return rd


# ---------------------------------------------------------------------------- RealizedDevice
class RealizedDevice:
    """design + fabrication + instance（+ calibration）的具體裝置實體。
    A concrete device instance: design + fabrication + instance (+ calibration)."""

    def __init__(
        self,
        device: Device,
        seed: int,
        instance_id: str,
        instance: Mapping[str, Mapping[str, ResolvedParam]],
        calibration: Mapping[str, Mapping[str, ResolvedParam]],
        twin_level: TwinLevel,
        diagnostics: tuple[Diagnostic, ...],
        calibration_sources: tuple[str, ...] = (),
        thermal_calibration: tuple[CrosstalkLink, ...] = (),
        injected: Mapping[str, Mapping[str, ResolvedParam]] | None = None,
        environment_injections: Mapping[str, float] | None = None,
    ) -> None:
        self.device = device
        # 實驗注入（spec §18）：只存在於「真實」實體，known() 會移除 / experiment injections exist only
        # on the physical instance; known() drops them
        self._injected: Mapping[str, Mapping[str, ResolvedParam]] = {
            cid: dict(v) for cid, v in (injected or {}).items() if v
        }
        self.environment_injections: Mapping[str, float] = dict(environment_injections or {})
        self.thermal_calibration = thermal_calibration
        self.seed = seed
        self.instance_id = instance_id
        self._instance = instance
        self._calibration = calibration
        self.twin_level: TwinLevel = twin_level
        self.diagnostics = diagnostics
        self.calibration_sources = calibration_sources
        self._initial_runtime = device.runtime_state()
        # 單次執行的覆寫（:meth:`with_run_overrides`）與覆寫前的實體 / per-run overrides and the instance
        # they were applied to
        self._run_overrides: Mapping[str, Mapping[str, float]] = {}
        self._run_fidelity: Mapping[str, str] = {}
        self._before_run: RealizedDevice | None = None

    # -- resolution ----------------------------------------------------------------------------
    def resolve(self, path: str, runtime: RuntimeState | None = None) -> ResolvedParam:
        """解析參數 ``元件.參數`` 的有效值（runtime ≻ experiment ≻ calibration ≻ instance ≻ design；
        :meth:`with_run_overrides` 的單次執行覆寫在最上層）。
        Resolve the effective value of ``component.param``
        (runtime ≻ experiment ≻ calibration ≻ instance ≻ design; the per-run overrides of
        :meth:`with_run_overrides` are on top).

        ``experiment`` 是 :meth:`with_injections` 注入的故障（spec §18）/ faults injected with
        :meth:`with_injections`.

        template 參照可穿透：``mzi_q0.coupler_a.gap`` 會讀取 ``coupler_a`` 指向的 template。
        Template refs are followed: ``mzi_q0.coupler_a.gap`` reads the template ``coupler_a`` names.

        ``runtime`` 為 None 時使用 QHDL 檔中 runtime 區塊的初始值。
        When ``runtime`` is None, the initial values from the QHDL runtime blocks are used.

        Raises:
            QHDLError: QHDL-E012，元件或參數不存在 / unknown component or parameter.
        """
        if self._before_run is not None:
            cid, _, param = path.partition(".")
            given = self._run_overrides.get(cid) or {}
            if param not in given:
                return self._before_run.resolve(path, runtime)
            try:
                below = self._before_run.resolve(path, runtime)
            except QHDLError:  # QHDL 沒寫的選填參數 / an optional parameter the QHDL leaves out
                below = None
            return overridden(path, float(given[param]), below)
        cid, _, param = path.partition(".")
        comp = self.device.components.get(cid)
        if comp is None or not param:
            raise QHDLError(
                "QHDL-E012",
                f"沒有元件或參數 '{path}'",
                f"no component or parameter '{path}'",
                "格式為 <元件 id>.<參數>",
                "use <component id>.<param>",
            )
        rt = runtime if runtime is not None else self._initial_runtime
        if rt.has(path):
            ref = "runtime_state" if runtime is not None else "qhdl_runtime_initial"
            return ResolvedParam(path, rt.get(path), None, "runtime", ref)
        hit = (
            self._injected.get(cid, {}).get(param)
            or self._calibration.get(cid, {}).get(param)
            or self._instance.get(cid, {}).get(param)
        )
        if hit is not None:
            return hit
        design = _design_numeric(comp)
        if param in design:
            fv = design[param]
            assert fv.value_si is not None
            return ResolvedParam(path, fv.value_si, fv.uncertainty_si, "design", fv.source_ref)
        through = self._resolve_through_template(comp, param, path)
        if through is not None:
            return through
        raise QHDLError(
            "QHDL-E012",
            f"參數 '{path}' 在任何狀態層都沒有值",
            f"parameter '{path}' has no value in any state layer",
            f"在 QHDL 的 {cid}.design 加上 {param}；{comp.type} 的欄位："
            f"{choices(comp.spec.design_fields, param)}",
            f"add {param} to {cid}.design in the QHDL; fields of {comp.type}: "
            f"{choices(comp.spec.design_fields, param)}",
        )

    def _resolve_through_template(self, comp: ComponentDecl, param: str, path: str) -> ResolvedParam | None:
        parts = param.split(".")
        design = comp.layer("design")
        for i in range(len(parts) - 1, 0, -1):
            head, rest = ".".join(parts[:i]), ".".join(parts[i:])
            fv = design.get(head)
            if fv is None:
                continue
            target = fv.meta.get("ref") if fv.kind == "control" else (fv.text if fv.kind == "ref" else None)
            tmpl = self.device.templates.get(target) if target is not None else None
            if tmpl is None:
                continue
            for tv in tmpl.values.values():
                if tv.param == rest and tv.value_si is not None:
                    return ResolvedParam(path, tv.value_si, tv.uncertainty_si, "design", tv.source_ref)
        return None

    def params(self, component_id: str) -> Mapping[str, ResolvedParam]:
        """某元件所有數值參數的有效值（不含 runtime）/ all numeric effective values of a component."""
        comp = self.device.components[component_id]
        names = set(_design_numeric(comp))
        names.update(self._instance.get(component_id, {}))
        names.update(self._calibration.get(component_id, {}))
        names.update(self._injected.get(component_id, {}))
        names.update(self._run_overrides.get(component_id, {}))
        return {n: self.resolve(f"{component_id}.{n}") for n in sorted(names)}

    # -- calibration ---------------------------------------------------------------------------
    def with_calibration(self, cal: Overlay, now: _dt.datetime | None = None) -> RealizedDevice:
        """疊加 calibration overlay（spec §6.3）；不符時拋出 E012/E013/E014，過期時加入 W003。
        Apply a calibration overlay (spec §6.3); raises E012/E013/E014 on mismatch, adds W003 if stale."""
        diags = DiagnosticList()
        rd = self._with_calibration(cal, now or _utcnow(), diags)
        diags.raise_if_errors()
        rd.diagnostics = (*rd.diagnostics, *diags.items)
        return rd

    def _with_calibration(self, cal: Overlay, now: _dt.datetime, diags: DiagnosticList) -> RealizedDevice:
        if self._before_run is not None:  # 覆寫永遠在最上層 / overrides always stay on top
            below = self._before_run._with_calibration(cal, now, diags)
            return below.with_run_overrides(self._run_overrides, self._run_fidelity)
        dev = self.device
        if cal.layer != "calibration":
            diags.add(
                "QHDL-E013",
                f"overlay 的 layer 是 {cal.layer}",
                f"overlay layer is {cal.layer}",
                cal.source,
                f"校正檔要寫 layer: calibration；{cal.layer} overlay 請列在 QHDL 的 overlays.{cal.layer}",
                f"a calibration file needs layer: calibration; list a {cal.layer} overlay under "
                f"overlays.{cal.layer} of the QHDL",
            )
            return self
        _check_design_hash(dev, cal, diags)
        if cal.applies_to_instance is not None and cal.applies_to_instance != self.instance_id:
            diags.add(
                "QHDL-E014",
                f"calibration 適用於實體 '{cal.applies_to_instance}'，但目前實體為 '{self.instance_id}'",
                f"calibration applies to instance '{cal.applies_to_instance}', not '{self.instance_id}'",
                cal.source,
                f"以 realize(instance=…) 使用 '{cal.applies_to_instance}' 的 instance overlay，或改用在 "
                f"'{self.instance_id}' 上量得的校正",
                f"realize the device with the instance overlay of '{cal.applies_to_instance}', or use a "
                f"calibration measured on '{self.instance_id}'",
            )
        grouped = merge_overlay_entries(dev.component_stub(), cal, diags, into_raw=False)
        new_cal = {cid: dict(v) for cid, v in self._calibration.items()}
        for cid, block in grouped.items():
            comp = dev.components[cid]
            values = parse_layer(
                comp.spec, "calibration", block, f"{cal.source}:entries[{cid}]", cal.source, diags
            )
            check_calibration_staleness(values, dev.calibration_validity_s, now, cal.source, diags)
            for fv in values.values():
                if fv.value_si is not None:
                    new_cal.setdefault(cid, {})[fv.param] = _calibrated(cid, fv)
        thermal = {(ln.heater, ln.target): ln for ln in self.thermal_calibration}
        if "thermal" in cal.extra:
            try:
                links = parse_crosstalk(cal.extra["thermal"], "calibration", dev.components)
            except QHDLError as exc:
                diags.add(
                    exc.code,
                    exc.message_zh,
                    exc.message_en,
                    f"{cal.source}:thermal.crosstalk",
                    exc.hint_zh,
                    exc.hint_en,
                )
                links = ()
            thermal.update({(ln.heater, ln.target): ln for ln in links})
        # 沒有量到任何東西的校正不是實測資料（spec §4.5）/ a calibration that measured nothing is no measurement
        measured = bool(grouped) or bool(cal.extra.get("thermal"))
        level = _calibrated_level(self.twin_level, cal.origin) if measured else self.twin_level
        return RealizedDevice(
            dev,
            self.seed,
            self.instance_id,
            self._instance,
            new_cal,
            level,
            self.diagnostics,
            (*self.calibration_sources, cal.source),
            tuple(thermal.values()),
            self._injected,
            self.environment_injections,
        )

    # -- identity --------------------------------------------------------------------------------
    def as_mock(self) -> RealizedDevice:
        """標示為 MockLab 的假裝 V3（spec §4.5）/ label as MockLab's pretend V3 (spec §4.5)."""
        if self._before_run is not None:  # 覆寫永遠在最上層 / overrides always stay on top
            below = self._before_run.as_mock()
            return below.with_run_overrides(self._run_overrides, self._run_fidelity)
        return RealizedDevice(
            self.device,
            self.seed,
            self.instance_id,
            self._instance,
            self._calibration,
            "V3-mock",
            self.diagnostics,
            self.calibration_sources,
            self.thermal_calibration,
            self._injected,
            self.environment_injections,
        )

    # -- per-run overrides (spec §5.5, §17) ------------------------------------------------------------
    @property
    def run_overrides(self) -> Mapping[str, Mapping[str, float]]:
        """單次執行的覆寫（元件 id → 參數 → SI 值）/ the per-run overrides (component → parameter → SI)."""
        return self._run_overrides

    @property
    def run_fidelity(self) -> Mapping[str, str]:
        """單次執行改變的精度層級 / the fidelity levels changed for this run."""
        return self._run_fidelity

    @property
    def before_overrides(self) -> RealizedDevice:
        """沒有單次執行覆寫的同一個實體 / the same instance without the per-run overrides."""
        return self if self._before_run is None else self._before_run

    def with_run_overrides(
        self,
        overrides: Mapping[str, Mapping[str, float]] | None = None,
        fidelity: Mapping[str, str] | None = None,
    ) -> RealizedDevice:
        """單次執行看到的實體：``ExecutionSettings.overrides`` 是最上層的狀態（spec §5.5、§17），``fidelity`` 取代
        元件的精度層級。

        執行的入口套用一次，之後每個讀裝置的模組（光路、環境過程、延遲線、電子時序、外掛）都看到同一組參數值，不必
        逐層傳遞。覆寫不寫回裝置，:meth:`known` 也看不到它（控制系統不知道）。
        The instance one run sees: ``ExecutionSettings.overrides`` are the topmost layer and ``fidelity``
        replaces the components' fidelity levels. The entry of a run applies them once, and every module that reads the device (optics, environment processes, delay
        lines, electronics timing, plug-ins) then sees the same values without handing them on. They are
        never written back, and :meth:`known` drops them (the control system does not know them).

        已有覆寫時合併，新的優先 / merged with overrides already present; the new ones win.
        """
        given = {cid: dict(v) for cid, v in (overrides or {}).items() if v}
        merged = {cid: dict(v) for cid, v in self._run_overrides.items()}
        for cid, v in given.items():
            merged.setdefault(cid, {}).update({p: float(x) for p, x in v.items()})
        base = self.before_overrides
        own = base.device.components
        levels = {**self._run_fidelity, **(fidelity or {})}
        levels = {cid: x for cid, x in levels.items() if cid in own and own[cid].fidelity != x}
        if merged == self._run_overrides and levels == self._run_fidelity:
            return self
        out = copy.copy(base)
        if levels:
            out.device = copy.copy(base.device)
            out.device.components = {
                cid: replace(c, fidelity=levels[cid]) if cid in levels else c for cid, c in own.items()
            }
        out._run_overrides = merged
        out._run_fidelity = levels
        out._before_run = base
        return out

    # -- experiment injections (CP13, spec §18) ------------------------------------------------------
    @property
    def injections(self) -> Mapping[str, Mapping[str, ResolvedParam]]:
        """實驗注入的參數（元件 id → 參數 → 值）/ injected parameters."""
        return self._injected

    def with_injections(
        self,
        params: Mapping[str, float] | None = None,
        environment: Mapping[str, float] | None = None,
        source_ref: str = "experiment",
    ) -> RealizedDevice:
        """回傳注入故障後的實體（spec §18）：修改物理參數，不修改任何結果。
        Return the instance with injected faults: physical parameters change, never results.

        Args:
            params: ``元件.參數`` → SI 值；取代先前同一路徑的注入 / ``component.param`` → SI value.
            environment: 環境鍵（:data:`ENVIRONMENT_INJECTION_KEYS`）→ SI 值 / environment keys.
            source_ref: 記錄在 :class:`ResolvedParam` 的來源 / provenance reference.

        Raises:
            QHDLError: QHDL-E012，元件或環境鍵不存在 / unknown component or environment key.
        """
        if self._before_run is not None:  # 覆寫永遠在最上層 / overrides always stay on top
            below = self._before_run._injecting(params, environment, source_ref)
            return below.with_run_overrides(self._run_overrides, self._run_fidelity)
        return self._injecting(params, environment, source_ref)

    def _injecting(
        self, params: Mapping[str, float] | None, environment: Mapping[str, float] | None, source_ref: str
    ) -> RealizedDevice:
        new = {cid: dict(v) for cid, v in self._injected.items()}
        for path, value in (params or {}).items():
            cid, _, param = path.partition(".")
            if cid not in self.device.components or not param:
                raise QHDLError(
                    "QHDL-E012",
                    f"注入目標 '{path}' 不存在",
                    f"injection target '{path}' does not exist",
                    "格式為 <元件 id>.<參數>",
                    "use <component id>.<param>",
                )
            new.setdefault(cid, {})[param] = ResolvedParam(path, float(value), None, "experiment", source_ref)
        env = dict(self.environment_injections)
        for key, value in (environment or {}).items():
            if key not in ENVIRONMENT_INJECTION_KEYS:
                raise QHDLError(
                    "QHDL-E012",
                    f"未知的環境鍵 '{key}'",
                    f"unknown environment key '{key}'",
                    f"可用：{', '.join(ENVIRONMENT_INJECTION_KEYS)}",
                    f"available: {', '.join(ENVIRONMENT_INJECTION_KEYS)}",
                )
            env[key] = float(value)
        return RealizedDevice(
            self.device,
            self.seed,
            self.instance_id,
            self._instance,
            self._calibration,
            self.twin_level,
            self.diagnostics,
            self.calibration_sources,
            self.thermal_calibration,
            new,
            env,
        )

    def without_injections(self) -> RealizedDevice:
        """移除所有實驗注入 / drop every experiment injection."""
        if self._before_run is not None:  # 覆寫永遠在最上層 / overrides always stay on top
            below = self._before_run.without_injections()
            return below.with_run_overrides(self._run_overrides, self._run_fidelity)
        return RealizedDevice(
            self.device,
            self.seed,
            self.instance_id,
            self._instance,
            self._calibration,
            self.twin_level,
            self.diagnostics,
            self.calibration_sources,
            self.thermal_calibration,
        )

    # -- parameter uncertainty (spec §7.17) ---------------------------------------------------------
    def parameter_uncertainties(self) -> tuple[ParameterUncertainty, ...]:
        """有效值帶有不確定度、且不是製程抽樣的參數（design、量測的 instance、calibration）。製程抽樣值
        的變異已由 :meth:`Device.realize` 的 seed 涵蓋。
        Parameters whose effective value carries an uncertainty and is not a fabrication sample (design,
        measured instance, calibration); fabrication spread is already covered by the realize seed."""
        out: list[ParameterUncertainty] = []
        for cid in sorted(self.device.components):
            for _, rp in sorted(self.params(cid).items()):
                if (
                    rp.source_layer in _UNCERTAIN_LAYERS
                    and rp.uncertainty_si is not None
                    and rp.uncertainty_si > 0.0
                    and math.isfinite(rp.value_si)
                ):
                    out.append(ParameterUncertainty.of_value(rp.path, rp.value_si, rp.uncertainty_si))
        return tuple(out)

    def with_parameter_sample(self, seed: int) -> RealizedDevice:
        """依 :meth:`parameter_uncertainties` 抽樣一組參數值的實體（``Result.model_uncertainty`` 用）。
        抽到的值夾在欄位的物理範圍內，來源層不變，``source_ref`` 註明抽樣 seed。
        An instance with every uncertain parameter drawn from :meth:`parameter_uncertainties` (used by
        ``Result.model_uncertainty``). Draws are clipped to the field's physical range; the source layer
        is kept and ``source_ref`` names the sample seed."""
        if self._before_run is not None:  # 覆寫永遠在最上層 / overrides always stay on top
            below = self._before_run.with_parameter_sample(seed)
            return below.with_run_overrides(self._run_overrides, self._run_fidelity)
        rng = make_generator(seed, (_PARAM_SAMPLE_STREAM,))
        inst = {cid: dict(v) for cid, v in self._instance.items()}
        cal = {cid: dict(v) for cid, v in self._calibration.items()}
        for u in self.parameter_uncertainties():
            cid, param = u.path.split(".", 1)
            rp = self.resolve(u.path)
            value = u.sample(rng)
            spec = self.device.components[cid].spec
            fs = spec.calibration_fields.get(param) or spec.design_fields.get(param)
            if fs is not None and fs.physical is not None:
                value = min(max(value, fs.physical[0]), fs.physical[1])
            drawn = ResolvedParam(
                u.path, value, rp.uncertainty_si, rp.source_layer, f"{rp.source_ref} [sample {seed}]"
            )
            (cal if rp.source_layer == "calibration" else inst).setdefault(cid, {})[param] = drawn
        return RealizedDevice(
            self.device,
            self.seed,
            f"{self.instance_id}:sample{seed}",
            inst,
            cal,
            self.twin_level,
            self.diagnostics,
            self.calibration_sources,
            self.thermal_calibration,
            self._injected,
            self.environment_injections,
        )

    def with_fabrication_of(self, other: RealizedDevice) -> RealizedDevice:
        """同一裝置的另一個實體：製程抽樣值取自 ``other``，校正、注入與單次執行的覆寫保留自己的 / another instance of
        the same device: the fabrication samples of ``other`` with this instance's calibration, injections and
        per-run overrides."""
        if self._before_run is not None:
            below = self._before_run.with_fabrication_of(other)
            return below.with_run_overrides(self._run_overrides, self._run_fidelity)
        return RealizedDevice(
            self.device,
            other.seed,
            other.instance_id,
            other._instance,
            self._calibration,
            self.twin_level,
            self.diagnostics,
            self.calibration_sources,
            self.thermal_calibration,
            self._injected,
            self.environment_injections,
        )

    def state_json(self) -> dict[str, Any]:
        """這個實體的完整狀態（抽樣值、校正、注入），供續跑重建同一個實體（spec §12.2）；
        :meth:`with_state` 還原。The instance's full state (sampled, calibrated and injected values) so
        that a resumed run rebuilds the same instance (spec §12.2); restored by :meth:`with_state`."""

        def layer(values: Mapping[str, Mapping[str, ResolvedParam]]) -> dict[str, Any]:
            return {
                cid: {
                    p: [r.path, r.value_si, r.uncertainty_si, r.source_layer, r.source_ref]
                    for p, r in v.items()
                }
                for cid, v in values.items()
            }

        return {
            "realized_hash": self.hash(),
            "seed": self.seed,
            "instance_id": self.instance_id,
            "instance": layer(self._instance),
            "calibration": layer(self._calibration),
            "injected": layer(self._injected),
            "environment_injections": dict(self.environment_injections),
            "twin_level": self.twin_level,
            "calibration_sources": list(self.calibration_sources),
            "thermal_calibration": [
                [ln.heater, ln.target, ln.r_th, ln.uncertainty, ln.source_layer]
                for ln in self.thermal_calibration
            ],
            "run_overrides": {c: dict(v) for c, v in self._run_overrides.items()},
            "run_fidelity": dict(self._run_fidelity),
        }

    def with_state(self, doc: Mapping[str, Any]) -> RealizedDevice:
        """以 :meth:`state_json` 的內容重建實體（同一個 ``Device``）/ the instance described by
        :meth:`state_json`, on this device."""

        def layer(name: str) -> dict[str, dict[str, ResolvedParam]]:
            return {cid: {p: ResolvedParam(*r) for p, r in v.items()} for cid, v in doc[name].items()}

        return RealizedDevice(
            self.device,
            int(doc["seed"]),
            str(doc["instance_id"]),
            layer("instance"),
            layer("calibration"),
            doc["twin_level"],
            self.diagnostics,
            tuple(doc["calibration_sources"]),
            tuple(CrosstalkLink(*x) for x in doc["thermal_calibration"]),
            layer("injected"),
            doc["environment_injections"],
        ).with_run_overrides(doc.get("run_overrides"), doc.get("run_fidelity"))

    def known(self) -> RealizedDevice:
        """控制系統「知道」的裝置：移除虛擬抽樣的製程值，保留量測（instance）與校正。
        The device as the control system knows it: virtual fabrication samples are removed, measured
        (instance) and calibrated values are kept; experiment injections are unknown faults and are
        removed too. 編譯器用它反解控制量，模擬則用完整實體，
        兩者之差就是真實機器上的未知製程誤差。The compiler inverts controls on this view while the
        simulation uses the full instance; the gap is the unknown fabrication error of a real machine.
        """
        if self._before_run is not None:
            return self._before_run.known()
        kept = {
            cid: {p: r for p, r in v.items() if r.source_layer != "fabrication_sampled"}
            for cid, v in self._instance.items()
        }
        return RealizedDevice(
            self.device,
            self.seed,
            f"{self.instance_id}:known",
            {cid: v for cid, v in kept.items() if v},
            self._calibration,
            self.twin_level,
            self.diagnostics,
            self.calibration_sources,
            self.thermal_calibration,
        )

    def crosstalk_links(self) -> tuple[CrosstalkLink, ...]:
        """有效的熱串擾鏈（calibration ≻ design）/ effective crosstalk links (calibration ≻ design).

        Raises:
            QHDLError: QHDL-E012，``thermal`` 區塊格式錯誤 / malformed ``thermal`` block.
        """
        design = parse_crosstalk(self.device.raw.get("thermal"), "design", self.device.components)
        merged = {(ln.heater, ln.target): ln for ln in design}
        merged.update({(ln.heater, ln.target): ln for ln in self.thermal_calibration})
        return tuple(merged[k] for k in sorted(merged))

    def hash(self) -> str:
        """design + fabrication + instance + calibration 的雜湊 / hash incl. instance and calibration."""
        payload: dict[str, Any] = {
            "device": self.device.hash(),
            "instance_id": self.instance_id,
            "instance": {
                cid: {p: [r.value_si, r.source_layer] for p, r in sorted(v.items())}
                for cid, v in sorted(self._instance.items())
            },
            "calibration": {
                cid: {p: [r.value_si, r.uncertainty_si] for p, r in sorted(v.items())}
                for cid, v in sorted(self._calibration.items())
            },
        }
        if self.thermal_calibration:
            payload["thermal_calibration"] = [ln.to_json() for ln in self.thermal_calibration]
        if self._injected:
            payload["injected"] = {
                cid: {p: r.value_si for p, r in sorted(v.items())}
                for cid, v in sorted(self._injected.items())
            }
        if self.environment_injections:
            payload["environment_injections"] = dict(sorted(self.environment_injections.items()))
        if self._run_overrides:
            payload["run_overrides"] = {
                cid: dict(sorted(v.items())) for cid, v in sorted(self._run_overrides.items())
            }
        if self._run_fidelity:
            payload["run_fidelity"] = dict(sorted(self._run_fidelity.items()))
        return sha256_of(payload)

    def simulation_hash(self) -> str:
        """決定模擬結果的全部裝置狀態：:meth:`hash` 加上 QHDL ``runtime:`` 的初始設定。所有由裝置推導的
        結果（磁碟或行程內）都以它為快取鍵，不能只用 :meth:`hash`。
        Everything about the device that decides a simulation: :meth:`hash` plus the initial settings of
        the QHDL ``runtime:`` blocks. Every cache of device-derived results, on disk or in memory, is
        keyed by it; :meth:`hash` alone is not enough."""
        return sha256_of({"realized": self.hash(), "runtime": self.device.runtime_settings()})

    def to_json(self) -> dict[str, Any]:
        """``realized_device.json``（spec §21.1）：抽樣實體每個元件數值參數的有效值與來源層。
        ``realized_device.json`` (spec §21.1): every component's effective numeric parameters and their
        source layers for this sampled instance."""
        return {
            "schema": "qcsope.realized_device/0.1",
            "device_id": self.device.id,
            "device_hash": self.device.hash(),
            "realized_hash": self.hash(),
            "instance_id": self.instance_id,
            "realize_seed": self.seed,
            "twin_level": self.twin_level,
            "calibration_sources": list(self.calibration_sources),
            "components": {
                cid: {
                    name: {
                        "value_si": r.value_si,
                        "uncertainty_si": r.uncertainty_si,
                        "source_layer": r.source_layer,
                        "source_ref": r.source_ref,
                        **({"calibration": dict(sorted(r.calibration.items()))} if r.calibration else {}),
                    }
                    for name, r in self.params(cid).items()
                }
                for cid in sorted(self.device.components)
            },
        }

    def environment_assumptions(self) -> tuple[str, ...]:
        """環境模型用到的預設值與沒有算進去的雷射功率起伏（spec §7.14 規則 1）/ the defaults the environment
        model uses and the laser power noise it leaves out (spec §7.14 rule 1)."""
        lasers = [
            cid
            for cid, c in sorted(self.device.components.items())
            if c.type == "pulsed_laser"
            and _design_numeric(c).get("power_rms_fraction") is not None
            and self.resolve(f"{cid}.power_rms_fraction").value_si > 0.0
        ]
        return environment_assumptions(self.device.raw.get("environment") or {}, lasers)

    def manifest_fields(self) -> dict[str, Any]:
        """寫入 run manifest 的裝置欄位（spec §21.1，含 ``twin_level``）。
        Device fields for the run manifest (spec §21.1, including ``twin_level``)."""
        return {
            "device_id": self.device.id,
            "device_hash": self.device.hash(),
            "design_hash": self.device.design_hash(),
            "realized_hash": self.hash(),
            # hash() 不含 runtime 層（spec §6.6）；物理不同的兩個 run 由這兩欄區分 / hash() leaves the
            # runtime layer out (spec §6.6); these two fields tell runs with different physics apart
            "simulation_hash": self.simulation_hash(),
            "runtime_settings": self.device.runtime_settings(),
            "instance_id": self.instance_id,
            "realize_seed": self.seed,
            "preset": self.device.preset,
            # 驗證平台（B1 等）：儀表板與報告依此顯示平台警示（spec §5.3.1、§20.2）/ the validation
            # platform (B1, ...): dashboards and reports show the platform banner from it
            "device_platform": str((self.device.raw.get("device") or {}).get("platform", "")),
            "twin_level": self.twin_level,
            # 零件版本、sha256 與資料來源（真實／替代／文獻），spec §12.6.2 規則 2 / part revisions,
            # sha256 and data origins (real / stand-in / literature), spec §12.6.2 rule 2
            "data_pack": self.device.data_pack(),
            "fidelity_levels": dict(self.device.fidelity_levels()),
            "calibration_sources": list(self.calibration_sources),
            "model_validity_warnings": [d.code for d in self.diagnostics if d.code == "QHDL-W004"],
            "environment_assumptions": list(self.environment_assumptions()),
            **(
                {
                    # spec §18：manifest["device"]["injections"]（SPEC-API-009）
                    "device": {
                        "injections": {
                            "params": {
                                f"{cid}.{p}": r.value_si
                                for cid, v in sorted(self._injected.items())
                                for p, r in sorted(v.items())
                            },
                            "environment": dict(sorted(self.environment_injections.items())),
                        }
                    }
                }
                if self._injected or self.environment_injections
                else {}
            ),
        }


# ---------------------------------------------------------------------------- helpers
_SAMPLED = "sampled-seed"  # 由 seed 抽樣的實體 id 前綴 / id prefix of an instance sampled from a seed


def _design_numeric(comp: ComponentDecl) -> dict[str, FieldValue]:
    return {fv.param: fv for fv in comp.layer("design").values() if fv.value_si is not None}


def _calibrated(cid: str, fv: FieldValue) -> ResolvedParam:
    """calibration 層的有效值，帶著校正時間、流程與條件 / a calibration-layer value with its time, routine
    and conditions."""
    assert fv.value_si is not None
    return ResolvedParam(
        f"{cid}.{fv.param}", fv.value_si, fv.uncertainty_si, "calibration", fv.source_ref, fv.meta
    )


def _check_design_hash(dev: Device, ov: Overlay, diags: DiagnosticList) -> None:
    if ov.design_hash is not None and ov.design_hash != dev.design_hash():
        diags.add(
            "QHDL-E014",
            f"overlay 的 design_hash 與裝置不符（{ov.design_hash[:19]}… ≠ {dev.design_hash()[:19]}…）",
            f"overlay design_hash does not match the device ({ov.design_hash[:19]}… ≠ {dev.design_hash()[:19]}…)",
            ov.source,
            f"目前的 design hash 為 {dev.design_hash()}",
            f"the current design hash is {dev.design_hash()}",
        )


def _check_calibration_targets(dev: Device, diags: DiagnosticList) -> None:
    """列出的 calibration 指定的實體必須也列在 QHDL，否則永遠不會套用；抽樣實體（``sampled-seed<k>``）由
    ``realize(k)`` 產生，不必列出。
    A listed calibration must name a listed instance, or it would never be applied; sampled instances
    (``sampled-seed<k>``) come from ``realize(k)`` and are not listed."""
    listed = sorted(o.instance_id for o in dev.instance_overlays if o.instance_id is not None)
    for cal in dev.calibration_overlays:
        target = cal.applies_to_instance
        if target is not None and target not in listed and not target.startswith(_SAMPLED):
            diags.add(
                "QHDL-E014",
                f"calibration 適用於實體 '{target}'，但 QHDL 列出的 instance overlay 是 {listed}",
                f"calibration applies to instance '{target}', but the listed instance overlays are {listed}",
                cal.source,
                "列出該實體的 instance overlay，或修正 applies_to.instance_id",
                "list that instance's overlay or correct applies_to.instance_id",
            )


def _sample(dist: Distribution, nominal: float, z: float) -> float:
    """以標準常態變量 z 抽樣（逆 CDF，使相關群組可共用 z）/ sample via inverse CDF of z."""
    base = nominal if dist.mode == "deviation" else 0.0
    if dist.kind == "normal":
        return base + dist.mean + dist.sigma * z
    if dist.kind == "lognormal":
        x = dist.median * math.exp(dist.sigma_log * z)
        return base + x
    u = float(ndtr(z))
    if dist.kind == "uniform":
        return base + dist.low + (dist.high - dist.low) * u
    if dist.kind == "truncated_normal":
        if dist.sigma == 0.0:
            return base + min(max(dist.mean, dist.low), dist.high)
        lo, hi = (dist.low - dist.mean) / dist.sigma, (dist.high - dist.mean) / dist.sigma
        # 上側遠尾的 CDF 會捨入成 1：改用鏡像的下側尾 / far in the upper tail the CDF rounds to 1: use the
        # mirrored lower tail
        side = -1.0 if lo > 5.0 else 1.0
        a, b = (float(ndtr(side * x)) for x in (lo, hi))
        p = min(max(a + u * (b - a), 1e-300), 1.0 - 1e-16)
        x = dist.mean + dist.sigma * side * float(ndtri(p))
        return base + min(max(x, dist.low), dist.high)
    # table
    acc = 0.0
    for v, p_i in zip(dist.values, dist.probs, strict=True):
        acc += p_i
        if u <= acc:
            return base + v
    return base + dist.values[-1]


def _physical_range(comp: ComponentDecl, name: str, param: str) -> tuple[float, float] | None:
    """fabrication 欄位所描述參數的物理範圍 / physical range of the parameter a fabrication field samples."""
    fab = comp.spec.layer_fields("fabrication")[name]
    if fab.mode != "deviation" and fab.physical is not None:
        return fab.physical
    fields = comp.spec.design_fields
    return next((fs.physical for n, fs in fields.items() if (fs.param or n) == param), None)


def _nominal(dev: Device, comp: ComponentDecl, name: str, param: str) -> float | None:
    """fabrication 偏差所加上的名義值：元件自己的 design 值，否則是同型別 template（如波導的
    ``cross_section``）提供的值；兩者都沒有時為 None。獨立的偏差參數（沒有對應的 design 欄位）名義值為 0。
    The nominal a fabrication deviation is added to: the component's own design value, else the one its
    template of the same type (a waveguide's ``cross_section``) supplies; None when neither has one. A
    standalone offset, which modifies no design field, has nominal 0."""
    own = _design_numeric(comp).get(param)
    if own is not None:
        return own.value_si
    if comp.spec.layer_fields("fabrication")[name].param is None:
        return 0.0
    for fname, fv in comp.layer("design").items():
        fs = comp.spec.design_fields[fname]
        tmpl = dev.templates.get(fv.text or "") if fv.kind == "ref" and fs.ref_type == comp.type else None
        for tv in tmpl.values.values() if tmpl is not None else ():
            if tv.param == param and tv.value_si is not None:
                return tv.value_si
    return None


#: 抽到範圍外時的重抽次數上限 / redraws of a sample outside the physical range
_MAX_REDRAWS = 100


def _realize(dev: Device, seed: int, instance: Overlay | None, diags: DiagnosticList) -> RealizedDevice:
    seed = check_seed(seed)
    measured: dict[str, dict[str, ResolvedParam]] = {}
    for comp in dev.components.values():
        for fv in comp.layer("instance").values():
            if fv.value_si is not None:
                measured.setdefault(comp.id, {})[fv.param] = ResolvedParam(
                    f"{comp.id}.{fv.param}",
                    fv.value_si,
                    fv.uncertainty_si,
                    "instance_measured",
                    fv.source_ref,
                )
    instance_id = f"{_SAMPLED}{seed}"
    if instance is not None:
        if instance.layer != "instance":
            diags.add(
                "QHDL-E013",
                f"overlay 的 layer 是 {instance.layer}",
                f"overlay layer is {instance.layer}",
                instance.source,
                f"傳入 layer: instance 的 overlay；{instance.layer} overlay 請列在 QHDL 的 "
                f"overlays.{instance.layer}",
                f"pass an overlay with layer: instance; list a {instance.layer} overlay under "
                f"overlays.{instance.layer} of the QHDL",
            )
        _check_design_hash(dev, instance, diags)
        instance_id = instance.instance_id or instance_id
        grouped = merge_overlay_entries(dev.component_stub(), instance, diags, into_raw=False)
        for cid, block in grouped.items():
            comp = dev.components[cid]
            values = parse_layer(
                comp.spec, "instance", block, f"{instance.source}:entries[{cid}]", instance.source, diags
            )
            warn_replaced_values(comp, dev.templates, values.values(), diags)
            for fv in values.values():
                if fv.value_si is not None:
                    measured.setdefault(cid, {})[fv.param] = ResolvedParam(
                        f"{cid}.{fv.param}",
                        fv.value_si,
                        fv.uncertainty_si,
                        "instance_measured",
                        fv.source_ref,
                    )
    realized: dict[str, dict[str, ResolvedParam]] = {cid: dict(v) for cid, v in measured.items()}
    group_z: dict[str, float] = {}
    for comp in dev.components.values():
        for name, fv in sorted(comp.layer("fabrication").items()):
            dist = fv.distribution
            if dist is None or fv.param in measured.get(comp.id, {}):
                continue
            nominal = _nominal(dev, comp, name, fv.param) if dist.mode == "deviation" else 0.0
            if nominal is None:
                diags.add(
                    "QHDL-E011",
                    f"偏差 '{comp.id}.{name}' 沒有名義值：design 與 template 都沒有 '{fv.param}'",
                    f"deviation '{comp.id}.{name}' has no nominal: neither design nor a template gives "
                    f"'{fv.param}'",
                    fv.source_ref,
                    f"在 design 加上 '{fv.param}'",
                    f"add '{fv.param}' to design",
                )
                continue
            rng = make_generator(seed, (_stable_key("fab", comp.id, name),))
            g = dist.correlation_group
            if g is not None and g not in group_z:
                group_z[g] = float(make_generator(seed, (_stable_key("corr", g),)).standard_normal())
            low, high = _physical_range(comp, name, fv.param) or (-math.inf, math.inf)
            # 分布的尾端可能落在物理範圍外（效率 > 1、負損耗）：從同一個亂數流重抽，等同截斷的分布；群組的
            # 共同分量不變 / a tail may leave the physical range (efficiency > 1, negative loss): redraw
            # from the same stream, i.e. truncate the distribution; the group's common part is kept
            for _ in range(_MAX_REDRAWS):
                z = float(rng.standard_normal())
                if g is not None:
                    z = math.sqrt(dist.rho) * group_z[g] + math.sqrt(1.0 - dist.rho) * z
                value = _sample(dist, nominal, z)
                if low <= value <= high:
                    break
            value = min(max(value, low), high)
            realized.setdefault(comp.id, {})[fv.param] = ResolvedParam(
                f"{comp.id}.{fv.param}", value, None, "fabrication_sampled", f"{fv.source_ref} (seed {seed})"
            )
    calibration: dict[str, dict[str, ResolvedParam]] = {}
    for comp in dev.components.values():
        for fv in comp.layer("calibration").values():
            if fv.value_si is not None:
                calibration.setdefault(comp.id, {})[fv.param] = _calibrated(comp.id, fv)
    # overlay 檔沒有實測證明，最多 V2（spec §4.5：V3 需要實際製造元件的量測，CP18/CP19 的匯入或
    # 真實硬體上的校正）/ overlay files carry no attestation of measurement, so at most V2 (spec §4.5:
    # V3 needs measurements of manufactured parts, imported by CP18/CP19 or calibrated on hardware)
    has_measured = bool(measured) or bool(calibration)
    concrete = has_measured or bool(dev.fabrication_overlays) or has_real_data(dev._parsed.raw)
    level: TwinLevel = "V2" if concrete else "V1"
    if (
        instance is not None and instance.entries
    ):  # TwinBuilder 由量測得到的實體 / an instance TwinBuilder measured
        level = _calibrated_level(level, instance.origin)
    return RealizedDevice(dev, seed, instance_id, realized, calibration, level, dev.diagnostics)


def _calibrated_level(current: TwinLevel, origin: str) -> TwinLevel:
    """套用一份 calibration 後的 twin_level（spec §4.5）/ the twin level after one calibration.

    MockLab 的資料永遠是 ``V3-mock``；只有真實硬體（``origin == "hardware"``）的量測升到 V3；
    檔案或模擬實驗室的 calibration 描述一個具體實體，最多 V2。
    MockLab data is always ``V3-mock``; only measurements on real hardware reach V3; calibrations from
    files or simulated labs describe a concrete instance and reach at most V2.
    """
    if current == "V3-mock" or origin == "mocklab":
        return "V3-mock"
    if current == "V3" or origin == "hardware":
        return "V3"
    return "V2"


# ---------------------------------------------------------------------------- entry points
def _design_view(raw: Mapping[str, Any]) -> dict[str, Any]:
    """文件中只含 design 層與拓樸的部分 / the design layer and topology of a document."""
    view = {k: copy.deepcopy(v) for k, v in raw.items() if k not in _NOT_HASHED}
    comps = []
    for c in raw.get("components") or []:
        comps.append({k: copy.deepcopy(c[k]) for k in _DESIGN_COMPONENT_KEYS if k in c})
    view["components"] = sorted(comps, key=lambda c: str(c.get("id")))
    view["connections"] = sorted(
        raw.get("connections") or [], key=lambda e: (str(e.get("from")), str(e.get("to")))
    )
    return view


def _build(
    base_doc: dict[str, Any],
    path: Path | None,
    preset: str | None,
    overrides: Mapping[str, Any] | None,
    now: _dt.datetime | None,
    diags: DiagnosticList | None = None,
    *,
    bind: BindMode = "none",
) -> Device:
    """解析並建立裝置；有錯誤時拋出 QHDLValidationError（診斷同時留在 ``diags``）。
    Parse and build a device; raises QHDLValidationError on errors (diagnostics also stay in ``diags``)."""
    d = diags if diags is not None else DiagnosticList()
    source = str(path) if path is not None else "<memory>"
    base_dir = path.parent if path is not None else Path.cwd()
    base_doc = unshare(base_doc)
    overrides = None if overrides is None else unshare(overrides)
    if bind != "none":
        schema_diagnostics(base_doc, source, d)  # 格式錯的文件不進行綁定 / never bind a malformed document
        d.raise_if_errors()
    embed_s_parameters(base_doc, base_dir, source, d)
    d.raise_if_errors()
    if bind != "none":
        drawing = base_doc
        base_doc = bind_document(drawing, d, source, use_pack=bind == "pack")
        d.raise_if_errors()
        if base_doc is not drawing:
            base_doc[DATA_PACK_KEY]["drawing_hash"] = sha256_of(_design_view(drawing))
    doc = copy.deepcopy(base_doc)
    parsed = parse_document(
        doc,
        source=source,
        base_dir=base_dir,
        preset=preset,
        overrides=overrides,
        now=now or _utcnow(),
        diags=d,
    )
    d.raise_if_errors()
    dev = Device(
        parsed, path=path, base_doc=base_doc, preset=preset, overrides=overrides, diagnostics=tuple(d.items)
    )
    for ov in dev.fabrication_overlays:
        _check_design_hash(dev, ov, d)
    d.raise_if_errors()
    dev.diagnostics = tuple(d.items)
    dev.reference_time = now
    return dev


def load_device(
    path: str | Path,
    preset: str | None = None,
    overrides: Mapping[str, Any] | None = None,
    *,
    now: _dt.datetime | None = None,
    bind: BindMode = "pack",
) -> Device:
    """載入並驗證 QHDL 裝置（spec §6.6）。有錯誤時拋出 QHDLValidationError；警告存於
    ``device.diagnostics``。
    Load and validate a QHDL device (spec §6.6). Raises QHDLValidationError on errors; warnings are
    kept in ``device.diagnostics``.

    Args:
        path: ``*.qhdl.yaml`` 路徑 / path.
        preset: ``presets`` 中的名稱 / name in ``presets``.
        overrides: 額外的點路徑 overrides / extra dotted-path overrides.
        now: 判斷校正過期用的時間（預設現在）/ time used for staleness checks (default: now).
        bind: 是否套用作用中的資料包（:data:`BindMode`）；run bundle 已記錄當時的值，重新載入不再解析 /
            whether to apply the active data pack; a document that recorded its values is never re-bound.
    """
    p = Path(path)
    diags = DiagnosticList()
    base = load_document(p, diags)
    diags.raise_if_errors()
    return _build(base, p, preset, overrides, now, diags, bind=bind)


def device_from_mapping(
    doc: Mapping[str, Any],
    preset: str | None = None,
    overrides: Mapping[str, Any] | None = None,
    *,
    now: _dt.datetime | None = None,
    base_dir: Path | None = None,
) -> Device:
    """由記憶體中的 QHDL 文件建立裝置（測試與程式產生的裝置用）。
    Build a device from an in-memory QHDL document (for tests and generated devices)."""
    path = (base_dir / "<memory>.qhdl.yaml") if base_dir is not None else None
    return _build(copy.deepcopy(dict(doc)), path, preset, overrides, now, bind="explicit")


def validate_qhdl(path: str | Path, *, now: _dt.datetime | None = None) -> list[Diagnostic]:
    """回傳 QHDL 檔的全部診斷（不拋出例外），包含 overlay、realize(0) 與每個 preset 的檢查（preset 只列錯誤，
    位置以 ``presets[<名稱>]`` 開頭）。
    Return every diagnostic of a QHDL file (never raises), including overlay and realize(0) checks and
    every preset (errors only, their location starts with ``presets[<name>]``)."""
    p = Path(path)
    diags = DiagnosticList()
    base = load_document(p, diags)
    if diags.errors:
        return diags.items
    try:
        dev = _build(base, p, None, None, now, diags, bind="pack")
    except QHDLValidationError:
        return _dedupe(diags.items)
    inst = dev.instance_overlays[0] if dev.instance_overlays else None
    _check_calibration_targets(dev, diags)
    rd = _realize(dev, 0, inst, diags)
    for cal in dev.calibration_overlays:
        if cal.applies_to_instance in (None, rd.instance_id):
            rd = rd._with_calibration(cal, now or _utcnow(), diags)
    for name in dev._base_doc.get("presets") or {}:
        sub = DiagnosticList()
        with contextlib.suppress(QHDLValidationError):
            _build(dev._base_doc, p, name, None, now, sub)
        known = {(d.code, d.message_en) for d in diags.items}
        diags.extend(
            [
                replace(d, location=f"presets[{name}] {d.location}")
                for d in sub.errors
                if (d.code, d.message_en) not in known
            ]
        )
    return _dedupe(diags.items)


def _dedupe(items: list[Diagnostic]) -> list[Diagnostic]:
    # 去除重複（device 診斷已在 diags 中）/ de-duplicate
    seen: set[tuple[str, str, str]] = set()
    out: list[Diagnostic] = []
    for d in items:
        key = (d.code, d.location, d.message_en)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out

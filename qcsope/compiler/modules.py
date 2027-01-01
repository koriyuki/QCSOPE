"""FBQC 模組清單與模組 instrument（spec §10.5–§10.8）/ FBQC module inventory and module instruments.

裝置的 ``fbqc`` 區塊列出每種模組的原型元件群組與實體數量；實體副本視為相同（「相同副本」近似，
記錄於 provenance）。本模組提供：
The device's ``fbqc`` block lists the prototype component groups and copy counts of each module
kind; copies are treated as identical (the "identical copies" approximation, recorded in provenance).
This module provides:

* :class:`FBQCInventory`：解析後的清單（資源檢查、延遲線長度、feed-forward 電子鏈）/ the parsed
  inventory.
* :class:`ModuleInstruments`：由 T0 萃取的製備、fusion 與量測 instrument（含 P5 控制合成：MZI 加熱
  功率以 :func:`~qcsope.compiler.synthesis.synthesize_mzi` 反解，EO 電壓以校正的 V_π 反解）。
  T0-extracted preparation, fusion and measurement instruments, with P5 control synthesis.

控制合成永遠使用控制系統所知的模型（``known``）；instrument 由 ``rd``（模擬時為真實裝置，
成本模型時為已知模型）萃取。
Control synthesis always uses the control system's model (``known``); instruments come from ``rd``
(the true device when simulating, the known model in the cost model).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol, TypeVar, cast

import numpy as np

from qcsope.channels.extraction import CacheDir, Instrument, extract_measurement, extract_rotation
from qcsope.channels.generators import resource_state
from qcsope.channels.primitives import (
    P1_PRIMITIVES,
    InstrumentFamily,
    PreparationFamily,
    PreparationInstrument,
    PrimitiveRef,
    environment_changes_primitive,
    extract_instrument,
    extract_preparation,
    instrument_interpolation_error,
)
from qcsope.compiler.layout import _DETECTOR_TYPES as DETECTOR_TYPES
from qcsope.compiler.layout import _SOURCE_TYPES
from qcsope.compiler.synthesis import synthesize_eo_pm, synthesize_mzi
from qcsope.engines.t0.network import check_overrides
from qcsope.errors import CompileError, PhysicsError
from qcsope.hardware import RealizedDevice, RuntimeState
from qcsope.jsontypes import JSONObject
from qcsope.physics import EnvironmentSample, build_component, component_params
from qcsope.physics.base import ModeTransfer
from qcsope.physics.electronics import FeedForwardTiming, device_feedforward
from qcsope.physics.env_model import EnvironmentModel, with_crosstalk
from qcsope.physics.environment import (
    OneOverFProcess,
    OUProcess,
    StaticGaussianProcess,
    TabulatedPSDProcess,
    TelegraphProcess,
)
from qcsope.physics.models import source_wavelength

__all__ = ["FBQCInventory", "ModuleInstruments", "inventory"]

C_LIGHT = 299_792_458.0
#: 跨實例的萃取快取（鍵含 ``simulation_hash``）/ cross-instance extraction cache keyed by ``simulation_hash``.
_SHARED: dict[tuple[str, ...], Any] = {}
_SHARED_MAX = 256


def _shared(key: tuple[str, ...], make: Any) -> Any:
    if key not in _SHARED:
        if len(_SHARED) >= _SHARED_MAX:
            _SHARED.pop(next(iter(_SHARED)))
        _SHARED[key] = make()
    return _SHARED[key]


MEAS_KINDS = ("mx_static", "mx_eo", "mz")
#: 環境軸的端點（±4σ）與名義值之差不超過此值時不展開（差計入內插誤差）/ an environment axis whose
#: end points (±4σ) differ from nominal by no more than this is not expanded (the difference joins
#: the interpolation error)
ENV_AXIS_TOL = 1e-9
#: 環境網格的萃取點上限（超過時粗化非泵浦軸）/ cap on extraction points of an environment grid
MAX_FAMILY_GRID = 125


def _prep_distance(a: PreparationInstrument, b: PreparationInstrument) -> float:
    return float(
        max(
            np.abs(a.state_given_herald - b.state_given_herald).max(),
            abs(a.herald_prob - b.herald_prob),
            abs(a.false_herald_fraction - b.false_herald_fraction),
        )
    )


def _instrument_distance(a: Instrument, b: Instrument) -> float:
    return max((float(np.max(np.abs(a.choi(m) - b.choi(m)))) for m in a.outcomes), default=0.0)


def _prep_family(
    axes: Mapping[str, np.ndarray],
    grid: tuple[PreparationInstrument, ...],
    err: float,
    base: EnvironmentSample,
) -> PreparationFamily:
    return PreparationFamily(axes, grid, err, base)


_T = TypeVar("_T")
_T_co = TypeVar("_T_co", covariant=True)


class _Evaluable(Protocol[_T_co]):
    """有 ``at(env)`` 的環境 family / an environment family with ``at(env)``."""

    def at(self, env: EnvironmentSample) -> _T_co: ...


@dataclass(frozen=True, slots=True)
class DelayLine:
    component: str
    count: int
    length_m: float
    group_index: float

    @property
    def delay_s(self) -> float:
        return self.group_index * self.length_m / C_LIGHT


@dataclass(frozen=True, slots=True)
class FBQCInventory:
    """裝置 ``fbqc`` 區塊 / the device's ``fbqc`` block."""

    generators: Mapping[str, tuple[str, int]]
    fusion: Mapping[str, tuple[str, int]]
    measurement: Mapping[str, tuple[tuple[str, ...], int]]
    switch: tuple[str, int] | None
    delay_lines: tuple[DelayLine, ...]
    feedforward: Mapping[str, tuple[str, str]]
    generator_config: Mapping[str, JSONObject] = field(default_factory=dict)
    #: 每種模組（``generators.<kind>`` 等）：每份需要的探測器數，與探測器齊全的可用份數 / per module
    #: kind: detectors each copy needs, and the copies whose prototype has all of them.
    detectors: Mapping[str, tuple[int, int]] = field(default_factory=dict)

    def counts(self) -> dict[str, dict[str, int]]:
        """資源檢查用的數量表 / counts for :func:`~qcsope.compiler.fusion.check_resources`.

        ``detectors.<模組>`` = 可用份數 × 每份的探測器數；缺探測器的原型不能量測，其副本不計 /
        usable copies × detectors per copy; copies of a prototype missing a detector cannot read out."""
        out = {
            "generators": {k: n for k, (_, n) in self.generators.items()},
            "fusion": {k: n for k, (_, n) in self.fusion.items()},
            "measurement": {k: n for k, (_, n) in self.measurement.items()},
            "switch": {"switch": self.switch[1] if self.switch else 0},
        }
        out["detectors"] = {key: need * usable for key, (need, usable) in self.detectors.items()}
        return out

    def fusion_primitive(self, kind: str) -> str:
        """fusion 種類 ``kind`` 的原型 / the primitive of the fusion kind ``kind``.

        Raises:
            ValueError: 裝置沒有這種 fusion 模組 / the device has no fusion module of that kind.
        """
        if kind not in self.fusion:
            raise ValueError(
                f"裝置沒有 {kind!r} fusion 模組（可用：{', '.join(sorted(self.fusion)) or '無'}）/ the device has no "
                f"fusion module {kind!r} (available: {', '.join(sorted(self.fusion)) or 'none'})"
            )
        return self.fusion[kind][0]

    def detectors_per_module(self, key: str) -> int:
        """一份 ``key`` 模組需要的探測器數 / detectors one copy of module ``key`` needs."""
        return self.detectors[key][0] if key in self.detectors else 0


def inventory(rd: RealizedDevice) -> FBQCInventory:
    """解析 ``fbqc`` 區塊 / parse the ``fbqc`` block.

    Raises:
        CompileError: COMP-E020，裝置沒有 FBQC 模組（多 qubit 電路無可行實作）/ no FBQC modules;
            COMP-E010，FBQC 路線目前只支援 dual-rail 編碼 / the FBQC route supports dual-rail only.
    """
    raw = rd.device.raw.get("fbqc")
    encoding = str(((rd.device.raw.get("device") or {}).get("encoding") or {}).get("primary", "dual_rail"))
    if encoding != "dual_rail":
        raise CompileError(
            "COMP-E010",
            f"FBQC 路線只支援 dual-rail 編碼，裝置為 '{encoding}'",
            f"the FBQC route supports dual-rail encoding only; the device uses '{encoding}'",
            "把 device.encoding.primary 改成 dual_rail；偏振編碼的裝置只能執行單 qubit 電路",
            "set device.encoding.primary to dual_rail; a device with another encoding runs single-qubit "
            "circuits only",
        )
    if not isinstance(raw, Mapping):
        raise CompileError(
            "COMP-E020",
            "裝置沒有 fbqc 模組清單，無法以 MBQC/FBQC 路線實作（多 qubit 閘需要 fusion 網路）",
            "the device has no fbqc module inventory, so the MBQC/FBQC route is unavailable (multi-qubit "
            "gates need a fusion network)",
            "使用含 fbqc 區塊的裝置，例如 devices/photonic/p2_fbqc_small.qhdl.yaml",
            "use a device with an fbqc block, e.g. devices/photonic/p2_fbqc_small.qhdl.yaml",
        )
    # ``plugin`` 產生器（CP14）以 "plugin:<名稱>" 記錄，設定放在 generator_config / plugin generators
    gens = {
        k: (str(v["primitive"]) if "primitive" in v else f"plugin:{v['plugin']}", int(v["count"]))
        for k, v in (raw.get("generators") or {}).items()
    }
    gen_cfg = {
        k: dict(v.get("config") or {}) for k, v in (raw.get("generators") or {}).items() if "plugin" in v
    }
    fus = {k: (str(v["primitive"]), int(v["count"])) for k, v in (raw.get("fusion") or {}).items()}
    meas = {k: (tuple(v["modules"]), int(v["count"])) for k, v in (raw.get("measurement") or {}).items()}
    sw = raw.get("switch")
    lines = []
    for d in raw.get("delay_lines") or []:
        cid = str(d["component"])
        length = rd.resolve(f"{cid}.length").value_si
        try:
            ng = rd.resolve(f"{cid}.group_index").value_si
        except Exception:
            ng = 1.468
        lines.append(DelayLine(cid, int(d["count"]), length, ng))
    ff = {k: (str(v["tagger"]), str(v["controller"])) for k, v in (raw.get("feedforward") or {}).items()}
    return FBQCInventory(
        gens,
        fus,
        meas,
        (str(sw["component"]), int(sw["count"])) if isinstance(sw, Mapping) else None,
        tuple(sorted(lines, key=lambda x: x.length_m)),
        ff,
        gen_cfg,
        _detector_inventory(rd, gens, fus, meas),
    )


def _primitive_detectors(prim: str) -> tuple[str, ...]:
    """基元的讀數探測器，含 boosted fusion 輔助態產生器的預告探測器 / the primitive's detectors, plus the
    herald detectors of a boosted fusion's ancilla generator."""
    ref = P1_PRIMITIVES[prim]
    extra = P1_PRIMITIVES[ref.ancilla_state].detectors if ref.ancilla_state in P1_PRIMITIVES else ()
    return (*ref.detectors, *extra)


def _primitive_parts(prim: PrimitiveRef | str) -> tuple[str, ...]:
    """基元的所有元件，含輔助態產生器的 / every component of a primitive, its ancilla generator's included."""
    ref = P1_PRIMITIVES[prim] if isinstance(prim, str) else prim
    extra = P1_PRIMITIVES[ref.ancilla_state].components if ref.ancilla_state in P1_PRIMITIVES else ()
    return (*ref.components, *extra)


def _detector_inventory(
    rd: RealizedDevice,
    gens: Mapping[str, tuple[str, int]],
    fus: Mapping[str, tuple[str, int]],
    meas: Mapping[str, tuple[tuple[str, ...], int]],
) -> dict[str, tuple[int, int]]:
    """每種模組：每份需要的探測器數與探測器齊全的可用份數（COMP-E030，spec §10.5）。
    Per module kind: detectors per copy and the usable copies with complete detectors (COMP-E030)."""
    comps = rd.device.components

    def complete(ids: Sequence[str]) -> bool:
        return all(c in comps and comps[c].type in DETECTOR_TYPES for c in ids)

    out: dict[str, tuple[int, int]] = {}
    for group, table in (("generators", gens), ("fusion", fus)):
        for kind, (prim, n) in table.items():
            if prim in P1_PRIMITIVES:  # plugin 產生器自行管理探測器 / plugins manage their own
                dets = _primitive_detectors(prim)
                out[f"{group}.{kind}"] = (len(dets), n if complete(dets) else 0)
    for kind, (protos, n) in meas.items():
        # 副本依序輪流使用所有原型，任一原型缺探測器即無法排程 / copies cycle through every prototype,
        # so one prototype with a missing detector makes the kind unusable
        ok = all(complete((f"{p}_d0", f"{p}_d1")) for p in protos)
        out[f"measurement.{kind}"] = (2, n if ok else 0)
    return out


def _opt(rd: RealizedDevice, path: str, default: float = 0.0) -> float:
    try:
        return float(rd.resolve(path).value_si)
    except Exception:
        return default


def _transmission(
    rd: RealizedDevice,
    cid: str,
    wavelength_m: float,
    env: EnvironmentSample,
    port: int = 0,
) -> float:
    """元件在 ``env`` 下的功率透射 |S_00|² / power transmission of a component in ``env``."""
    act = build_component(rd, cid).derive_dynamics(component_params(rd, cid), env, wavelength_m)
    assert isinstance(act, ModeTransfer)
    return float(abs(act.matrix[port, port]) ** 2)


class ModuleInstruments:
    """FBQC 模組的 instrument 提供者（含快取）/ instrument provider for FBQC modules (cached).

    Args:
        rd: 萃取 instrument 的裝置 / device the instruments are extracted from；屬性 ``rd`` 已含 ``overrides`` /
            the attribute ``rd`` includes ``overrides``.
        known: 控制合成用的模型（預設 ``rd.known()``）/ model for control synthesis.
        env_points: 晶片溫度內插網格點數（±4σ）/ chip-temperature interpolation grid points (±4σ).
        overrides: 元件 → 參數 → SI 值，作用在萃取上（noise budget 的理想化）/ per-component SI
            parameter overrides applied to every extraction (noise-budget idealization).
        cache_dir: 萃取的磁碟快取目錄（spec §9.3 步驟 5；``None`` = 預設目錄，``False`` 不快取）/ disk
            cache of the extractions (None: the default directory, False: off).
        environment: 固定的環境：所有萃取都在此環境下進行，隨機環境過程（泵浦漂移、晶片溫度…）視為
            不存在 / a fixed environment: every extraction uses it and the stochastic environment
            processes (pump drift, chip temperature, …) are treated as absent.
    """

    def __init__(
        self,
        rd: RealizedDevice,
        known: RealizedDevice | None = None,
        wavelength_m: float | None = None,
        env_points: int = 5,
        overrides: Mapping[str, Mapping[str, float]] | None = None,
        cache_dir: CacheDir = None,
        held_controls: Mapping[str, float] | None = None,
        environment: EnvironmentSample | None = None,
    ) -> None:
        # 所有讀裝置的程式（instrument、環境過程、延遲線、時序）都用含覆寫的同一個實體 / everything that reads
        # the device (instruments, environment processes, delay lines, timing) uses one instance, overrides
        # included
        check_overrides(rd, overrides)
        rd = self.rd = rd.with_run_overrides(overrides)
        self._rd_key = rd.simulation_hash()
        self.cache_dir = cache_dir
        # 其他模組加熱器的控制量（跨模組熱串擾，§7.4）；None = 各模組停在角度 0 的偏壓
        # other modules' heater settings (cross-module thermal crosstalk); None = each at its angle-0 bias
        self.held_controls = None if held_controls is None else dict(held_controls)
        if int(env_points) < 2:
            # 環境 family 需要至少 2 個格點才能內插並估內插誤差 / an environment family needs at least
            # two grid points to interpolate and estimate the interpolation error
            raise ValueError(f"env_points must be ≥ 2 (got {env_points}) / env_points 至少為 2")
        self.overrides = {c: dict(v) for c, v in rd.run_overrides.items()}
        self._ov_key = ""
        self.known = known if known is not None else rd.known()
        self.inv = inventory(rd)
        # 光子的實際波長，與控制系統以為的波長（合成控制量用）/ the photons' actual wavelength and the one the
        # control system assumes when it synthesizes controls
        self.wavelength_m = wavelength_m if wavelength_m is not None else source_wavelength(rd)
        self.known_wavelength_m = wavelength_m if wavelength_m is not None else source_wavelength(self.known)
        self.env_model = EnvironmentModel.from_device(rd)
        self._env_nominal = self.env_model.nominal()
        self.fixed_environment = environment
        if environment is not None:
            self.env_model = replace(self.env_model, processes=(), stds={})
            if environment.key() != self._env_nominal.key():
                self._env_nominal = environment
                self._ov_key += repr(environment.key())  # 行程內快取的 key / the in-process cache key
        self.env_points = env_points
        self._trims: dict[str, float] | None = None
        self._heat: dict[str, float] | None = None
        # 串擾溫升與修正值都由控制模型決定，不同的控制模型不得共用行程內快取 / heat and trims follow from the
        # control model, so different control models must not share the in-process cache
        self._ov_key += repr((self.known.simulation_hash(), sorted((self.held_controls or {}).items())))
        self._prep: dict[str, PreparationInstrument] = {}
        self._fus: dict[str, Instrument] = {}
        self._meas: dict[tuple[str, int, float], Instrument] = {}
        self._fam: dict[tuple[Any, ...], Any] = {}  # InstrumentFamily | PreparationFamily
        self._ctrl: dict[tuple[str, int, float], dict[str, float]] = {}
        self._ctrl_res: dict[tuple[str, int, float], float] = {}
        self._xsyn: dict[str, Any] = {}
        self._ff: dict[str, FeedForwardTiming] = {}
        # 每個 family 最近一次的 (環境樣本, 結果)：同一條軌跡內重複的模組不重算 / the last (environment
        # sample, result) per family: repeated modules within one trajectory are not recomputed
        self._at_last: dict[tuple[Any, ...], tuple[EnvironmentSample, Any]] = {}

    # -- inventory helpers -------------------------------------------------------------------------
    def module_prefix(self, kind: str, copy: int = 0) -> str:
        mods, _ = self.inv.measurement[kind]
        return mods[copy % len(mods)]

    def n_prototypes(self, kind: str) -> int:
        return len(self.inv.measurement[kind][0]) if kind in self.inv.measurement else 0

    def photon_sources(self) -> tuple[str, ...]:
        """模組實際使用的光源元件（PIR ``trigger_source`` 目標，spec §11）/ the photon-source components the
        modules actually use (the PIR ``trigger_source`` targets).

        原語的 ``source`` 與附屬光子的 ``ancilla_source``；plugin 產生器讀 ``config.source``，沒有時取裝置上
        所有光源元件 / primitive ``source`` and ancilla sources; plugin generators read ``config.source``,
        falling back to every source component of the device.
        """
        found: set[str] = set()
        comps = self.rd.device.components
        for kind, (prim, _) in self.inv.generators.items():
            if prim.startswith("plugin:"):
                src = self.inv.generator_config.get(kind, {}).get("source")
                if src is not None:
                    found.add(str(src))
                else:
                    found.update(c for c, comp in comps.items() if comp.type in _SOURCE_TYPES)
            elif P1_PRIMITIVES[prim].source is not None:
                found.add(str(P1_PRIMITIVES[prim].source))
        for prim, _ in self.inv.fusion.values():
            ref = P1_PRIMITIVES[prim]
            if ref.ancillas and ref.source is not None:
                found.add(ref.source)
        missing = sorted(c for c in found if c not in comps)
        if missing:
            raise CompileError(
                "COMP-E020",
                f"FBQC 模組參照不存在的光源：{', '.join(missing)}",
                f"the FBQC modules refer to missing photon sources: {', '.join(missing)}",
                f"在 components: 加入名為 {', '.join(missing)} 的光源，或改正 fbqc 區塊中 source 的名稱",
                f"add sources named {', '.join(missing)} under components:, or correct the source names in "
                "the fbqc block",
            )
        return tuple(sorted(found))

    # -- preparations and fusions --------------------------------------------------------------------
    def preparation(self, kind: str, env: Any = None) -> PreparationInstrument:
        """資源態製備。給定環境樣本時，以作用在此產生器元件上的每個共享環境過程（泵浦漂移、晶片溫度、
        量子點頻譜擴散／調諧殘差／閃爍、振動…，§7.16）為軸的網格多線性內插（§9.6，
        :class:`PreparationFamily`）；否則為名義環境（含低溫 ε）。
        Resource-state preparation; with an environment sample it is interpolated on a grid whose
        axes are every shared environment process acting on the generator's components (pump drift,
        chip temperature, QD spectral diffusion / tuning residual / blinking, vibration…, §7.16),
        otherwise the nominal environment (with the cryo ε)."""
        if env is not None:
            fam = self.preparation_family(kind)
            if fam is not None:
                return self._at(("prep", kind), fam, env)
        return self._nominal_preparation(kind)

    def _at(self, key: tuple[Any, ...], fam: _Evaluable[_T], env: EnvironmentSample) -> _T:
        """``fam.at(env)``，同一個環境樣本物件（一條軌跡）重複使用上次的結果 / ``fam.at(env)``, reusing the
        last result for the same environment-sample object (one trajectory)."""
        last = self._at_last.get(key)
        if last is not None and last[0] is env:
            return cast(_T, last[1])
        out = fam.at(env)
        self._at_last[key] = (env, out)
        return out

    def preparation_family(self, kind: str) -> PreparationFamily | None:
        """環境過程網格上的製備 family；可忽略的軸（±4σ 端點與名義值之差 ≤ ``ENV_AXIS_TOL``）不展開，
        其差計入內插誤差。內插誤差以中央網格格的中心直接萃取估計 / the preparation family on the
        environment-process grid. Negligible axes (end point within ``ENV_AXIS_TOL`` of nominal) are
        not expanded and their difference joins the interpolation error, estimated by a direct
        extraction at the centre of the central cell."""
        key = ("prep_family", kind, 0, 0.0)
        if key not in self._fam:
            gen = self.inv.generators[kind][0]
            if gen.startswith("plugin:"):
                name = gen.split(":", 1)[1]
                cfg = self.inv.generator_config.get(kind, {})
                comps: tuple[str, ...] = tuple(self.rd.device.components)

                def at(vals: Mapping[str, float]) -> PreparationInstrument:
                    return resource_state(self.rd, name, cfg, self.processes_env(vals))

            else:
                prim = P1_PRIMITIVES[gen]
                comps = (*prim.components, *((prim.source,) if prim.source else ()))

                def at(vals: Mapping[str, float]) -> PreparationInstrument:
                    return self._extract_preparation(prim, self.processes_env(vals))

            self._fam[key] = self._build_family(
                comps,
                at,
                _prep_distance,
                _prep_family,
                lambda: self._nominal_preparation(kind),
                None if gen.startswith("plugin:") else self._env_changes(P1_PRIMITIVES[gen]),
            )
        out: PreparationFamily | None = self._fam[key]
        return out

    def _build_family(
        self,
        components: Sequence[str],
        at: Any,
        distance: Any,
        make: Any,
        nominal_of: Any,
        changes: Any = None,
    ) -> Any:
        """環境過程網格上的 family（instrument 或製備共用）/ a family on the environment-process grid.

        Args:
            at: 過程值 → 該環境下直接萃取的結果 / process values → a direct extraction there.
            distance: (a, b) → 兩個結果的最大差 / the max difference of two results.
            make: (axes, grid, error) → family。
            nominal_of: () → 名義環境的結果（共用快取）/ the nominal result (shared cache).
            changes: 可選 (過程值) → 是否改變萃取用到的元件動作；False 時該端點與名義值逐位元相同，
                不必萃取 / optional: whether the process values change any component action the
                extraction uses; False means that end point is bit-identical to nominal (no extraction).
        Returns:
            family；裝置沒有作用在這些元件上的過程時為 None / None when no process acts on them.
        """
        axes_all = self.env_axes(components)
        if not axes_all:
            return None
        nominal = nominal_of()
        axes: dict[str, np.ndarray] = {}
        neglected = 0.0

        def end(vals: Mapping[str, float]) -> float:
            if changes is not None and not changes(vals):
                return 0.0
            return float(distance(at(vals), nominal))

        for name, grid in axes_all.items():
            probe = max(end({name: float(grid[0])}), end({name: float(grid[-1])}))
            if probe > ENV_AXIS_TOL:
                axes[name] = grid
            else:
                neglected = max(neglected, probe)
        while math.prod(len(g) for g in axes.values()) > MAX_FAMILY_GRID:
            # 粗化最長的非泵浦軸（保留端點）/ coarsen the longest non-pump axis (end points kept)
            name = max(
                (n for n in axes if n != "pump_power_factor" and len(axes[n]) > 2), key=lambda n: len(axes[n])
            )
            g = axes[name]
            axes[name] = np.linspace(float(g[0]), float(g[-1]), max(2, (len(g) + 1) // 2))
        names = list(axes)
        combos = list(itertools.product(*(axes[n] for n in names)))
        insts = tuple(at(dict(zip(names, (float(x) for x in c), strict=True))) for c in combos) or (nominal,)
        # 環境樣本缺某軸時取該過程的名義值（亮態、平均值）/ a sample without an axis key takes the
        # process's nominal value (bright state, mean)
        base = self.processes_env(self.process_nominals(names))
        fam = make(axes, insts, 0.0, base)
        if names:
            mid = {}
            discrete = self.discrete_processes()
            for n in names:
                g = axes[n]
                if n in discrete:  # 二態過程只取網格值 / two-state processes only take grid values
                    mid[n] = float(g[-1])
                    continue
                k = len(g) // 2 if len(g) > 2 else 0
                mid[n] = 0.5 * float(g[k] + g[min(k + 1, len(g) - 1)])
            err = distance(fam.at(self.processes_env(mid)), at(mid))
        else:
            err = 0.0
        return replace(fam, interpolation_error=max(err, neglected))

    def _env_changes(self, prim: PrimitiveRef) -> Any:
        """(過程值) → 是否改變基元萃取用到的元件動作 / whether process values change the primitive."""

        def changes(vals: Mapping[str, float]) -> bool:
            return environment_changes_primitive(
                self.rd,
                prim,
                self._heated(self.processes_env(vals)),
                reference=self._heated(self._env_nominal),
                wavelength_m=self.wavelength_m,
                actuators=self._trims_of(prim),
            )

        return changes

    def env_axes(self, components: Sequence[str]) -> dict[str, np.ndarray]:
        """作用在 ``components`` 上的共享環境過程 → 網格（高斯類 ±4σ；泵浦用 2·env_points − 1 點；
        閃爍為 {0, 1}）/ the shared processes acting on the components → their grids."""
        out: dict[str, np.ndarray] = {}
        for proc in self.env_model.processes:
            if not any(proc.affects_component(c) for c in components) and "*" not in proc.affects:
                continue
            if isinstance(proc, TelegraphProcess):
                if 0.0 < proc.on_fraction < 1.0:
                    out[proc.name] = np.array([0.0, 1.0])
                continue
            if isinstance(proc, OUProcess | StaticGaussianProcess):
                mu, sd = float(proc.mean), float(proc.std)
            elif isinstance(proc, OneOverFProcess | TabulatedPSDProcess):
                mu, sd = 0.0, float(proc.rms)
            else:
                continue
            if sd <= 0.0:
                continue
            n = 2 * self.env_points - 1 if proc.name == "pump_power_factor" else self.env_points
            lo = mu - 4.0 * sd
            if proc.name == "pump_power_factor":
                lo = max(1e-3, lo)  # 泵浦功率為正 / pump power is positive
            out[proc.name] = np.linspace(lo, mu + 4.0 * sd, n)
        return out

    def discrete_processes(self) -> frozenset[str]:
        """只取網格值的二態過程（閃爍）/ two-state processes that only take grid values (blinking)."""
        return frozenset(p.name for p in self.env_model.processes if isinstance(p, TelegraphProcess))

    def process_nominals(self, names: Sequence[str]) -> dict[str, float]:
        """過程的名義值：高斯類為平均、閃爍為亮態（1）/ nominal process values: the mean, or on (1)."""
        out: dict[str, float] = {}
        for proc in self.env_model.processes:
            if proc.name in names:
                if isinstance(proc, TelegraphProcess):
                    out[proc.name] = 1.0
                elif isinstance(proc, OUProcess | StaticGaussianProcess):
                    out[proc.name] = float(proc.mean)
                else:
                    out[proc.name] = 0.0
        return out

    def processes_env(self, values: Mapping[str, float]) -> EnvironmentSample:
        """共享過程取指定值的環境樣本（其他鍵為名義值）/ an environment with the given process values."""
        vals = {k: float(np.ravel(v)[0]) for k, v in self._env_nominal.values.items()}
        for name, value in values.items():
            vals[name] = float(value)
            for alias, source in self.env_model.aliases.items():
                if source == name:  # 桌上型裝置的晶片溫度 = 室溫 / tabletop: the chip is at room temperature
                    vals[alias] = float(value)
            for proc in self.env_model.processes:
                if proc.name == name:
                    for cid in proc.affects:
                        if cid != "*" and not cid.startswith(name.split(".", 1)[0] + "."):
                            vals[f"{cid}.{name}"] = float(value)
        return EnvironmentSample.of(vals)

    # -- shared physical state of the module extractions ----------------------------------------------
    def _extract_preparation(self, prim: PrimitiveRef, env: EnvironmentSample) -> PreparationInstrument:
        return extract_preparation(
            self.rd,
            prim,
            env=self._heated(env),
            wavelength_m=self.wavelength_m,
            cache_dir=self.cache_dir,
            actuators=self._trims_of(prim),
        )

    def _extract_fusion(self, prim: PrimitiveRef, env: EnvironmentSample) -> Instrument:
        return extract_instrument(
            self.rd,
            prim,
            env=self._heated(env),
            wavelength_m=self.wavelength_m,
            cache_dir=self.cache_dir,
            actuators=self._trims_of(prim),
        )

    def _shifter_trims(self) -> dict[str, float]:
        """fusion 與產生器模組中相移器實際送出的相位指令：QHDL 的目標減去控制系統所知的靜態相位（校正的
        offset、晶片溫度），與 ``mx_static`` 的相移器相同。沒有靜態相位的不列出。
        The phase commands really sent to the shifters of the fusion and generator modules: the QHDL target
        minus the static phase the control system knows (calibrated offset, chip temperature), as for the
        shifter of ``mx_static``. Shifters without a static phase are left out."""
        if self._trims is None:
            prims = [p for p, _ in (*self.inv.fusion.values(), *self.inv.generators.values())]
            rt = self.rd.device.runtime_state()
            comps = self.rd.device.components
            self._trims = {}
            for cid in sorted({c for p in prims if p in P1_PRIMITIVES for c in _primitive_parts(p)}):
                path = f"{cid}.target_phase"
                # 直接以功率驅動的相移器沒有相位指令可修正 / one driven by a power has no command to trim
                if cid not in comps or comps[cid].type != "thermo_optic_phase_shifter" or not rt.has(path):
                    continue
                off = self._static_phase(cid, "target_phase")
                if off != 0.0:
                    self._trims[path] = (rt.get(path) - off) % (2 * math.pi)
        return self._trims

    def _trims_of(self, prim: PrimitiveRef) -> dict[str, float]:
        parts = set(_primitive_parts(prim))
        return {k: v for k, v in self._shifter_trims().items() if k.partition(".")[0] in parts}

    def _heated(self, env: EnvironmentSample) -> EnvironmentSample:
        """``env`` 加上維持通電的加熱器造成的溫升（跨模組熱串擾，spec §7.4）/ ``env`` plus the temperature rises
        caused by the heaters that stay powered (cross-module thermal crosstalk)."""
        if not self.rd.crosstalk_links():
            return env
        return with_crosstalk(self.rd, self._held_runtime(None), env, self.wavelength_m)

    def _nominal_preparation(self, kind: str) -> PreparationInstrument:
        if kind not in self._prep and self.inv.generators[kind][0].startswith("plugin:"):
            name = self.inv.generators[kind][0].split(":", 1)[1]
            cfg = self.inv.generator_config.get(kind, {})
            self._prep[kind] = _shared(
                ("plugin", self._rd_key, name, repr(sorted(cfg.items())), self._ov_key),
                lambda: resource_state(self.rd, name, cfg, self._env_nominal),
            )
        if kind not in self._prep:
            prim = self.inv.generators[kind][0]
            self._prep[kind] = _shared(
                ("prep", self._rd_key, prim, repr(self.wavelength_m), self._ov_key),
                lambda: self._extract_preparation(P1_PRIMITIVES[prim], self._env_nominal),
            )
        return self._prep[kind]

    def fusion(self, kind: str, env: Any = None) -> Instrument:
        """fusion instrument。給定環境樣本時，以作用在 fusion 模組元件上的每個共享環境過程為軸的網格
        多線性內插（§9.6）；否則為名義環境。
        Fusion instrument; with an environment sample it is interpolated on a grid over every shared
        environment process acting on the fusion module's components (§9.6), else nominal."""
        fam = self.fusion_family(kind) if env is not None else None
        if fam is not None:
            return self._at(("fusion", kind), fam, env)
        if kind not in self._fus:
            prim = self.inv.fusion_primitive(kind)
            self._fus[kind] = _shared(
                ("fusion", self._rd_key, prim, repr(self.wavelength_m), self._ov_key),
                lambda: self._extract_fusion(P1_PRIMITIVES[prim], self._env_nominal),
            )
        return self._fus[kind]

    def fusion_at(self, kind: str, env: EnvironmentSample) -> Instrument:
        """在指定環境樣本下萃取的 fusion instrument（不內插）/ the fusion instrument extracted in a
        given environment sample (no interpolation)."""
        prim = self.inv.fusion_primitive(kind)
        out: Instrument = _shared(
            ("fusion_at", self._rd_key, prim, repr(self.wavelength_m), self._ov_key, repr(env.key())),
            lambda: self._extract_fusion(P1_PRIMITIVES[prim], env),
        )
        return out

    def process_env(self, name: str, value: float) -> EnvironmentSample:
        """共享過程 ``name`` 取值 ``value`` 的環境樣本（其他鍵為名義值）/ an environment with the shared
        process ``name`` at ``value``."""
        return self.processes_env({name: value})

    def pump_drift_std(self) -> float:
        """泵浦功率因子的標準差（無泵浦漂移時為 0）/ std of the shared pump-power factor (0 if none)."""
        for proc in self.env_model.processes:
            if proc.name == "pump_power_factor":
                return float(proc.std) if isinstance(proc, OUProcess | StaticGaussianProcess) else 0.0
        return 0.0

    def pump_env(self, factor: float) -> EnvironmentSample:
        """泵浦功率因子為 ``factor`` 的環境樣本（其他鍵為名義值）/ an environment with the given pump factor."""
        return self.processes_env({"pump_power_factor": factor})

    def fusion_family(self, kind: str) -> InstrumentFamily | None:
        """環境過程網格上的 fusion instrument family（見 :meth:`preparation_family`）/ the fusion
        instrument family on the environment-process grid."""
        key = ("fusion_family", kind, 0, 0.0)
        if key not in self._fam:
            prim = P1_PRIMITIVES[self.inv.fusion_primitive(kind)]

            def at(vals: Mapping[str, float]) -> Instrument:
                return self._extract_fusion(prim, self.processes_env(vals))

            self._fam[key] = self._build_family(
                (*prim.components, *((prim.source,) if prim.source else ())),
                at,
                _instrument_distance,
                InstrumentFamily.build,
                lambda: self.fusion(kind),
                self._env_changes(prim),
            )
        fam: InstrumentFamily | None = self._fam[key]
        return fam

    # -- measurement modules --------------------------------------------------------------------------
    def _ports(
        self, kind: str, prefix: str
    ) -> tuple[tuple[tuple[str, str], tuple[str, str]], tuple[str, str]]:
        dets = (f"{prefix}_d0", f"{prefix}_d1")
        if kind == "mx_static":
            return ((f"{prefix}_mzi.in0", ""), (f"{prefix}_ps.in", "")), dets
        if kind == "mx_eo":
            return ((f"{prefix}_mzi.in0", ""), (f"{prefix}_pm.in", "")), dets
        return ((f"{prefix}_w0.in", ""), (f"{prefix}_w1.in", "")), dets

    def controls(self, kind: str, angle: float, copy: int = 0) -> dict[str, float]:
        """P5：量測角 → 元件控制量（以已知模型反解）/ measurement angle → component controls.

        XY 平面角 θ：使 (|0⟩ + e^{iθ}|1⟩)/√2 送到 bit 0。``mx_static`` 由 MZI 的兩個加熱功率實現；
        ``mx_eo`` 以 MZI 固定在 X 基底，rail 1 的 EO 相位 −θ（電壓 V = (φ − offset) V_π / π）。
        Angle θ sends (|0⟩ + e^{iθ}|1⟩)/√2 to bit 0. ``mx_static`` uses the MZI's two heater powers;
        ``mx_eo`` fixes the MZI to the X basis and applies an EO phase −θ on rail 1.

        Raises:
            CompileError: COMP-E050（合成未收斂）/ synthesis did not converge.
        """
        # 與 measurement 相同的角度捨入：控制量只由 key 決定，不受哪個呼叫者先來影響（worker 不編譯，續跑從
        # 中間開始，兩者的順序都不同）/ rounded as in ``measurement``, so the controls depend on the key alone
        # and not on who asked first (workers do not compile, and a resumed run starts in the middle)
        a = round(float(angle) % (2 * math.pi), 12)
        key = (kind, copy, a)
        if key in self._ctrl:
            return self._ctrl[key]
        prefix = self.module_prefix(kind, copy)
        ctrl: dict[str, float] = {}
        residual = 0.0
        if kind in ("mx_static", "mx_eo"):
            mzi = f"{prefix}_mzi"
            fv = self.known.device.components[mzi].layer("design").get("control.internal_phase")
            rng = fv.range_si if fv is not None and fv.range_si is not None else (0.0, 0.1)
            syn = self._x_basis(mzi, rng)
            residual = max(residual, float(syn.residual))
            ctrl.update({f"{c}.{f}": v for c, f, v, _u in syn.settings})
            if kind == "mx_static":
                # 以已知模型扣除相移器的靜態相位（傳播相位、晶片溫度）/ subtract the phase shifter's
                # static phase (propagation, chip temperature) predicted by the known model
                off = self._static_phase(f"{prefix}_ps", "target_phase")
                ctrl[f"{prefix}_ps.target_phase"] = math.remainder(-a - off, 2 * math.pi) % (2 * math.pi)
            else:
                pm = f"{prefix}_pm"
                eo = synthesize_eo_pm(self.known, pm, -a, self.known_wavelength_m, env=self._env_nominal)
                residual = max(residual, float(eo.residual))
                ctrl.update({f"{c}.{f}": v for c, f, v, _u in eo.settings})
        self._ctrl[key] = ctrl
        self._ctrl_res[key] = residual
        return ctrl

    def control_residual(self, kind: str, angle: float, copy: int = 0) -> float:
        """:meth:`controls` 的合成殘差（各合成步驟的最大值；Bloch／相位距離）/ synthesis residual of
        :meth:`controls` (largest over its steps)."""
        self.controls(kind, angle, copy)
        return self._ctrl_res[(kind, copy, round(float(angle) % (2 * math.pi), 12))]

    def _static_phase(self, cid: str, control: str) -> float:
        """已知模型下控制量為 0 時元件的透射相位 / the component's transmission phase at zero control
        according to the known model."""
        key = f"static:{cid}"
        if key not in self._xsyn:
            params = component_params(self.known, cid)
            if control in params:
                params[control] = replace(params[control], value_si=0.0)
            act = build_component(self.known, cid).derive_dynamics(
                params, self._env_nominal, self.known_wavelength_m
            )
            assert isinstance(act, ModeTransfer)
            self._xsyn[key] = float(np.angle(act.matrix[0, 0]))
        return float(self._xsyn[key])

    def _x_basis(self, mzi: str, rng: tuple[float, float]) -> Any:
        """MZI 固定在 X 基底（|+⟩ → bit 0）/ the MZI fixed to the X basis."""
        if mzi not in self._xsyn:
            try:
                self._xsyn[mzi] = synthesize_mzi(
                    self.known,
                    mzi,
                    math.pi / 2,
                    0.0,
                    self.known_wavelength_m,
                    rng,
                    self._env_nominal,
                    "measure",
                )
            except PhysicsError as e:
                raise CompileError(
                    "COMP-E050",
                    f"{mzi} 無法合成 X 基底量測：{e.message_zh}",
                    f"cannot synthesize the X-basis measurement on {mzi}: {e.message_en}",
                    f"需要 θ = π/2 的驅動；放寬 {mzi} 的 control.internal_phase range，或提高其加熱器的 "
                    "thermal_resistance",
                    f"it needs a drive for θ = π/2: widen the control.internal_phase range of {mzi}, or "
                    "raise the thermal_resistance of its heater",
                ) from e
        return self._xsyn[mzi]

    def _extract(self, kind: str, copy: int, angle: float, env: EnvironmentSample) -> Instrument:
        prefix = self.module_prefix(kind, copy)
        ports, dets = self._ports(kind, prefix)
        rt = self._held_runtime(prefix)
        for k, v in self.controls(kind, angle, copy).items():
            rt.set(k, v, 0.0)
        # 熱串擾（§7.4、§7.16）：此模組與其他模組加熱器造成的溫升 / thermal crosstalk from this
        # module's heaters and from the other modules' held heaters
        env = with_crosstalk(self.rd, rt, env, self.wavelength_m)
        return extract_measurement(
            self.rd,
            ports,
            dets,
            rt,
            env,
            self.wavelength_m,
            cache_dir=self.cache_dir,
        )

    def _held_runtime(self, prefix: str | None) -> RuntimeState:
        """萃取 ``prefix`` 模組時的裝置 runtime：其他模組的加熱器維持通電（跨模組熱串擾，spec §7.4、
        §7.16）。Device runtime used when extracting module ``prefix``: the other modules' heaters stay
        powered (cross-module thermal crosstalk).

        給了 ``held_controls`` 就用它；否則只對 ``thermal`` 區塊列為加熱器的模組，取其角度 0 的控制量
        （``mx_static`` 的 MZI 內部加熱功率與角度無關；相移器取角度 0 是近似）。
        Uses ``held_controls`` when given; otherwise each module that owns a ``thermal`` heater is held
        at its angle-0 controls (the ``mx_static`` MZI heater power does not depend on the angle; the
        angle-0 shifter setting is an approximation).
        """
        rt = self.rd.device.runtime_state()
        links = self.rd.crosstalk_links()
        if not links:
            return rt
        for k, v in self._shifter_trims().items():
            rt.set(k, v, 0.0)
        if self.held_controls is not None:
            for k, v in self.held_controls.items():
                if prefix is None or not k.startswith(f"{prefix}_"):
                    rt.set(k, v, 0.0)
            return rt
        heated = {ln.heater.split(".")[0] for ln in links}
        seen = set() if prefix is None else {prefix}
        for kind, (mods, _n) in sorted(self.inv.measurement.items()):
            for copy, other in enumerate(mods):
                if other in seen or not any(h.startswith(f"{other}_") for h in heated):
                    continue
                seen.add(other)
                for k, v in self.controls(kind, 0.0, copy).items():
                    rt.set(k, v, 0.0)
        return rt

    def _temperature_dependent(self, kind: str, copy: int) -> bool:
        if kind == "mz":
            return False
        prefix = self.module_prefix(kind, copy)
        comps = self.rd.device.components
        return any(comps[c].fidelity in ("L2", "L3") for c in (f"{prefix}_mzi", f"{prefix}_ps") if c in comps)

    def measurement(self, kind: str, angle: float, env: Any = None, copy: int = 0) -> Instrument:
        """量測模組 instrument；env 不為 None 且模組含 L2 熱光元件時以晶片溫度網格內插（§9.6）。
        Measurement-module instrument; with an environment sample and L2 thermo-optic parts it is
        interpolated on a chip-temperature grid (§9.6)."""
        a = round(float(angle) % (2 * math.pi), 12)
        key = (kind, copy, a)
        if env is None or self.fixed_environment is not None or not self._temperature_dependent(kind, copy):
            if key not in self._meas:
                self._meas[key] = self._extract(kind, copy, a, self._env_nominal)
            return self._meas[key]
        if key not in self._fam:
            t0 = float(self._env_nominal.scalar("chip_temperature", 298.15))
            # 桌上型裝置的晶片溫度就是室溫 / on a tabletop device the chip temperature is the room temperature
            source = self.env_model.aliases.get("chip_temperature", "chip_temperature")
            sd = self.env_model.std(source) or 1e-3
            axis = np.linspace(t0 - 4 * sd, t0 + 4 * sd, self.env_points)

            def temp_env(t: float) -> EnvironmentSample:
                vals = {k: float(np.ravel(v)[0]) for k, v in self._env_nominal.values.items()}
                vals["chip_temperature"] = float(t)
                return EnvironmentSample.of(vals)

            grid = tuple(self._extract(kind, copy, a, temp_env(float(t))) for t in axis)
            tf = InstrumentFamily.build({"chip_temperature": axis}, grid, 0.0, self._env_nominal)
            k = len(axis) // 2
            mid = 0.5 * float(axis[max(k - 1, 0)] + axis[k]) if len(axis) > 1 else float(axis[0])
            err = instrument_interpolation_error(
                tf, self._extract(kind, copy, a, temp_env(mid)), temp_env(mid)
            )
            self._fam[key] = replace(tf, interpolation_error=err)
        tfam: InstrumentFamily = self._fam[key]
        return self._at(("meas", *key), tfam, env)

    def rotation(self, kind: str, angle: float, copy: int = 0) -> Instrument:
        """量測模組的靜態旋轉 ``dr_rotate``（spec §9.4）：與 :meth:`measurement` 同樣的控制量，但光子停在
        MZI 的兩個輸出軌（不偵測）；把 (|0⟩ + e^{iθ}|1⟩)/√2 轉到 |0⟩。用於 magic state 注入。
        The static rotation ``dr_rotate`` of a measurement module: the same controls as
        :meth:`measurement`, but the photon stays in the MZI's two output rails (no detection); it
        maps (|0⟩ + e^{iθ}|1⟩)/√2 to |0⟩. Used for magic-state injection.
        """
        if kind not in ("mx_static", "mx_eo"):
            raise ValueError(f"no static rotation in a {kind!r} module / 此模組沒有靜態旋轉")
        a = round(float(angle) % (2 * math.pi), 12)
        key = (f"rot:{kind}", copy, a)
        if key not in self._meas:
            prefix = self.module_prefix(kind, copy)
            ports, _ = self._ports(kind, prefix)
            rt = self._held_runtime(prefix)
            for k, v in self.controls(kind, a, copy).items():
                rt.set(k, v, 0.0)
            env = with_crosstalk(self.rd, rt, self._env_nominal, self.wavelength_m)
            self._meas[key] = extract_rotation(
                self.rd,
                ports,
                (f"{prefix}_mzi.out0", f"{prefix}_mzi.out1"),
                rt,
                env,
                self.wavelength_m,
                cache_dir=self.cache_dir,
            )
        return self._meas[key]

    # -- passive transmissions and latencies ----------------------------------------------------------
    def switch_transmission(self) -> float:
        """M-to-1 開關樹每級的功率透射 / power transmission per switch-tree stage."""
        if self.inv.switch is None:
            return 1.0
        sw = self.inv.switch[0]
        return _transmission(self.rd, sw, self.wavelength_m, self._env_nominal)

    def delay_transmission(self, component: str) -> float:
        return _transmission(self.rd, component, self.wavelength_m, self._env_nominal)

    def settings_json(self) -> dict[str, Any]:
        """萃取所用的覆寫與固定環境（manifest 的 ``execution_settings``；沒有時為空）/ the overrides and fixed
        environment of the extractions (``execution_settings`` of a manifest; empty without any)."""
        out: dict[str, Any] = {}
        if self.overrides:
            out["overrides"] = {c: dict(v) for c, v in sorted(self.overrides.items())}
        if self.fixed_environment is not None:
            out["environment"] = dict(self.fixed_environment.key())
        return out

    def buffer_transmission(self, duration_s: float, component: str | None = None) -> float:
        """在延遲線 ``component``（預設最短的型式）中等待 ``duration_s`` 的功率透射（重試的緩衝，spec
        §10.5）；以該線的損耗依長度比例換算 / power transmission of waiting ``duration_s`` in the delay line
        ``component`` (default: the shortest type; the retry buffer), scaled by length from that line's
        loss. 沒有延遲線時為 0（不能緩衝）/ 0 without delay lines (no buffering possible)."""
        if duration_s <= 0.0:
            return 1.0
        if not self.inv.delay_lines:
            return 0.0
        line = next((d for d in self.inv.delay_lines if d.component == component), self.inv.delay_lines[0])
        key = f"buffer:{line.component}"
        if key not in self._xsyn:
            self._xsyn[key] = self.delay_transmission(line.component)
        t = float(self._xsyn[key])
        return float(t ** (duration_s / line.delay_s)) if line.delay_s > 0 else 1.0

    def ff_latency(self, route: str, actuator: str = "eo") -> float:
        """feed-forward 延遲 = 讀出 + 時間標記 + 控制器 + DAC + 致動器建立時間 / feed-forward latency.

        ``actuator="thermo"`` 使用熱光時間常數（COMP-E021 的情況）/ thermo-optic time constant.
        """
        # §5.4 鏈：讀出 → 時間標記 → 控制器（或解碼器）→ DAC → 致動器；數值由 QHDL 元件讀取
        # （EDR DEF-PHYS-001）/ the §5.4 chain read from the QHDL components
        ff = self._ff.get(route)
        if ff is None:  # 每條路線讀一次（排程每個跳躍都會查詢）/ read once per route; queried per hop
            ff = self._ff[route] = device_feedforward(self.rd, route)
        lat = ff.readout_s + ff.tagger_s + ff.dac_s
        lat += ff.decoder_fixed_s if ff.controller_s == 0.0 else ff.controller_s
        if actuator == "thermo":
            prefix = self.module_prefix("mx_static", 0)
            lat += _opt(self.rd, f"{prefix}_ps.time_constant", 10e-6)
        else:
            lat += ff.eo_s  # EO 建立時間（L0 理想 EO 為 0）/ EO settling (0 for an ideal L0 EO)
        return lat

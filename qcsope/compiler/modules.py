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

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from qcsope.channels.extraction import CacheDir, Instrument, extract_measurement, extract_rotation
from qcsope.channels.generators import resource_state
from qcsope.channels.primitives import (
    P1_PRIMITIVES,
    InstrumentFamily,
    PreparationFamily,
    PreparationInstrument,
    extract_instrument,
    extract_preparation,
    instrument_interpolation_error,
    preparation_interpolation_error,
)
from qcsope.compiler.layout import _DETECTOR_TYPES as DETECTOR_TYPES
from qcsope.compiler.layout import _SOURCE_TYPES
from qcsope.compiler.synthesis import synthesize_eo_pm, synthesize_mzi
from qcsope.errors import CompileError, PhysicsError
from qcsope.hardware import RealizedDevice
from qcsope.jsontypes import JSONObject
from qcsope.physics import NOMINAL_ENVIRONMENT, EnvironmentSample, build_component, component_params
from qcsope.physics.base import ModeTransfer
from qcsope.physics.electronics import FeedForwardTiming, device_feedforward
from qcsope.physics.env_model import EnvironmentModel, with_crosstalk
from qcsope.physics.environment import OUProcess, StaticGaussianProcess

__all__ = ["DEFAULT_WAVELENGTH_M", "FBQCInventory", "ModuleInstruments", "inventory"]

#: FBQC 模組萃取 instrument 的預設工作波長（QD 光源的典型值）/ default working wavelength of the FBQC
#: module instruments (typical QD source)
DEFAULT_WAVELENGTH_M = 925e-9

C_LIGHT = 299_792_458.0
#: 跨實例的萃取快取（鍵含裝置雜湊）/ cross-instance extraction cache keyed by the device hash.
_SHARED: dict[tuple[str, ...], Any] = {}
_SHARED_MAX = 256


def _shared(key: tuple[str, ...], make: Any) -> Any:
    if key not in _SHARED:
        if len(_SHARED) >= _SHARED_MAX:
            _SHARED.pop(next(iter(_SHARED)))
        _SHARED[key] = make()
    return _SHARED[key]


MEAS_KINDS = ("mx_static", "mx_eo", "mz")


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
    port: int = 0,
    overrides: Mapping[str, float] | None = None,
) -> float:
    """元件在名義環境下的功率透射 |S_00|² / power transmission of a component."""
    params = component_params(rd, cid)
    for k, v in (overrides or {}).items():
        if k in params:
            params[k] = replace(params[k], value_si=float(v), source_layer="runtime")
    act = build_component(rd, cid).derive_dynamics(params, NOMINAL_ENVIRONMENT, wavelength_m)
    assert isinstance(act, ModeTransfer)
    return float(abs(act.matrix[port, port]) ** 2)


class ModuleInstruments:
    """FBQC 模組的 instrument 提供者（含快取）/ instrument provider for FBQC modules (cached).

    Args:
        rd: 萃取 instrument 的裝置 / device the instruments are extracted from.
        known: 控制合成用的模型（預設 ``rd.known()``）/ model for control synthesis.
        env_points: 晶片溫度內插網格點數（±4σ）/ chip-temperature interpolation grid points (±4σ).
        overrides: 元件 → 參數 → SI 值，作用在萃取上（noise budget 的理想化）/ per-component SI
            parameter overrides applied to every extraction (noise-budget idealization).
        cache_dir: 萃取的磁碟快取目錄（spec §9.3 步驟 5；``None`` = 預設目錄，``False`` 不快取）/ disk
            cache of the extractions (None: the default directory, False: off).
    """

    def __init__(
        self,
        rd: RealizedDevice,
        known: RealizedDevice | None = None,
        wavelength_m: float = DEFAULT_WAVELENGTH_M,
        env_points: int = 5,
        overrides: Mapping[str, Mapping[str, float]] | None = None,
        cache_dir: CacheDir = None,
    ) -> None:
        self.rd = rd
        self.cache_dir = cache_dir
        if int(env_points) < 2:
            # 環境 family 需要至少 2 個格點才能內插並估內插誤差 / an environment family needs at least
            # two grid points to interpolate and estimate the interpolation error
            raise ValueError(f"env_points must be ≥ 2 (got {env_points}) / env_points 至少為 2")
        self.overrides = {c: dict(v) for c, v in (overrides or {}).items()}
        self._ov_key = repr(sorted((c, sorted(v.items())) for c, v in self.overrides.items()))
        self.known = known if known is not None else rd.known()
        self.inv = inventory(rd)
        self.wavelength_m = wavelength_m
        self.env_model = EnvironmentModel.from_device(rd)
        self._env_nominal = self.env_model.nominal()
        self.env_points = env_points
        self._prep: dict[str, PreparationInstrument] = {}
        self._fus: dict[str, Instrument] = {}
        self._meas: dict[tuple[str, int, float], Instrument] = {}
        self._fam: dict[tuple[Any, ...], Any] = {}  # InstrumentFamily | PreparationFamily
        self._ctrl: dict[tuple[str, int, float], dict[str, float]] = {}
        self._ctrl_res: dict[tuple[str, int, float], float] = {}
        self._xsyn: dict[str, Any] = {}
        self._ff: dict[str, FeedForwardTiming] = {}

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
            )
        return tuple(sorted(found))

    # -- preparations and fusions --------------------------------------------------------------------
    def preparation(self, kind: str, env: Any = None) -> PreparationInstrument:
        """資源態製備。裝置有泵浦漂移（§7.16 共享過程 ``pump_power_factor``）且給定環境樣本時，以泵浦
        功率網格內插（§9.6，:class:`PreparationFamily`）；否則為名義環境（含低溫 ε）。
        Resource-state preparation; with a pump-drift shared process and an environment sample it is
        interpolated on a pump-power grid (§9.6), otherwise the nominal environment (with the cryo ε)."""
        if env is not None and not self.inv.generators[kind][0].startswith("plugin:"):
            fam = self.preparation_family(kind)
            if fam is not None:
                return fam.at(env)
        return self._nominal_preparation(kind)

    def preparation_family(self, kind: str) -> PreparationFamily | None:
        """泵浦功率網格（±4σ）上的製備 family；內插誤差以中央區間中點的直接萃取估計 / pump-grid family
        of a preparation; the interpolation error is estimated by a direct extraction at the midpoint
        of the central interval."""
        sd = self.pump_drift_std()
        if sd <= 0:
            return None
        key = ("prep_family", kind, 0, 0.0)
        if key not in self._fam:
            prim = self.inv.generators[kind][0]

            def at(f: float) -> PreparationInstrument:
                return extract_preparation(
                    self.rd,
                    P1_PRIMITIVES[prim],
                    env=self.pump_env(f),
                    wavelength_m=self.wavelength_m,
                    overrides=self.overrides or None,
                    cache_dir=self.cache_dir,
                )

            axis = np.linspace(max(1e-3, 1.0 - 4 * sd), 1.0 + 4 * sd, 2 * self.env_points - 1)
            fam = PreparationFamily(
                {"pump_power_factor": axis}, tuple(at(float(f)) for f in axis), 0.0, self._env_nominal
            )
            k = len(axis) // 2
            mid = 0.5 * float(axis[k] + axis[k + 1])
            err = preparation_interpolation_error(fam, at(mid), self.pump_env(mid))
            self._fam[key] = replace(fam, interpolation_error=err)
        out: PreparationFamily = self._fam[key]
        return out

    def _nominal_preparation(self, kind: str) -> PreparationInstrument:
        if kind not in self._prep and self.inv.generators[kind][0].startswith("plugin:"):
            name = self.inv.generators[kind][0].split(":", 1)[1]
            cfg = self.inv.generator_config.get(kind, {})
            self._prep[kind] = _shared(
                ("plugin", self.rd.hash(), name, repr(sorted(cfg.items())), self._ov_key),
                lambda: resource_state(self.rd, name, cfg, self._env_nominal),
            )
        if kind not in self._prep:
            prim = self.inv.generators[kind][0]
            self._prep[kind] = _shared(
                ("prep", self.rd.hash(), prim, repr(self.wavelength_m), self._ov_key),
                lambda: extract_preparation(
                    self.rd,
                    P1_PRIMITIVES[prim],
                    env=self._env_nominal,
                    wavelength_m=self.wavelength_m,
                    overrides=self.overrides or None,
                    cache_dir=self.cache_dir,
                ),
            )
        return self._prep[kind]

    def fusion(self, kind: str, env: Any = None) -> Instrument:
        """fusion instrument。裝置有泵浦漂移（§7.16 共享過程 ``pump_power_factor``）且給定環境樣本時，
        以泵浦功率網格內插（§9.6）；否則為名義環境。
        Fusion instrument; with a pump-drift shared process and an environment sample it is
        interpolated on a pump-power grid (§9.6), otherwise the nominal environment is used."""
        fam = self.fusion_family(kind) if env is not None else None
        if fam is not None:
            return fam.at(env)
        if kind not in self._fus:
            prim = self.inv.fusion[kind][0]
            self._fus[kind] = _shared(
                ("fusion", self.rd.hash(), prim, repr(self.wavelength_m), self._ov_key),
                lambda: extract_instrument(
                    self.rd,
                    P1_PRIMITIVES[prim],
                    env=self._env_nominal,
                    wavelength_m=self.wavelength_m,
                    overrides=self.overrides or None,
                    cache_dir=self.cache_dir,
                ),
            )
        return self._fus[kind]

    def fusion_at(self, kind: str, env: EnvironmentSample) -> Instrument:
        """在指定環境樣本下萃取的 fusion instrument（不內插）/ the fusion instrument extracted in a
        given environment sample (no interpolation)."""
        prim = self.inv.fusion[kind][0]
        key = tuple(sorted((k, float(np.ravel(v)[0])) for k, v in env.values.items()))
        out: Instrument = _shared(
            ("fusion_at", self.rd.hash(), prim, repr(self.wavelength_m), self._ov_key, repr(key)),
            lambda: extract_instrument(
                self.rd,
                P1_PRIMITIVES[prim],
                env=env,
                wavelength_m=self.wavelength_m,
                overrides=self.overrides or None,
                cache_dir=self.cache_dir,
            ),
        )
        return out

    def process_env(self, name: str, value: float) -> EnvironmentSample:
        """共享過程 ``name`` 取值 ``value`` 的環境樣本（其他鍵為名義值）/ an environment with the shared
        process ``name`` at ``value``."""
        vals = {k: float(np.ravel(v)[0]) for k, v in self._env_nominal.values.items()}
        vals[name] = float(value)
        for proc in self.env_model.processes:
            if proc.name == name:
                for cid in proc.affects:
                    if cid != "*":
                        vals[f"{cid}.{name}"] = float(value)
        return EnvironmentSample.of(vals)

    def pump_drift_std(self) -> float:
        """泵浦功率因子的標準差（無泵浦漂移時為 0）/ std of the shared pump-power factor (0 if none)."""
        for proc in self.env_model.processes:
            if proc.name == "pump_power_factor":
                return float(proc.std) if isinstance(proc, OUProcess | StaticGaussianProcess) else 0.0
        return 0.0

    def pump_env(self, factor: float) -> EnvironmentSample:
        """泵浦功率因子為 ``factor`` 的環境樣本（其他鍵為名義值）/ an environment with the given pump factor."""
        vals = {k: float(np.ravel(v)[0]) for k, v in self._env_nominal.values.items()}
        vals["pump_power_factor"] = float(factor)
        for proc in self.env_model.processes:
            if proc.name == "pump_power_factor":
                for cid in proc.affects:
                    vals[f"{cid}.pump_power_factor"] = float(factor)
        return EnvironmentSample.of(vals)

    def fusion_family(self, kind: str) -> InstrumentFamily | None:
        """泵浦功率網格（±4σ，``env_points`` 點）上的 fusion instrument family / pump-grid family."""
        sd = self.pump_drift_std()
        if sd <= 0:
            return None
        key = ("fusion_family", kind, 0, 0.0)
        if key not in self._fam:
            prim = self.inv.fusion[kind][0]
            # 泵浦響應（π 脈衝面積 ∝ √f）在 f = 1 附近強烈非線性：用 2·env_points − 1 點 / the pump
            # response is strongly nonlinear around f = 1, so the grid is twice as fine
            axis = np.linspace(max(1e-3, 1.0 - 4 * sd), 1.0 + 4 * sd, 2 * self.env_points - 1)

            def at(f: float) -> Instrument:
                return extract_instrument(
                    self.rd,
                    P1_PRIMITIVES[prim],
                    env=self.pump_env(f),
                    wavelength_m=self.wavelength_m,
                    overrides=self.overrides or None,
                    cache_dir=self.cache_dir,
                )

            ffam = InstrumentFamily.build(
                {"pump_power_factor": axis}, tuple(at(float(f)) for f in axis), 0.0, self._env_nominal
            )
            # 內插誤差：中央區間中點的直接萃取（§9.6）/ interpolation error from a direct extraction at the
            # central interval's midpoint
            k = len(axis) // 2
            mid = 0.5 * float(axis[k] + axis[k + 1])
            err = instrument_interpolation_error(ffam, at(mid), self.pump_env(mid))
            self._fam[key] = replace(ffam, interpolation_error=err)
        fam: InstrumentFamily = self._fam[key]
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
        a = float(angle) % (2 * math.pi)
        key = (kind, copy, round(a, 12))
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
                eo = synthesize_eo_pm(self.known, pm, -a, self.wavelength_m, env=self._env_nominal)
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
                params, self._env_nominal, self.wavelength_m
            )
            assert isinstance(act, ModeTransfer)
            self._xsyn[key] = float(np.angle(act.matrix[0, 0]))
        return float(self._xsyn[key])

    def _x_basis(self, mzi: str, rng: tuple[float, float]) -> Any:
        """MZI 固定在 X 基底（|+⟩ → bit 0）/ the MZI fixed to the X basis."""
        if mzi not in self._xsyn:
            try:
                self._xsyn[mzi] = synthesize_mzi(
                    self.known, mzi, math.pi / 2, 0.0, self.wavelength_m, rng, self._env_nominal, "measure"
                )
            except PhysicsError as e:
                raise CompileError(
                    "COMP-E050",
                    f"{mzi} 無法合成 X 基底量測：{e.message_zh}",
                    f"cannot synthesize the X-basis measurement on {mzi}: {e.message_en}",
                ) from e
        return self._xsyn[mzi]

    def _extract(self, kind: str, copy: int, angle: float, env: EnvironmentSample) -> Instrument:
        prefix = self.module_prefix(kind, copy)
        ports, dets = self._ports(kind, prefix)
        rt = self.rd.device.runtime_state()
        for k, v in self.controls(kind, angle, copy).items():
            rt.set(k, v, 0.0)
        # 熱串擾（§7.4、§7.16）：此模組加熱器造成的鄰近溫升 / thermal crosstalk from this module's heaters
        env = with_crosstalk(self.rd, rt, env)
        return extract_measurement(
            self.rd,
            ports,
            dets,
            rt,
            env,
            self.wavelength_m,
            overrides=self.overrides or None,
            cache_dir=self.cache_dir,
        )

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
        if env is None or not self._temperature_dependent(kind, copy):
            if key not in self._meas:
                self._meas[key] = self._extract(kind, copy, a, self._env_nominal)
            return self._meas[key]
        if key not in self._fam:
            t0 = float(self._env_nominal.scalar("chip_temperature", 298.15))
            sd = self.env_model.std("chip_temperature") or 1e-3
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
        return tfam.at(env)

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
            rt = self.rd.device.runtime_state()
            for k, v in self.controls(kind, a, copy).items():
                rt.set(k, v, 0.0)
            env = with_crosstalk(self.rd, rt, self._env_nominal)
            self._meas[key] = extract_rotation(
                self.rd,
                ports,
                (f"{prefix}_mzi.out0", f"{prefix}_mzi.out1"),
                rt,
                env,
                self.wavelength_m,
                overrides=self.overrides or None,
                cache_dir=self.cache_dir,
            )
        return self._meas[key]

    # -- passive transmissions and latencies ----------------------------------------------------------
    def switch_transmission(self) -> float:
        """M-to-1 開關樹每級的功率透射 / power transmission per switch-tree stage."""
        if self.inv.switch is None:
            return 1.0
        sw = self.inv.switch[0]
        return _transmission(self.rd, sw, self.wavelength_m, overrides=self.overrides.get(sw))

    def delay_transmission(self, component: str) -> float:
        return _transmission(self.rd, component, self.wavelength_m, overrides=self.overrides.get(component))

    def buffer_transmission(self, duration_s: float) -> float:
        """在最短的延遲線型式中等待 ``duration_s`` 的功率透射（重試的緩衝，spec §10.5）；以該線的損耗
        依長度比例換算 / power transmission of waiting ``duration_s`` in the shortest delay-line type (the
        retry buffer), scaled by length from that line's loss. 沒有延遲線時為 0（不能緩衝）/ 0 without
        delay lines (no buffering possible)."""
        if duration_s <= 0.0:
            return 1.0
        if not self.inv.delay_lines:
            return 0.0
        line = self.inv.delay_lines[0]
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

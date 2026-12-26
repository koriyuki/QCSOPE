"""``Experiment``：故障注入與掃描（spec §18）/ fault injection and sweeps (spec §18).

::

    exp = Experiment(backend).set_temperature(299.15, "chip").inject("det_q0_r0", "dark_count", 1e3, "Hz")
    res = exp.run(qc, shots=10_000)              # Result；manifest["experiment"] 記錄注入與參數差異
    sw = exp.sweep("hwp0", "angular_misalignment", [0, 0.01, 0.02]).run(qc, 4000)   # SweepResult

注入只建立一個新的 :class:`~qcsope.hardware.RealizedDevice`（``experiment`` 狀態層），以它取代後端
模擬的實體；控制系統的模型（``known()``）不知道注入的故障，就像真實機器上的未知漂移。結果仍由
物理引擎產生，實驗模式從不修改任何結果欄位。
Injection only builds a new realized device (the ``experiment`` state layer) that replaces the
backend's simulated instance; the control model (``known()``) does not know the faults, like unknown
drift on a real machine. Results are still produced by the physics engines; experiment mode never
edits a result field.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Generic, Literal, Protocol, Self, TypeVar

import numpy as np
from numpy.typing import NDArray

from qcsope.experiment.core.effects import (
    EFFECTS,
    ENVIRONMENT,
    TEMPERATURE_KEYS,
    Effect,
    ExperimentError,
)
from qcsope.hardware import RealizedDevice
from qcsope.hardware.environment import psd_integral, vibration_psd_table
from qcsope.hardware.registry import get_spec
from qcsope.jsontypes import JSONValue
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import MODEL_REGISTRY, override_value_error
from qcsope.units import parse_quantity, si_unit

if TYPE_CHECKING:
    from qcsope.results import Result

__all__ = ["Experiment", "InjectableBackend", "Injection", "ParamChange", "SweepResult"]


class _Job(Protocol):
    def result(self, timeout_s: float | None = None) -> Result: ...


class InjectableBackend(Protocol):
    """``Experiment`` 需要的後端公開方法（spec §19.1：核心不匯入 ``qcsope.backends``）。

    The public backend methods ``Experiment`` needs (spec §19.1: the core never imports
    ``qcsope.backends``).
    """

    @property
    def realized(self) -> RealizedDevice:
        """後端模擬的實體 / the instance the backend simulates."""
        ...

    def with_realized(self, realized: RealizedDevice) -> Self:
        """模擬另一個實體、控制模型不變的後端 / the same backend simulating another instance."""
        ...

    def compile(self, circuit: Any, options: Any = None) -> Any:
        """編譯 / compile."""
        ...

    def run(self, program: Any, shots: int, seed: int | None = None) -> _Job:
        """執行 / run."""
        ...


B = TypeVar("B", bound=InjectableBackend)

Mode = Literal["set", "add", "scale"]
#: ``set_temperature`` 步驟的效果名稱字首 / effect-name prefix of the ``set_temperature`` steps
_TEMPERATURE = "temperature:"


@dataclass(frozen=True, slots=True)
class Injection:
    """一次注入（值為效果空間的 SI 值）/ one injection (effect-space SI value).

    Attributes:
        component: 元件 id、元件型別、``"*"``（所有適用元件）或 ``"environment"`` / a component id,
            a component type, ``"*"`` (every applicable component) or ``"environment"``.
        effect: §18 效果名稱，或 ``temperature:<where>`` / effect name or ``temperature:<where>``.
        value: 效果值（SI；``scale`` 時為倍率）/ effect value (SI; a factor for ``scale``).
        mode: ``set``、``add`` 或 ``scale``.
    """

    component: str
    effect: str
    value: float
    mode: Mode = "add"

    def to_json(self) -> dict[str, Any]:
        return {"component": self.component, "effect": self.effect, "value": self.value, "mode": self.mode}


#: 可注入環境鍵的 SI 單位 / SI units of the injectable environment keys.
_ENV_UNITS = {
    "chip_temperature": "K",
    "air_temperature": "K",
    "cryo_temperature": "K",
    "vibration_amplitude": "m",
}


def param_unit(rd: RealizedDevice, cid: str, param: str) -> str:
    """元件參數的 SI 單位（由元件註冊表的欄位維度）/ the SI unit of a component parameter, from the
    registry field dimension; ``1`` when dimensionless or unknown."""
    comp = rd.device.components.get(cid)
    spec = get_spec(comp.type) if comp is not None else None
    if spec is None:
        return "1"
    for fields in (
        spec.design_fields,
        spec.fabrication_fields,
        spec.instance_fields,
        spec.calibration_fields,
        spec.runtime_fields,
    ):
        for name, f in fields.items():
            if (f.param or name) == param and f.kind in ("quantity", "distribution", "dimensionless"):
                return si_unit(f.dimension)
    return "1"


@dataclass(frozen=True, slots=True)
class ParamChange:
    """注入前後的一個物理參數（provenance 差異）/ one physical parameter before and after injection.

    Attributes:
        path: ``元件.參數`` 或 ``environment.<鍵>`` / parameter path.
        before / after: SI 值（注入前不存在時 before 為 None）/ SI values (None if absent before).
        before_layer / after_layer: 解析出的狀態層 / resolved state layers.
        unit: 值的 SI 單位（spec §18 manifest 的 ``unit``；``1`` = 無因次）/ SI unit of the values.
    """

    path: str
    before: float | None
    after: float
    before_layer: str | None
    after_layer: str
    unit: str = "1"

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "before": self.before,
            "after": self.after,
            "unit": self.unit,
            "before_layer": self.before_layer,
            "after_layer": self.after_layer,
        }


@dataclass(frozen=True, slots=True)
class SweepResult:
    """掃描的每一點結果 / results of every sweep point.

    Attributes:
        component / effect: 掃描的目標 / sweep target.
        values: 效果值（SI）/ effect values (SI).
        results: 每點的 :class:`~qcsope.results.Result` / one result per point.
        changes: 每點的參數差異 / parameter changes per point.
    """

    component: str
    effect: str
    values: tuple[float, ...]
    results: tuple[Result, ...]
    changes: tuple[tuple[ParamChange, ...], ...] = ()

    def metric(self, fn: Callable[[Result], float]) -> NDArray[np.float64]:
        """每點的指標 / one metric value per point."""
        return np.array([float(fn(r)) for r in self.results])

    def success_probability(
        self, keys: Callable[[str], bool]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """每點的成功率與標準誤差 / success probability and standard error per point."""
        est = [r.success_probability(keys) for r in self.results]
        return np.array([e.value for e in est]), np.array([e.std_error for e in est])

    def to_json(self) -> dict[str, Any]:
        return {
            "component": self.component,
            "effect": self.effect,
            "values": list(self.values),
            "results": [r.manifest.get("realized_hash") for r in self.results],
            "changes": [[c.to_json() for c in ch] for ch in self.changes],
        }


class Experiment(Generic[B]):
    """實驗：一串注入 + 可選的一個掃描 / an experiment: injections plus an optional sweep.

    Args:
        backend: 要注入故障的模擬後端（例如 :class:`~qcsope.backends.VirtualBackend`）/ the simulating
            backend to inject into.
    """

    def __init__(self, backend: B) -> None:
        self.backend = backend
        self._base: RealizedDevice = backend.realized.without_injections()
        self._steps: list[Injection] = []
        self._sweep: tuple[str, str, tuple[float, ...], Mode] | None = None

    # -- building -------------------------------------------------------------------------------------
    def set_temperature(self, kelvin: float, where: Literal["room", "chip", "cryo_epsilon"] = "room") -> Self:
        """設定溫度（K）：室溫、晶片溫度（偏離 TEC 設定點）或低溫 ε / set a temperature.

        Raises:
            ExperimentError: EXP-E001，未知位置，或裝置上全是不含溫度的 L0 元件 / unknown location, or a
                device of L0 parts only, whose models know no temperature；EXP-E003，負的或非有限的溫度 /
                negative or non-finite temperature.

        溫度步驟一律先於其他注入套用，所以與呼叫順序無關（例如 ``phase_drift`` 是疊加在晶片溫度上的局部
        溫升）/ temperature steps are applied before all other injections, so the order of the calls does
        not matter (``phase_drift``, for example, is a local rise on top of the chip temperature).
        """
        if where not in TEMPERATURE_KEYS:
            raise ExperimentError(
                "EXP-E001",
                f"未知的溫度位置 '{where}'",
                f"unknown temperature location '{where}'",
                f"可用：{', '.join(TEMPERATURE_KEYS)}",
                f"use one of {', '.join(TEMPERATURE_KEYS)}",
            )
        if not 0.0 <= kelvin < math.inf:
            raise ExperimentError(
                "EXP-E003",
                f"溫度必須是非負的有限值（得到 {kelvin}）",
                f"temperature must be finite and non-negative (got {kelvin})",
                "以 K 給 0 以上的溫度；攝氏溫度加 273.15（例如 25 °C = 298.15 K）",
                "give a temperature ≥ 0 in K; add 273.15 to a Celsius value (e.g. 25 °C = 298.15 K)",
            )
        self._require_environment(f"{_TEMPERATURE}{where}")
        self._steps.append(Injection(ENVIRONMENT, f"{_TEMPERATURE}{where}", float(kelvin), "set"))
        return self

    def inject(
        self,
        component: str,
        effect: str,
        value: float,
        unit: str | None = None,
        mode: Mode = "add",
    ) -> Self:
        """注入一個 §18 效果 / inject one §18 effect.

        Args:
            component: 元件 id、元件型別、``"*"`` 或 ``"environment"`` / id, type, ``"*"`` or environment.
            effect: 效果名稱（:data:`~qcsope.experiment.EFFECTS`）/ effect name.
            value: 效果值 / effect value.
            unit: 單位（None = SI；``scale`` 時忽略）/ unit (None = SI; ignored for ``scale``).
            mode: ``set``（取代）、``add``（加上，預設）、``scale``（乘上）/ replace, add, multiply.

        套用全部注入後的值若超出物理範圍（效率 > 1、負的暗計數率、NaN …），在執行或取得後端時拋出
        EXP-E003 / the value that results after all injections must be physical (no efficiency > 1,
        negative dark-count rate, NaN …); otherwise running, or asking for the backend, raises EXP-E003.

        Raises:
            ExperimentError: EXP-E001，未知效果或沒有適用元件 / unknown effect or no applicable part.
        """
        eff = self._effect(effect)
        if mode not in ("set", "add", "scale"):
            raise ExperimentError(
                "EXP-E001",
                f"未知的 mode '{mode}'",
                f"unknown mode '{mode}'",
                "可用：set（取代）、add（相加）、scale（相乘）",
                "use one of set (replace), add, scale (multiply)",
            )
        v = float(value)
        if unit is not None and mode != "scale":
            v = float(parse_quantity({"value": value, "unit": unit}, eff.dimension))
        self._targets(component, eff)  # 立即檢查 / validate now
        self._steps.append(Injection(component, effect, v, mode))
        return self

    def sweep(
        self,
        component: str,
        effect: str,
        values: Sequence[float],
        unit: str | None = None,
        mode: Mode = "set",
    ) -> Self:
        """掃描一個效果（每點在其他注入之後套用；預設 ``set``）/ sweep one effect (applied last)."""
        eff = self._effect(effect)
        vs = tuple(
            float(parse_quantity({"value": x, "unit": unit}, eff.dimension))
            if unit is not None and mode != "scale"
            else float(x)
            for x in values
        )
        self._targets(component, eff)
        self._sweep = (component, effect, vs, mode)
        return self

    def reset(self) -> None:
        """清除所有注入與掃描 / clear every injection and the sweep."""
        self._steps.clear()
        self._sweep = None

    @property
    def injections(self) -> tuple[Injection, ...]:
        return tuple(self._steps)

    # -- devices --------------------------------------------------------------------------------------
    def realized(self, extra: Sequence[Injection] = ()) -> RealizedDevice:
        """套用全部注入後的實體 / the instance with every injection applied."""
        rd = self._base
        # 溫度先套用：其他效果的編碼（ΔT、g2 ↔ 脈寬、群延遲）都以當時的溫度換算 / temperatures first: the
        # encodings of other effects (ΔT, g2 ↔ pulse width, group delay) are evaluated at the temperature
        for inj in sorted((*self._steps, *extra), key=lambda i: not i.effect.startswith(_TEMPERATURE)):
            rd = self._apply(rd, inj)
        return rd

    def changes(self, extra: Sequence[Injection] = ()) -> tuple[ParamChange, ...]:
        """注入造成的參數差異（provenance diff, AC-13.1）/ parameter differences caused by injection."""
        rd = self.realized(extra)
        out: list[ParamChange] = []
        for cid, params in sorted(rd.injections.items()):
            for p in sorted(params):
                path = f"{cid}.{p}"
                after = rd.resolve(path)
                try:
                    b = self._base.resolve(path)
                    before, layer = float(b.value_si), str(b.source_layer)
                except Exception:
                    before, layer = None, None
                out.append(
                    ParamChange(
                        path,
                        before,
                        float(after.value_si),
                        layer,
                        str(after.source_layer),
                        param_unit(rd, cid, p),
                    )
                )
        env0 = EnvironmentModel.from_device(self._base).nominal()
        for key, v in sorted(rd.environment_injections.items()):
            before = env0.scalar(key, float("nan")) if env0.has(key) else None
            unit = _ENV_UNITS.get(key, "1")
            out.append(ParamChange(f"{ENVIRONMENT}.{key}", before, float(v), "design", "experiment", unit))
        return tuple(out)

    def backend_for(self, extra: Sequence[Injection] = ()) -> B:
        """模擬注入後實體的後端（控制模型不變）/ a backend simulating the injected instance."""
        return self.backend.with_realized(self.realized(extra))

    # -- running ----------------------------------------------------------------------------------------
    def run(
        self, circuit: Any, shots: int, seed: int | None = None, compile_options: Any = None
    ) -> Result | SweepResult:
        """執行；有 ``sweep`` 時回傳 :class:`SweepResult` / run; a sweep returns a SweepResult."""
        if self._sweep is None:
            return self._run_one(circuit, shots, seed, compile_options, ())
        comp, effect, values, mode = self._sweep
        results: list[Result] = []
        changes: list[tuple[ParamChange, ...]] = []
        for v in values:
            extra = (Injection(comp, effect, v, mode),)
            results.append(self._run_one(circuit, shots, seed, compile_options, extra))
            changes.append(self.changes(extra))
        return SweepResult(comp, effect, values, tuple(results), tuple(changes))

    def _run_one(
        self, circuit: Any, shots: int, seed: int | None, compile_options: Any, extra: Sequence[Injection]
    ) -> Result:
        b = self.backend_for(extra)
        program = b.compile(circuit, compile_options) if compile_options is not None else circuit
        res = b.run(program, shots, seed).result()
        experiment: dict[str, JSONValue] = {
            "injections": [i.to_json() for i in (*self._steps, *extra)],
            "param_changes": [c.to_json() for c in self.changes(extra)],
            "base_realized_hash": self._base.hash(),
        }
        return replace(res, manifest={**res.manifest, "experiment": experiment})

    # -- internals -------------------------------------------------------------------------------------
    @staticmethod
    def _effect(name: str) -> Effect:
        eff = EFFECTS.get(name)
        if eff is None:
            raise ExperimentError(
                "EXP-E001",
                f"未知的效果 '{name}'",
                f"unknown effect '{name}'",
                f"可用：{', '.join(EFFECTS)}",
                f"available: {', '.join(EFFECTS)}",
            )
        return eff

    def _targets(self, component: str, eff: Effect) -> list[str]:
        if eff.environment_key is not None:
            if component != ENVIRONMENT:
                raise ExperimentError(
                    "EXP-E001",
                    f"{eff.name} 是環境效果，component 必須是 'environment'",
                    f"{eff.name} is an environment effect; use component 'environment'",
                    f"寫成 inject('environment', '{eff.name}', …)，而不是 '{component}'",
                    f"write inject('environment', '{eff.name}', …) and not '{component}'",
                )
            self._require_environment(eff.name)
            return []
        comps = self._base.device.components
        types = {t.component_type for t in eff.targets}
        if component == "*":
            ids = [cid for cid, c in comps.items() if c.type in types]
        elif component in comps:
            ids = [component]
        else:
            ids = [cid for cid, c in comps.items() if c.type == component and component in types]
        # 每個元件的精度層級都必須含此效果；否則拋出 EXP-E001，不靜默略過（spec §18）
        # every selected component's fidelity level must contain the effect: EXP-E001, never skipped
        for cid in ids:
            eff.check_measured(self._base, cid)
        if not ids:
            raise ExperimentError(
                "EXP-E001",
                f"'{component}' 沒有可套用 {eff.name} 的元件",
                f"no component matching '{component}' accepts {eff.name}",
                f"可用型別：{', '.join(sorted(types))}",
                f"applicable types: {', '.join(sorted(types))}",
            )
        return sorted(ids)

    def _require_environment(self, effect: str) -> None:
        """裝置上沒有任何元件的模型會讀這個環境效果時拒絕 / refuse an environment effect that no component
        model of the device can feel.

        振動需要含 ``vibration_phase_noise`` 的元件；溫度只要求至少一個元件高於 L0（L0 不含溫度）。
        Vibration needs a part that models ``vibration_phase_noise``; a temperature only needs one part
        above L0 (L0 models contain no temperature).

        Raises:
            ExperimentError: EXP-E001.
        """
        if effect == "vibration_amplitude":
            felt = any(
                "vibration_phase_noise" in MODEL_REGISTRY[c.type].effects_by_level.get(c.fidelity, ())
                for c in self._base.device.components.values()
                if c.type in MODEL_REGISTRY
            )
        else:
            felt = any(c.fidelity != "L0" for c in self._base.device.components.values())
        if not felt:
            raise ExperimentError(
                "EXP-E001",
                f"裝置上沒有元件的模型含 {effect}；注入不會有任何物理作用",
                f"no component model of this device contains {effect}; the injection would have no "
                "physical effect",
                "把相關元件的精度層級調高（L0 是理想元件）",
                "raise the fidelity level of the parts concerned (L0 parts are ideal)",
            )

    def _apply(self, rd: RealizedDevice, inj: Injection) -> RealizedDevice:
        if inj.effect.startswith(_TEMPERATURE):
            where = inj.effect.split(":", 1)[1]
            key = TEMPERATURE_KEYS[where]
            rd = rd.with_injections(environment={key: inj.value})
            if where == "cryo_epsilon":
                # 低溫台元件的 ε 也記錄為注入的物理參數 / also record the cryostat-stage ε
                stages = [c for c, x in rd.device.components.items() if x.type == "cryostat_stage"]
                rd = rd.with_injections({f"{c}.epsilon": inj.value for c in stages}) if stages else rd
            return rd
        eff = EFFECTS[inj.effect]
        if eff.environment_key is not None:
            key = eff.environment_key
            x = _combine(rd.environment_injections.get(key, _environment_default(rd, key)), inj)
            eff.check(ENVIRONMENT, x)
            return rd.with_injections(environment={key: x})
        params: dict[str, float] = {}
        for cid in self._targets(inj.component, eff):
            t = eff._target(rd, cid)
            x = _combine(eff.current(rd, self._base, cid), inj)
            eff.check(cid, x)
            value = eff.encode(rd, self._base, cid, x)
            # L1 的 c_re 只是 g2 · τ / t_p 的載體，g2 的範圍已在 check 檢查 / at L1 c_re merely carries
            # g2 · τ / t_p; the range of g2 itself was checked above
            carrier = t.encoding == "g2_to_reexcitation"
            if not carrier and (why := override_value_error(rd, cid, {t.param: value})):
                raise ExperimentError(
                    "EXP-E003",
                    f"{cid} 的 {eff.name} = {x:g} 超出物理範圍：{why}",
                    f"{eff.name} = {x:g} of {cid} is outside the physical range: {why}",
                    f"注意 mode='{inj.mode}'：檢查的是合併後的值",
                    f"note mode='{inj.mode}': the combined value is what is checked",
                )
            params[f"{cid}.{t.param}"] = value
        out = rd.with_injections(params, source_ref=f"experiment:{inj.effect}")
        for path in params:
            if out.resolve(path).source_layer != "experiment":
                raise ExperimentError(
                    "EXP-E004",
                    f"{path} 由 runtime 層決定，注入會被覆蓋",
                    f"{path} is set by the runtime layer; the injection would be shadowed",
                    "改注入其他效果，或修改 runtime 設定",
                    "inject another effect or change the runtime setting",
                )
        return out


def _combine(current: float, inj: Injection) -> float:
    if inj.mode == "set":
        return inj.value
    if inj.mode == "add":
        return current + inj.value
    return current * inj.value


def _environment_default(rd: RealizedDevice, key: str) -> float:
    if key == "vibration_amplitude":
        node = (rd.device.raw.get("environment") or {}).get("vibration")
        if isinstance(node, Mapping) and node.get("enabled", True):
            if node.get("amplitude_rms") is not None:
                return float(parse_quantity(node["amplitude_rms"], "length"))
            if node.get("psd_model") == "table":
                return math.sqrt(sum(psd_integral(vibration_psd_table(rd.device.raw["environment"]))))
        return 0.0
    return float(EnvironmentModel.from_device(rd).nominal().scalar(key, 0.0))

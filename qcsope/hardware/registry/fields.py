"""元件型別註冊表的資料結構（spec §6.4、§7.17）。

Data structures of the component-type registry (spec §6.4, §7.17).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

__all__ = [
    "LAYERS",
    "ComponentSpec",
    "FieldKind",
    "FieldSpec",
    "Layer",
    "ParameterUncertainty",
    "PortKind",
    "PortSpec",
    "ValidityDomain",
]

Layer = Literal["design", "fabrication", "instance", "calibration", "runtime"]
LAYERS: tuple[Layer, ...] = ("design", "fabrication", "instance", "calibration", "runtime")

PortKind = Literal[
    "optical_in", "optical_out", "electrical_in", "electrical_out", "microwave_in", "microwave_out"
]

# 欄位種類 / field kinds:
#   quantity      {value|nominal, unit}（維度由 dimension 指定）/ dimensioned quantity
#   dimensionless 純數字或 {value, unit: "1"} / bare number
#   distribution  fabrication 層的分布 / fabrication-layer distribution
#   int, bool, string, enum     純量 / scalars
#   ref           指向 template 的 {ref: id} / reference to a template
#   component_ref 指向另一個元件 id 的字串 / string naming another component
#   control       致動器宣告 {actuator, ref, range} / actuator declaration
#   timestamp     ISO-8601 時間 / ISO-8601 timestamp
#   s_parameters  S 參數檔 {file, ports, time_convention} / an S-parameter file
FieldKind = Literal[
    "quantity",
    "dimensionless",
    "distribution",
    "int",
    "bool",
    "string",
    "enum",
    "ref",
    "component_ref",
    "control",
    "s_parameters",
]


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """一個狀態層中的一個欄位。
    One field in one state layer.

    Attributes:
        kind: 欄位種類 / field kind.
        dimension: ``parse_quantity`` 的預期維度（quantity / distribution；control 為其 ``range``）/
            expected dimension (for a control: of its ``range``).
        required: 是否必填（只對 design 層有意義）/ required (meaningful for design only).
        param: 此欄位設定的標準參數名；預設為欄位名 / canonical parameter it sets (default: own name).
        mode: fabrication 層：``deviation`` 為相對 design 名義值的偏差，``absolute`` 為絕對值分布 /
            fabrication only: ``deviation`` from the design nominal, or ``absolute`` value distribution.
        physical: 物理允許範圍（SI，含端點），超出為 QHDL-E006 / physical range (SI, inclusive) → E006.
        typical: 文獻常見範圍（SI），超出為 QHDL-W002 / typical literature range → W002.
        choices: enum 可選值 / enum choices.
        ref_type: ref 指向的 template 型別 / template type a ref must point to.
        description_en: 簡短英文說明 / short English description.
        needs: 模型要一起讀的參數；這個值不為 0 而缺少其中之一時它會被忽略，所以是 QHDL-E011 / parameters the
            model reads together with this one; a non-zero value would be ignored without them → E011.
    """

    kind: FieldKind
    dimension: str = "dimensionless"
    required: bool = False
    param: str | None = None
    mode: Literal["deviation", "absolute"] | None = None
    physical: tuple[float, float] | None = None
    typical: tuple[float, float] | None = None
    choices: tuple[str, ...] = ()
    ref_type: str | None = None
    description_en: str = ""
    needs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PortSpec:
    """元件埠 / Component port (spec §6.4)."""

    name: str
    kind: PortKind
    modes: int = 1


@dataclass(frozen=True, slots=True)
class ValidityDomain:
    """模型適用範圍（spec §7.17）。超出 ``ranges`` 時發出 QHDL-W004。
    Model validity domain (spec §7.17). Values outside ``ranges`` raise QHDL-W004.

    Attributes:
        ranges: 標準參數名 → SI 區間 / canonical parameter → SI interval.
        assumptions_zh / assumptions_en: 模型假設 / model assumptions.
        neglected_effects: 模型外的已知效應（受控詞彙，§27.H）/ effects outside the model.
        references: 文獻 key / bibliography keys.
    """

    ranges: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    assumptions_zh: tuple[str, ...] = ()
    assumptions_en: tuple[str, ...] = ()
    neglected_effects: tuple[str, ...] = ()
    references: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParameterUncertainty:
    """參數不確定度（spec §7.17）：``Result.model_uncertainty`` 由它抽樣裝置實例。
    Parameter uncertainty (spec §7.17): ``Result.model_uncertainty`` samples device instances from it.

    Attributes:
        path: ``元件.參數`` / ``component.param``.
        kind: 分布種類 / distribution kind.
        params: ``normal`` (平均 mean, 標準差 sd)、``lognormal`` (ln 的 μ, σ)、``uniform`` (下限 lo, 上限 hi)、
            ``samples``（等權樣本 / equally weighted samples）。
    """

    path: str
    kind: Literal["normal", "lognormal", "uniform", "samples"]
    params: tuple[float, ...]

    def __post_init__(self) -> None:
        n = {"normal": 2, "lognormal": 2, "uniform": 2}.get(self.kind)
        if self.kind not in ("normal", "lognormal", "uniform", "samples"):
            raise ValueError(f"unknown kind {self.kind!r} / 未知的分布種類")
        if (n is not None and len(self.params) != n) or (self.kind == "samples" and not self.params):
            raise ValueError(f"{self.kind} needs {n or '≥1'} params, got {len(self.params)} / 參數個數不符")
        if self.kind in ("normal", "lognormal") and not self.params[1] >= 0.0:
            raise ValueError("the spread must be ≥ 0 / 分布寬度須 ≥ 0")
        if self.kind == "uniform" and not self.params[0] <= self.params[1]:
            raise ValueError("uniform needs lo ≤ hi / 均勻分布須 lo ≤ hi")

    @staticmethod
    def of_value(path: str, value: float, sigma: float) -> ParameterUncertainty:
        """由「值 ± 標準不確定度」建立：正值用平均與標準差相同的對數常態（保持正號），其餘用常態。
        From "value ± standard uncertainty": a lognormal with the same mean and standard deviation for
        positive values (keeps the sign), a normal otherwise."""
        if value > 0.0:
            s2 = math.log1p((sigma / value) ** 2)
            return ParameterUncertainty(path, "lognormal", (math.log(value) - 0.5 * s2, math.sqrt(s2)))
        return ParameterUncertainty(path, "normal", (value, sigma))

    def mean(self) -> float:
        """分布平均 / the distribution mean."""
        a = self.params
        if self.kind == "normal":
            return a[0]
        if self.kind == "lognormal":
            return math.exp(a[0] + 0.5 * a[1] ** 2)
        if self.kind == "uniform":
            return 0.5 * (a[0] + a[1])
        return math.fsum(a) / len(a)

    def sample(self, rng: np.random.Generator) -> float:
        """抽一個值（隨機性由呼叫者的 generator 提供）/ draw one value from the caller's generator."""
        a = self.params
        if self.kind == "normal":
            return float(rng.normal(a[0], a[1]))
        if self.kind == "lognormal":
            return float(rng.lognormal(a[0], a[1]))
        if self.kind == "uniform":
            return float(rng.uniform(a[0], a[1]))
        return float(a[int(rng.integers(len(a)))])


@dataclass(frozen=True, slots=True)
class ComponentSpec:
    """一個 component type 的完整描述（spec §6.4）。
    Full description of one component type (spec §6.4).

    ``extra_port_kinds``：允許在 QHDL 中額外宣告的埠種類（例如多通道時間標記器）。
    ``extra_port_kinds``: port kinds a QHDL file may declare beyond ``ports`` (e.g. a multi-channel
    time tagger).
    """

    type_name: str
    architecture: Literal["photonic", "superconducting", "trapped_ion", "classical"]
    ports: tuple[PortSpec, ...]
    fidelity_levels: tuple[str, ...]
    design_fields: Mapping[str, FieldSpec]
    fabrication_fields: Mapping[str, FieldSpec]
    instance_fields: Mapping[str, FieldSpec]
    calibration_fields: Mapping[str, FieldSpec]
    runtime_fields: Mapping[str, FieldSpec]
    validity: ValidityDomain
    principle_zh: str
    principle_en: str
    references: tuple[str, ...]
    limitations: tuple[str, ...]
    model_factory: str
    extra_port_kinds: tuple[PortKind, ...] = ()

    def layer_fields(self, layer: Layer) -> Mapping[str, FieldSpec]:
        """取得某一層的欄位表 / field table of one layer."""
        if layer == "design":
            return self.design_fields
        if layer == "fabrication":
            return self.fabrication_fields
        if layer == "instance":
            return self.instance_fields
        if layer == "calibration":
            return self.calibration_fields
        return self.runtime_fields

    def param_of(self, layer: Layer, field_name: str) -> str:
        """欄位對應的標準參數名 / canonical parameter of a field."""
        spec = self.layer_fields(layer)[field_name]
        return spec.param if spec.param is not None else field_name

    def port(self, name: str) -> PortSpec | None:
        """依名稱取得埠 / port by name."""
        for p in self.ports:
            if p.name == name:
                return p
        return None

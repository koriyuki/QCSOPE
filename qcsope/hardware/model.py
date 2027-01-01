"""已解析的 QHDL 資料結構（spec §6.3–§6.6）。

Parsed QHDL data structures (spec §6.3-§6.6).

核心之外的邊界層：數值已轉為 SI float64，但保留來源（檔案與鍵）以供 provenance（spec §9.5）。
Boundary layer: values are already SI float64, but keep their source (file and key) for
provenance (spec §9.5).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Literal

from qcsope.hardware.registry import ComponentSpec, FieldKind, Layer, PortSpec
from qcsope.hardware.s_parameters import SParameterTable

__all__ = [
    "ComponentDecl",
    "Connection",
    "Distribution",
    "FieldValue",
    "OpticalGraph",
    "TemplateDecl",
]

DistKind = Literal["normal", "lognormal", "uniform", "truncated_normal", "table"]


@dataclass(frozen=True, slots=True)
class Distribution:
    """fabrication 層的機率分布（全部 SI）。
    A fabrication-layer probability distribution (all SI).

    Attributes:
        kind: 分布種類 / distribution kind.
        mode: ``deviation``（加到 design 名義值）或 ``absolute`` / added to nominal, or absolute.
        mean, sigma: normal / truncated_normal（deviation 時 mean 預設 0）。
        median, sigma_log: lognormal（sigma_log 為自然對數的標準差）/ sigma_log is std of ln.
        low, high: uniform 或 truncated_normal 的界限 / bounds.
        values, probs: table 分布 / table distribution.
        correlation_group: 共享亂數群組名（spec §7.16 晶圓共同偏移）/ shared-draw group name.
        rho: 與群組共同成分的相關係數平方根權重 ρ ∈ [0, 1] / correlation ρ with the group draw.
        lot: 製程批次 / process lot.
    """

    kind: DistKind
    mode: Literal["deviation", "absolute"]
    mean: float = 0.0
    sigma: float = 0.0
    median: float = 0.0
    sigma_log: float = 0.0
    low: float = 0.0
    high: float = 0.0
    values: tuple[float, ...] = ()
    probs: tuple[float, ...] = ()
    correlation_group: str | None = None
    rho: float = 0.0
    lot: str | None = None


@dataclass(frozen=True, slots=True)
class FieldValue:
    """一個已解析的欄位值 / one parsed field value.

    Attributes:
        layer: 所在狀態層 / state layer.
        field: QHDL 中的欄位名（以點連接）/ field name as written (dotted).
        param: 標準參數名 / canonical parameter name.
        kind: 欄位種類 / field kind.
        value_si: 數值（quantity / dimensionless / int）/ numeric value.
        uncertainty_si: 不確定度（SI）/ uncertainty (SI).
        text: enum / string / ref / component_ref / control 的文字值 / text value.
        flag: bool 值 / bool value.
        distribution: fabrication 分布 / fabrication distribution.
        range_si: 致動器或調諧範圍 / actuator or tuning range.
        meta: 其他字串中繼資料（calibrated_at、routine、actuator 等）/ other string metadata.
        source_ref: ``檔案:鍵`` / ``file:key``.
        table: S 參數檔的內容 / the content of an S-parameter file.
    """

    layer: Layer
    field: str
    param: str
    kind: FieldKind
    value_si: float | None = None
    uncertainty_si: float | None = None
    text: str | None = None
    flag: bool | None = None
    distribution: Distribution | None = None
    range_si: tuple[float, float] | None = None
    meta: Mapping[str, str] = dc_field(default_factory=dict)
    source_ref: str = ""
    table: SParameterTable | None = None


@dataclass(frozen=True, slots=True)
class ComponentDecl:
    """一個元件宣告 / one component declaration.

    Attributes:
        id: 元件 id / component id.
        type: component type 名稱 / type name.
        fidelity: 精度層級 L0–L3 / fidelity level.
        spec: 型別規格 / type spec.
        values: 層 → 欄位名 → 值 / layer → field → value.
        ports: 埠（型別埠 + 宣告的額外埠）/ ports (type ports + declared extras).
        source: 宣告所在檔案 / declaring file.
    """

    id: str
    type: str
    fidelity: str
    spec: ComponentSpec
    values: Mapping[Layer, Mapping[str, FieldValue]]
    ports: tuple[PortSpec, ...]
    source: str = ""

    def layer(self, layer: Layer) -> Mapping[str, FieldValue]:
        """某一層的欄位 / fields of one layer."""
        return self.values.get(layer, {})

    def port(self, name: str) -> PortSpec | None:
        """依名稱取得埠 / port by name."""
        for p in self.ports:
            if p.name == name:
                return p
        return None


@dataclass(frozen=True, slots=True)
class TemplateDecl:
    """可重用參數區塊（spec §6.1 ``templates``）/ reusable parameter block."""

    id: str
    type: str
    values: Mapping[str, FieldValue]
    source: str = ""


@dataclass(frozen=True, slots=True)
class Connection:
    """兩個埠之間的連線 / a connection between two ports.

    Attributes:
        src / dst: ``元件.埠`` / ``component.port``.
        medium: 傳輸介質：光學連線為 fiber 或 free_space，其他為 electrical / medium type: fiber or
            free_space for an optical connection, electrical for the others.
        length_m: 介質長度（m），未指定為 None / medium length (m) or None.
    """

    src: str
    dst: str
    medium: str | None = None
    length_m: float | None = None


@dataclass(frozen=True, slots=True)
class OpticalGraph:
    """連線圖：節點為埠，邊為連線（spec §6.6）。
    Connection graph: nodes are ports, edges are connections (spec §6.6)."""

    nodes: tuple[str, ...]
    edges: tuple[Connection, ...]

    def outgoing(self, port: str) -> tuple[Connection, ...]:
        """自某埠出發的連線 / connections leaving a port."""
        return tuple(e for e in self.edges if e.src == port)

    def incoming(self, port: str) -> tuple[Connection, ...]:
        """進入某埠的連線 / connections entering a port."""
        return tuple(e for e in self.edges if e.dst == port)

    def downstream(self, component_id: str) -> tuple[str, ...]:
        """直接下游的元件 id（排序）/ directly downstream component ids (sorted)."""
        out = {e.dst.split(".", 1)[0] for e in self.edges if e.src.split(".", 1)[0] == component_id}
        return tuple(sorted(out))

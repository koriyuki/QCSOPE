"""P6：排程與 feed-forward（spec §10.8）/ P6: scheduling and feed-forward (spec §10.8).

1. 依串流順序計算每個量測的時間：不需 feed-forward 的光子在抵達時量測（t = 0）；需要 feed-forward
   的光子等到所有 X 依賴（含其副產物 signal）的偵測結果經過電子鏈（time tagger → 控制器 → EO
   致動器）後才量測。
   Measurement times: photons without feed-forward are measured on arrival (t = 0); feed-forward
   photons wait until every X-dependency outcome (including its byproduct signals) has passed the
   electronics chain (time tagger → controller → EO actuator).
2. 等待時光子存放於延遲線；選擇最短的足夠長度（裝置提供離散長度，取上界）。
   Waiting photons sit in delay lines; the shortest sufficient discrete length is chosen.
3. 檢查 / checks：沒有足夠長的延遲線 → COMP-E041（截止時間無法滿足）；延遲線數量不足 → COMP-E040；
   以熱光致動器做 feed-forward → COMP-E021。
4. 輸出每個光子的延遲與延遲線損耗（延遲越長損耗越大）/ per-photon delay and delay-line loss.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from qcsope.compiler.fusion import FusionNetwork, MeasurementSlot
from qcsope.compiler.modules import FBQCInventory, ModuleInstruments
from qcsope.errors import CompileError

__all__ = ["FFRule", "Schedule", "schedule_network"]


@dataclass(frozen=True)
class FFRule:
    """一條 feed-forward 規則（PIR ``feedforward``）/ one feed-forward rule.

    角度 = (−1)^{⊕ x_signals} base_angle；``inputs`` 為所需的全部原始 signal（含副產物）。
    Angle = (−1)^{⊕ x_signals} base_angle; ``inputs`` lists every raw signal needed (byproducts too).
    """

    id: str
    measurement: int
    module: str
    base_angle: float
    x_signals: tuple[str, ...]
    inputs: tuple[str, ...]
    route: str
    latency_s: float
    latency_budget_s: float

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "inputs": list(self.inputs),
            "logic": {
                "kind": "parity_angle",
                "base_angle": self.base_angle,
                "x_signals": list(self.x_signals),
                "route": self.route,
            },
            "latency_budget_s": self.latency_budget_s,
        }


@dataclass(frozen=True)
class Schedule:
    """P6 的結果 / result of P6.

    Attributes:
        time_s: 量測 id → 量測時間（自產生起算）/ measurement id → measurement time.
        delay_line: 量測 id → 使用的延遲線元件（None = 不延遲）/ delay line used.
        delay_transmission: 量測 id → 延遲線功率透射 / delay-line power transmission.
        latency_s: 最長的 feed-forward 鏈 / longest feed-forward chain.
        duration_s: 執行時間（時槽數 × t_slot）/ execution time.
    """

    slot_s: float
    time_s: Mapping[int, float]
    delay_line: Mapping[int, str | None]
    delay_transmission: Mapping[int, float]
    ff_rules: tuple[FFRule, ...]
    latency_s: float
    duration_s: float
    lines_used: Mapping[str, int] = field(default_factory=dict)
    delay_length_m: float = 0.0

    @property
    def n_delay_lines(self) -> int:
        return int(sum(self.lines_used.values()))


def _closure(m: MeasurementSlot, by_signal: Mapping[str, MeasurementSlot]) -> set[str]:
    """計算 ⊕ x_signals 所需的全部原始 signal / every raw signal needed to evaluate the X parity."""
    need: set[str] = set()
    stack = list(m.x_signals)
    while stack:
        s = stack.pop()
        if s in need:
            continue
        need.add(s)
        src = by_signal.get(s)
        if src is not None and src.basis != "Z":
            stack.extend(src.z_signals)
    return need


def schedule_network(
    net: FusionNetwork,
    inv: FBQCInventory,
    mods: ModuleInstruments,
    route_of: Mapping[int, str] | None = None,
    slot_s: float = 12.5e-9,
) -> Schedule:
    """P6 排程 / P6 scheduling.

    Args:
        route_of: 量測 id → feed-forward 電子路徑（``fpga`` / ``host``；預設 ``fpga``）/ route per
            feed-forward measurement.

    Raises:
        CompileError: COMP-E021、COMP-E040、COMP-E041。
    """
    route_of = dict(route_of or {})
    by_signal = {m.signal: m for m in net.measurements}
    time_s: dict[int, float] = {}
    line_of: dict[int, str | None] = {}
    trans: dict[int, float] = {}
    rules: list[FFRule] = []
    used: dict[str, int] = {}
    caps = {d.component: d.count for d in inv.delay_lines}
    latency = 0.0
    for kind, mid in net.steps:
        if kind != "meas":
            continue
        m = net.measurements[mid]
        if not m.feedforward:
            time_s[mid] = 0.0
            line_of[mid] = None
            trans[mid] = 1.0
            continue
        if m.module == "mx_static":
            raise CompileError(
                "COMP-E021",
                f"量測 {m.signal} 需要 feed-forward，但指派到熱光（慢速）模組 mx_static",
                f"measurement {m.signal} needs feed-forward but is assigned to the slow thermo-optic module "
                "mx_static",
                "使用 mx_eo（電光）模組，或避免非 Pauli 角度的適應性量測",
                "use an mx_eo (electro-optic) module, or avoid adaptive non-Pauli angles",
            )
        route = route_of.get(mid, "fpga")
        lat = mods.ff_latency(route, "eo")
        inputs = _closure(m, by_signal)
        ready = max(
            (time_s.get(by_signal[s].id, 0.0) if s in by_signal else 0.0 for s in inputs), default=0.0
        )
        need = ready + lat
        choice = None
        for d in inv.delay_lines:
            if d.delay_s + 1e-15 >= need and used.get(d.component, 0) < caps[d.component]:
                choice = d
                break
        if choice is None:
            longest = inv.delay_lines[-1] if inv.delay_lines else None
            if longest is None or longest.delay_s + 1e-15 < need:
                raise CompileError(
                    "COMP-E041",
                    f"{m.signal} 的 feed-forward 需要 {need * 1e9:.1f} ns 的延遲，但最長的延遲線只有 "
                    f"{(longest.delay_s if longest else 0.0) * 1e9:.1f} ns",
                    f"feed-forward for {m.signal} needs a {need * 1e9:.1f} ns delay but the longest delay "
                    f"line holds {(longest.delay_s if longest else 0.0) * 1e9:.1f} ns",
                    "縮短電子延遲鏈（time tagger、控制器、致動器）或加入更長的延遲線",
                    "shorten the electronics chain (tagger, controller, actuator) or add a longer delay line",
                )
            raise CompileError(
                "COMP-E040",
                f"延遲線不足：{m.signal} 需要 ≥ {need * 1e9:.1f} ns，但足夠長的延遲線都已使用"
                f"（已用 {dict(used)}）",
                f"insufficient delay lines: {m.signal} needs ≥ {need * 1e9:.1f} ns but every long enough "
                f"line is in use (used {dict(used)})",
                "加入延遲線或減少需要 feed-forward 的量測",
                "add delay lines or reduce the number of feed-forward measurements",
            )
        used[choice.component] = used.get(choice.component, 0) + 1
        time_s[mid] = choice.delay_s
        line_of[mid] = choice.component
        trans[mid] = mods.delay_transmission(choice.component)
        latency = max(latency, need)
        rules.append(
            FFRule(
                f"{m.signal}_phase",
                mid,
                m.module,
                m.angle,
                m.x_signals,
                tuple(sorted(inputs)),
                route,
                lat,
                choice.delay_s - ready,
            )
        )
    duration = (int(max(time_s.values(), default=0.0) // slot_s) + 1) * slot_s
    length = sum(d.length_m * used.get(d.component, 0) for d in inv.delay_lines)
    return Schedule(slot_s, time_s, line_of, trans, tuple(rules), latency, duration, used, length)

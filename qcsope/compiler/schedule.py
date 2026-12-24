"""P6：排程與 feed-forward（spec §10.8）/ P6: scheduling and feed-forward (spec §10.8).

串流（just-in-time）模型 / streaming (just-in-time) model:

1. 依串流順序處理。資源態在第一次被使用時、於「古典前緣」之前一條 feed-forward 延遲線的時間產生：
   B = ⌈max(0, R − d_ff)⌉（取到時槽），R 為目前已知最晚 signal 的時間加電子鏈延遲，d_ff 為最短足夠長的延遲線。
   因此每個光子只需等待約一個 feed-forward 跳躍，而非整條鏈（深電路不會累積延遲）。
   Steps are processed in streaming order. A resource state is generated at its first use, one
   feed-forward line before
   the classical frontier: B = max(0, R − d_ff) rounded up to a slot, with R the latest known signal time plus the
   electronics latency. Each photon then waits about one feed-forward hop, never the whole chain.
2. 不需 feed-forward 的光子抵達即量測；需要的光子等到 X 依賴（含副產物 signal）經過電子鏈
   （time tagger → 控制器 → EO 致動器）後才量測，期間存放於延遲線（取最短的足夠長度）。fusion 中
   較早產生的光子也在延遲線中等待較晚的夥伴。
   Photons without feed-forward are measured on arrival; feed-forward photons wait in a delay line
   (the shortest sufficient length) until every X-dependency has passed the electronics chain. In a
   fusion the earlier photon also waits in a delay line for its partner.
3. 檢查 / checks：沒有足夠長的延遲線 → COMP-E041；同一時槽進入同一種延遲線的光子多於裝置數量
   （光纖可同時存放不同時槽的脈衝）→ COMP-E040；以熱光致動器做 feed-forward → COMP-E021。
   No line long enough → E041; more photons entering one line type in the same slot than the device
   has (a fiber holds pulses of different slots at once) → E040; thermo-optic feed-forward → E021.
4. 輸出每個光子的延遲線損耗（延遲越長損耗越大）/ per-photon delay-line loss.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from qcsope.compiler.fusion import FusionNetwork, MeasurementSlot
from qcsope.compiler.modules import FBQCInventory, ModuleInstruments
from qcsope.errors import CompileError

__all__ = ["FFRule", "Schedule", "schedule_network"]


@dataclass(frozen=True, slots=True)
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
    #: 古典項 (clbit, θ)：角度 = (−1)^{⊕x}(base + Σ θ·b_clbit) / classical terms.
    classical_terms: tuple[tuple[int, float], ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "inputs": list(self.inputs),
            "logic": {
                "kind": "parity_angle",
                "base_angle": self.base_angle,
                "x_signals": list(self.x_signals),
                "classical_terms": [[c, th] for c, th in self.classical_terms],
                "route": self.route,
            },
            "latency_budget_s": self.latency_budget_s,
        }


@dataclass(frozen=True, slots=True)
class Schedule:
    """P6 的結果 / result of P6.

    Attributes:
        time_s: 量測 id → 量測時間（自產生起算）/ measurement id → measurement time.
        delay_line: 量測 id → 使用的延遲線元件（None = 不延遲）/ delay line used.
        delay_transmission: 量測 id → 延遲線功率透射 / delay-line power transmission.
        wait_transmission: qubit → fusion 前等待夥伴的延遲線透射 / transmission of a fusion photon that
            waited for its partner.
        birth_s: 資源態 id → 產生時間 / resource-state id → generation time.
        wait_line: qubit → fusion 前等待用的延遲線元件（可串接多次）/ delay lines a waiting fusion photon
            used (possibly several passes).
        peak_modules: 每種模組在同一時槽的最大同時使用數（``generators.<kind>``、``fusion.<kind>``、
            ``measurement.<kind>``、``switch.switch``）；模組在不同時槽間重複使用 / peak per-slot use of
            each module kind; modules are reused from slot to slot.
        lines_used: 每種延遲線同一時槽的最大同時使用數 / peak per-slot use of each line type.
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
    wait_transmission: Mapping[int, float] = field(default_factory=dict)
    birth_s: Mapping[int, float] = field(default_factory=dict)
    wait_line: Mapping[int, tuple[str, ...]] = field(default_factory=dict)
    peak_modules: Mapping[str, int] = field(default_factory=dict)

    @property
    def n_delay_lines(self) -> int:
        return int(sum(self.lines_used.values()))


def _closure(
    m: MeasurementSlot,
    by_signal: Mapping[str, MeasurementSlot],
    by_clbit: Mapping[int, MeasurementSlot] | None = None,
) -> set[str]:
    """計算 ⊕ x_signals 與古典項所需的全部原始 signal / every raw signal needed to evaluate the X
    parity and the classical terms (an output bit is its raw outcome ⊕ its X signals)."""
    need: set[str] = set()
    stack = list(m.x_signals)
    for c, _th in m.c_terms:
        out = (by_clbit or {})[c]
        stack.extend((out.signal, *out.x_signals))
    while stack:
        s = stack.pop()
        if s in need:
            continue
        need.add(s)
        src = by_signal.get(s)
        if src is not None and src.basis != "Z":
            stack.extend(src.z_signals)
    return need


def _peak_modules(
    net: FusionNetwork,
    birth: Mapping[int, float],
    fusion_t: Mapping[int, float],
    time_s: Mapping[int, float],
    slot_s: float,
    per_module: Callable[[str], int] = lambda key: 0,
) -> dict[str, int]:
    """每種模組（與其探測器，``detectors.<模組>``）每個時槽的同時使用數的最大值 / peak per-slot use of
    each module kind and of its detectors."""
    per: dict[tuple[str, int], int] = {}

    def add(key: str, t: float, n: int) -> None:
        k = (key, round(t / slot_s))
        per[k] = per.get(k, 0) + n

    for r in net.resource_states:
        t = birth.get(r.id, 0.0)
        add(f"generators.{r.kind}", t, r.multiplexing)
        add("switch.switch", t, max(r.multiplexing - 1, 0))
    for f in net.fusions:
        add(f"fusion.{f.kind}", fusion_t.get(f.id, 0.0), 1)
    for m in net.measurements:
        add(f"measurement.{m.module}", time_s.get(m.id, 0.0), 1)
    # 探測器隨模組使用（每個時槽）/ detectors in use with their modules, per slot
    det: dict[tuple[str, int], int] = {}
    for (key, sl), n in per.items():
        if key != "switch.switch":
            det[(f"detectors.{key}", sl)] = n * per_module(key)
    per.update(det)
    peak: dict[str, int] = {}
    for (key, _slot), n in per.items():
        peak[key] = max(peak.get(key, 0), n)
    return dict(sorted(peak.items()))


def _check_peak(peak: Mapping[str, int], inv: FBQCInventory) -> None:
    """同一時槽需要的模組多於裝置數量 → COMP-E030 / more modules in one slot than exist → COMP-E030."""
    have = inv.counts()
    short = []
    for key, n in peak.items():
        group, _, kind = key.partition(".")
        h = have.get(group, {}).get(kind, 0)
        if group == "detectors" and n == 0:
            continue
        if n > h:
            short.append(f"{key}: need {n} per slot, have {h}")
    if short:
        raise CompileError(
            "COMP-E030",
            "裝置資源不足（同一時槽）：" + "；".join(short),
            "insufficient device resources (per slot): " + "; ".join(short),
            "降低多工度 M、選擇較少資源的路徑，或使用更大的裝置",
            "lower the multiplexing M, choose leaner paths, or use a larger device",
        )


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
    by_clbit = {m.clbit: m for m in net.measurements if m.role == "output" and m.clbit is not None}
    lines = list(inv.delay_lines)
    caps = {d.component: d.count for d in lines}

    # 因果下限：量測結果最早只能作用在下一個時槽的光子上，即使 L0 理想電子學延遲為 0 /
    # causal floor: an outcome can act at the earliest on the next slot's photon, even with ideal
    # (zero-latency, L0) electronics
    def hop_latency(route: str) -> float:
        return max(mods.ff_latency(route, "eo"), slot_s)

    lat_default = hop_latency("fpga") if "fpga" in inv.feedforward else 0.0
    slot_of: dict[tuple[str, int], int] = {}

    def line_for(wait: float, what: str) -> Any:
        if wait <= 1e-15:
            return None
        for d in lines:
            if d.delay_s + 1e-15 >= wait:
                return d
        longest = lines[-1] if lines else None
        raise CompileError(
            "COMP-E041",
            f"{what} 需要 {wait * 1e9:.1f} ns 的延遲，但最長的延遲線只有 "
            f"{(longest.delay_s if longest else 0.0) * 1e9:.1f} ns",
            f"{what} needs a {wait * 1e9:.1f} ns delay but the longest delay line holds "
            f"{(longest.delay_s if longest else 0.0) * 1e9:.1f} ns",
            "縮短電子延遲鏈（time tagger、控制器、致動器）或加入更長的延遲線",
            "shorten the electronics chain (tagger, controller, actuator) or add a longer delay line",
        )

    def free(d: Any, t_in: float) -> bool:
        return slot_of.get((d.component, round(t_in / slot_s)), 0) < caps[d.component]

    def occupy(d: Any, t_in: float, what: str) -> None:
        key = (d.component, round(t_in / slot_s))
        slot_of[key] = slot_of.get(key, 0) + 1
        if slot_of[key] > caps[d.component]:
            raise CompileError(
                "COMP-E040",
                f"延遲線不足：{what} 需要 {d.component}，但該時槽的 {caps[d.component]} 條都已使用",
                f"insufficient delay lines: {what} needs {d.component} but all {caps[d.component]} are in "
                "use in that slot",
                "加入延遲線或減少需要 feed-forward 的量測",
                "add delay lines or reduce the number of feed-forward measurements",
            )

    # 每個 feed-forward 跳躍的延遲線長度 / line length of one feed-forward hop
    d_ff = 0.0
    if any(m.feedforward for m in net.measurements) and lines:
        hop = next((d for d in lines if d.delay_s + 1e-15 >= lat_default), lines[-1])
        d_ff = hop.delay_s
    owner_of = {q: r.id for r in net.resource_states for q in r.qubits}
    birth: dict[int, float] = {}
    sig_t: dict[str, float] = {}
    time_s: dict[int, float] = {}
    line_of: dict[int, str | None] = {}
    trans: dict[int, float] = {}
    wait_t: dict[int, float] = {}
    wait_line: dict[int, tuple[str, ...]] = {}
    rules: list[FFRule] = []
    frontier = 0.0
    latency = 0.0

    def born(r: int) -> float:
        """資源態在第一次被使用時、於古典前緣前一個 feed-forward 跳躍產生 / a state is generated at its
        first use, one feed-forward hop before the classical frontier."""
        if r not in birth:
            # 光源只在時槽上觸發，所以向上取到下一個時槽 / sources fire on the slot clock only, so round up
            # to the next slot
            birth[r] = max(0, math.ceil((frontier - d_ff) / slot_s - 1e-6)) * slot_s
        return birth[r]

    fusion_t: dict[int, float] = {}
    for kind, i in net.steps:
        if kind == "prep":
            continue  # 延後到第一次使用時才產生 / generated lazily at first use
        if kind == "fuse":
            f = net.fusions[i]
            ta, tb = (born(owner_of[q]) for q in f.qubits)
            t_f = max(ta, tb)
            early = f.qubits[0] if ta < tb else f.qubits[1]
            # 等待超過最長的線時串接多次（光纖迴圈記憶，損耗相乘）/ waits longer than the longest
            # line chain several passes (a fiber-loop memory; losses multiply)
            remaining, t_in, chain = abs(ta - tb), min(ta, tb), []
            while lines and remaining > lines[-1].delay_s + 1e-15:
                chain.append(lines[-1])
                remaining -= lines[-1].delay_s
            last = line_for(remaining, f"fusion f{f.id}")
            if last is not None:
                # 最短的合適線在該時槽已滿時改用較長的線（多等的時間只是讓早到的光子晚一點到）
                # if the shortest fitting line is full in that slot, take a longer one
                t_last = t_in + sum(d.delay_s for d in chain)
                for d in lines:
                    if d.delay_s >= last.delay_s and free(d, t_last):
                        last = d
                        break
                chain.append(last)
            if chain:
                tr = 1.0
                for d in chain:
                    occupy(d, t_in, f"fusion f{f.id}")
                    t_in += d.delay_s
                    tr *= mods.delay_transmission(d.component)
                wait_t[early] = tr
                wait_line[early] = tuple(d.component for d in chain)
            retries = max(1, int(f.retries))
            if retries > 1 and lines:
                # 重試（spec §10.5）：每次失敗後，已組好的那一塊在最短的延遲線緩衝一個時槽，等新的一塊；
                # 最壞情況下結果晚 (R−1) 個時槽，緩衝線在那些時槽被占用（損耗已在 plan 的 assembly_q）/
                # retries: after each failure the assembled piece waits one slot in the shortest line
                # for a fresh piece; the outcome is up to R−1 slots later and the buffer line is in use
                # for those slots (its loss is already in the plan's assembly_q)
                for j in range(retries - 1):
                    occupy(lines[0], t_f + j * slot_s, f"retry buffer of fusion f{f.id}")
                t_f += (retries - 1) * slot_s
            for s in (f"f{f.id}x", f"f{f.id}z"):
                sig_t[s] = t_f
            fusion_t[f.id] = t_f
            frontier = max(frontier, t_f)
        else:
            m = net.measurements[i]
            b = born(owner_of[m.qubit])
            if not m.feedforward:
                time_s[i] = b
                line_of[i] = None
                trans[i] = 1.0
                sig_t[m.signal] = b
                frontier = max(frontier, b)
                continue
            if m.module == "mx_static":
                raise CompileError(
                    "COMP-E021",
                    f"量測 {m.signal} 需要 feed-forward，但指派到熱光（慢速）模組 mx_static",
                    f"measurement {m.signal} needs feed-forward but is assigned to the slow thermo-optic "
                    "module mx_static",
                    "使用 mx_eo（電光）模組，或避免非 Pauli 角度的適應性量測",
                    "use an mx_eo (electro-optic) module, or avoid adaptive non-Pauli angles",
                )
            route = route_of.get(i, "fpga")
            lat = hop_latency(route)
            inputs = _closure(m, by_signal, by_clbit)
            ready = max((sig_t.get(s, 0.0) for s in inputs), default=0.0)
            need = max(ready + lat, b)
            d = line_for(need - b, f"{m.signal} 的 feed-forward / feed-forward for {m.signal}")
            t_m = b + (d.delay_s if d is not None else 0.0)
            if d is not None:
                occupy(d, b, m.signal)
            time_s[i] = t_m
            line_of[i] = d.component if d is not None else None
            trans[i] = mods.delay_transmission(d.component) if d is not None else 1.0
            sig_t[m.signal] = t_m
            frontier = max(frontier, t_m + lat)
            latency = max(latency, t_m)
            rules.append(
                FFRule(
                    f"{m.signal}_phase",
                    i,
                    m.module,
                    m.angle,
                    m.x_signals,
                    tuple(sorted(inputs)),
                    route,
                    lat,
                    t_m - ready,
                    m.c_terms,
                )
            )
    peak = _peak_modules(net, birth, fusion_t, time_s, slot_s, inv.detectors_per_module)
    _check_peak(peak, inv)
    used: dict[str, int] = {}
    for (comp, _slot), n in slot_of.items():
        used[comp] = max(used.get(comp, 0), n)
    per_line = {d.component: d.length_m for d in lines}
    length = sum(per_line[c] * n for c, n in used.items())
    end = max([*time_s.values(), *birth.values(), *fusion_t.values(), 0.0])
    duration = (int(end // slot_s) + 1) * slot_s
    return Schedule(
        slot_s,
        time_s,
        line_of,
        trans,
        tuple(rules),
        latency,
        duration,
        used,
        length,
        wait_t,
        birth,
        wait_line,
        peak,
    )

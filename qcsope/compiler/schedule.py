"""P6：排程與 feed-forward（spec §10.8）/ P6: scheduling and feed-forward (spec §10.8).

串流（just-in-time）模型 / streaming (just-in-time) model:

1. 依串流順序處理。資源態在第一次被使用時、於「古典前緣」之前一條 feed-forward 延遲線的時間產生：
   B = ⌈max(0, R − d_ff)⌉（取到時槽），R 為目前已知最晚 signal 的時間加電子鏈延遲，d_ff 為最短足夠長的延遲線。
   因此每個光子只需等待約一個 feed-forward 跳躍，而非整條鏈（深電路不會累積延遲）。
   Steps are processed in streaming order. A resource state is generated at its first use, one
   feed-forward line before
   the classical frontier: B = max(0, R − d_ff) rounded up to a slot, with R the latest known signal time plus the
   electronics latency. Each photon then waits about one feed-forward hop, never the whole chain.
   可重試的節點組裝（spec §10.5）最多用 R_v 個連續時槽，光子在最後一個時槽才可用（排程固定，先成功的那次在
   延遲線中緩衝到該時槽），所以它提早 R_v − 1 個時槽開始，使「可用時間」落在 B。
   A retried node assembly (spec §10.5) takes up to R_v consecutive slots and its photons are available
   in the last one only (the schedule is fixed; an earlier success is buffered in delay lines until
   then), so it starts R_v − 1 slots early to have them ready at B. 最後整體平移，使最早的產生在時槽 0 /
   finally everything is shifted so that the earliest generation is in slot 0.
2. 不需 feed-forward 的光子抵達即量測；需要的光子等到 X 依賴（含副產物 signal）經過電子鏈
   （time tagger → 控制器 → EO 致動器）後才量測，期間存放於延遲線（取最短的足夠長度）。fusion 中
   較早產生的光子也在延遲線中等待較晚的夥伴。
   Photons without feed-forward are measured on arrival; feed-forward photons wait in a delay line
   (the shortest sufficient length) until every X-dependency has passed the electronics chain. In a
   fusion the earlier photon also waits in a delay line for its partner.
3. 模組在時槽間重複使用；同一時槽不夠時，節點組裝與節點間的 fusion 延後到有空的時槽（光子多等待，損耗計入）。
   Modules are reused from slot to slot; when a slot has too few left, a node assembly or a fusion between
   nodes is put off until there are enough (the photons waiting for it lose more).
4. 檢查 / checks：沒有足夠長的延遲線 → COMP-E041；同一時槽進入同一種延遲線的光子多於裝置數量
   （光纖可同時存放不同時槽的脈衝）→ COMP-E040；以熱光致動器做 feed-forward → COMP-E021。
   No line long enough → E041; more photons entering one line type in the same slot than the device
   has (a fiber holds pulses of different slots at once) → E040; thermo-optic feed-forward → E021.
5. 輸出每個光子的延遲線損耗（延遲越長損耗越大）/ per-photon delay-line loss.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from qcsope.compiler.fusion import FusionNetwork, MeasurementSlot
from qcsope.compiler.modules import FBQCInventory, ModuleInstruments
from qcsope.compiler.pir import split_slot
from qcsope.errors import CompileError

__all__ = ["FFRule", "Schedule", "assembly_retries", "schedule_network"]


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
        wait_transmission: qubit → fusion 前等待夥伴（或空的 fusion 模組）的延遲線透射 / transmission of a
            fusion photon that waited for its partner (or for a free fusion module).
        birth_s: 資源態 id → （第一次嘗試的）產生時間 / resource-state id → generation time (first attempt).
        ready_s: 資源態 id → 其光子最早可用的時間：節點組裝最後一次重試的時槽 / resource-state id → when
            its photons are available: the slot of the node assembly's last retry.
        buffer_line: 節點 → 組裝先成功時緩衝到 ready_s 用的延遲線元件 / node → the delay line that buffers
            its retried assembly until ready_s.
        crowded: 模組或延遲線被占用，使某個組裝、fusion 或光子等得比在空的裝置上久 / taken modules or delay
            lines made some assembly, fusion or photon wait longer than on an idle device.
        wait_line: qubit → fusion 前等待用的延遲線元件（可串接多次）/ delay lines a waiting fusion photon
            used (possibly several passes).
        peak_modules: 每種模組在同一時槽的最大同時使用數（``generators.<kind>``、``fusion.<kind>``、
            ``measurement.<kind>``、``switch.switch``）；模組在不同時槽間重複使用 / peak per-slot use of
            each module kind; modules are reused from slot to slot.
        lines_used: 每種延遲線同一時槽的最大同時使用數 / peak per-slot use of each line type.
        latency_s: 最長的 feed-forward 鏈，由鏈的第一個 signal 起算 / longest feed-forward chain, from the
            chain's first signal.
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
    ready_s: Mapping[int, float] = field(default_factory=dict)
    buffer_line: Mapping[int, str] = field(default_factory=dict)
    crowded: bool = False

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


def assembly_retries(net: FusionNetwork) -> dict[int, int]:
    """節點 → 其組裝（片段製備與合併 fusion）的最多嘗試次數 / node → attempts of its assembly (pieces and
    merge fusions)."""
    return {f.nodes[0]: max(1, int(f.retries)) for f in net.fusions if f.purpose == "merge"}


def _peak_modules(
    net: FusionNetwork,
    birth: Mapping[int, float],
    fusion_t: Mapping[int, float],
    time_s: Mapping[int, float],
    slot_s: float,
    per_module: Callable[[str], int] = lambda key: 0,
) -> dict[str, int]:
    """每種模組（與其探測器，``detectors.<模組>``）每個時槽的同時使用數的最大值；重試的組裝在每個嘗試時槽都
    用一組新的片段與合併 fusion。熱光量測模組 ``mx_static`` 的角度是靜態設定（τ_th ≫ t_slot，spec §7.4），一個
    模組在整個程式（每個 shot 重複）只有一個角度：需要的模組數是各角度的最大同時使用數之和。
    Peak per-slot use of each module kind and of its detectors; a retried assembly uses fresh pieces and its
    merge fusions in every slot it may try in. The angle of a thermo-optic ``mx_static`` module is a static
    setting (τ_th ≫ t_slot, spec §7.4), one per module for the whole program (which every shot repeats): the
    modules needed are the sum over the angles of each angle's peak use."""
    per: dict[tuple[str, int], int] = {}

    def add(key: str, t: float, n: int, attempts: int = 1) -> None:
        for j in range(attempts):
            k = (key, round(t / slot_s) + j)
            per[k] = per.get(k, 0) + n

    tries = assembly_retries(net)
    for r in net.resource_states:
        t, n_try = birth.get(r.id, 0.0), tries.get(r.node, 1)
        add(f"generators.{r.kind}", t, r.multiplexing, n_try)
        add("switch.switch", t, max(r.multiplexing - 1, 0), n_try)
    for f in net.fusions:
        # 合併 fusion 的 fusion_t 是最後一次嘗試 / a merge's fusion_t is its last attempt
        n_try = tries[f.nodes[0]] if f.purpose == "merge" else 1
        add(f"fusion.{f.kind}", fusion_t.get(f.id, 0.0) - (n_try - 1) * slot_s, 1, n_try)
    fixed: dict[tuple[float, int], int] = {}  # (靜態角度, 時槽) → 使用數 / (static angle, slot) → uses
    for m in net.measurements:
        t = time_s.get(m.id, 0.0)
        if m.module == "mx_static":
            use = (round(m.angle % (2.0 * math.pi), 9) % round(2.0 * math.pi, 9), round(t / slot_s))
            fixed[use] = fixed.get(use, 0) + 1
        else:
            add(f"measurement.{m.module}", t, 1)
    if fixed:
        by_angle: dict[float, int] = {}
        for (angle, _slot), n in fixed.items():
            by_angle[angle] = max(by_angle.get(angle, 0), n)
        per[("measurement.mx_static", 0)] = sum(by_angle.values())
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
    crowded = False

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

    def free(d: Any, t_in: float, n: int = 1) -> bool:
        return slot_of.get((d.component, round(t_in / slot_s)), 0) + n <= caps[d.component]

    def available(d: Any, t_in: float) -> Any:
        """d 在該時槽已滿時改用較長的空線（光子只是多等一會）；都滿時仍為 d / a longer free line when d is
        full in that slot (the photon merely waits longer); d itself when every one is full."""
        nonlocal crowded
        crowded = crowded or not free(d, t_in)
        return next((x for x in lines if x.delay_s >= d.delay_s and free(x, t_in)), d)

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

    def store(t_in: float, wait: float, what: str) -> list[Any]:
        """讓光子等待 ``wait``：用最短的空線；沒有夠長的空線時先過一次最長的空線再等剩下的時間（光纖迴圈記憶，
        損耗相乘）/ hold a photon for ``wait``: the shortest free line that is long enough; without one,
        pass the longest free line and hold for the rest (a fiber-loop memory; the losses multiply)."""
        chain: list[Any] = []
        while wait > 1e-15:
            # 沒有任何延遲線 → COMP-E041；全都滿 → occupy 拋出 COMP-E040 / no line at all → COMP-E041; all
            # full → occupy raises COMP-E040
            best = line_for(min(wait, lines[-1].delay_s if lines else wait), what)
            d = available(best, t_in)
            if not free(d, t_in):
                d = next((x for x in reversed(lines) if x.delay_s > 1e-15 and free(x, t_in)), d)
            occupy(d, t_in, what)
            chain.append(d)
            t_in += d.delay_s
            wait -= d.delay_s
        return chain

    # 每個 feed-forward 跳躍的延遲線長度 / line length of one feed-forward hop
    d_ff = 0.0
    if any(m.feedforward for m in net.measurements) and lines:
        hop = next((d for d in lines if d.delay_s + 1e-15 >= lat_default), lines[-1])
        d_ff = hop.delay_s
    owner_of = {q: r.id for r in net.resource_states for q in r.qubits}
    birth: dict[int, float] = {}
    ready: dict[int, float] = {}
    buffer_line: dict[int, str] = {}
    tries = assembly_retries(net)
    pieces: dict[int, list[Any]] = {}
    #: 節點組裝每個時槽用的模組；節點間的 fusion 另由 fusion_slot 安排 / the modules a node assembly uses in each
    #: of its slots; fusion_slot places the fusions between nodes
    demand: dict[int, dict[str, int]] = {}
    for rs in net.resource_states:
        pieces.setdefault(rs.node, []).append(rs)
        per = demand.setdefault(rs.node, {})
        for key, n in ((f"generators.{rs.kind}", rs.multiplexing), ("switch.switch", rs.multiplexing - 1)):
            per[key] = per.get(key, 0) + n
    for fs in net.fusions:
        if fs.purpose == "merge":
            per = demand[fs.nodes[0]]
            per[f"fusion.{fs.kind}"] = per.get(f"fusion.{fs.kind}", 0) + 1
    have = {f"{group}.{kind}": n for group, table in inv.counts().items() for kind, n in table.items()}
    busy: dict[tuple[str, int], int] = {}
    sig_t: dict[str, float] = {}
    time_s: dict[int, float] = {}
    line_of: dict[int, str | None] = {}
    trans: dict[int, float] = {}
    wait_t: dict[int, float] = {}
    wait_line: dict[int, tuple[str, ...]] = {}
    rules: list[FFRule] = []
    chain_t0: dict[str, float] = {}
    frontier = 0.0
    latency = 0.0

    def assembly_window(node: int, first: int, extra: int) -> tuple[int, Any]:
        """節點組裝的第一個時槽（≥ ``first``）與緩衝線：之後 ``extra`` + 1 個時槽都要有足夠的產生器、開關與合併
        fusion 模組；最早在第一次嘗試就成功，所以每個合併 fusion 另占一條線到最後一個時槽（損耗則計入每個存活
        的光子）。硬體不足時延後，連空的裝置都不夠時不延後，由 COMP-E030／E040 回報。
        First slot (≥ ``first``) and buffer line of a node assembly: the next ``extra`` + 1 slots all need
        enough generators, switches and merge-fusion modules, and as the first attempt may succeed, each
        merge fusion also takes one line until the last slot (the loss counts for every surviving photon).
        It is put off while the hardware is taken; when even an idle device is too small it is not, and
        COMP-E030 / E040 reports that."""
        nonlocal crowded
        need = {k: n for k, n in demand[node].items() if n <= have.get(k, 0)}
        n_buf = len(pieces[node]) - 1
        while True:
            taken = [
                k
                for k in range(first, first + extra + 1)
                if any(busy.get((key, k), 0) + n > have[key] for key, n in need.items())
            ]
            if taken:
                first = taken[-1] + 1
                continue
            if not extra or not lines:
                return first, None
            last_full: list[int] = []
            for d in (d for d in lines if caps[d.component] >= n_buf):
                full = [k for k in range(first, first + extra) if not free(d, k * slot_s, n_buf)]
                if not full:
                    crowded = crowded or bool(last_full)
                    return first, d
                last_full.append(full[-1])
            if not last_full:
                return first, lines[0]
            first = min(last_full) + 1

    def available_at(r: int) -> float:
        """資源態的光子可用的時間。節點的片段在第一次被使用時一起產生，使光子在古典前緣前一個 feed-forward
        跳躍可用；重試 R 次的組裝提早 R − 1 個時槽開始 / when the photons of a state are available. A node's
        pieces are generated together at its first use, so that they are ready one feed-forward hop before
        the classical frontier; an assembly with R attempts starts R − 1 slots earlier."""
        nonlocal crowded
        if r not in ready:
            node = net.resource_states[r].node
            extra = tries.get(node, 1) - 1
            # 光源只在時槽上觸發，所以向上取到下一個時槽 / sources fire on the slot clock only, so round up
            # to the next slot
            wanted = max(0, math.ceil((frontier - d_ff) / slot_s - 1e-6)) - extra
            first, buffer = assembly_window(node, wanted, extra)
            crowded = crowded or first > wanted
            for k in range(first, first + extra + 1):
                for key, n in demand[node].items():
                    busy[(key, k)] = busy.get((key, k), 0) + n
            if buffer is not None:
                buffer_line[node] = buffer.component
                for k in range(first, first + extra):
                    for _ in pieces[node][1:]:
                        occupy(buffer, k * slot_s, f"retry buffer of node {node}")
            for p in pieces[node]:
                birth[p.id] = first * slot_s
                ready[p.id] = (first + extra) * slot_s
        return ready[r]

    def fusion_slot(kind: str, t: float) -> float:
        """節點間的 fusion 的時間：``t`` 起第一個還有空模組的時槽，光子在延遲線中等待；沒有延遲線時不能等，由
        COMP-E030 回報 / when a fusion between nodes takes place: the first slot from ``t`` on with a free module,
        while the photons wait in delay lines; without delay lines they cannot, and COMP-E030 reports it."""
        nonlocal crowded
        key, first = f"fusion.{kind}", round(t / slot_s)
        k = first
        if lines and have.get(key, 0) > 0:
            while busy.get((key, k), 0) >= have[key]:
                k += 1
        busy[(key, k)] = busy.get((key, k), 0) + 1
        crowded = crowded or k > first
        return t if k == first else k * slot_s

    fusion_t: dict[int, float] = {}
    for kind, i in net.steps:
        if kind == "prep":
            continue  # 延後到第一次使用時才產生 / generated lazily at first use
        if kind == "fuse":
            f = net.fusions[i]
            arrive = [available_at(owner_of[q]) for q in f.qubits]
            t_f = max(arrive)
            if f.purpose != "merge":  # 合併屬於節點組裝 / merges belong to the node assembly
                t_f = fusion_slot(f.kind, t_f)
            for q, t_q in zip(f.qubits, arrive, strict=True):
                if t_f - t_q > 1e-15:
                    chain = store(t_q, t_f - t_q, f"fusion f{f.id}")
                    wait_t[q] = math.prod(mods.delay_transmission(d.component) for d in chain)
                    wait_line[q] = tuple(d.component for d in chain)
            for s in (f"f{f.id}x", f"f{f.id}z"):
                sig_t[s] = t_f
            fusion_t[f.id] = t_f
            frontier = max(frontier, t_f)
        else:
            m = net.measurements[i]
            b = available_at(owner_of[m.qubit])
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
            known = max((sig_t.get(s, 0.0) for s in inputs), default=0.0)
            need = max(known + lat, b)
            d = line_for(need - b, f"{m.signal} 的 feed-forward / feed-forward for {m.signal}")
            if d is not None:
                d = available(d, b)
            t_m = b + (d.delay_s if d is not None else 0.0)
            if d is not None:
                occupy(d, b, m.signal)
            time_s[i] = t_m
            line_of[i] = d.component if d is not None else None
            trans[i] = mods.delay_transmission(d.component) if d is not None else 1.0
            sig_t[m.signal] = t_m
            frontier = max(frontier, t_m + lat)
            # 鏈從它最早的 signal 起算（不含鏈開始前的組裝時間）/ a chain runs from its earliest signal (the
            # assembly before it is no feed-forward)
            chain_t0[m.signal] = min((chain_t0.get(s, sig_t.get(s, 0.0)) for s in inputs), default=b)
            latency = max(latency, t_m - chain_t0[m.signal])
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
                    t_m - known,
                    m.c_terms,
                )
            )
    # 重試的組裝可能早於時間 0 開始：全部平移，讓最早的產生在時槽 0 / a retried assembly may start before
    # time 0: shift everything so that the earliest generation is in slot 0
    shift = -min((round(t / slot_s) for t in birth.values()), default=0) * slot_s
    if shift > 0.0:
        for times in (birth, ready, fusion_t, time_s):
            times.update({k: t + shift for k, t in times.items()})
    peak = _peak_modules(net, birth, fusion_t, time_s, slot_s, inv.detectors_per_module)
    _check_peak(peak, inv)
    used: dict[str, int] = {}
    for (comp, _slot), n in slot_of.items():
        used[comp] = max(used.get(comp, 0), n)
    per_line = {d.component: d.length_m for d in lines}
    length = sum(per_line[c] * n for c, n in used.items())
    end = max([*time_s.values(), *ready.values(), *fusion_t.values(), 0.0])
    duration = (split_slot(end, slot_s)[0] + 1) * slot_s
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
        ready,
        buffer_line,
        crowded,
    )

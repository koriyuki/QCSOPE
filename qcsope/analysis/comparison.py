"""架構對照報告（spec §5.1、CP14 AC-14.1／AC-14.2）。

Architecture comparison reports (spec §5.1, CP14 AC-14.1 / AC-14.2).

* :func:`compare_routes`（AC-14.2）：同一電路在 FBQC（T1，P2 機器）與 postselected CZ（T0，閘模型晶片）
  兩條路線上的接受率、P(success | accepted)、TVD、是否有預告與硬體用量。兩台裝置的元件參數相同
  （相同的量子點、SNSPD、波導與耦合器）。
  The same circuit on the FBQC route (T1, the P2 machine) and the post-selected CZ route (T0, the
  gate-model chip): acceptance, P(success | accepted), TVD, heralding and resources, with identical
  component parameters on both devices.
* :func:`compare_sources`（AC-14.1）：同一 postselected CZ 晶片上量子點與 SPDC 光源的差異；以
  ``ExecutionSettings.max_source_occupation = 1``（每個光源輸出埠至多一個光子，其餘權重丟棄後重新
  正規化）做 ablation，把差異歸因到多光子（多對）事件；可選的泵浦功率掃描顯示速率與錯誤的取捨。
  Quantum-dot vs SPDC sources on the same post-selected CZ chip; an ablation with
  ``max_source_occupation = 1`` attributes the difference to multi-photon (multi-pair) events; an
  optional pump-power sweep shows the rate–error trade-off.

postselected CZ 的數值是固定環境（設定值）下 T0 的精確機率，不是抽樣估計；FBQC 的數值來自 T1 抽樣。
Post-selected CZ numbers are exact T0 probabilities at the nominal environment, not sampled
estimates; FBQC numbers come from T1 sampling.

理想分布來自 ``qcsope.validation``（分析層可用理想參考，物理層不可）。
Ideal distributions come from ``qcsope.validation`` (allowed in the analysis layer only).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from qcsope.analysis.fbqc import fbqc_report
from qcsope.backends import VirtualBackend
from qcsope.backends.executor import ExecutionSettings
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.linear_optics import PostselectedProgram, compile_postselected, gate_model_layout
from qcsope.engines.t0.network import NetworkBuilder
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.jsontypes import JSONObject
from qcsope.physics.base import DetectorPOVM, SourceEmission
from qcsope.physics.env_model import EnvironmentModel
from qcsope.validation.ideal import ideal_distribution

__all__ = [
    "RouteComparison",
    "RouteRun",
    "SourceComparison",
    "SourceRun",
    "compare_routes",
    "compare_sources",
    "postselected_exact",
    "source_multiphoton",
]

Circuit = QuantumCircuit | LogicalIR


def _ir(c: Circuit) -> LogicalIR:
    return c.to_ir() if isinstance(c, QuantumCircuit) else c


def _keys(ideal: Mapping[str, float], keys: Iterable[str] | None) -> tuple[str, ...]:
    if keys is not None:
        return tuple(sorted(keys))
    top = max(ideal.values())
    return tuple(sorted(k for k, v in ideal.items() if v >= top - 1e-9))


def _tvd(p: Mapping[str, float], q: Mapping[str, float]) -> float:
    return 0.5 * sum(abs(p.get(k, 0.0) - q.get(k, 0.0)) for k in set(p) | set(q))


# --------------------------------------------------------------------------------- exact T0 runs
@dataclass(frozen=True, slots=True)
class ExactRun:
    """postselected CZ 程式的精確結果 / exact outcome of a post-selected CZ program.

    Attributes:
        accepted_fraction: 每次觸發被接受（預告成功且每個 qubit 一個點擊）的機率 / acceptance per trigger.
        distribution: 被接受結果的條件分布 / conditional distribution of accepted outcomes.
        rejected: 被拒絕的分類 → 每次觸發的機率 / rejected classes per trigger.
        truncated_weight: 截斷的光源組態權重 / truncated source-configuration weight.
    """

    accepted_fraction: float
    distribution: Mapping[str, float]
    rejected: Mapping[str, float]
    truncated_weight: float


def postselected_exact(
    backend: VirtualBackend,
    program: PostselectedProgram,
    settings: ExecutionSettings | None = None,
) -> ExactRun:
    """固定環境下的精確結果（T0）/ exact T0 outcome at the nominal environment."""
    out = backend.exact(program, settings)
    phys = backend.physics(program, settings)
    acc = {k: v for k, v in out.items() if k and k[0] in "01"}
    tot = sum(acc.values())
    dist = {k: v / tot for k, v in sorted(acc.items())} if tot > 0 else {}
    rej = {k: v for k, v in out.items() if k not in acc}
    return ExactRun(tot, dist, rej, float(phys.truncated_weight))


# ----------------------------------------------------------------------------------- AC-14.2
@dataclass(frozen=True, slots=True)
class RouteRun:
    """一條路線上的一個電路 / one circuit on one route.

    Attributes:
        route: ``"fbqc"`` 或 ``"postselected_cz"``。
        accepted_fraction: 每個 shot（觸發）被接受的機率；FBQC 為所有 fusion 與預告成功 / acceptance
            per shot; for FBQC every fusion and herald succeeded.
        log10_accepted: log10(accepted_fraction)（FBQC 用成本模型預測，接受率極小時仍可讀）/ log10.
        success: P(success | accepted)。
        success_interval: 95 % 區間（精確值時上下界相同）/ 95 % interval (equal for exact values).
        tvd: 與理想分布的 TVD / TVD to the ideal distribution.
        heralded: 成功是否在量測前被預告（可作為子程序串接）/ whether success is heralded before
            the final measurement (composable).
        exact: 精確機率（True）或抽樣估計（False）/ exact probabilities or sampled estimates.
    """

    route: str
    device: str
    circuit: str
    success_keys: tuple[str, ...]
    accepted_fraction: float
    log10_accepted: float
    success: float
    success_interval: tuple[float, float]
    tvd: float
    distribution: Mapping[str, float]
    ideal: Mapping[str, float]
    heralded: bool
    exact: bool
    resources: JSONObject
    notes: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "route": self.route,
            "device": self.device,
            "circuit": self.circuit,
            "success_keys": list(self.success_keys),
            "accepted_fraction": self.accepted_fraction,
            "log10_accepted": self.log10_accepted,
            "success": self.success,
            "success_interval": list(self.success_interval),
            "tvd": self.tvd,
            "distribution": dict(self.distribution),
            "ideal": dict(self.ideal),
            "heralded": self.heralded,
            "exact": self.exact,
            "resources": {k: v for k, v in self.resources.items() if isinstance(v, int | float | str | bool)},
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class RouteComparison:
    """FBQC 與 postselected CZ 的比較（AC-14.2）/ FBQC vs post-selected CZ (AC-14.2)."""

    runs: tuple[RouteRun, ...]

    def get(self, route: str, circuit: str) -> RouteRun:
        for r in self.runs:
            if r.route == route and r.circuit == circuit:
                return r
        raise KeyError(f"{route}/{circuit}")

    def to_json(self) -> dict[str, Any]:
        return {"runs": [r.to_json() for r in self.runs]}

    def show(self) -> str:
        """雙語表格 / bilingual table."""
        lines = [
            "路線 route | 電路 circuit | log10 接受率 accepted | P(success|acc) | TVD | 預告 heralded | 光子 photons | 光源 sources",
        ]
        for r in self.runs:
            lines.append(
                f"{r.route} | {r.circuit} | {r.log10_accepted:.2f} | {r.success:.4f} | {r.tvd:.4f} | "
                f"{'是 yes' if r.heralded else '否 no'} | {r.resources.get('photons', '—')} | "
                f"{r.resources.get('sources', '—')}"
            )
            lines.extend(f"    · {n}" for n in r.notes)
        return "\n".join(lines)


_LEAK_ZH = (
    "多個 postselected CZ 串接時，前一個 CZ 的失敗事件（1/3 耦合器中的光子聚束）可在後一個 CZ 回到符合"
    "子空間，因此符合計數不再代表閘成功：這是路線本身的限制，不是模擬誤差"
)
_LEAK_EN = (
    "with cascaded post-selected CZs, failure events of an earlier CZ (photon bunching in the 1/3 "
    "coupler) can re-enter the coincidence subspace at a later CZ, so a coincidence no longer means "
    "the gates succeeded: a limitation of the route, not a simulation error"
)


def compare_routes(
    circuits: Mapping[str, Circuit],
    fbqc_backend: VirtualBackend,
    postselected_backend: VirtualBackend,
    *,
    fbqc_shots: int = 2000,
    success_keys: Mapping[str, Iterable[str]] | None = None,
    fbqc_options: CompileOptions | None = None,
    seed: int = 0,
) -> RouteComparison:
    """AC-14.2：每個電路在兩條路線上執行 / run every circuit on both routes.

    Args:
        fbqc_options: FBQC 編譯選項；預設固定多工度 M = 64（沒有 QEC 時每個 fusion 都必須成功，自動
            多工常無法達到目標成功率）/ FBQC compile options; defaults to a fixed multiplexing M = 64.
    """
    runs: list[RouteRun] = []
    fbqc_options = fbqc_options if fbqc_options is not None else CompileOptions(multiplexing=64)
    for name, circ in circuits.items():
        ir = _ir(circ)
        ideal = ideal_distribution(ir)
        keys = _keys(ideal, (success_keys or {}).get(name))
        sel = set(keys)
        rep = fbqc_report(fbqc_backend, ir, fbqc_shots, success_keys=keys, options=fbqc_options, seed=seed)
        runs.append(
            RouteRun(
                "fbqc",
                str(fbqc_backend.device.raw.get("device", {}).get("id", "")),
                name,
                keys,
                rep.accepted_fraction,
                rep.log10_accepted,
                rep.success.value,
                (rep.success.low, rep.success.high),
                rep.tvd.value,
                dict(rep.distribution),
                dict(ideal),
                True,
                False,
                dict(rep.resources),
                (
                    "fusion 失敗與預告失敗在量測前即已知（有預告的中止）/ fusion and herald failures are "
                    "known before the measurement (heralded aborts)",
                ),
            )
        )
        prog = compile_postselected(ir, postselected_backend.model)
        ex = postselected_exact(postselected_backend, prog)
        succ = sum(v for k, v in ex.distribution.items() if k in sel)
        notes = [
            f"理想 CZ 的符合機率 (1/9)^{prog.n_cz} = {prog.ideal_success_probability:.4g} / ideal coincidence "
            "probability",
            "成功只在最後的符合計數才知道（沒有預告，不能串接）/ success is known only from the final "
            "coincidence (not heralded, not composable)",
        ]
        if prog.n_cz >= 2:
            notes.append(f"{_LEAK_ZH} / {_LEAK_EN}")
        runs.append(
            RouteRun(
                "postselected_cz",
                str(postselected_backend.device.raw.get("device", {}).get("id", "")),
                name,
                keys,
                ex.accepted_fraction,
                math.log10(ex.accepted_fraction) if ex.accepted_fraction > 0 else -math.inf,
                succ,
                (succ, succ),
                _tvd(ex.distribution, ideal),
                ex.distribution,
                dict(ideal),
                False,
                True,
                prog.resources(),
                tuple(notes),
            )
        )
    return RouteComparison(tuple(runs))


# ----------------------------------------------------------------------------------- AC-14.1
def source_multiphoton(
    backend: VirtualBackend,
    source: str,
    herald: str | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> dict[str, float]:
    """光源每次（預告）發射的光子數統計 / photon statistics per (heralded) emission.

    QD：P(n ≥ 2 | n ≥ 1)。SPDC：以預告探測器的效率與暗計數條件化信號光子數
    P_h(n) ∝ p(n) [1 − (1 − p_d)(1 − η_h)^n]（spec §7.11）。
    QD: P(n ≥ 2 | n ≥ 1). SPDC: the signal number conditioned on the herald detector's click.
    ``overrides`` 為單次執行的參數覆寫（例如泵浦功率）/ per-run parameter overrides (e.g. the pump power).

    Returns:
        ``{"p_emit"或"p_herald", "p_multi", "mean_pairs"}``。
    """
    rd = backend.realized
    env = EnvironmentModel.from_device(rd).nominal()
    nb = NetworkBuilder(rd, rd.device.runtime_state(), env, 925e-9, overrides)
    em = nb.action(source)
    assert isinstance(em, SourceEmission)
    dist = dict(em.distribution)
    if herald is None:
        p1 = sum(p for occ, p in dist.items() if sum(occ) >= 1)
        p2 = sum(p for occ, p in dist.items() if sum(occ) >= 2)
        return {
            "p_emit": p1,
            "p_multi": p2 / p1 if p1 > 0 else 0.0,
            "mean_photons": sum(sum(o) * p for o, p in dist.items()),
        }
    resp = nb.action(herald)
    assert isinstance(resp, DetectorPOVM)
    eta, pd = resp.efficiency, resp.dark_probability(1e-9)
    ph = {occ[0]: p * (1.0 - (1.0 - pd) * (1.0 - eta) ** occ[1]) for occ, p in dist.items()}
    tot = sum(ph.values())
    return {
        "p_herald": tot,
        "p_multi": sum(p for n, p in ph.items() if n >= 2) / tot if tot > 0 else 0.0,
        "mean_pairs": sum(occ[0] * p for occ, p in dist.items()),
    }


@dataclass(frozen=True, slots=True)
class SourceRun:
    """一種光源上的一個電路 / one circuit with one source type.

    Attributes:
        accepted_fraction: 每次觸發被接受的機率（SPDC 含兩個預告同時成功）/ acceptance per trigger.
        success: P(success | accepted)（完整模型 / full model）。
        success_single: 每個光源埠至多一個光子時的 P(success | accepted) / with at most one photon per
            source port.
        multiphoton_effect: success − success_single（多光子事件造成的差異）/ the multi-photon part.
        tvd / tvd_single: 與理想分布的 TVD / TVD to the ideal distribution.
        p_multi: 每次（預告）發射多於一個光子的機率 / multi-photon probability per (heralded) emission.
    """

    source: str
    device: str
    circuit: str
    accepted_fraction: float
    success: float
    success_single: float
    multiphoton_effect: float
    tvd: float
    tvd_single: float
    p_multi: float
    distribution: Mapping[str, float]

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "device": self.device,
            "circuit": self.circuit,
            "accepted_fraction": self.accepted_fraction,
            "success": self.success,
            "success_single": self.success_single,
            "multiphoton_effect": self.multiphoton_effect,
            "tvd": self.tvd,
            "tvd_single": self.tvd_single,
            "p_multi": self.p_multi,
            "distribution": dict(self.distribution),
        }


@dataclass(frozen=True, slots=True)
class SourceComparison:
    """量子點 vs SPDC（AC-14.1）/ quantum dot vs SPDC (AC-14.1).

    Attributes:
        runs: 每個（光源, 電路）/ per (source, circuit).
        pump_sweep: SPDC 泵浦功率掃描：{pump_power_w, mean_pairs, p_multi, accepted_fraction, success,
            success_single, multiphoton_effect}（每個電路；``p_multi`` 為該功率下的值）/ SPDC pump sweep per
            circuit (``p_multi`` at that pump power).
    """

    runs: tuple[SourceRun, ...]
    pump_sweep: Mapping[str, tuple[Mapping[str, float], ...]] = field(default_factory=dict)

    def get(self, source: str, circuit: str) -> SourceRun:
        for r in self.runs:
            if r.source == source and r.circuit == circuit:
                return r
        raise KeyError(f"{source}/{circuit}")

    def to_json(self) -> dict[str, Any]:
        return {
            "runs": [r.to_json() for r in self.runs],
            "pump_sweep": {k: [dict(x) for x in v] for k, v in self.pump_sweep.items()},
        }

    def show(self) -> str:
        lines = [
            "光源 source | 電路 circuit | 接受率 accepted | P(success|acc) | 單光子 single-photon | 多光子差異 multi-photon Δ | P(n≥2)",
        ]
        for r in self.runs:
            lines.append(
                f"{r.source} | {r.circuit} | {r.accepted_fraction:.3e} | {r.success:.4f} | {r.success_single:.4f} | "
                f"{r.multiphoton_effect:+.4f} | {r.p_multi:.2e}"
            )
        for name, pts in self.pump_sweep.items():
            lines.append(f"SPDC 泵浦掃描 pump sweep · {name}:")
            lines.extend(
                f"  P = {p['pump_power_w'] * 1e3:.1f} mW, μ = {p['mean_pairs']:.3g}: accepted = "
                f"{p['accepted_fraction']:.2e}, P(success|acc) = {p['success']:.4f} (single {p['success_single']:.4f})"
                for p in pts
            )
        return "\n".join(lines)


def _source_run(
    label: str,
    backend: VirtualBackend,
    name: str,
    ir: LogicalIR,
    keys: Sequence[str],
    ideal: Mapping[str, float],
    overrides: Mapping[str, Mapping[str, float]] | None = None,
) -> SourceRun:
    prog = compile_postselected(ir, backend.model)
    ov = dict(overrides or {})
    full = postselected_exact(backend, prog, ExecutionSettings(overrides=ov))
    single = postselected_exact(backend, prog, ExecutionSettings(overrides=ov, max_source_occupation=1))
    sel = set(keys)
    s_full = sum(v for k, v in full.distribution.items() if k in sel)
    s_single = sum(v for k, v in single.distribution.items() if k in sel)
    lay = prog.layout
    heralds = dict(zip(lay.sources, lay.heralds, strict=False)) if lay.heralds else {}
    p_multi = max(source_multiphoton(backend, s, heralds.get(s), ov)["p_multi"] for s in lay.sources)
    return SourceRun(
        label,
        str(backend.device.raw.get("device", {}).get("id", "")),
        name,
        full.accepted_fraction,
        s_full,
        s_single,
        s_full - s_single,
        _tvd(full.distribution, ideal),
        _tvd(single.distribution, ideal),
        p_multi,
        full.distribution,
    )


def compare_sources(
    circuits: Mapping[str, Circuit],
    qd_backend: VirtualBackend,
    spdc_backend: VirtualBackend,
    *,
    pump_powers_w: Sequence[float] = (),
    success_keys: Mapping[str, Iterable[str]] | None = None,
) -> SourceComparison:
    """AC-14.1：同一晶片上的量子點與 SPDC 光源 / QD vs SPDC sources on the same chip.

    Args:
        pump_powers_w: SPDC 泵浦功率掃描點（W；兩個光源同時設定，經 ``ExecutionSettings.overrides``，
            編譯不變）/ pump powers for the SPDC sweep (both sources; compilation unchanged).
    """
    runs: list[SourceRun] = []
    sweep: dict[str, tuple[Mapping[str, float], ...]] = {}
    srcs = gate_model_layout(spdc_backend.model.known())
    for name, circ in circuits.items():
        ir = _ir(circ)
        ideal = ideal_distribution(ir)
        keys = _keys(ideal, (success_keys or {}).get(name))
        runs.append(_source_run("qd", qd_backend, name, ir, keys, ideal))
        runs.append(_source_run("spdc", spdc_backend, name, ir, keys, ideal))
        pts = []
        for p in pump_powers_w:
            ov = {s: {"pump_power": float(p)} for s in srcs.sources}
            r = _source_run("spdc", spdc_backend, name, ir, keys, ideal, ov)
            mu = _mean_pairs(spdc_backend, srcs.sources[0], float(p))
            pts.append(
                {
                    "pump_power_w": float(p),
                    "mean_pairs": mu,
                    "p_multi": r.p_multi,
                    "accepted_fraction": r.accepted_fraction,
                    "success": r.success,
                    "success_single": r.success_single,
                    "multiphoton_effect": r.multiphoton_effect,
                }
            )
        if pts:
            sweep[name] = tuple(pts)
    return SourceComparison(tuple(runs), sweep)


def _mean_pairs(backend: VirtualBackend, source: str, pump_w: float) -> float:
    rd = backend.realized
    env = EnvironmentModel.from_device(rd).nominal()
    nb = NetworkBuilder(rd, rd.device.runtime_state(), env, 925e-9, {source: {"pump_power": pump_w}})
    em = nb.action(source)
    assert isinstance(em, SourceEmission)
    return float(sum(occ[0] * p for occ, p in em.distribution.items()))

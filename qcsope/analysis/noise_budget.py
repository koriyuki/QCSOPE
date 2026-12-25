"""Noise budget（spec §17）：以 ablation / inclusion / sensitivity 把誤差歸因到物理誤差群組。

Noise budget (spec §17): attribute error to physical error groups by ablation / inclusion /
sensitivity.

每個群組的「理想化」都是改物理參數（overrides）或固定環境，絕不直接改輸出；製程抽樣值的理想化是換回
控制系統所知的設計值。各項貢獻不可直接相加為 fidelity 分解（Shapley 除外）。
Idealizing a group always changes physical parameters (overrides) or fixes the environment, never
the output; fabrication samples are idealized back to the design values the control system knows.
Contributions do not add up to a fidelity decomposition (except Shapley).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.compiler.logical_route import LogicalProgram
from qcsope.compiler.mbqc import MBQCProgram
from qcsope.engines.t0.network import FIBER_CONNECTIONS
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import RealizedDevice
from qcsope.hardware.registry.plugins import plugin_noise_exclusions, plugin_noise_groups
from qcsope.physics import component_params
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import physical_range
from qcsope.results import B1_LABEL_EN, B1_LABEL_ZH, Estimate, Result
from qcsope.results.result import register_analysis
from qcsope.rng import make_generator

__all__ = [
    "DEFAULT_GROUPS",
    "INTRINSIC_GROUPS",
    "METHODS",
    "NOTE_EN",
    "NOTE_ZH",
    "NoiseBudget",
    "applicable_groups",
    "derivative",
    "device_groups",
    "excluded_groups",
    "group_overrides",
    "ideal_settings",
    "metric_estimate",
    "noise_budget",
    "probability_metric",
    "register_viewer",
    "scaled_overrides",
    "sensitivity_parameters",
    "unit_bounded",
]

NOTE_ZH = "各項貢獻不可直接相加為 fidelity 分解（Shapley 除外）"
NOTE_EN = "contributions do not add up to a fidelity decomposition (except Shapley)"

DEFAULT_GROUPS = (
    "source_efficiency",
    "source_multiphoton",
    "distinguishability",
    "waveguide_loss",
    "coupler_error",
    "phase_error",
    "switch_loss",
    "delay_loss",
    "detector_efficiency",
    "dark_counts",
    "jitter_and_deadtime",
    "fusion_failure",
    "environment_drift",
)

#: spec §17 的方法（``shapley`` 為選配，未實作）/ the §17 methods (``shapley`` is optional)
METHODS = ("ablation", "inclusion", "sensitivity")
#: 固有群組：沒有可理想化的元件參數，只在有 fusion 的路線上以反事實計算（``fbqc_noise_budget``）/
#: intrinsic groups: no component parameter to idealize; computed as a counterfactual on routes with
#: fusions (``fbqc_noise_budget``)
INTRINSIC_GROUPS = ("fusion_failure",)

#: spec §17：``metric: Callable[[Result], float]``
Metric = Callable[[Result], float]
_DESIGN = object()  # 換回已知（設計）值 / restore the known (design) value

# 群組 → (元件型別, 參數, 理想值) / group → (component type, parameter, ideal value)
_RULES: dict[str, tuple[tuple[str, str, object], ...]] = {
    "source_efficiency": (
        ("qd_single_photon_source", "beta_factor", 1.0),
        ("qd_single_photon_source", "cavity_outcoupling_efficiency", 1.0),
        ("qd_single_photon_source", "fiber_coupling_efficiency", 1.0),
        ("qd_single_photon_source", "filter_efficiency", 1.0),
    ),
    "source_multiphoton": (
        ("qd_single_photon_source", "reexcitation_coefficient", 0.0),
        ("qd_single_photon_source", "laser_leakage_fraction", 0.0),
    ),
    "distinguishability": (
        ("qd_single_photon_source", "pure_dephasing_rate_0K", 0.0),
        ("qd_single_photon_source", "pure_dephasing_temperature_coefficient", 0.0),
        ("qd_single_photon_source", "spectral_diffusion_std", 0.0),
        # 聲子邊帶（L2 超歐姆耦合）與量子點之間的中心頻率差 / the phonon sideband (L2 super-Ohmic
        # coupling) and the centre-frequency difference between dots
        ("qd_single_photon_source", "phonon.alpha", 0.0),
        ("qd_single_photon_source", "center_frequency_offset", 0.0),
    ),
    "delay_loss": (("fiber_delay_line", "loss", 0.0),),
    "waveguide_loss": (
        ("waveguide", "loss", 0.0),
        ("waveguide", "cross_section.loss", 0.0),
        ("mzi", "waveguide.loss", 0.0),
        ("mzi", "coupler_a.excess_loss", 0.0),
        ("mzi", "coupler_b.excess_loss", 0.0),
        ("mzi", "coupler_a.waveguide.loss", 0.0),
        ("mzi", "coupler_b.waveguide.loss", 0.0),
        ("eo_phase_modulator", "insertion_loss", 0.0),
        ("fiber_coupler", "mode_overlap_efficiency", 1.0),
        ("polarizing_beam_splitter", "insertion_loss", 0.0),
        ("half_wave_plate", "insertion_loss", 0.0),
        ("quarter_wave_plate", "insertion_loss", 0.0),
        ("directional_coupler", "excess_loss", 0.0),
    ),
    "coupler_error": (
        ("mzi", "coupler_gap_deviation", 0.0),
        ("directional_coupler", "gap", _DESIGN),
        ("polarizing_beam_splitter", "extinction_ratio_t", 200.0),
        ("polarizing_beam_splitter", "extinction_ratio_r", 200.0),
    ),
    "phase_error": (
        ("mzi", "arm_length_mismatch", 0.0),
        ("waveguide", "length", _DESIGN),
        ("half_wave_plate", "thickness", _DESIGN),
        ("quarter_wave_plate", "thickness", _DESIGN),
    ),
    "switch_loss": (("active_demux", "stage_loss", 0.0), ("eo_switch", "insertion_loss", 0.0)),
    "detector_efficiency": (("snspd", "system_efficiency", 1.0), ("spad", "system_efficiency", 1.0)),
    "dark_counts": (("snspd", "dark_count_rate", 0.0), ("spad", "dark_count_rate", 0.0)),
    "jitter_and_deadtime": (
        ("snspd", "timing_jitter_fwhm", 0.0),
        ("spad", "timing_jitter_fwhm", 0.0),
        ("snspd", "reset_time", 0.0),
        ("spad", "dead_time", 0.0),
    ),
}
#: 理想值為 1 的參數是 [0, 1] 中的效率；敏感度的 +h 一側不得超過 1 / parameters whose ideal value is 1
#: are efficiencies in [0, 1]; the +h side of a sensitivity step must not exceed 1
_UNIT_BOUNDED = {(t, p) for rules in _RULES.values() for t, p, v in rules if v == 1.0}


def unit_bounded(name: str) -> bool:
    """``型別.參數`` 是否為 [0, 1] 中的效率（敏感度的 +h 不得超過 1）/ whether ``type.param`` is an
    efficiency in [0, 1] (the +h side of a sensitivity step must not exceed 1)."""
    t, p = name.split(".", 1)
    return (t, p) in _UNIT_BOUNDED


def probability_metric(fn: Callable[[Mapping[str, float]], float]) -> Metric:
    """把「機率（含被拒絕分類，分母為全部 shot）→ 數值」包成 ``Result`` 指標 / wrap a metric on the
    probabilities incl. rejected classes as a ``Result`` metric."""

    def metric(r: Result) -> float:
        return float(fn(r.probabilities(include_rejected=True)))

    return metric


def device_groups(rd: RealizedDevice) -> tuple[str, ...]:
    """此裝置的群組：§17 的預設群組，加上該架構 plugin 登錄的命名空間群組，含它宣告為無法單獨理想化的（spec
    §5.5）/ the groups of this device: the §17 defaults plus the namespaced groups of the architecture's
    plug-in, those it declares impossible to idealize alone included."""
    arch = rd.device.architecture
    if arch == "photonic":
        return DEFAULT_GROUPS
    return (*DEFAULT_GROUPS, *plugin_noise_groups(arch), *plugin_noise_exclusions(arch))


def _rules(rd: RealizedDevice, group: str) -> tuple[tuple[str, str, object], ...]:
    if group in _RULES:
        return _RULES[group]
    arch = rd.device.architecture
    mine = plugin_noise_groups(arch).get(group, ()) if arch != "photonic" else ()
    return tuple((t, p, _DESIGN if v is None else v) for t, p, v in mine)


def group_overrides(rd: RealizedDevice, group: str) -> dict[str, dict[str, float]]:
    """群組理想化的參數覆蓋 / parameter overrides that idealize a group."""
    out: dict[str, dict[str, float]] = {}
    rules = _rules(rd, group)
    if not rules:
        return out
    if group == "delay_loss" and any(e.medium == "fiber" and e.length_m for e in rd.device.connections):
        # 光纖連線的 Rayleigh 損耗（連線不是元件）/ the fiber connections' Rayleigh loss
        out[FIBER_CONNECTIONS] = {"loss": 0.0}
    known = rd.known()
    for cid, comp in rd.device.components.items():
        mine = [(p, v) for t, p, v in rules if t == comp.type]
        if not mine:
            continue
        params = component_params(rd, cid)
        known_params = component_params(known, cid) if any(v is _DESIGN for _, v in mine) else {}
        for p, v in mine:
            if v is _DESIGN:
                if p in params and p in known_params and params[p].source_layer == "fabrication_sampled":
                    out.setdefault(cid, {})[p] = known_params[p].value_si
            # QD 與 plugin 元件沒寫在 QHDL 的選填參數有模型預設值 / optional parameters of a QD or a
            # plug-in component that QHDL leaves out have model defaults
            elif p in params or comp.type == "qd_single_photon_source" or group not in _RULES:
                out.setdefault(cid, {})[p] = float(v)  # type: ignore[arg-type]
    return out


def _acts(rd: RealizedDevice, component_type: str, param: str) -> bool:
    """裝置上是否有該型別的元件帶著非零的參數 / whether a component of the type has a non-zero value of it."""
    values = (
        component_params(rd, cid).get(param)
        for cid, c in rd.device.components.items()
        if c.type == component_type
    )
    return any(v is not None and v.value_si != 0.0 for v in values)


def excluded_groups(
    rd: RealizedDevice, groups: Iterable[str] | None = None, *, fusions: bool = False
) -> dict[str, str]:
    """對此裝置（路線）沒有作用的群組與原因；不會被靜默略過 / groups with no effect on this device
    (route) and why; they are reported, never dropped silently.

    Raises:
        ValueError: 未知的群組 / unknown group.
    """
    model = EnvironmentModel.from_device(rd)
    known = device_groups(rd)
    arch = rd.device.architecture
    declared = plugin_noise_exclusions(arch) if arch != "photonic" else {}
    out: dict[str, str] = {}
    for g in groups if groups is not None else known:
        if g not in known:
            raise ValueError(f"未知的誤差群組 / unknown error group {g!r} (one of {known})")
        if g == "environment_drift":
            if not model.stochastic:
                out[g] = "裝置沒有隨機環境過程 / the device has no stochastic environment process"
        elif g in INTRINSIC_GROUPS:
            if not fusions:
                out[g] = (
                    "此路線沒有 fusion（T0／postselected）/ this route has no fusions (T0 / postselected)"
                )
        elif g == "source_multiphoton" and _has_spdc(rd):
            continue  # SPDC：以每埠光子數上限理想化（ideal_settings）/ idealized by the occupation cap
        elif g in declared and _acts(rd, declared[g][0], declared[g][1]):
            out[g] = declared[g][2]
        elif not group_overrides(rd, g):
            if g in declared:
                out[g] = "裝置上沒有這個效應 / the device does not have this effect"
            elif any(v is _DESIGN for _, _, v in _rules(rd, g)) and g not in _RULES:
                out[g] = (
                    "這個實體沒有抽樣的製程偏差 / this instance has no sampled fabrication deviation of the "
                    "group's parameters"
                )
            else:
                out[g] = (
                    "裝置上沒有此群組可理想化的元件參數 / no component parameter of this group on the device"
                )
    return out


def applicable_groups(
    rd: RealizedDevice, groups: Iterable[str] | None = None, *, fusions: bool = False
) -> tuple[str, ...]:
    """對此裝置（路線）有作用的群組 / groups that act on this device (route).

    ``fusion_failure``（固有）只在有 fusion 的路線（``fusions=True``）上適用 / the intrinsic
    ``fusion_failure`` applies only on routes with fusions."""
    gs = tuple(groups) if groups is not None else device_groups(rd)
    skip = excluded_groups(rd, gs, fusions=fusions)
    return tuple(g for g in gs if g not in skip)


def sensitivity_parameters(rd: RealizedDevice, groups: Iterable[str] = DEFAULT_GROUPS) -> tuple[str, ...]:
    """敏感度分析的參數（``元件型別.參數``，裝置上存在且非零；ln 需要正值）/ parameters for the
    sensitivity method (``type.param`` present on the device and non-zero, since ln needs > 0)."""
    out: dict[str, None] = {}
    for g in groups:
        for t, p, v in _rules(rd, g):
            if v is _DESIGN:
                continue
            for cid, comp in rd.device.components.items():
                if comp.type != t:
                    continue
                params = component_params(rd, cid)
                if p in params and 0.0 < params[p].value_si < math.inf:
                    out[f"{t}.{p}"] = None
                    break
    return tuple(out)


def scaled_overrides(rd: RealizedDevice, name: str, h: float) -> dict[str, dict[str, float]]:
    """把所有 ``型別`` 元件的參數乘上 e^h / multiply the parameter of every component of the type by e^h."""
    t, p = name.split(".", 1)
    out: dict[str, dict[str, float]] = {}
    for cid, comp in rd.device.components.items():
        if comp.type != t:
            continue
        params = component_params(rd, cid)
        if p in params and params[p].value_si > 0:
            out[cid] = {p: params[p].value_si * math.exp(h)}
    return out


def _has_spdc(rd: RealizedDevice) -> bool:
    return any(c.type == "spdc_source" for c in rd.device.components.values())


def ideal_settings(rd: RealizedDevice, groups: Iterable[str], env_batches: int = 16) -> ExecutionSettings:
    """把多個群組設為理想的執行設定 / execution settings with several groups idealized.

    * ``environment_drift``：固定在名義環境 / fixed at the nominal environment.
    * ``fusion_failure``（固有）：``ideal_fusion`` 反事實（FBQC 路線）/ the ``ideal_fusion``
      counterfactual (FBQC route).
    * SPDC 的 ``source_multiphoton``：每個光源輸出埠最多一個光子（多對事件丟棄並重新正規化；μ 不變，
      所以單對的產生率不受影響）/ SPDC ``source_multiphoton``: at most one photon per source port
      (multi-pair events dropped and renormalized; μ unchanged, so the single-pair rate is kept).
    """
    gs = tuple(groups)
    ov: dict[str, dict[str, float]] = {}
    fixed_env = None
    for g in gs:
        if g == "environment_drift":
            fixed_env = EnvironmentModel.from_device(rd).nominal()
            continue
        for cid, pv in group_overrides(rd, g).items():
            ov.setdefault(cid, {}).update(pv)
    occupation = 1 if "source_multiphoton" in gs and _has_spdc(rd) else None
    return ExecutionSettings(
        overrides=ov,
        env_batches=env_batches,
        environment=fixed_env,
        max_source_occupation=occupation,
        ideal_fusion="fusion_failure" in gs,
    )


#: 在 T3 與 FBQC 路線上不計算的群組的原因：邏輯錯誤模型由含 fusion 失敗的 syndrome 抽樣推導 / why these
#: groups are not computed at T3 and on the FBQC route: the logical error model comes from syndrome
#: samples that include fusion failure
_NO_T3_FUSION = (
    "T3 的邏輯錯誤模型沒有 fusion 不失敗的反事實 / the T3 logical error model has no counterfactual "
    "without fusion failure"
)
_NO_OCCUPATION_CAP = (
    "SPDC 的光子數上限只適用於 T0 / the SPDC occupation cap that idealizes this group exists at T0 only"
)


def _excluded_on_route(backend: VirtualBackend, program: Any, groups: Sequence[str]) -> dict[str, str]:
    """``program`` 的路線上不計算的群組與原因 / groups not computed on the program's route, and why."""
    rd = backend.realized
    fusions = isinstance(program, MBQCProgram) and bool(program.network.fusions)
    out = excluded_groups(rd, groups, fusions=fusions)
    logical = isinstance(program, LogicalProgram | LogicalIR)
    if logical:
        out.update({g: _NO_T3_FUSION for g in groups if g in INTRINSIC_GROUPS})
    if "source_multiphoton" in groups and _has_spdc(rd) and (logical or isinstance(program, MBQCProgram)):
        out["source_multiphoton"] = _NO_OCCUPATION_CAP
    return out


#: ``NoiseBudget.show()`` 開啟儀表板的函式（儀表板層匯入時登錄，因為 analysis 在 dashboard 之下）/
#: the function ``NoiseBudget.show()`` uses to open the dashboard (registered by the dashboard layer,
#: which sits above analysis)
_VIEWERS: list[Callable[[NoiseBudget], str | None]] = []


def register_viewer(fn: Callable[[NoiseBudget], str | None]) -> None:
    """登錄 :meth:`NoiseBudget.show` 的儀表板開啟函式（回傳網址，或 None = 未開啟）/ register the
    dashboard opener of :meth:`NoiseBudget.show` (returns the URL, or None when nothing was opened)."""
    _VIEWERS[:] = [fn]


@dataclass(frozen=True, slots=True)
class NoiseBudget:
    """Noise budget 結果（spec §17）/ noise-budget result.

    Attributes:
        metric: 指標名稱 / metric name.
        total: 完整模型的指標 / metric of the full model.
        ideal: 所有群組理想時的指標 / metric with every group ideal.
        contributions: 群組 → Δ_g（``sensitivity``：``型別.參數`` → ∂metric/∂ln(param)）/ group →
            contribution (``sensitivity``: ``type.param`` → ∂metric/∂ln(param)).
        method: ``"ablation"``、``"inclusion"`` 或 ``"sensitivity"``。
        note: 不可相加的提醒 / non-additivity note.
        excluded: 未計算的群組 → 原因（不靜默略過）/ groups not computed → why (never silent).
    """

    metric: str
    total: Estimate
    ideal: Estimate
    contributions: Mapping[str, Estimate]
    method: str
    what_if: Mapping[str, Estimate] = field(default_factory=dict)
    note: str = f"{NOTE_ZH} / {NOTE_EN}"
    #: 每個情境的 accepted_fraction（FBQC 路線）/ accepted fraction per scenario (FBQC route).
    accepted: Mapping[str, float] = field(default_factory=dict)
    excluded: Mapping[str, str] = field(default_factory=dict)
    #: B1 驗證平台的結果帶「驗證平台，非目標架構」標籤（spec §5.3.1）/ the B1 validation-bench label.
    platform_label: str | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "platform_label": self.platform_label,
            "metric": self.metric,
            "method": self.method,
            "total": self.total.to_json(),
            "ideal": self.ideal.to_json(),
            "contributions": {g: e.to_json() for g, e in self.ranked()},
            "what_if": {k: e.to_json() for k, e in self.what_if.items()},
            "accepted": dict(self.accepted),
            "excluded": dict(self.excluded),
            "note": self.note,
        }

    def ranked(self) -> list[tuple[str, Estimate]]:
        """依 |Δ| 排序 / sorted by |Δ|."""
        return sorted(self.contributions.items(), key=lambda kv: -abs(kv[1].value))

    def show(self) -> str:
        """開啟儀表板的 Noise 頁（spec §17、§19.1；``QCSOPE_DASHBOARD=off`` 時不開啟），並回傳文字瀑布表
        （開啟時附網址）/ open the dashboard's Noise page (not with ``QCSOPE_DASHBOARD=off``) and return
        the text waterfall table (with the URL when opened)."""
        text = self.summary()
        url = _VIEWERS[0](self) if _VIEWERS else None
        return f"{text}\n  → {url}" if url else text

    def summary(self) -> str:
        """文字瀑布表 / text waterfall table."""
        lines = [f"⚠ {self.platform_label}"] if self.platform_label else []
        lines.append(
            f"{self.metric}: full = {self.total.value:.6g}, ideal = {self.ideal.value:.6g} ({self.method})"
        )
        sym = "∂/∂ln" if self.method == "sensitivity" else "Δ"
        for g, e in self.ranked():
            lines.append(f"  {g:<22s} {sym} = {e.value:+.6g} ± {e.std_error:.2g}")
        for g, why in self.excluded.items():
            lines.append(f"  {g:<22s} —  {why}")
        lines.append(f"  ※ {self.note}")
        return "\n".join(lines)


def metric_estimate(
    backend: VirtualBackend,
    circuit: Any,
    metric: Metric,
    settings: ExecutionSettings,
    shots: int | None,
    seed: int,
) -> Estimate:
    """以 ``settings`` 跑一次並估計指標（含 FBQC 重要性抽樣的 bootstrap；shots None = 精確，僅 T0）/
    run once with ``settings`` and estimate the metric (bootstrap incl. FBQC importance sampling;
    ``shots=None`` is exact, T0 only)."""
    return _evaluate(backend, circuit, metric, settings, shots, seed)


def _evaluate(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    metric: Metric,
    settings: ExecutionSettings,
    shots: int | None,
    seed: int,
) -> Estimate:
    if shots is None:
        probs = backend.exact(circuit, settings, settings.environment)
        v = float(metric(Result.from_probabilities(probs, {"shots": None})))
        return Estimate(v, v, v, 0.0, 0, "exact")
    res = backend.run(circuit, shots=shots, seed=seed, settings=settings).result()
    v = float(metric(res))
    man = {"shots": shots, "bootstrap": True}
    rng = make_generator(0)
    if res.weights is not None:
        rows = _weighted_bootstrap(res, rng, 200)
        vals = np.array([metric(Result.from_probabilities(row, man)) for row in rows])
        se = float(vals.std(ddof=1))
        return Estimate(v, v - 1.96 * se, v + 1.96 * se, se, shots, "bootstrap")
    # 誤差：對全部分類（含被拒絕）的機率做 multinomial bootstrap，指標在只含機率的 Result 上計算 /
    # error: multinomial bootstrap of the probabilities incl. rejected classes, metric on
    # probability-only results
    probs = res.probabilities(include_rejected=True)
    keys = sorted(probs)
    p = np.array([probs[k] for k in keys])
    boots = rng.multinomial(shots, p / p.sum(), size=200) / shots
    vals = np.array(
        [metric(Result.from_probabilities(dict(zip(keys, row, strict=True)), man)) for row in boots]
    )
    se = float(vals.std(ddof=1))
    return Estimate(v, v - 1.96 * se, v + 1.96 * se, se, shots, "bootstrap")


def _weighted_bootstrap(res: Result, rng: np.random.Generator, n_boot: int) -> list[dict[str, float]]:
    """重要性抽樣結果的 bootstrap（``sampling="fusions"``）：重抽的是 shot，不是估計出的機率。
    Bootstrap of an importance-sampled result: shots are resampled, not the estimated probabilities.

    抽到的 shot 幾乎全被接受、各帶權重；接受率 ∝ Σw / shots，所以每次重抽：各位元串的 shot 數
    m_k ~ Multinomial(n, n_k/n)，權重和 W_k* ≈ m_k·w̄_k + √m_k·s_k·z（s_k 為該鍵的權重標準差），
    接受率 acc* = acc·ΣW*/ΣW。直接對 ``probabilities(include_rejected=True)``（接受率可小到 1e-5）做
    multinomial 會讓幾乎每次重抽都只剩被拒絕的分類，標準誤嚴重失真。
    The sampled shots are (almost) all accepted and weighted; the accepted fraction is ∝ Σw / shots,
    so each replicate draws per-key shot counts m_k ~ Multinomial(n, n_k/n), weight sums
    W_k* ≈ m_k·w̄_k + √m_k·s_k·z, and acc* = acc·ΣW*/ΣW. A multinomial over
    ``probabilities(include_rejected=True)`` (acceptance down to 1e-5) leaves nearly every replicate
    with rejected classes only and badly distorts the standard error.
    """
    weights = res.weights or {}
    counts = res.counts
    keys = sorted(weights)
    n = res.n_shots
    n_k = np.array([counts.get(k, 0) for k in keys], dtype=float)
    w = np.array([weights[k][0] for k in keys])
    w2 = np.array([weights[k][1] for k in keys])
    safe = np.maximum(n_k, 1.0)
    mean = w / safe
    sd = np.sqrt(np.maximum(w2 / safe - mean * mean, 0.0))
    p = np.append(n_k, max(n - n_k.sum(), 0.0))
    total = w.sum()
    acc = res.accepted_fraction
    out = []
    for m in rng.multinomial(n, p / p.sum(), size=n_boot):
        mk = m[:-1].astype(float)
        wk = np.maximum(mk * mean + np.sqrt(mk) * sd * rng.standard_normal(len(keys)), 0.0)
        tot = wk.sum()
        acc_b = acc * tot / total if total > 0 else 0.0
        row = {k: acc_b * x / tot for k, x in zip(keys, wk, strict=True)} if tot > 0 else {}
        row["aborted_herald"] = max(0.0, 1.0 - acc_b)
        out.append(row)
    return out


def _diff(a: Estimate, b: Estimate) -> Estimate:
    v = a.value - b.value
    se = math.hypot(a.std_error, b.std_error)
    return Estimate(v, v - 1.96 * se, v + 1.96 * se, se, min(a.n, b.n), a.method)


def check_step(step: float) -> None:
    """靈敏度的 ln 步長必須在 (0, 1) 內 / the ln step of a sensitivity must be in (0, 1).

    Raises:
        ValueError: 步長不在範圍內 / the step is out of range.
    """
    if not (math.isfinite(step) and 0.0 < step < 1.0):
        raise ValueError(f"step 必須在 (0, 1) 內 / step must be in (0, 1), got {step!r}")


def derivative(plus: Estimate, minus: Estimate, span: float, kind: str) -> Estimate:
    v = (plus.value - minus.value) / span
    se = math.hypot(plus.std_error, minus.std_error) / span
    return Estimate(v, v - 1.96 * se, v + 1.96 * se, se, min(plus.n, minus.n) or plus.n, kind)


def _sensitivity(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    metric: Metric,
    params: Sequence[str],
    full: Estimate,
    shots: int | None,
    seed: int,
    step: float,
) -> dict[str, Estimate]:
    """∂metric/∂ln(param) 以中央差分（2P 次模擬）；效率參數在 +h 會超過 1 時改用後向差分。
    ∂metric/∂ln(param) by central differences (2P runs); efficiencies whose +h step would exceed 1
    use a backward difference."""
    rd = backend.realized
    eb = backend.env_batches
    out: dict[str, Estimate] = {}
    for name in params:
        up = scaled_overrides(rd, name, step)
        down = scaled_overrides(rd, name, -step)
        if not up:
            raise ValueError(f"裝置上沒有非零的 {name} / no non-zero {name} on the device")
        lo = _evaluate(
            backend, circuit, metric, ExecutionSettings(overrides=down, env_batches=eb), shots, seed
        )
        # plugin 的效率不在 _RULES 中，物理上限取自元件型別 / plug-in efficiencies are not in _RULES; their
        # physical limit comes from the component type
        over = any(
            v > (physical_range(rd, cid, p) or (0.0, math.inf))[1]
            for cid, pv in up.items()
            for p, v in pv.items()
        )
        if over or (unit_bounded(name) and any(v > 1.0 for pv in up.values() for v in pv.values())):
            out[name] = derivative(full, lo, step, "backward_difference")
        else:
            hi = _evaluate(
                backend, circuit, metric, ExecutionSettings(overrides=up, env_batches=eb), shots, seed
            )
            out[name] = derivative(hi, lo, 2.0 * step, "central_difference")
    return out


def noise_budget(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    metric: Metric,
    method: str = "ablation",
    shots: int | None = 10_000,
    groups: Sequence[str] | None = None,
    seed: int = 0,
    metric_name: str = "metric",
    what_if: Mapping[str, Mapping[str, Mapping[str, float]]] | None = None,
    *,
    params: Sequence[str] | None = None,
    step: float = 0.01,
) -> NoiseBudget:
    """計算 noise budget（spec §17）/ compute a noise budget.

    Args:
        metric: ``Result`` → 數值（spec §17）。``shots=None`` 時 ``Result`` 只含精確機率
            （:meth:`Result.from_probabilities`）。機率型指標可用 :func:`probability_metric` 包裝 /
            ``Result`` → value; with ``shots=None`` the Result holds exact probabilities only. Wrap
            probability metrics with :func:`probability_metric`.
        method: ``ablation``：Δ_g = metric(g 理想) − metric(完整)；``inclusion``：Δ_g =
            metric(全理想) − metric(只開 g)；``sensitivity``：∂metric/∂ln(param) 的中央差分。
        shots: None 時使用精確機率，只適用於 T0 的程式 / None uses exact probabilities, which exist for
            T0 programs only.
        groups: 要列出的群組；預設為裝置上所有群組。``ideal`` 與 ``inclusion`` 的基準不受它影響，永遠是
            所有適用群組都理想 / the groups to list (default: all of the device). ``ideal`` and the
            ``inclusion`` baseline do not depend on it: they idealize every applicable group.
        what_if: 名稱 → overrides 的情境 / named override scenarios.
        params: ``sensitivity`` 的參數（``型別.參數``）；預設為群組內裝置上非零的參數 / parameters
            for ``sensitivity`` (``type.param``); defaults to the non-zero ones of the groups.
        step: ``sensitivity`` 的 ln 步長 h / the ln step h of ``sensitivity``.

    Raises:
        ValueError: 未知方法或群組 / unknown method or group.
        BackendError: BACK-E003，``shots=None`` 用在 FBQC 或 T3 / ``shots=None`` on the FBQC route or T3.
    """
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r} ({' | '.join(METHODS)})")
    check_step(step)
    rd = backend.realized
    asked = tuple(groups) if groups is not None else device_groups(rd)
    # 先編譯一次：路線決定 fusion_failure 是否適用（FBQC 路線以 ideal_fusion 反事實計算；T0／postselected
    # 路線沒有 fusion，列為 excluded）/ compile once: the route decides whether fusion_failure applies
    # (the FBQC route uses the ideal_fusion counterfactual; T0 / post-selected routes have no fusions)
    if isinstance(circuit, QuantumCircuit | LogicalIR):
        circuit = backend.compile(circuit)
    excluded = _excluded_on_route(backend, circuit, asked)
    gs = tuple(g for g in asked if g not in excluded)
    # ideal 與 inclusion 的基準永遠把所有群組設為理想，``groups`` 只限制要列出的貢獻（與
    # fbqc_noise_budget 相同）/ ``ideal`` and the inclusion baseline always idealize every group;
    # ``groups`` only limits which contributions are listed (as in fbqc_noise_budget)
    skip = _excluded_on_route(backend, circuit, device_groups(rd))
    every = tuple(g for g in device_groups(rd) if g not in skip)
    eb = backend.env_batches
    full = _evaluate(backend, circuit, metric, ExecutionSettings(env_batches=eb), shots, seed)
    ideal = _evaluate(backend, circuit, metric, ideal_settings(rd, every, eb), shots, seed)
    contrib: dict[str, Estimate] = {}
    if method == "sensitivity":
        ps = tuple(params) if params is not None else sensitivity_parameters(rd, gs)
        contrib = _sensitivity(backend, circuit, metric, ps, full, shots, seed, step)
    else:
        for g in gs:
            if method == "ablation":
                e = _evaluate(backend, circuit, metric, ideal_settings(rd, [g], eb), shots, seed)
                contrib[g] = _diff(e, full)
            else:
                e = _evaluate(
                    backend,
                    circuit,
                    metric,
                    ideal_settings(rd, [h for h in every if h != g], eb),
                    shots,
                    seed,
                )
                contrib[g] = _diff(ideal, e)
    wi = {
        name: _evaluate(
            backend, circuit, metric, ExecutionSettings(overrides=ov, env_batches=eb), shots, seed
        )
        for name, ov in (what_if or {}).items()
    }
    label = f"{B1_LABEL_ZH} / {B1_LABEL_EN}" if backend.platform == "B1" else None
    return NoiseBudget(metric_name, full, ideal, contrib, method, wi, excluded=excluded, platform_label=label)


def _result_noise_budget(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    metric: Metric,
    method: str,
    shots: int | None,
    groups: Sequence[str] | None,
    seed: int,
    metric_name: str,
) -> NoiseBudget:
    """``Result.noise_budget`` 的實作 / implementation behind ``Result.noise_budget``."""
    return noise_budget(backend, circuit, metric, method, shots, groups, seed, metric_name)


register_analysis("noise_budget", _result_noise_budget)

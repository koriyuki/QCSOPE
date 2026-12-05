"""Noise budget（spec §17）：以 ablation / inclusion 把誤差歸因到物理誤差群組。

Noise budget (spec §17): attribute error to physical error groups by ablation / inclusion.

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

import numpy as np

from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice
from qcsope.physics import component_params
from qcsope.physics.env_model import EnvironmentModel
from qcsope.results import Estimate
from qcsope.results.result import register_analysis

__all__ = [
    "DEFAULT_GROUPS",
    "NOTE_EN",
    "NOTE_ZH",
    "NoiseBudget",
    "applicable_groups",
    "group_overrides",
    "ideal_settings",
    "noise_budget",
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

Metric = Callable[[Mapping[str, float]], float]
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
    "jitter_and_deadtime": (("snspd", "timing_jitter_fwhm", 0.0), ("spad", "timing_jitter_fwhm", 0.0)),
}


def group_overrides(rd: RealizedDevice, group: str) -> dict[str, dict[str, float]]:
    """群組理想化的參數覆蓋 / parameter overrides that idealize a group."""
    out: dict[str, dict[str, float]] = {}
    rules = _RULES.get(group, ())
    if not rules:
        return out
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
            elif p in params or comp.type == "qd_single_photon_source":  # QD 選填參數有模型預設值
                out.setdefault(cid, {})[p] = float(v)  # type: ignore[arg-type]
    return out


def applicable_groups(rd: RealizedDevice, groups: Iterable[str] = DEFAULT_GROUPS) -> tuple[str, ...]:
    """對此裝置有作用的群組 / groups that act on this device."""
    model = EnvironmentModel.from_device(rd)
    out = []
    for g in groups:
        if g == "environment_drift":
            if model.stochastic:
                out.append(g)
        elif group_overrides(rd, g):
            out.append(g)
    return tuple(out)


def ideal_settings(rd: RealizedDevice, groups: Iterable[str], env_batches: int = 16) -> ExecutionSettings:
    """把多個群組設為理想的執行設定 / execution settings with several groups idealized."""
    ov: dict[str, dict[str, float]] = {}
    fixed_env = None
    for g in groups:
        if g == "environment_drift":
            fixed_env = EnvironmentModel.from_device(rd).nominal()
            continue
        for cid, pv in group_overrides(rd, g).items():
            ov.setdefault(cid, {}).update(pv)
    return ExecutionSettings(overrides=ov, env_batches=env_batches, environment=fixed_env)


@dataclass(frozen=True, slots=True)
class NoiseBudget:
    """Noise budget 結果（spec §17）/ noise-budget result.

    Attributes:
        metric: 指標名稱 / metric name.
        total: 完整模型的指標 / metric of the full model.
        ideal: 所有群組理想時的指標 / metric with every group ideal.
        contributions: 群組 → Δ_g / group → contribution.
        method: ``"ablation"`` 或 ``"inclusion"``。
        note: 不可相加的提醒 / non-additivity note.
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

    def to_json(self) -> dict[str, object]:
        return {
            "metric": self.metric,
            "method": self.method,
            "total": self.total.to_json(),
            "ideal": self.ideal.to_json(),
            "contributions": {g: e.to_json() for g, e in self.ranked()},
            "what_if": {k: e.to_json() for k, e in self.what_if.items()},
            "accepted": dict(self.accepted),
            "note": self.note,
        }

    def ranked(self) -> list[tuple[str, Estimate]]:
        """依 |Δ| 排序 / sorted by |Δ|."""
        return sorted(self.contributions.items(), key=lambda kv: -abs(kv[1].value))

    def show(self) -> str:
        """文字瀑布表 / text waterfall table."""
        lines = [
            f"{self.metric}: full = {self.total.value:.6g}, ideal = {self.ideal.value:.6g} ({self.method})"
        ]
        for g, e in self.ranked():
            lines.append(f"  {g:<22s} Δ = {e.value:+.6g} ± {e.std_error:.2g}")
        lines.append(f"  ※ {self.note}")
        return "\n".join(lines)


def _evaluate(
    backend: VirtualBackend,
    circuit: QuantumCircuit,
    metric: Metric,
    settings: ExecutionSettings,
    shots: int | None,
    seed: int,
) -> Estimate:
    if shots is None:
        v = float(metric(backend.exact(circuit, settings, settings.environment)))
        return Estimate(v, v, v, 0.0, 0, "exact")
    res = backend.run(circuit, shots=shots, seed=seed, settings=settings).result()
    probs = res.probabilities(include_rejected=True)
    v = float(metric(probs))
    keys = sorted(probs)
    p = np.array([probs[k] for k in keys])
    rng = np.random.default_rng(0)
    boots = rng.multinomial(shots, p / p.sum(), size=200) / shots
    vals = np.array([metric(dict(zip(keys, row, strict=True))) for row in boots])
    se = float(vals.std(ddof=1))
    return Estimate(v, v - 1.96 * se, v + 1.96 * se, se, shots, "bootstrap")


def _diff(a: Estimate, b: Estimate) -> Estimate:
    v = a.value - b.value
    se = math.hypot(a.std_error, b.std_error)
    return Estimate(v, v - 1.96 * se, v + 1.96 * se, se, min(a.n, b.n), a.method)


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
) -> NoiseBudget:
    """計算 noise budget / compute a noise budget.

    Args:
        metric: 以機率（含 ``erased`` 等被拒絕分類，分母為全部 shot）計算的指標 / metric on the
            probabilities incl. rejected classes.
        method: ``ablation``：Δ_g = metric(g 理想) − metric(完整)；``inclusion``：Δ_g =
            metric(全理想) − metric(只開 g)。
        shots: None 時使用精確機率 / None uses exact probabilities.
        what_if: 名稱 → overrides 的情境 / named override scenarios.
    """
    if method not in ("ablation", "inclusion"):
        raise ValueError(f"unknown method {method!r} (ablation | inclusion)")
    rd = backend.realized
    gs = applicable_groups(rd, groups if groups is not None else DEFAULT_GROUPS)
    eb = backend.env_batches
    full = _evaluate(backend, circuit, metric, ExecutionSettings(env_batches=eb), shots, seed)
    ideal = _evaluate(backend, circuit, metric, ideal_settings(rd, gs, eb), shots, seed)
    contrib: dict[str, Estimate] = {}
    for g in gs:
        if method == "ablation":
            e = _evaluate(backend, circuit, metric, ideal_settings(rd, [g], eb), shots, seed)
            contrib[g] = _diff(e, full)
        else:
            e = _evaluate(
                backend, circuit, metric, ideal_settings(rd, [h for h in gs if h != g], eb), shots, seed
            )
            contrib[g] = _diff(ideal, e)
    wi = {
        name: _evaluate(
            backend, circuit, metric, ExecutionSettings(overrides=ov, env_batches=eb), shots, seed
        )
        for name, ov in (what_if or {}).items()
    }
    return NoiseBudget(metric_name, full, ideal, contrib, method, wi)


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

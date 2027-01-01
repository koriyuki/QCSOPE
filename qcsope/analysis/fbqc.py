"""FBQC 路線的報告與 noise budget（spec §17，CP9）。

FBQC-route report and noise budget (spec §17, CP9).

``fbqc_report`` 回報 accepted_fraction、P(success | accepted)、與理想分布的 TVD、資源與失敗預算。
``fbqc_noise_budget`` 以 ablation 把 P(success | accepted) 的損失歸因到物理誤差群組：每個群組的
理想化只改被模擬裝置的參數（instrument 萃取時的 overrides）或固定環境，編譯好的程式與控制系統的
模型不變。條件分布對 fusion 失敗與預告不敏感（它們是有預告的中止），所以使用重要性抽樣
（``condition_on_fusions``）。
``fbqc_report`` reports the accepted fraction, P(success | accepted), the TVD to the ideal
distribution, resources and the failure budget. ``fbqc_noise_budget`` attributes the loss of
P(success | accepted) to physical error groups by ablation: idealizing a group only changes the
simulated device's parameters (overrides at instrument extraction) or fixes the environment; the
compiled program and the control system's model stay the same. The conditional distribution does
not depend on fusion failures or heralds (they are heralded aborts), so importance sampling
(``condition_on_fusions``) is used.

理想分布來自 ``qcsope.validation``（分析層可用理想矩陣作為參考，物理層不可）。
The ideal distribution comes from ``qcsope.validation`` (the analysis layer may use ideal references;
the physics layer may not).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import numpy as np

from qcsope.analysis.noise_budget import (
    DEFAULT_GROUPS,
    INTRINSIC_GROUPS,
    METHODS,
    NoiseBudget,
    check_step,
    derivative,
    excluded_groups,
    group_overrides,
    scaled_overrides,
    sensitivity_parameters,
    unit_bounded,
)
from qcsope.backends import VirtualBackend
from qcsope.backends.fbqc import executable_pattern
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.compiler.modules import ModuleInstruments
from qcsope.engines.t1 import T1Engine, T1Result
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import RealizedDevice
from qcsope.jsontypes import JSONObject, as_float, as_object, as_str
from qcsope.physics.environment import EnvironmentSample
from qcsope.results import Estimate, Result
from qcsope.rng import make_generator
from qcsope.validation.ideal import ideal_distribution

__all__ = ["FBQCReport", "fbqc_failure_rates", "fbqc_noise_budget", "fbqc_report", "group_device_overrides"]

_Z95 = 1.959963984540054


@dataclass(frozen=True, slots=True)
class FBQCReport:
    """FBQC 執行報告（AC-09.2）/ FBQC run report.

    Attributes:
        circuit: 電路名稱 / circuit name.
        success_keys: 視為成功的位元串 / keys counted as success.
        accepted_fraction: 被接受的 shot 比例（含解析存活率）/ accepted fraction (incl. presurvival).
        accepted_fraction_sigma: 其標準誤 / its standard error.
        predicted_shot_success: 成本模型預測的接受率 / cost-model prediction of the accepted fraction.
        log10_accepted: log10(預測接受率)，接受率極小時仍可讀 / log10 of the predicted accepted fraction.
        success: P(success | accepted)。
        tvd: 與理想分布的總變異距離 / TVD to the ideal distribution.
        distribution: 被接受 shot 的分布 / distribution of accepted shots.
        ideal: 理想分布 / ideal distribution.
        resources: 所需硬體資源 / hardware resources.
        cost: 成本模型分解 / cost-model breakdown.
        abort_budget: 中止原因比例（抽樣條件化時為條件比例）/ abort fractions (conditional when the
            sampling is conditioned).
        sampling: 抽樣方式 / sampling mode.
        effective_samples: 有效樣本數 / effective sample size.
        result: 原始 ``Result`` / the underlying result.
    """

    circuit: str
    success_keys: tuple[str, ...]
    accepted_fraction: float
    accepted_fraction_sigma: float
    predicted_shot_success: float
    log10_accepted: float
    success: Estimate
    tvd: Estimate
    distribution: Mapping[str, float]
    ideal: Mapping[str, float]
    resources: JSONObject
    cost: Mapping[str, float]
    abort_budget: Mapping[str, float]
    sampling: str
    effective_samples: float
    result: Result | None = field(default=None, repr=False, compare=False)

    def to_json(self) -> dict[str, Any]:
        return {
            "circuit": self.circuit,
            "success_keys": list(self.success_keys),
            "accepted_fraction": self.accepted_fraction,
            "accepted_fraction_sigma": self.accepted_fraction_sigma,
            "predicted_shot_success": self.predicted_shot_success,
            "log10_accepted": self.log10_accepted,
            "success": self.success.to_json(),
            "tvd": self.tvd.to_json(),
            "distribution": dict(self.distribution),
            "ideal": dict(self.ideal),
            "resources": dict(self.resources),
            "cost": dict(self.cost),
            "abort_budget": dict(self.abort_budget),
            "sampling": self.sampling,
            "effective_samples": self.effective_samples,
        }

    def show(self) -> str:
        """文字摘要 / text summary."""
        return "\n".join(
            [
                f"{self.circuit}（{self.sampling}，n_eff = {self.effective_samples:.0f}）",
                f"  accepted_fraction = {self.accepted_fraction:.4g} ± {self.accepted_fraction_sigma:.2g}"
                f"（預測 predicted 10^{self.log10_accepted:.2f}）",
                f"  P(success | accepted) = {self.success.value:.4f} "
                f"[{self.success.low:.4f}, {self.success.high:.4f}]",
                f"  TVD(ideal) = {self.tvd.value:.4f} ± {self.tvd.std_error:.2g}",
                f"  resources: {dict(self.resources)}",
            ]
        )


def _ir(circuit: QuantumCircuit | LogicalIR) -> LogicalIR:
    return circuit.to_ir() if isinstance(circuit, QuantumCircuit) else circuit


def _success_keys(ideal: Mapping[str, float], keys: Iterable[str] | None) -> tuple[str, ...]:
    if keys is not None:
        return tuple(sorted(keys))
    top = max(ideal.values())
    return tuple(sorted(k for k, v in ideal.items() if v >= top - 1e-9))


def fbqc_report(
    backend: VirtualBackend,
    circuit: QuantumCircuit | LogicalIR,
    shots: int,
    *,
    success_keys: Iterable[str] | None = None,
    options: CompileOptions | None = None,
    seed: int | None = None,
    program: MBQCProgram | None = None,
) -> FBQCReport:
    """編譯（MBQC 路線）、在 T1 上執行並產生報告 / compile (MBQC route), run on T1 and report.

    Args:
        success_keys: 成功的位元串；預設為理想分布中機率最大的鍵 / success keys; defaults to the
            most likely ideal keys.
        program: 已編譯的程式（略過編譯）/ an already compiled program.
    """
    ir = _ir(circuit)
    ideal = ideal_distribution(ir)
    keys = _success_keys(ideal, success_keys)
    prog = program if program is not None else compile_mbqc(ir, backend.model, options)
    res = backend.run(prog, shots, seed).result()
    sel = set(keys)
    man = res.manifest
    log_s = as_float(man.get("predicted_log_success"), math.log(max(prog.predicted_shot_success, 1e-300)))
    return FBQCReport(
        ir.name,
        keys,
        as_float(man["accepted_fraction"]),
        as_float(man.get("accepted_fraction_sigma"), 0.0),
        prog.predicted_shot_success,
        log_s / math.log(10.0),
        res.success_probability(lambda k: k in sel),
        res.tvd_to(ideal),
        res.probabilities(),
        ideal,
        {
            **dict(prog.cost.resources),
            "resource_states": len(prog.network.resource_states),
            "fusions": len(prog.network.fusions),
            "multiplexing": prog.multiplexing,
            "max_live_qubits": man.get("max_live_qubits"),
            "duration_s": prog.schedule.duration_s,
        },
        prog.cost.as_dict(),
        {str(k): as_float(v) for k, v in as_object(man.get("abort_budget")).items()},
        as_str(man.get("sampling"), "direct"),
        as_float(man.get("effective_samples"), float(res.n_shots)),
        res,
    )


# ------------------------------------------------------------------------------------- budget
def group_device_overrides(rd: RealizedDevice, groups: Iterable[str]) -> dict[str, dict[str, float]]:
    """多個群組理想化時的元件參數 overrides（不含 environment_drift）/ component overrides for groups."""
    ov: dict[str, dict[str, float]] = {}
    for g in groups:
        if g == "environment_drift" or g in INTRINSIC_GROUPS:
            continue
        for cid, pv in group_overrides(rd, g).items():
            ov.setdefault(cid, {}).update(pv)
    return ov


def _conditional(res: T1Result, keys: Sequence[str]) -> Estimate:
    return Estimate.weighted_proportion(*res.conditional(keys), res.effective_samples())


def _simulate(
    prog: MBQCProgram,
    rd: RealizedDevice,
    known: RealizedDevice,
    groups: Sequence[str],
    keys: Sequence[str],
    shots: int,
    seed: int,
    cache: dict[tuple[str, ...], ModuleInstruments],
    scaled: Mapping[str, Mapping[str, float]] | None = None,
    scaled_key: str = "",
    environment: EnvironmentSample | None = None,
) -> tuple[Estimate, float]:
    """``groups`` 理想化（``scaled``：額外的參數縮放，敏感度用）後的 P(keys | accepted) 與 accepted
    fraction / P(keys | accepted) and the accepted fraction with ``groups`` idealized (``scaled``:
    extra parameter scaling for sensitivities)."""
    ov = group_device_overrides(rd, groups)
    for cid, pv in (scaled or {}).items():
        ov.setdefault(cid, {}).update(pv)
    gkey = (
        *sorted(g for g in groups if g != "environment_drift" and g not in INTRINSIC_GROUPS),
        *((f"scaled:{scaled_key}",) if scaled else ()),
        *(("set-points",) if "environment_drift" in groups else ()),
    )
    mi = cache.get(gkey)
    if mi is None:
        mi = ModuleInstruments(
            rd, known=known, overrides=ov, environment=None if "environment_drift" in groups else environment
        )
        cache[gkey] = mi
    exe, _ = executable_pattern(prog, rd, mi, sample_env="environment_drift" not in groups)
    eng = T1Engine(rng=make_generator(seed))
    res = eng.run_pattern(
        exe,
        shots,
        condition_on_heralds=True,
        condition_on_fusions=True,
        ideal_fusion="fusion_failure" in groups,
    )
    return _conditional(res, keys), res.accepted_fraction


def _diff(a: Estimate, b: Estimate) -> Estimate:
    v = a.value - b.value
    se = math.hypot(a.std_error, b.std_error)
    return Estimate(v, v - _Z95 * se, v + _Z95 * se, se, min(a.n, b.n), "weighted")


def fbqc_noise_budget(
    backend: VirtualBackend,
    circuit: QuantumCircuit | LogicalIR,
    shots: int = 2000,
    *,
    success_keys: Iterable[str] | None = None,
    groups: Sequence[str] | None = None,
    options: CompileOptions | None = None,
    seed: int = 0,
    program: MBQCProgram | None = None,
    method: str = "ablation",
    params: Sequence[str] | None = None,
    step: float = 0.2,
) -> NoiseBudget:
    """FBQC 路線的 noise budget，指標為 P(success | accepted)（AC-09.3、spec §17）。
    Noise budget on the FBQC route; the metric is P(success | accepted).

    ``method``：``ablation``（Δ_g = P(g 理想) − P(完整)）、``inclusion``（Δ_g = P(全理想) −
    P(只開 g)）或 ``sensitivity``（∂P/∂ln(param) 的中央差分；``params`` 預設為群組內裝置上非零的
    參數）/ ``ablation``, ``inclusion`` or ``sensitivity`` (central differences of ∂P/∂ln(param);
    ``params`` defaults to the non-zero parameters of the groups on the device).
    T1 是抽樣（共同亂數）：ln 步長 ``step`` 預設 0.2，太小的步長不會翻轉任何 shot 而得到 0 /
    T1 is sampled (common random numbers): the ln ``step`` defaults to 0.2, since too small a step
    flips no shot and yields 0.

    Δ_g = P(g 理想) − P(完整模型) / P(g ideal) − P(full model). ``ideal`` 是所有群組理想時的值，
    應回到理想值 / ``ideal`` is the value with every group ideal and should recover the ideal value.
    ``NoiseBudget.accepted`` 列出每個情境的 accepted_fraction / lists each scenario's accepted fraction.

    ``fusion_failure``（固有，spec §17）沒有元件參數可理想化：以反事實計算——fusion 權重改為「未
    erasure」的機率（:meth:`T1Engine.run_pattern` 的 ``ideal_fusion``），所以它主要改變 accepted
    fraction；P(success | accepted) 本來就不受有預告的失敗影響。The intrinsic ``fusion_failure`` has
    no component parameter: it is computed as a counterfactual (fusion weight = probability of "not
    erased", ``ideal_fusion``), so it mainly changes the accepted fraction; P(success | accepted) does
    not depend on heralded failures.

    Raises:
        ValueError: 未知方法或群組，或 ``step`` 不在 (0, 1) 內 / unknown method or group, or ``step`` outside
            (0, 1).
    """
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r} ({' | '.join(METHODS)})")
    check_step(step)
    ir = _ir(circuit)
    keys = _success_keys(ideal_distribution(ir), success_keys)
    prog = program if program is not None else compile_mbqc(ir, backend.model, options)
    rd = backend.realized
    known = backend.model  # 控制系統的模型，含 calibrate() / the control system's model, calibrate() included
    has_fusions = bool(prog.network.fusions)
    skip_all = excluded_groups(rd, DEFAULT_GROUPS, fusions=has_fusions)
    every = tuple(g for g in DEFAULT_GROUPS if g not in skip_all)
    asked = tuple(groups) if groups is not None else DEFAULT_GROUPS
    excluded = excluded_groups(rd, asked, fusions=has_fusions)
    gs = tuple(g for g in asked if g not in excluded)
    cache: dict[tuple[str, ...], ModuleInstruments] = {}
    base = backend._base_settings  # 被分析的執行固定了環境時 / when the run under study fixed its environment
    sim = partial(_simulate, environment=None if base is None else base.environment)
    full, acc_full = sim(prog, rd, known, (), keys, shots, seed, cache)
    # ideal 永遠把所有群組設為理想（groups 只限制要列出的貢獻）/ ``ideal`` always idealizes every
    # group (``groups`` only limits which contributions are listed)
    ideal, acc_ideal = sim(prog, rd, known, every, keys, shots, seed, cache)
    contrib: dict[str, Estimate] = {}
    accepted = {"full": acc_full, "ideal": acc_ideal}
    if method == "sensitivity":
        ps = tuple(params) if params is not None else sensitivity_parameters(rd, gs)
        for name in ps:
            up, down = scaled_overrides(rd, name, step), scaled_overrides(rd, name, -step)
            if not up:
                raise ValueError(f"裝置上沒有非零的 {name} / no non-zero {name} on the device")
            lo, acc_lo = sim(prog, rd, known, (), keys, shots, seed, cache, down, f"{name}-")
            if unit_bounded(name) and any(v > 1.0 for pv in up.values() for v in pv.values()):
                contrib[name] = derivative(full, lo, step, "backward_difference")
            else:
                hi, _ = sim(prog, rd, known, (), keys, shots, seed, cache, up, f"{name}+")
                contrib[name] = derivative(hi, lo, 2.0 * step, "central_difference")
            accepted[name] = acc_lo
    else:
        for g in gs:
            if method == "ablation":
                e, acc = sim(prog, rd, known, (g,), keys, shots, seed, cache)
                contrib[g] = _diff(e, full)
            else:
                e, acc = sim(prog, rd, known, tuple(h for h in every if h != g), keys, shots, seed, cache)
                contrib[g] = _diff(ideal, e)
            accepted[g] = acc
    name = f"P({'|'.join(keys)} | accepted)"
    return NoiseBudget(name, full, ideal, contrib, method, accepted=accepted, excluded=excluded)


# ------------------------------------------------------------------------------- failure rates
def fbqc_failure_rates(
    prog: MBQCProgram,
    rd: RealizedDevice,
    mods: ModuleInstruments | None = None,
    known: RealizedDevice | None = None,
) -> dict[str, Any]:
    """各基元的成功率與失敗率（儀表板 Failure rates 頁）/ per-primitive success and failure rates.

    fusion 與量測的機率以最大混合輸入態計算（與態無關的平均值）；預告機率為單一產生器與多工後的值。
    Fusion and measurement probabilities use the maximally mixed input (state-averaged); herald
    probabilities are given per generator and after multiplexing.

    Args:
        known: 控制系統的模型（``backend.model``，含 ``calibrate()`` 的結果），預設 ``rd.known()`` / the control
            system's model (``backend.model``, ``calibrate()`` included), default ``rd.known()``.
    """
    mi = mods if mods is not None else ModuleInstruments(rd, known=known if known is not None else rd.known())
    m = prog.multiplexing
    prep: dict[str, dict[str, float]] = {}
    for r in prog.network.resource_states:
        if r.kind in prep:
            continue
        p = mi.preparation(r.kind)
        prep[r.kind] = {
            "herald_prob": float(p.herald_prob),
            "multiplexed_herald_prob": 1.0 - (1.0 - float(p.herald_prob)) ** m,
            "false_herald_fraction": float(p.false_herald_fraction),
        }

    def _avg(instr: Any) -> dict[str, float]:
        out: dict[str, float] = {}
        for label, ks in instr.outcomes.items():
            dim = ks[0].shape[1] if ks else 1
            out[label] = float(sum(np.trace(k.conj().T @ k).real for k in ks) / dim)
        return out

    fusion: dict[str, dict[str, float]] = {}
    for f in prog.network.fusions:
        if f.kind in fusion:
            continue
        probs = _avg(mi.fusion(f.kind))
        erased = set(mi.fusion(f.kind).erasure_outcomes)
        fusion[f.kind] = {
            "success": sum(v for k, v in probs.items() if k.startswith("success") and k not in erased),
            "failure": sum(v for k, v in probs.items() if k.startswith("fail")),
            "erasure": sum(v for k, v in probs.items() if k in erased),
            "invalid": probs.get("invalid", 0.0),
        }
    meas: dict[str, dict[str, float]] = {}
    for ms in prog.network.measurements:
        if ms.module in meas:
            continue
        instr = mi.measurement(ms.module, 0.0)
        probs = _avg(instr)
        erased = set(instr.erasure_outcomes)
        meas[ms.module] = {
            "valid": sum(v for k, v in probs.items() if k not in erased and k != "invalid"),
            "erasure": sum(v for k, v in probs.items() if k in erased),
            "invalid": probs.get("invalid", 0.0),
        }
    return {
        "schema": "qcsope.failure_rates/0.1",
        "multiplexing": m,
        "preparation": prep,
        "fusion": fusion,
        "measurement": meas,
        "switch_stage_transmission": mi.switch_transmission(),
        "predicted_shot_success": prog.predicted_shot_success,
        "predicted_log10_success": prog.cost.log_success / math.log(10.0),
    }

"""Noise budget 的 what-if 滑桿（spec §17、§20.2）：由 run bundle 重建後端，改變參數後以物理引擎重跑。

What-if sliders of the noise budget (spec §17, §20.2): rebuild the backend from a run bundle, change
parameters and re-run through the physics engines.

**[中]** 每個滑桿對應一種元件參數（例如所有 SNSPD 的 ``system_efficiency``），值以 SI 套用為
``ExecutionSettings.overrides``；與 noise budget 的理想化相同，只改執行設定、不改裝置。基準值與
what-if 值用同一個 seed 與 shot 數（或同為精確機率），所以差值只來自參數。bundle 必須含
``circuit.json`` 與 ``device.qhdl.yaml``（spec §21.1）。

**[EN]** Each slider maps to one kind of component parameter (e.g. every SNSPD's
``system_efficiency``), applied in SI as ``ExecutionSettings.overrides``; like the noise-budget
idealizations it changes the execution settings, not the device. Baseline and what-if use the same
seed and shots (or both exact probabilities), so the difference comes from the parameter alone. The
bundle must hold ``circuit.json`` and ``device.qhdl.yaml`` (spec §21.1).
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qcsope.analysis.noise_budget import metric_estimate, probability_metric
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.executor import settings_from_json
from qcsope.compiler.compile import CompileOptions
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.hardware import RealizedDevice, load_device
from qcsope.jsontypes import JSONObject, as_int
from qcsope.physics.models import present_value
from qcsope.results import Estimate
from qcsope.results.bundle import SCHEMA, check_schema

__all__ = [
    "KNOBS",
    "SUPPORTED_TIERS",
    "T1_WHAT_IF_SHOTS",
    "BundleRun",
    "Knob",
    "bundle_knobs",
    "bundle_what_if",
    "load_bundle_run",
    "result_key",
]


@dataclass(frozen=True, slots=True)
class Knob:
    """一種 what-if 滑桿 / one kind of what-if slider.

    Attributes:
        key: 滑桿代號 / slider id.
        component_types: 作用的 QHDL 元件型別 / QHDL component types it acts on.
        param: 參數名稱 / parameter name.
        lo, hi, step: SI 範圍與步長 / SI range and step.
    """

    key: str
    label_zh: str
    label_en: str
    component_types: tuple[str, ...]
    param: str
    unit: str
    lo: float
    hi: float
    step: float


#: 提供的滑桿（只列出裝置上存在的）/ the sliders offered (only those present on the device)
KNOBS = (
    Knob("detector_efficiency", "探測器效率", "detector efficiency", ("snspd",), "system_efficiency",
         "", 0.5, 1.0, 0.01),
    Knob("source_coupling", "光源光纖耦合效率", "source fiber coupling", ("qd_single_photon_source",),
         "fiber_coupling_efficiency", "", 0.1, 1.0, 0.01),
    Knob("dark_count_rate", "暗計數率", "dark-count rate", ("snspd",), "dark_count_rate", "Hz",
         0.0, 10_000.0, 10.0),
    Knob("waveguide_loss", "波導損耗", "waveguide loss", ("waveguide",), "loss", "1/m", 0.0, 50.0, 0.5),
)  # fmt: skip
_BY_KEY = {k.key: k for k in KNOBS}
_NO_TARGET = (
    "這個 run 的裝置沒有滑桿可以改變的元件：相關元件都是理想的（L0），或裝置上沒有 / the device of this run has "
    "no component that a slider could change: they are ideal (L0) or not present"
)
#: what-if 支援的 tier：T0 精確機率；T1（FBQC／MBQC）以抽樣重跑 / tiers with what-if: T0 exactly, T1
#: (FBQC / MBQC) by re-sampling
SUPPORTED_TIERS = ("T0", "T1")
#: T1 what-if 的預設 shot 上限（沿用 bundle 的 shot 數，不超過此值）/ default cap on T1 what-if shots
T1_WHAT_IF_SHOTS = 2000


@dataclass(frozen=True, slots=True)
class BundleRun:
    """由 bundle 重建的執行 / a run rebuilt from a bundle."""

    backend: VirtualBackend
    circuit: QuantumCircuit
    manifest: JSONObject
    counts: Mapping[str, int]
    #: manifest 記錄的編譯選項（沒有記錄時為 None，用預設選項）/ the compile options the manifest
    #: recorded (None when none were: defaults)
    options: CompileOptions | None = None

    @property
    def program(self) -> Any:
        """重跑時使用的程式：以原本的編譯選項重編譯（例如 §19.1 的 ``min_success_probability=1e-5``；
        以預設值重編譯可能 COMP-E060 或得到另一個程式）/ what re-runs execute: recompiled with the
        original options (defaults may raise COMP-E060 or give another program)."""
        if self.options is None:
            return self.circuit
        return self.backend.compile(self.circuit, self.options)


def _read(path: Path, schema: str) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:  # 含 JSONDecodeError、UnicodeDecodeError / includes both
        raise ValueError(f"無法讀取 {path} / cannot read it: {exc}") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{path} 不是 JSON 物件 / is not a JSON object")
    check_schema(doc, schema, path)
    return doc


def load_bundle_run(bundle: str | Path) -> BundleRun:
    """由 bundle 的 ``circuit.json``、``device.qhdl.yaml`` 與 manifest 重建後端與電路。
    Rebuild the backend and circuit from the bundle's ``circuit.json``, ``device.qhdl.yaml`` and manifest.

    Raises:
        FileNotFoundError: bundle 缺少必要檔案 / required files are missing.
        ValueError: 檔案損壞，或裝置雜湊與 manifest 不符 / a damaged file, or the device hash does not match
            the manifest.
        QHDLError: ``device.qhdl.yaml`` 有錯 / errors in ``device.qhdl.yaml``.
    """
    d = Path(bundle)
    need = ("manifest.json", "results.json", "circuit.json", "device.qhdl.yaml")
    missing = [n for n in need if not (d / n).is_file()]
    if missing:
        raise FileNotFoundError(
            f"{d} 缺少 {', '.join(missing)}（請重新執行以產生 §21.1 bundle）/ is missing {', '.join(missing)}"
        )
    try:
        return _rebuild(d)
    except (LookupError, TypeError, AttributeError) as exc:
        raise ValueError(
            f"{d} 的內容損壞，無法重建 / holds damaged files and cannot be rebuilt: {type(exc).__name__}: {exc}"
        ) from exc


def _rebuild(d: Path) -> BundleRun:
    man = _read(d / "manifest.json", SCHEMA["manifest"])
    qc = QuantumCircuit.from_ir(LogicalIR.from_json(_read(d / "circuit.json", SCHEMA["circuit"])))
    # bundle 的值在當時已經決定；較早的 bundle 沒有記下「沒有套用資料包」/ the values of a bundle are settled; older
    # ones do not say that no data pack applied
    dev = load_device(d / "device.qhdl.yaml", preset=None, bind="none")
    if dev.hash() != man.get("device_hash"):
        raise ValueError(
            "device.qhdl.yaml 的雜湊與 manifest 不符 / device.qhdl.yaml does not match device_hash"
        )
    tier = str(man.get("tier", "auto"))
    backend = VirtualBackend(
        dev,
        tier=tier if tier in ("T0", "T1", "T3") else "auto",  # type: ignore[arg-type]
        seed=int(man.get("realize_seed", man.get("seed", 0))),
        env_batches=int(man.get("env_batches", 16)),
    )
    if "reference_optics" in man:
        raise ValueError(
            "斷層掃描的單次量測不能由 bundle 重跑 / a single measurement of a tomography cannot be re-run from its bundle"
        )
    for name in ("instance_state", "control_state"):
        state = man.get(name)
        if isinstance(state, Mapping):
            rd = backend.device.realize(backend.seed).with_state(state)
            if name == "control_state":
                backend._control = rd
            else:
                backend = backend.with_realized(rd)
    if backend.realized.hash() != man.get("realized_hash", backend.realized.hash()):
        raise ValueError(
            "由 bundle 重建的裝置實體與原本執行的不同（較早的版本沒有記下換過的實體），請重新執行 / the instance rebuilt from "
            "the bundle differs from the one that ran (older versions did not record a replaced instance); run "
            "it again"
        )
    given = man.get("run_settings")
    if isinstance(given, Mapping):
        backend = backend._run_view(settings_from_json(given))
    results = _read(d / "results.json", SCHEMA["results"])
    counts = {str(k): int(v) for k, v in (results.get("counts") or {}).items()}
    opts = man.get("compile_options")
    if isinstance(opts, Mapping):
        # 用原本的編譯選項重編譯（例如 §19.1 的 min_success_probability=1e-5），否則以預設值重編譯可能
        # 失敗（COMP-E060）或得到另一個程式 / recompile with the original options (e.g. §19.1's
        # min_success_probability=1e-5); defaults may fail (COMP-E060) or give another program
        return BundleRun(backend, qc, man, counts, CompileOptions.from_json(opts))
    return BundleRun(backend, qc, man, counts)


def _targets(rd: RealizedDevice, knob: Knob) -> list[str]:
    """滑桿作用的元件。L0 是理想元件（沒有效率、損耗與暗計數），改這些參數沒有作用，所以不算 / the components a
    slider acts on. L0 is the ideal component (no inefficiency, loss or dark counts): changing these
    parameters does nothing there, so it is left out."""
    return sorted(
        cid
        for cid, c in rd.device.components.items()
        if c.type in knob.component_types
        and c.fidelity != "L0"
        and present_value(rd, cid, knob.param) is not None
    )


def bundle_knobs(bundle: str | Path) -> dict[str, Any]:
    """bundle 可用的滑桿與目前值（各目標元件的平均）；沒有可用的滑桿時 ``reason`` 說明原因 / the sliders available
    for a bundle and their values; ``reason`` says why when there is none."""
    run = load_bundle_run(bundle)
    rd = run.backend.realized
    knobs = []
    for k in KNOBS:
        cids = _targets(rd, k)
        if not cids:
            continue
        vals = [v for c in cids if (v := present_value(rd, c, k.param)) is not None]
        knobs.append(
            {
                "key": k.key,
                "label_zh": k.label_zh,
                "label_en": k.label_en,
                "unit": k.unit,
                "min": k.lo,
                "max": k.hi,
                "step": k.step,
                "value": math.fsum(vals) / len(vals),
                "targets": [f"{c}.{k.param}" for c in cids],
            }
        )
    tier = _tier(run)
    return {
        "tier": run.manifest.get("tier"),
        "supported": tier in SUPPORTED_TIERS,
        # T0 給精確機率；T1 以抽樣重跑（同 seed、同 shot 數）/ T0 is exact; T1 re-samples
        "exact": tier == "T0",
        "shots": None if tier == "T0" else _default_shots(run),
        "metric_key": result_key(run, None),
        "knobs": knobs,
        "reason": None if knobs else _NO_TARGET,
    }


def _tier(run: BundleRun) -> str:
    """實際執行的 tier（bundle 記錄的優先；MBQC 程式在 auto 後端上走 T1）/ the tier that actually ran."""
    tier = str(run.manifest.get("tier") or run.backend.tier)
    return tier if tier != "auto" else run.backend.tier


def _default_shots(run: BundleRun) -> int:
    n = sum(run.counts.values()) or as_int(run.manifest.get("shots", T1_WHAT_IF_SHOTS) or T1_WHAT_IF_SHOTS)
    return max(1, min(int(n), T1_WHAT_IF_SHOTS))


def result_key(run: BundleRun, key: str | None) -> str:
    """指標 P(key) 的位元串：預設為最常見的結果（沒有計數時為空字串）/ the bitstring of the metric P(key); by
    default the most frequent outcome (empty without counts).

    Raises:
        ValueError: ``key`` 不可能是這個 run 的結果（不是 0/1，或位元數不同）/ ``key`` cannot be an outcome of
            this run (characters other than 0/1, or another number of bits).
    """
    if not key:
        return max(run.counts, key=lambda k: run.counts[k]) if run.counts else ""
    bits = len(next(iter(run.counts))) if run.counts else run.circuit.n_clbits
    if set(key) - {"0", "1"} or len(key) != bits:
        raise ValueError(
            f"指標位元串必須是 {bits} 個 0/1 字元（得到 {key!r}）/ the metric bitstring must be {bits} characters "
            f"of 0 and 1 (got {key!r})"
        )
    return key


def _evaluate(
    run: BundleRun, settings: ExecutionSettings, key: str, shots: int | None, seed: int
) -> Estimate:
    """指標 P(key)，分母含被拒絕的 shot（T1 條件化抽樣含重要性權重的 bootstrap）/ the metric P(key)
    over all shots (T1 conditioned sampling with the weighted bootstrap)."""
    metric = probability_metric(lambda p: float(p.get(key, 0.0)))
    return metric_estimate(run.backend, run.program, metric, settings, shots, seed)


def bundle_what_if(
    bundle: str | Path,
    values: Mapping[str, float],
    *,
    metric_key: str | None = None,
    shots: int | None = None,
) -> dict[str, Any]:
    """以滑桿值重跑並與基準比較 / re-run with slider values and compare with the baseline.

    Args:
        values: 滑桿代號 → SI 值 / slider id → SI value.
        metric_key: 指標位元串（預設最常見者）；指標 = P(位元串)，分母含被拒絕的 shot / the metric
            bitstring (default the most frequent); metric = P(bitstring) over all shots.
        shots: None = 精確機率（T0）；T1 run 為 None 時沿用 bundle 的 shot 數（上限
            :data:`T1_WHAT_IF_SHOTS`）/ None means exact probabilities (T0); for a T1 run None takes the
            bundle's shot count (capped at :data:`T1_WHAT_IF_SHOTS`).
    Raises:
        ValueError: 未知或沒有作用的滑桿、值超出範圍、不可能出現的 ``metric_key``，或 tier 不支援（T2/T3/外掛）/ a
            slider that is unknown or has no effect, a value out of range, a ``metric_key`` that cannot occur,
            or an unsupported tier (T2/T3/plug-ins).
    """
    run = load_bundle_run(bundle)
    tier = _tier(run)
    if tier not in SUPPORTED_TIERS:
        raise ValueError(
            f"what-if 只支援 T0／T1 run（此 run 為 {tier}）/ what-if supports T0 and T1 runs only "
            f"(this run is {tier})"
        )
    if tier != "T0" and shots is None:
        shots = _default_shots(run)
    rd = run.backend.realized
    overrides: dict[str, dict[str, float]] = {}
    for key, v in values.items():
        knob = _BY_KEY.get(key)
        if knob is None:
            raise ValueError(f"未知的滑桿 / unknown slider {key!r}")
        val = float(v)
        if not (math.isfinite(val) and knob.lo <= val <= knob.hi):
            raise ValueError(f"{key} = {val} 超出範圍 / out of range [{knob.lo}, {knob.hi}]")
        targets = _targets(rd, knob)
        if not targets:
            raise ValueError(f"{key}: {_NO_TARGET}")
        for cid in targets:
            overrides.setdefault(cid, {})[knob.param] = val
    key = result_key(run, metric_key)
    seed = as_int(run.manifest.get("seed", 0))
    eb = run.backend.env_batches
    base = _evaluate(run, ExecutionSettings(env_batches=eb), key, shots, seed)
    what = _evaluate(run, ExecutionSettings(overrides=overrides, env_batches=eb), key, shots, seed)
    return {
        "metric": f"P({key})",
        "values": {k: float(v) for k, v in values.items()},
        "overrides": overrides,
        "baseline": base.to_json(),
        "what_if": what.to_json(),
        "delta": what.value - base.value,
        "delta_std_error": math.hypot(what.std_error, base.std_error),
        "tier": tier,
        "shots": shots,
    }

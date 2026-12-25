"""預設實驗 E1–E8（spec §18）：每個都只經由注入修改物理參數，再以物理引擎計算指標。

Preset experiments E1–E8 (spec §18): each changes physical parameters through injection only and
computes its metric with the physics engines.

| ID | 修改 Change | 指標 Metric | 預期 Expected |
|---|---|---|---|
| E1 | 晶片溫度偏離 TEC 設定 / chip temperature off set-point | H 閘過程保真度、等效相位誤差 | 保真度下降 |
| E2 | 波片角度誤差 / waveplate angle error | 過程保真度 | ≈ 1 − c·δθ² |
| E3 | 材料吸收 / absorption | 光子存活率 / survival | 指數下降 |
| E4 | 光子頻寬 / photon bandwidth | 偏振相干 \\|ρ_HV\\| | 下降 |
| E5 | 暗計數 / dark counts | 量測錯誤率 / readout error | 線性上升 |
| E6 | 兩光子時間差 / two-photon delay | HOM 可見度 / visibility | 依波包重疊下降 |
| E7 | 低溫 ε / cryo ε | M、HOM、Grover 成功率 | 下降 |
| E8 | 解碼延遲 / decoder latency | 邏輯錯誤率 / logical error | 上升 |

指標的理想參考（例如過程保真度的目標么正）來自 :mod:`qcsope.validation`：它只用來「評分」，
從不進入模擬。所有指標都由 ``VirtualBackend`` 經引擎算出，例外有二：E7 的 M 是光源模型的閉式性質（列於
``model_properties``）；E8 的記憶實驗直接在 T2 上執行，``VirtualBackend`` 只提供物理輸入。
The ideal references of the metrics (e.g. the target unitary) come from :mod:`qcsope.validation`; they
only score results and never enter the simulation. Every metric is computed by the engines through
``VirtualBackend``, with two exceptions: the M of E7 is a closed-form property of the source model (listed
in ``model_properties``), and the memory experiment of E8 runs directly on T2, with ``VirtualBackend``
supplying the physics inputs.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from typing import Any, Literal, ParamSpec

import numpy as np
from numpy.typing import NDArray

from qcsope.analysis import process_fidelity, process_tomography
from qcsope.backends import VirtualBackend
from qcsope.experiment.core.experiment import Experiment
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device, RealizedDevice, load_device
from qcsope.integration import active_pack
from qcsope.jsontypes import JSONObject
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.models import build_component, component_params
from qcsope.resources import data_dir
from qcsope.rng import child_seed
from qcsope.validation import circuit_unitary

__all__ = ["PRESETS", "PresetResult", "device_path", "run_preset"]

Trend = Literal["decreasing", "increasing"]
_P = ParamSpec("_P")
_DEVICES = data_dir("devices") / "photonic"
C_LIGHT = 299_792_458.0
#: HOM 兩個延遲位置的 seed 串流 / the seed stream of the two delays of a HOM measurement
_HOM_STREAM = 1018
#: 趨勢至少要改變最大值的這個比例 / a trend changes the metric by at least this share of its largest value
MIN_RELATIVE_EFFECT = 1e-4


def device_path(name: str) -> Path:
    """``devices/photonic/<name>.qhdl.yaml``."""
    return _DEVICES / f"{name}.qhdl.yaml"


@dataclass(frozen=True, slots=True)
class PresetResult:
    """一個預設實驗的掃描結果 / the sweep result of one preset.

    Attributes:
        id: ``"E1"`` … ``"E8"``.
        title_zh / title_en: 標題 / title.
        parameter / unit: 掃描量與顯示單位 / swept quantity and display unit.
        values: 掃描值（顯示單位）/ swept values (display unit).
        metrics: 指標名稱 → 每點的值 / metric → value per point.
        errors: 指標名稱 → 每點的標準誤差（確定性計算為 0）/ standard errors (0 if deterministic).
        expected: 指標名稱 → 預期趨勢 / expected trend per metric.
        device: 使用的裝置 / device used.
        changes: 每點的參數差異（provenance）/ parameter changes per point.
        model_properties: 直接取自元件模型閉式性質的指標；其他指標都由模擬引擎算出 / metrics read straight from a
            closed-form property of the component model; every other metric comes from a simulation engine.
    """

    id: str
    title_zh: str
    title_en: str
    parameter: str
    unit: str
    values: tuple[float, ...]
    metrics: Mapping[str, tuple[float, ...]]
    errors: Mapping[str, tuple[float, ...]]
    expected: Mapping[str, Trend]
    device: str
    changes: tuple[tuple[JSONObject, ...], ...] = field(default=())
    model_properties: tuple[str, ...] = ()

    def trend_ok(self, metric: str, n_sigma: float = 3.0, min_effect: float = MIN_RELATIVE_EFFECT) -> bool:
        """端點之差符合預期方向（超過 n_sigma 個合併標準誤差，且至少為最大值的 ``min_effect`` 倍），且中間點不
        反向超過誤差。確定性指標沒有統計誤差，所以要有最小效應：否則 10⁻⁷ 的殘餘變化也會被當成趨勢。
        The end-to-end change has the expected sign beyond ``n_sigma`` combined errors and is at least
        ``min_effect`` of the largest value, and no step reverses by more than its error. Deterministic
        metrics have no statistical error, so without a minimum effect a residual change of 10⁻⁷ would pass
        as a trend."""
        y = np.asarray(self.metrics[metric], dtype=float)
        e = np.asarray(self.errors.get(metric, (0.0,) * len(y)), dtype=float)
        sign = 1.0 if self.expected[metric] == "increasing" else -1.0
        total = sign * (y[-1] - y[0])
        if total <= max(n_sigma * math.hypot(e[0], e[-1]), min_effect * float(np.max(np.abs(y)))):
            return False
        steps = sign * np.diff(y)
        tol = n_sigma * np.hypot(e[1:], e[:-1]) + 1e-12
        return bool(np.all(steps > -tol))

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title_zh": self.title_zh,
            "title_en": self.title_en,
            "parameter": self.parameter,
            "unit": self.unit,
            "values": list(self.values),
            "metrics": {k: list(v) for k, v in self.metrics.items()},
            "errors": {k: list(v) for k, v in self.errors.items()},
            "expected": dict(self.expected),
            "trend_ok": {k: self.trend_ok(k) for k in self.expected},
            "device": self.device,
            "changes": [list(c) for c in self.changes],
            "model_properties": list(self.model_properties),
        }


# --------------------------------------------------------------------------------------- helpers
def _per_pack(load: Callable[_P, Device]) -> Callable[_P, Device]:
    """快取載入的裝置，但只在同一份資料包內有效：切換資料包（或修改其檔案）後重新載入。
    Cache loaded devices within one data pack only: after a switch (or an edit of its files) they are
    loaded again."""

    known: dict[Any, Device] = {}

    @wraps(load)
    def device(*args: _P.args, **kwargs: _P.kwargs) -> Device:
        key = (active_pack().sha256, args, tuple(sorted(kwargs.items())))
        if key not in known:
            known[key] = load(*args, **kwargs)
        return known[key]

    return device


@_per_pack
def _device(name: str, preset: str | None) -> Device:
    return load_device(device_path(name), preset=preset)


def _backend(name: str, preset: str | None = "literature_2026", seed: int = 0) -> VirtualBackend:
    return VirtualBackend(_device(name, preset), seed=seed)


def _h_circuit() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1, name="h")
    qc.h(0)
    qc.measure(0, 0)
    return qc


def _changes(exp: Experiment[VirtualBackend]) -> tuple[dict[str, Any], ...]:
    return tuple(c.to_json() for c in exp.changes())


def _process_fidelity(exp: Experiment[VirtualBackend], qc: QuantumCircuit) -> float:
    res = process_tomography(exp.backend_for(), qc)  # 精確機率 / exact probabilities
    return process_fidelity(res.choi, circuit_unitary(qc.to_ir()))


def _process_and_unitary(
    exp: Experiment[VirtualBackend], qc: QuantumCircuit
) -> tuple[float, NDArray[np.complex128]]:
    """程序保真度與最接近的么正（皆由 tomography 的 Choi 矩陣）。
    Process fidelity and the nearest unitary, both from the tomography Choi matrix.

    主 Kraus 算符（Choi 最大特徵向量，J[(i,a),(j,b)] = E(|i⟩⟨j|)[a,b] ⇒ K[a,i] = v[i·d + a]）經極分解
    得最接近的么正 W。The dominant Kraus operator (top Choi eigenvector) is polar-decomposed into W.
    """
    res = process_tomography(exp.backend_for(), qc)
    u = circuit_unitary(qc.to_ir())
    d = u.shape[0]
    w, v = np.linalg.eigh(0.5 * (res.choi + res.choi.conj().T))
    k = (math.sqrt(max(float(w[-1]), 0.0)) * v[:, -1]).reshape(d, d).T
    a, _, bh = np.linalg.svd(k)
    return process_fidelity(res.choi, u), np.asarray(a @ bh, dtype=np.complex128)


def _rotation_angle(v: NDArray[np.complex128]) -> float:
    """么正 V（忽略全域相位）的旋轉角 2·arccos(|Tr V|/d) / rotation angle of V up to a global phase."""
    return 2.0 * math.acos(min(1.0, abs(complex(np.trace(v))) / v.shape[0]))


def _hom_bench_visibility(exp: Experiment[VirtualBackend], shots: int, seed: int) -> tuple[float, float]:
    """校正台上兩個量子點的 HOM 可見度：量測的 PIR 由 ``VirtualBackend``（T0 引擎）執行 / HOM visibility on the bench:
    the PIR of the measurement runs on ``VirtualBackend`` (T0 engine).

    控制系統以未注入的實體對齊（Stark 電壓與零延遲位置），量測零延遲與遠離零延遲的符合計數；
    V = 1 − C(0)/C(∞)。The controller aligns with the un-injected instance; V = 1 − C(0)/C(∞).
    """
    from qcsope.calibration.routines import _aligned_voltage, _hom_paths, _zero_delay
    from qcsope.calibration.session import LabSession, count_clicks
    from qcsope.integration.drivers.memory import MemoryLab

    backend = exp.backend_for()
    model = exp.realized().without_injections()
    # 這個工作階段只用來產生 PIR，沒有接任何實驗室 / this session only builds the PIR; no lab is attached
    s = LabSession(MemoryLab().drivers, model, 4e-9)
    path = _hom_paths(model)[0]
    if path.stage is None:  # pragma: no cover - the bench always has a stage
        raise ValueError("HOM path without delay stage")
    tune = _aligned_voltage(s, path)
    x0, slope = _zero_delay(s, path, tune)
    tau = model.resolve(f"{path.sources[0]}.radiative_lifetime").value_si
    key = f"{path.stage}.delay_stage"

    def coincidences(x: float, k: int) -> int:
        pir = s.pir(path.sources, path.detectors, {**tune, key: x})
        events = backend.run(pir, shots, child_seed(seed, _HOM_STREAM, k)).result().events
        assert events is not None  # T0 一定有事件 / T0 always keeps events
        return count_clicks(events, pir, path.detectors, shots).coincidences(*path.detectors)

    c0, cf = coincidences(x0, 0), coincidences(x0 + 20.0 * tau / slope, 1)
    v = 1.0 - c0 / max(cf, 1)
    err = math.sqrt(c0 + c0**2 / max(cf, 1)) / max(cf, 1)  # Poisson / Poisson
    return float(v), float(err)


def _qd_properties(rd: RealizedDevice, cid: str) -> Any:
    """量子點模型的閉式性質；用到它的指標列在 ``PresetResult.model_properties`` / closed-form properties of the dot
    model; a metric taken from here is listed in ``PresetResult.model_properties``."""
    env = EnvironmentModel.from_device(rd).nominal()
    model = build_component(rd, cid)
    return model.properties(component_params(rd, cid), env)  # type: ignore[attr-defined]


# --------------------------------------------------------------------------------------- presets
def e1_chip_temperature(offsets_k: Sequence[float] = (0.0, 0.5, 1.0, 2.0), seed: int = 0) -> PresetResult:
    """E1：晶片溫度偏離 TEC 設定點（p1_small，MZI 為 L2 熱光模型）/ chip temperature off set-point.

    ``equivalent_phase_error_rad`` 是 tomography 程序的最接近么正相對於設定點（ΔT = 0）的旋轉角，
    不由保真度反推（SPEC-ENV-008）/ the rotation of the tomographed nearest unitary relative to the
    set-point (ΔT = 0), not inverted from the fidelity.
    """
    b = _backend("p1_small", seed=seed)
    t0 = float(EnvironmentModel.from_device(b.realized).nominal().scalar("chip_temperature", 293.15))
    qc = _h_circuit()
    fid: list[float] = []
    phase: list[float] = []
    ch = []
    exp = Experiment(b)
    exp.set_temperature(t0, "chip")
    _, w_ref = _process_and_unitary(exp, qc)  # 設定點的程序 / the set-point process
    for d in offsets_k:
        exp.reset()
        exp.set_temperature(t0 + float(d), "chip")
        f, w = _process_and_unitary(exp, qc)
        fid.append(f)
        # 溫度偏離造成的同調旋轉：相對於設定點的程序 / coherent rotation caused by the offset,
        # relative to the set-point process (not inverted from the fidelity)
        phase.append(_rotation_angle(w_ref.conj().T @ w))
        ch.append(_changes(exp))
    z = (0.0,) * len(fid)
    return PresetResult(
        "E1",
        "晶片溫度偏離 TEC 設定點",
        "Chip temperature off the TEC set-point",
        "ΔT_chip",
        "K",
        tuple(float(x) for x in offsets_k),
        {"process_fidelity": tuple(fid), "equivalent_phase_error_rad": tuple(phase)},
        {"process_fidelity": z, "equivalent_phase_error_rad": z},
        {"process_fidelity": "decreasing", "equivalent_phase_error_rad": "increasing"},
        "p1_small",
        tuple(ch),
    )


def e2_waveplate_angle(angles_deg: Sequence[float] = (0.0, 0.5, 1.0, 2.0), seed: int = 0) -> PresetResult:
    """E2：半波片角度誤差（b1_polarization）/ half-wave-plate angle error.

    斷層掃描的輸入態由參考光學準備，波片只做「閘 + 量測基底」；角度誤差 δ 使偏振多轉 2δ（Bloch 球上 4δ），理想元件的
    過程保真度為 cos²(2δ) = 1 − sin²(2δ)。The tomography's reference optics prepare the inputs and the
    plates do "gate + measurement basis" only; an angle error δ turns the polarization by 2δ more (4δ on the
    Bloch sphere), so with ideal parts the process fidelity is cos²(2δ) = 1 − sin²(2δ).
    """
    exp = Experiment(_backend("b1_polarization", seed=seed))
    qc = _h_circuit()
    fid: list[float] = []
    ch = []
    for a in angles_deg:
        exp.reset()
        exp.inject("hwp0", "angular_misalignment", float(a), "deg", mode="set")
        fid.append(_process_fidelity(exp, qc))
        ch.append(_changes(exp))
    return PresetResult(
        "E2",
        "波片角度誤差",
        "Waveplate angle error",
        "δθ",
        "deg",
        tuple(float(x) for x in angles_deg),
        {"process_fidelity": tuple(fid)},
        {"process_fidelity": (0.0,) * len(fid)},
        {"process_fidelity": "decreasing"},
        "b1_polarization",
        tuple(ch),
    )


def e3_absorption(alphas_db_cm: Sequence[float] = (0.0, 1.0, 2.0, 4.0), seed: int = 0) -> PresetResult:
    """E3：波導材料吸收（p1_single_qubit）/ waveguide material absorption."""
    exp = Experiment(_backend("p1_single_qubit", seed=seed))
    qc = QuantumCircuit(1, 1, name="prepare0")
    qc.measure(0, 0)
    surv: list[float] = []
    ch = []
    for a in alphas_db_cm:
        exp.reset()
        exp.inject("waveguide", "absorption", float(a), "dB/cm")
        ex = exp.backend_for().exact(qc)
        surv.append(float(ex.get("0", 0.0) + ex.get("1", 0.0)))
        ch.append(_changes(exp))
    return PresetResult(
        "E3",
        "材料吸收",
        "Material absorption",
        "α_abs",
        "dB/cm",
        tuple(float(x) for x in alphas_db_cm),
        {"photon_survival": tuple(surv)},
        {"photon_survival": (0.0,) * len(surv)},
        {"photon_survival": "decreasing"},
        "p1_single_qubit",
        tuple(ch),
    )


def e4_photon_bandwidth(
    bandwidths_thz: Sequence[float] = (0.1, 1.0, 3.0, 10.0), seed: int = 0, points: int = 61
) -> PresetResult:
    """E4：SPDC 濾波頻寬 → H 閘輸出的偏振相干 |ρ_HV|（b1_polarization，VirtualBackend + T0）。
    E4: SPDC filter bandwidth → polarization coherence |ρ_HV| of the H-gate output (b1_polarization,
    through the VirtualBackend and the T0 engine).

    T0 在 ``points`` 個頻率格點上重新推導每個元件（波片延遲 Γ(λ) 的材料色散），光子帶 SPDC 的濾波頻譜
    （``ExecutionSettings(spectral_bins=points)``，SPEC-ENV-008）；ρ 由精確態斷層掃描得到，量測基底由消色差的
    參考光學選擇，所以相干的下降來自 H 閘波片的色散。零階波片的效應很小：|ρ_HV| 的下降與 Δν² 成正比，10 THz 時約
    1.8 × 10⁻⁴。
    T0 re-derives every component on ``points`` frequencies (material dispersion of the retardance
    Γ(λ)) and the photons carry the filtered SPDC spectrum; ρ comes from exact state tomography, whose
    achromatic reference optics select the basis, so the lost coherence is the dispersion of the H gate's
    plates. With zero-order plates the effect is small: |ρ_HV| falls with Δν², by about 1.8 × 10⁻⁴ at 10 THz.
    """
    from qcsope.analysis.tomography import state_tomography
    from qcsope.backends.executor import ExecutionSettings

    exp = Experiment(_backend("b1_polarization", seed=seed))
    qc = _h_circuit()
    settings = ExecutionSettings(spectral_bins=int(points))
    coh: list[float] = []
    ch = []
    for bw in bandwidths_thz:
        exp.reset()
        exp.inject("spdc0", "photon_bandwidth", float(bw), "THz", mode="set")
        rho = state_tomography(exp.backend_for(), qc, settings=settings).rho
        coh.append(float(abs(rho[0, 1])))
        ch.append(_changes(exp))
    return PresetResult(
        "E4",
        "光子頻寬",
        "Photon bandwidth",
        "Δν",
        "THz",
        tuple(float(x) for x in bandwidths_thz),
        {"polarization_coherence": tuple(coh)},
        {"polarization_coherence": (0.0,) * len(coh)},
        {"polarization_coherence": "decreasing"},
        "b1_polarization",
        tuple(ch),
    )


def e5_dark_counts(rates_hz: Sequence[float] = (0.0, 1e4, 1e5, 1e6), seed: int = 0) -> PresetResult:
    """E5：所有探測器的暗計數率（p1_single_qubit，準備 |0⟩）/ dark-count rate of every detector."""
    exp = Experiment(_backend("p1_single_qubit", seed=seed))
    qc = QuantumCircuit(1, 1, name="prepare0")
    qc.measure(0, 0)
    err: list[float] = []
    ch = []
    for r in rates_hz:
        exp.reset()
        exp.inject("*", "dark_count", float(r), "Hz", mode="set")
        ex = exp.backend_for().exact(qc)
        acc = ex.get("0", 0.0) + ex.get("1", 0.0)
        err.append(float(ex.get("1", 0.0) / acc) if acc > 0 else 0.5)
        ch.append(_changes(exp))
    return PresetResult(
        "E5",
        "暗計數",
        "Dark counts",
        "R_dark",
        "Hz",
        tuple(float(x) for x in rates_hz),
        {"readout_error": tuple(err)},
        {"readout_error": (0.0,) * len(err)},
        {"readout_error": "increasing"},
        "p1_single_qubit",
        tuple(ch),
    )


def e6_two_photon_delay(
    delays_ps: Sequence[float] = (0.0, 50.0, 200.0, 500.0), shots: int = 20_000, seed: int = 1
) -> PresetResult:
    """E6：兩光子到達時間差 → HOM 可見度（校正台的兩個量子點，T0 引擎）/ two-photon delay → HOM."""
    exp = Experiment(_backend("p1_calibration_bench", seed=0))
    vis: list[float] = []
    err: list[float] = []
    ch = []
    for d in delays_ps:
        exp.reset()
        exp.inject("path_h1", "timing_offset", float(d), "ps", mode="set")
        v, e = _hom_bench_visibility(exp, shots, seed)
        vis.append(v)
        err.append(e)
        ch.append(_changes(exp))
    return PresetResult(
        "E6",
        "兩光子時間差",
        "Two-photon delay",
        "Δt",
        "ps",
        tuple(float(x) for x in delays_ps),
        {"hom_visibility": tuple(vis)},
        {"hom_visibility": tuple(err)},
        {"hom_visibility": "decreasing"},
        "p1_calibration_bench",
        tuple(ch),
    )


# E7 的 Grover 裝置：P2 理想裝置，只有量子點為 L1（含 p1_small 的聲子參數）/ the Grover device for E7
_E7_OVERRIDES: Mapping[str, Any] = {
    "qd_gen.fidelity": "L1",
    "qd_gen.phonon.alpha": {"value": 0.027, "unit": "ps^2"},  # [verify] 與 p1_small 相同 / as p1_small
    "qd_gen.phonon.omega_c": {"value": 2.2, "unit": "1/ps"},
    # 與 p1_small 相同不濾聲子邊帶：B²(ε) 降低 M。p2 的 §5.2 光源濾掉邊帶，ε 只降低效率，而 fusion
    # 條件化的 Grover 成功率對效率不敏感 / unfiltered sideband as on p1_small, so B²(ε) lowers M; p2's
    # §5.2 source filters it, where ε only costs efficiency, to which fusion-conditioned success is blind
    "qd_gen.psb_filter": False,
}


# E7 的 HOM 校正台：所有量子點帶 p1_small 的聲子參數，HOM 由 T0 引擎算出 /
# the E7 HOM bench: every QD carries p1_small's phonon parameters; HOM is computed by the T0 engine
_E7_BENCH_QDS = ("qd_a", "qd_b", "qd_e", "qd_h1", "qd_h2")


@_per_pack
def _e7_bench_device() -> Device:
    over: dict[str, Any] = {}
    for q in _E7_BENCH_QDS:
        over[f"{q}.phonon.model"] = "super_ohmic"
        over[f"{q}.phonon.alpha"] = {
            "value": 0.027,
            "unit": "ps^2",
        }  # [verify] 與 p1_small 相同 / as p1_small
        over[f"{q}.phonon.omega_c"] = {"value": 2.2, "unit": "1/ps"}
    return load_device(device_path("p1_calibration_bench"), preset="literature_2026", overrides=over)


@_per_pack
def _e7_grover_device() -> Device:
    return load_device(device_path("p2_fbqc_small"), preset="ideal", overrides=dict(_E7_OVERRIDES))


def e7_cryo_epsilon(
    epsilons_k: Sequence[float] = (0.5, 5.0, 10.0, 20.0),
    *,
    hom_shots: int = 20_000,
    grover_shots: int = 2_000,
    seed: int = 1,
) -> PresetResult:
    """E7：低溫 ε → 不可分辨度 M、HOM 可見度（p1_small 的量子點，含聲子 B²(T)），以及（``grover_shots``
    > 0 時）P2 上 Grover-2 的成功率（T1，fusion 條件化抽樣）。M 是光源模型的閉式性質，不是引擎的輸出
    （``model_properties``）；HOM 可見度是它在引擎中的結果。
    E7: cryo ε → indistinguishability M and HOM visibility (p1_small's QD with phonon B²(T)), plus the
    Grover-2 success on P2 (T1, fusion-conditioned sampling) when ``grover_shots`` > 0. M is a closed-form
    property of the source model and no engine output (``model_properties``); the HOM visibility is what it
    does in the engine."""
    from qcsope.algorithms import grover
    from qcsope.compiler import CompileOptions

    exp = Experiment(_backend("p1_small", seed=0))
    bench = Experiment(VirtualBackend(_e7_bench_device(), seed=0))
    m: list[float] = []
    hom: list[float] = []
    hom_err: list[float] = []
    ch = []
    for eps in epsilons_k:
        exp.reset()
        exp.set_temperature(float(eps), "cryo_epsilon")
        p = _qd_properties(exp.realized(), "qd0")
        m.append(float(p.indistinguishability))
        # HOM 可見度：T0 引擎算出的符合計數（不用 M − (1 + M) g² 公式）/ HOM visibility from coincidences
        # of the T0 engine (not the M − (1 + M) g² formula)
        bench.reset()
        bench.set_temperature(float(eps), "cryo_epsilon")
        v, e = _hom_bench_visibility(bench, hom_shots, seed)
        hom.append(v)
        hom_err.append(e)
        ch.append(_changes(exp) + _changes(bench))
    metrics: dict[str, tuple[float, ...]] = {"indistinguishability_M": tuple(m), "hom_visibility": tuple(hom)}
    z = (0.0,) * len(m)
    errors: dict[str, tuple[float, ...]] = {"indistinguishability_M": z, "hom_visibility": tuple(hom_err)}
    expected: dict[str, Trend] = {"indistinguishability_M": "decreasing", "hom_visibility": "decreasing"}
    if grover_shots > 0:
        gexp = Experiment(VirtualBackend(_e7_grover_device(), seed=seed))
        ps: list[float] = []
        es: list[float] = []
        for eps in epsilons_k:
            gexp.reset()
            gexp.set_temperature(float(eps), "cryo_epsilon")
            b = gexp.backend_for()
            prog = b.compile(grover(2, "11"), CompileOptions(multiplexing=64))
            est = b.run(prog, grover_shots, seed=seed).result().success_probability(lambda k: k == "11")
            ps.append(float(est.value))
            es.append(float(est.std_error))
        metrics["grover2_success"] = tuple(ps)
        errors["grover2_success"] = tuple(es)
        expected["grover2_success"] = "decreasing"
    return PresetResult(
        "E7",
        "低溫 ε",
        "Cryostat ε",
        "ε",
        "K",
        tuple(float(x) for x in epsilons_k),
        metrics,
        errors,
        expected,
        "p1_small + p1_calibration_bench" + (" + p2_fbqc_small" if grover_shots > 0 else ""),
        tuple(ch),
        ("indistinguishability_M",),
    )


@_per_pack
def _e8_device() -> Device:
    # 低於閾值的 P2（boosted fusion SNSPD L1、0.995），延遲線為 L1（3 dB/km）；電子學為 L1，否則 L0
    # 理想電子學是瞬時的，解碼延遲無從作用 / below-threshold P2; electronics at L1, since ideal (L0)
    # electronics are instantaneous and the decoder latency would have nothing to act on
    ov = {
        "bf_d*.fidelity": "L1",
        "bf_d*.system_efficiency": 0.995,
        "dl*.fidelity": "L1",
        "tt0.fidelity": "L1",
        "fpga0.fidelity": "L1",
        "dec0.fidelity": "L1",
    }
    return load_device(device_path("p2_fbqc_small"), preset="ideal", overrides=ov)


def e8_decoder_latency(
    latencies_us: Sequence[float] = (0.0, 0.2, 0.5), shots: int = 1500, d: int = 3, seed: int = 1
) -> PresetResult:
    """E8：解碼器固定延遲 → 光子在光纖中多等的時間 → 邏輯錯誤率（P2 記憶實驗，T2）。
    E8: decoder latency → extra fiber buffering → logical error rate (P2 memory experiment, T2)."""
    from qcsope.qec.experiment import device_qec_model, memory_experiment

    exp = Experiment(VirtualBackend(_e8_device(), seed=seed))
    pl: list[float] = []
    se: list[float] = []
    ch = []
    for lat in latencies_us:
        exp.reset()
        exp.inject("*", "decoder_latency", float(lat), "us")
        # 物理輸入取自後端的模組 instrument / the physics inputs come from the backend's module instruments
        b = exp.backend_for()
        mdl = device_qec_model(b.realized, mods=b.module_instruments())
        r = memory_experiment(b.realized, d, d, shots, seed=seed, model=mdl)
        pl.append(float(r.p_logical.value))
        se.append(float(r.p_logical.std_error))
        ch.append(_changes(exp))
    return PresetResult(
        "E8",
        "解碼延遲",
        "Decoder latency",
        "Δt_decode",
        "µs",
        tuple(float(x) for x in latencies_us),
        {"logical_error": tuple(pl)},
        {"logical_error": tuple(se)},
        {"logical_error": "increasing"},
        "p2_fbqc_small",
        tuple(ch),
    )


PRESETS: Mapping[str, Callable[..., PresetResult]] = {
    "E1": e1_chip_temperature,
    "E2": e2_waveplate_angle,
    "E3": e3_absorption,
    "E4": e4_photon_bandwidth,
    "E5": e5_dark_counts,
    "E6": e6_two_photon_delay,
    "E7": e7_cryo_epsilon,
    "E8": e8_decoder_latency,
}


def run_preset(preset_id: str, **kwargs: Any) -> PresetResult:
    """執行一個預設實驗 / run one preset.

    Raises:
        KeyError: 未知 ID / unknown id.
    """
    return PRESETS[preset_id](**kwargs)

"""由量測資料建立數位分身（spec §12.6.5）/ a digital twin from measurement data (spec §12.6.5).

:class:`TwinBuilder` 以 §12.5 的校正流程分析資料集（與在儀器上校正是同一份程式），結果寫成：
:class:`TwinBuilder` analyses a dataset with the §12.5 calibration routines, the same code that calibrates on
instruments, and writes:

* instance overlay：資料集的元件量測 / the dataset's component metrology;
* calibration overlay：擬合出的參數與不確定度 / fitted parameters with uncertainties;
* :class:`FitReport`：參數、殘差、模型差異 / parameters, residuals and model discrepancy.

模型差異 / model discrepancy
    以擬合後的分身預測每一個掃描，再與資料比較。只留下整體效率可調：每個探測器一個比例，多個光源時再加上光源之間
    的比例（分身未必知道耦合效率）；其餘差異都算在模型上 / the fitted twin predicts every scan and is compared
    with the data. Only overall efficiencies stay free, one factor per detector plus the ratio between sources
    (the twin may not know the coupling); every other difference counts against the model::

        w = √( max(χ² − ν, 0) / N )                       每個 shot 的效應大小 / effect size per shot

    w 不隨 shot 數增加，所以資料再多也不會把可忽略的差異標成問題。超過門檻且統計顯著時，報告指出「模型可能
    缺少物理效應」，而不是把差異塞進某個參數。w does not grow with the number of shots, so more data never turns
    a negligible difference into a finding. Above the threshold, and when significant, the report says that the
    model may be missing physics instead of forcing the difference into a parameter.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

import numpy as np
import yaml
from numpy.typing import NDArray
from scipy.optimize import least_squares
from scipy.stats import chi2 as chi2_dist

from qcsope.calibration import CalibrationSet, run_calibration
from qcsope.calibration.fitting import pooled_pearson
from qcsope.calibration.routines import exact_cells
from qcsope.calibration.session import LabSession
from qcsope.errors import QCSOPEError
from qcsope.hardware import RealizedDevice
from qcsope.hardware.overlays import CalibrationOverlay, InstanceOverlay, Overlay
from qcsope.integration.dataset import MeasurementDataset, ReplaySession, Scan, dataset_error
from qcsope.integration.drivers.memory import MemoryLab

__all__ = [
    "DISCREPANCY_THRESHOLD",
    "Estimate",
    "FitReport",
    "TwinBuilder",
    "attestation",
    "overlay_text",
    "write_twin",
]

#: ``model_discrepancy`` 的門檻 / threshold of ``model_discrepancy``
DISCREPANCY_THRESHOLD = 0.03
_SIGNIFICANCE = 1e-6
MISSING_ZH = "模型可能缺少物理效應"
MISSING_EN = "the model may be missing physics"


@dataclass(frozen=True, slots=True)
class Estimate:
    """一個擬合參數 / one fitted parameter.

    Attributes:
        value, sigma, unit: 值、1σ 與單位 / value, 1σ and unit.
        routine: 產生它的流程或量測方法 / the routine or measurement method.
        prior: 使用的先驗 (平均, 1σ)；最小平方法為 None / the prior used, None for least squares.
    """

    value: float
    sigma: float
    unit: str | None
    routine: str
    prior: tuple[float, float] | None = None


@dataclass(frozen=True)
class FitReport:
    """擬合報告 / the fit report.

    Attributes:
        parameters: ``元件.欄位`` → 估計值 / ``component.field`` → estimate.
        residuals: ``流程:對象`` → 該擬合的 χ²/ν / ``routine:target`` → χ²/ν of that fit.
        model_discrepancy: ``流程:對象`` → 效應大小 w / ``routine:target`` → effect size w.
        missing_physics: 超過門檻的掃描 / the scans above the threshold.
        twin_level: 分身等級；只有真實硬體的資料是 V3 / the twin level; only hardware data give V3.
        throughput: ``流程:對象`` → 探測器的整體效率比例（資料 / 模型）/ overall efficiency factors
            (data / model) per detector.
        warnings: 其他要注意的事 / further remarks.
    """

    parameters: Mapping[str, Estimate]
    residuals: Mapping[str, float]
    model_discrepancy: Mapping[str, float]
    twin_level: str
    missing_physics: tuple[str, ...] = ()
    threshold: float = DISCREPANCY_THRESHOLD
    throughput: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    dataset_sha256: str = ""
    source: str = "hardware"
    method: str = "least_squares"
    warnings: tuple[str, ...] = ()

    @property
    def model_is_adequate(self) -> bool:
        return not self.missing_physics

    def to_json(self) -> dict[str, Any]:
        return {
            "report_schema": "1.0",
            "twin_level": self.twin_level,
            "source": self.source,
            "dataset_sha256": self.dataset_sha256,
            "method": self.method,
            "parameters": {
                k: {"value": e.value, "sigma": e.sigma, "unit": e.unit, "routine": e.routine,
                    "prior": None if e.prior is None else list(e.prior)}
                for k, e in self.parameters.items()
            },
            "residuals": dict(self.residuals),
            "model_discrepancy": dict(self.model_discrepancy),
            "discrepancy_threshold": self.threshold,
            "missing_physics": list(self.missing_physics),
            "throughput": {k: dict(v) for k, v in self.throughput.items()},
            "warnings": list(self.warnings),
        }  # fmt: skip

    def text(self) -> str:
        """可讀的報告 / a readable report."""
        lines = [
            f"數位分身 / digital twin: {self.twin_level} ({self.source}, {self.method})",
            f"資料 / dataset: sha256 {self.dataset_sha256[:16]}…",
            "",
            "參數 / parameters",
        ]
        for k, e in sorted(self.parameters.items()):
            lines.append(
                f"  {k} = {e.value:.6g} ± {e.sigma:.2g} {e.unit or ''}".rstrip() + f"  [{e.routine}]"
            )
        lines += ["", f"模型差異 / model discrepancy (門檻 / threshold {self.threshold:g})"]
        for k, w in sorted(self.model_discrepancy.items()):
            chi = f"  χ²/ν = {self.residuals[k]:.2f}" if k in self.residuals else ""
            lines.append(f"  {'✗' if k in self.missing_physics else '✓'} {k}: {w:.4f}{chi}")
        if self.missing_physics:
            keys = ", ".join(self.missing_physics)
            lines += ["", f"⚠ {MISSING_ZH}：{keys}", f"⚠ {MISSING_EN}: {keys}"]
        lines += [f"⚠ {w}" for w in self.warnings]
        return "\n".join(lines) + "\n"


class TwinBuilder:
    """由資料集擬合分身 / fits a twin to a dataset.

    Args:
        threshold: ``model_discrepancy`` 的門檻 / the ``model_discrepancy`` threshold.
        check_points: 每個掃描用來檢查模型的取樣點數上限 / points per scan used to check the model.
    """

    def __init__(self, threshold: float = DISCREPANCY_THRESHOLD, check_points: int = 16) -> None:
        self.threshold = float(threshold)
        self.check_points = int(check_points)

    def fit(
        self,
        device: RealizedDevice,
        data: MeasurementDataset,
        routines: Sequence[str] | Literal["all"] = "all",
        method: Literal["least_squares", "bayesian"] = "least_squares",
    ) -> tuple[InstanceOverlay, CalibrationOverlay, FitReport]:
        """擬合 / fit.

        Args:
            device: 控制系統目前的模型（其設計不會被改變）/ the present model; its design is never changed.
            data: 量測資料 / the measurements.
            routines: 要分析的流程 / the routines to analyse.
            method: ``"least_squares"`` 只用資料；``"bayesian"`` 再與模型已知的值（高斯先驗）結合，結合時忽略
                參數間的相關 / ``"least_squares"`` uses the data only; ``"bayesian"`` also combines them with the
                values the model already knows (Gaussian priors), neglecting correlations between parameters.
        Raises:
            HardwareError: HW-E008，資料與裝置不符 / the data do not fit the device.
            FitError: CAL-E001，擬合失敗，或資料決定不了控制量所需的參數 / a fit failed, or the data do not
                determine a parameter the controls depend on.
        """
        if method not in ("least_squares", "bayesian"):
            raise ValueError(f"unknown method {method!r}")
        dev = device.device
        data.check_device(dev)
        warnings = []
        if data.design_hash not in (None, dev.design_hash()):
            warnings.append(
                "資料錄製時的設計與目前的設計檔不同 / the design file has changed since the data were recorded"
            )
        if data.preset not in (None, dev.preset or "none"):
            warnings.append(
                f"資料是以 preset '{data.preset}' 量測的，這裡的裝置用的是 '{dev.preset or 'none'}' / the data were "
                f"taken with preset '{data.preset}', the device here uses '{dev.preset or 'none'}'"
            )
        instance = self._instance(device, data)
        model = dev.realize(device.seed, instance=instance).known() if data.metrology else device.known()
        used: set[str] = set()
        offline = MemoryLab().drivers

        def session(routine: str, current: RealizedDevice) -> LabSession:
            return ReplaySession(data, offline, routine, current, used)

        cal = run_calibration(offline, model, routines, session_factory=session)
        warnings.extend(cal.warnings())
        params = self._combine(model, cal, method)
        calibration = self._calibration(model, cal, params, data)
        # 控制模型的 id 帶有 ":known"，這裡不比對實體 / the control model's id ends in ":known", so the
        # instance is not compared here
        twin = model.with_calibration(replace(calibration, applies_to_instance=None), _when(data))
        fits = {f"{r.routine}:{r.target}": r.chi2_red for r in cal.results}
        discrepancy, missing, throughput = self._check(twin, data)
        unused = [s.key for s in data.scans if s.key not in used]
        if unused:
            warnings.append(f"沒有流程用到的掃描 / scans no routine used: {', '.join(unused)}")
        report = FitReport(
            parameters={**{m.parameter: Estimate(m.value, m.uncertainty, m.unit, m.method or "metrology")
                           for m in data.metrology}, **params},
            residuals=fits,
            model_discrepancy=discrepancy,
            twin_level=twin.twin_level,
            missing_physics=missing,
            threshold=self.threshold,
            throughput=throughput,
            dataset_sha256=data.sha256,
            source=data.source,
            method=method,
            warnings=tuple(warnings),
        )  # fmt: skip
        return instance, calibration, report

    # -- overlays ----------------------------------------------------------------------------------
    def _instance(self, device: RealizedDevice, data: MeasurementDataset) -> Overlay:
        entries: dict[str, Any] = {}
        for m in data.metrology:
            e: dict[str, Any] = {"value": m.value, "uncertainty": m.uncertainty}
            if m.unit:
                e["unit"] = m.unit
            entries[m.parameter] = e
        return Overlay(
            layer="instance",
            entries=entries,
            design_hash=device.device.design_hash(),
            instance_id=data.instance_id,
            source="<twin:instance>",
            origin=data.source,
        )

    def _combine(self, model: RealizedDevice, cal: CalibrationSet, method: str) -> dict[str, Estimate]:
        routine_of = {p: r.routine for r in cal.results for p in r.entries}
        out = {}
        for path, p in cal.entries().items():
            prior = _prior(model, path) if method == "bayesian" else None
            value, sigma = p.value, p.sigma
            if prior is not None and sigma > 0:
                a, b = 1.0 / prior[1] ** 2, 1.0 / sigma**2
                value, sigma = (a * prior[0] + b * value) / (a + b), math.sqrt(1.0 / (a + b))
            out[path] = Estimate(value, sigma, p.unit, routine_of[path], prior)
        for r in cal.results:
            for ln in r.thermal:
                p = r.params["r_th"]
                out[f"thermal.{ln.heater}->{ln.target}.r_th"] = Estimate(p.value, p.sigma, p.unit, r.routine)
        return out

    def _calibration(
        self,
        model: RealizedDevice,
        cal: CalibrationSet,
        params: Mapping[str, Estimate],
        data: MeasurementDataset,
    ) -> Overlay:
        base = cal.to_overlay(model, "<twin:calibration>")
        entries = {}
        for path, raw in base.entries.items():
            assert isinstance(raw, Mapping)
            est = params[path]
            # 校正時間是量測的時間，不是擬合的時間 / the calibration time is when it was measured
            entries[path] = {
                **raw,
                "value": est.value,
                "uncertainty": est.sigma,
                "calibrated_at": data.recorded_at,
            }
        applies = data.instance_id if data.metrology else None
        return replace(base, entries=entries, applies_to_instance=applies, origin=data.source)

    # -- model check -------------------------------------------------------------------------------
    def _check(
        self, twin: RealizedDevice, data: MeasurementDataset
    ) -> tuple[dict[str, float], tuple[str, ...], dict[str, dict[str, float]]]:
        out: dict[str, float] = {}
        missing, throughput = [], {}
        for s in data.scans:
            w, p_value, scales = self._discrepancy(twin, s)
            out[s.key] = w
            throughput[s.key] = dict(zip(s.detectors, scales, strict=True))
            if w > self.threshold and p_value < _SIGNIFICANCE:
                missing.append(s.key)
        return out, tuple(missing), throughput

    def _discrepancy(self, twin: RealizedDevice, scan: Scan) -> tuple[float, float, list[float]]:
        idx = np.unique(np.linspace(0, len(scan.points) - 1, self.check_points).round().astype(int))
        points = [scan.points[i] for i in idx]
        session = LabSession(MemoryLab().drivers, twin, scan.window_s)
        n_det = len(scan.detectors)
        n_src = len(scan.sources)
        # 每組「存活的光源」各自的預測 / one prediction per set of surviving sources
        subsets = [[x for j, x in enumerate(scan.sources) if (m >> j) & 1] for m in range(1, 1 << n_src)]
        try:
            grids = [
                np.array([exact_cells(session, sub, scan.detectors, c.controls) for c in points])
                for sub in (subsets if n_src > 1 else [list(scan.sources)])
            ]
        except QCSOPEError as exc:
            raise dataset_error(
                scan.key,
                f"模型無法預測這個掃描：{exc}",
                f"the model cannot predict this scan: {exc}",
                "先解決引號中的錯誤，或從資料集移除這個掃描",
                "solve the quoted error first, or remove this scan from the dataset",
            ) from exc
        k = np.array(
            [
                [c.cell(tuple(bool((b >> j) & 1) for j in range(n_det))) for b in range(1 << n_det)]
                for c in points
            ],
            dtype=float,
        )
        n = k.sum(axis=1, keepdims=True)

        def expected(x: NDArray[np.float64]) -> NDArray[np.float64]:
            p = _unbalanced(grids, x[n_det:])
            return np.asarray(n * np.clip(_thin(p, x[:n_det]), 1e-12, 1.0))

        def resid(s: NDArray[np.float64]) -> NDArray[np.float64]:
            mu = expected(s)
            return np.asarray((k - mu) / np.sqrt(mu + 1.0)).ravel()

        x0 = np.ones(n_det + n_src - 1)
        sol = least_squares(resid, x0, bounds=(0.0, 5.0), x_scale=0.1)
        chi2, cells = pooled_pearson(k.ravel(), expected(sol.x).ravel(), len(points))
        dof = max(cells - len(points) - x0.size, 1)
        w = math.sqrt(max(chi2 - dof, 0.0) / float(n.sum()))
        return w, float(chi2_dist.sf(chi2, dof)), [float(x) for x in sol.x[:n_det]]


def _unbalanced(grids: Sequence[NDArray[np.float64]], r: NDArray[np.float64]) -> NDArray[np.float64]:
    """第 j ≥ 1 個光源的光子以機率 r 存活後的樣式機率（每個光源至多一個光子的展開）/ pattern probabilities when
    source j ≥ 1 passes its photon with probability r_j, expanded for at most one photon per source."""
    if r.size == 0:
        return grids[0]
    weights = [1.0]
    for x in (np.float64(1.0), *r):
        weights = [*(w * (1.0 - x) for w in weights), *(w * x for w in weights)]
    # 沒有任何光源存活的項權重為 0（第 0 個光源固定為 1）/ the empty set has weight 0: source 0 is fixed at 1
    return np.asarray(sum(w * g for w, g in zip(weights[1:], grids, strict=True)))


def _thin(p: NDArray[np.float64], s: NDArray[np.float64]) -> NDArray[np.float64]:
    """每個探測器的點擊以機率 s_d 保留後的樣式機率 / pattern probabilities when each click of detector d
    survives with probability s_d."""
    out = p
    for d, sd in enumerate(s):
        on = np.array([(b >> d) & 1 for b in range(p.shape[1])], dtype=bool)
        nxt = out.copy()
        nxt[:, on] = sd * out[:, on]
        nxt[:, ~on] = out[:, ~on] + (1.0 - sd) * out[:, on]
        out = nxt
    return out


def _prior(model: RealizedDevice, path: str) -> tuple[float, float] | None:
    try:
        r = model.resolve(path)
    except QCSOPEError:
        return None
    return (r.value_si, r.uncertainty_si) if r.uncertainty_si else None


def _when(data: MeasurementDataset) -> Any:
    import datetime as _dt

    return _dt.datetime.fromisoformat(data.recorded_at.replace("Z", "+00:00"))


def overlay_text(ov: Overlay, attestation: Mapping[str, Any] | None = None) -> str:
    """overlay 檔的內容 / the content of an overlay file."""
    applies: dict[str, Any] = {}
    if ov.design_hash:
        applies["design_hash"] = ov.design_hash
    if ov.applies_to_instance:
        applies["instance_id"] = ov.applies_to_instance
    doc: dict[str, Any] = {"layer": ov.layer, "applies_to": applies}
    if ov.instance_id:
        doc["instance_id"] = ov.instance_id
    doc["entries"] = {k: dict(v) if isinstance(v, Mapping) else v for k, v in ov.entries.items()}
    if ov.extra.get("thermal"):
        doc["thermal"] = ov.extra["thermal"]
    if attestation is not None:
        doc["attestation"] = dict(attestation)
    head = "# 由量測資料產生，請勿手動修改 / generated from measurement data; do not edit\n"
    return head + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def attestation(report: FitReport) -> dict[str, Any]:
    """overlay 的量測證明 / an overlay's attestation of measurement."""
    return {
        "origin": report.source,
        "dataset_sha256": report.dataset_sha256,
        "routines": sorted({e.routine for e in report.parameters.values()}),
    }


def write_twin(
    folder: str | Path,
    instance: Overlay,
    calibration: Overlay,
    report: FitReport,
) -> Path:
    """寫出資料包可用的分身資料夾 / write a twin folder a data pack can use.

    ``instance.yaml``（有元件量測時）、``calibration.yaml``、``report.json``、``report.txt``。
    ``instance.yaml`` (when there is metrology), ``calibration.yaml``, ``report.json`` and ``report.txt``.
    """
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    att = attestation(report)
    for name, ov in (("instance", instance), ("calibration", calibration)):
        path = root / f"{name}.yaml"
        if not ov.entries and not ov.extra:
            path.unlink(missing_ok=True)  # 不留下先前擬合的檔案 / leave no file of an earlier fit
            continue
        path.write_text(overlay_text(ov, att), encoding="utf-8")
    (root / "report.json").write_text(
        json.dumps(report.to_json(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (root / "report.txt").write_text(report.text(), encoding="utf-8")
    return root

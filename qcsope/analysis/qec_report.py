"""FBQC 閾值報告（spec AC-11.8、P8）：如實指出是否低於閾值，並對每個主要參數做一維掃描。

FBQC threshold report (spec AC-11.8, P8): states plainly whether the device is below threshold and
scans each main physical parameter group in one dimension to find the crossing.

掃描變數 x ∈ [0, 1] 是「該群組朝理想值改善的比例」：參數值 = 現值 + x·(理想值 − 現值)，理想值與
noise budget 的群組定義相同（:mod:`qcsope.analysis.noise_budget`）。交點 x* = p_L(d=5) 與 p_L(d=3)
曲線的交點；x = 1 仍高於閾值時回報「單獨改善此群組不足以達到閾值」。
The scan variable x ∈ [0, 1] is the fraction of the way each group moves towards its ideal value
(the same ideal values as the noise budget). The crossing x* is where p_L(d=5) meets p_L(d=3); if the
device is still above threshold at x = 1 the report says improving that group alone is not enough.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from qcsope.analysis.noise_budget import DEFAULT_GROUPS, applicable_groups, group_overrides
from qcsope.compiler.modules import ModuleInstruments
from qcsope.hardware import RealizedDevice
from qcsope.physics import component_params
from qcsope.qec import DeviceQECModel, device_qec_model, memory_experiment
from qcsope.qec.errors import ASSEMBLY_ASSUMED_IDEAL
from qcsope.qec.experiment import ERASURE_THRESHOLDS, crossing_threshold, threshold_verdict
from qcsope.results import Estimate

__all__ = ["GroupScan", "QECThresholdReport", "improved_model", "qec_threshold_report"]

Verdict = Literal["below", "above", "undecided"]


@dataclass(frozen=True, slots=True)
class GroupScan:
    """一個群組的一維掃描 / one group's 1D scan.

    Attributes:
        group: 群組名稱 / group name.
        fractions: 改善比例 x / improvement fractions.
        p_logical: 每個 x 的 {d: p_L} / p_L per distance at each x.
        p_erase / p_flip: 每個 x 的平均邊錯誤率 / mean edge rates at each x.
        crossing: 閾值交點 x*（None = 掃描範圍內未達到或無法判定）/ the crossing fraction (None = not reached or
            undecided).
        outcome: ``"below"`` = 掃描中有一點低於閾值；``"above"`` = 每一點都高於閾值；``"undecided"`` = 沒有一點確定低於，
            但也不是每一點都確定高於（shot 數不足）/ ``"below"``: a scanned point is below threshold;
            ``"above"``: every point is above; ``"undecided"``: none is certainly below, but not all are
            certainly above (too few shots).
    """

    group: str
    fractions: tuple[float, ...]
    p_logical: tuple[Mapping[int, Estimate], ...]
    p_erase: tuple[float, ...]
    p_flip: tuple[float, ...]
    crossing: Estimate | None
    outcome: Verdict

    @property
    def reachable(self) -> bool:
        """掃描中是否有任一點確定低於閾值 / whether a scanned point is certainly below threshold."""
        return self.outcome == "below"

    def to_json(self) -> dict[str, Any]:
        return {
            "group": self.group,
            "fractions": list(self.fractions),
            "p_logical": [{str(k): v.to_json() for k, v in pl.items()} for pl in self.p_logical],
            "p_erase": list(self.p_erase),
            "p_flip": list(self.p_flip),
            "crossing": None if self.crossing is None else self.crossing.to_json(),
            "outcome": self.outcome,
            "reachable": self.reachable,
        }


@dataclass(frozen=True, slots=True)
class QECThresholdReport:
    """閾值報告 / threshold report.

    Attributes:
        device: 裝置說明 / device description.
        resource: 資源態 / resource kind.
        verdict: ``below``、``above`` 或 ``inconclusive``.
        nominal: 名義參數下每個碼距的 p_L / p_L per distance at nominal parameters.
        p_unencoded: 同層數的未編碼錯誤率 / unencoded error over the same layers.
        physical: 名義參數的物理摘要 / nominal physical summary.
        scans: 每個群組的掃描 / per-group scans.
        correlated_vs_iid: 相關與 i.i.d. 模型的 p_L（§7.16 (c)）；無共享原因時為 None.
        notes: 文字結論（中英）/ written conclusions.
    """

    device: str
    resource: str
    verdict: str
    nominal: Mapping[int, Estimate]
    p_unencoded: float
    physical: Mapping[str, float]
    scans: tuple[GroupScan, ...]
    correlated_vs_iid: Mapping[str, Estimate] | None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def below_threshold(self) -> bool:
        return self.verdict == "below"

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "qcsope.qec_threshold_report/0.1",
            "device": self.device,
            "resource": self.resource,
            "verdict": self.verdict,
            "below_threshold": self.below_threshold,
            "nominal": {str(k): v.to_json() for k, v in self.nominal.items()},
            "p_unencoded": self.p_unencoded,
            "physical": dict(self.physical),
            "scans": [s.to_json() for s in self.scans],
            "correlated_vs_iid": None
            if self.correlated_vs_iid is None
            else {k: v.to_json() for k, v in self.correlated_vs_iid.items()},
            "notes": list(self.notes),
        }

    def to_markdown(self) -> str:
        ds = sorted(self.nominal)
        lines = [
            f"# FBQC 閾值報告 · FBQC threshold report — {self.device}",
            "",
            f"- 資源態 · resource: `{self.resource}`",
            f"- 結論 · verdict: **{self.verdict}**",
            "- 名義參數 p_L · nominal p_L: "
            + ", ".join(f"d={d}: {self.nominal[d].value:.4g} ± {self.nominal[d].std_error:.2g}" for d in ds)
            + f"; 未編碼 · unencoded: {self.p_unencoded:.4g}",
            f"- 平均邊 erasure · mean edge erasure: {self.physical.get('mean_p_erase', math.nan):.4g} "
            f"({self.resource} 閾值 · threshold ≈ {ERASURE_THRESHOLDS[self.resource]})",
            f"- 平均邊翻轉 · mean edge flip: {self.physical.get('mean_p_flip', math.nan):.4g}",
            "",
            "| 群組 group | x* (達到閾值所需改善比例 · fraction to threshold) | 掃描中低於閾值 · below in the scan |",
            "|---|---|---|",
        ]
        for s in self.scans:
            x = (
                "—"
                if s.crossing is None
                else f"{s.crossing.value:.3g} [{s.crossing.low:.3g}, {s.crossing.high:.3g}]"
            )
            lines.append(f"| {s.group} | {x} | {_ANSWER[s.outcome]} |")
        if self.correlated_vs_iid is not None:
            c, i = self.correlated_vs_iid["correlated"], self.correlated_vs_iid["iid"]
            lines += ["", f"- 相關 vs i.i.d. · correlated vs i.i.d.: {c.value:.4g} vs {i.value:.4g}"]
        lines += ["", *[f"- {n}" for n in self.notes]]
        return "\n".join(lines) + "\n"


_ANSWER: Mapping[Verdict, str] = {
    "below": "是 · yes",
    "above": "否 · no",
    "undecided": "無法判定，請增加 shots · undecided, use more shots",
}


def _fraction_overrides(rd: RealizedDevice, groups: Sequence[str], x: float) -> dict[str, dict[str, float]]:
    """把群組參數往理想值移動比例 x / move the groups' parameters a fraction x towards ideal."""
    out: dict[str, dict[str, float]] = {}
    for g in groups:
        for cid, pv in group_overrides(rd, g).items():
            params = component_params(rd, cid)
            for p, ideal in pv.items():
                if x >= 1.0:
                    out.setdefault(cid, {})[p] = float(ideal)
                elif p in params and x > 0.0:
                    cur = float(params[p].value_si)
                    out.setdefault(cid, {})[p] = cur + x * (float(ideal) - cur)
    return out


def _outcome(verdicts: Sequence[str]) -> Verdict:
    """整條掃描的結論 / the conclusion of a whole scan."""
    if "below" in verdicts:
        return "below"
    return "above" if all(v == "above" for v in verdicts) else "undecided"


def _scan_groups(rd: RealizedDevice, groups: Sequence[str] | None = None) -> list[str]:
    """可以用參數改善的群組 / the groups that parameters can improve."""
    names = groups if groups is not None else applicable_groups(rd, DEFAULT_GROUPS)
    return [g for g in names if g != "environment_drift"]


def improved_model(
    rd: RealizedDevice,
    base: DeviceQECModel,
    x: float,
    groups: Sequence[str] | None = None,
    known: RealizedDevice | None = None,
) -> DeviceQECModel:
    """誤差群組（預設全部）朝理想值改善比例 ``x`` 後的 QEC 物理輸入；解碼器時序沿用 ``base``。
    The QEC physics inputs with the error groups (default: all) moved a fraction ``x`` towards their ideal
    values; the decoder timing stays that of ``base``. ``known``: 控制系統的模型 / the control system's model.

    Raises:
        ValueError: ``x`` 不在 [0, 1] / ``x`` outside [0, 1].
    """
    if not 0.0 <= x <= 1.0:  # 含 NaN / NaN included
        raise ValueError(f"改善比例必須在 0 與 1 之間 / the fraction must be between 0 and 1, got {x!r}")
    if x == 0.0:
        return base
    ov = _fraction_overrides(rd, _scan_groups(rd, groups), x)
    ctrl = known if known is not None else rd.known()
    return replace_latency(device_qec_model(rd, mods=ModuleInstruments(rd, known=ctrl, overrides=ov)), base)


def _point(
    rd: RealizedDevice,
    model: DeviceQECModel,
    resource: str,
    distances: tuple[int, int],
    shots: int,
    seed: int,
) -> tuple[dict[int, Estimate], float, float, float]:
    out: dict[int, Estimate] = {}
    pe = pf = unenc = 0.0
    for d in distances:
        r = memory_experiment(rd, d, d, shots, resource=resource, model=model, seed=seed + d)  # type: ignore[arg-type]
        out[d] = r.p_logical
        pe, pf = r.physical_summary["mean_p_erase"], r.physical_summary["mean_p_flip"]
        if d == distances[0]:
            unenc = r.p_unencoded
    return out, pe, pf, unenc


def qec_threshold_report(
    rd: RealizedDevice,
    *,
    name: str = "",
    groups: Sequence[str] | None = None,
    fractions: Sequence[float] = (0.0, 0.25, 0.5, 0.75, 1.0),
    resource: str = "ring6_encoded22",
    distances: tuple[int, int] = (3, 5),
    shots: int = 1000,
    seed: int = 0,
    include_all_groups: bool = True,
    known: RealizedDevice | None = None,
) -> QECThresholdReport:
    """產生閾值報告（時空體積 d × d × d）/ build the threshold report (spacetime volume d × d × d).

    Args:
        known: 控制系統的模型（``backend.model``，含 ``calibrate()`` 的結果），預設 ``rd.known()`` / the control
            system's model (``backend.model``, ``calibrate()`` included), default ``rd.known()``.
    """
    gs = _scan_groups(rd, groups)
    base = device_qec_model(rd, mods=ModuleInstruments(rd, known=known if known is not None else rd.known()))
    nominal, pe0, pf0, unenc = _point(rd, base, resource, distances, shots, seed)
    verdict = threshold_verdict(nominal, pe0, distances, resource)
    scans: list[GroupScan] = []
    targets: list[tuple[str, list[str]]] = [(g, [g]) for g in gs]
    if include_all_groups and len(gs) > 1:
        targets.append(("all_groups", list(gs)))
    a, b = distances
    for label, members in targets:
        pls, pes, pfs = [], [], []
        for x in fractions:
            if x == 0.0:
                pls.append(nominal)
                pes.append(pe0)
                pfs.append(pf0)
                continue
            mdl = improved_model(rd, base, float(x), members, known)
            pl, pe, pf, _ = _point(rd, mdl, resource, distances, shots, seed)
            pls.append(pl)
            pes.append(pe)
            pfs.append(pf)
        xs = np.asarray(fractions, dtype=float)
        cross = crossing_threshold(
            xs, np.array([p[a].value for p in pls]), np.array([p[b].value for p in pls]), shots, shots
        )
        # 掃描中任一點低於閾值即可達（理想端點的 p_L 可能小到 shots 無法分辨兩個碼距）/ reachable if any
        # scanned point is below threshold (at the ideal end p_L can be too small to resolve)
        outcome = _outcome(
            [threshold_verdict(pl, pe, distances, resource) for pl, pe in zip(pls, pes, strict=True)]
        )
        if outcome != "below":
            cross = None
        scans.append(
            GroupScan(
                label,
                tuple(float(x) for x in fractions),
                tuple(pls),
                tuple(pes),
                tuple(pfs),
                cross,
                outcome,
            )
        )
    corr = None
    if base.drift_nodes is not None:
        d0 = distances[0]
        c = memory_experiment(rd, d0, d0, shots, resource=resource, model=base, seed=seed, correlated=True)  # type: ignore[arg-type]
        i = memory_experiment(rd, d0, d0, shots, resource=resource, model=base, seed=seed, correlated=False)  # type: ignore[arg-type]
        corr = {"correlated": c.p_logical, "iid": i.p_logical}
    graph = "RHG (cubic)" if resource == "rhg" else "6-ring (FCC)"
    notes = [
        _conclusion(verdict, pe0, ERASURE_THRESHOLDS[resource], scans),
        f"閾值以本模擬的 {graph} syndrome 圖與 union-find 解碼器判定；週期邊界，時空體積 d³ / "
        f"threshold judged with our {graph} syndrome graph and union-find; periodic boundaries, d³ volume.",
        ASSEMBLY_ASSUMED_IDEAL,
    ]
    return QECThresholdReport(
        device=name or str((rd.device.raw.get("device") or {}).get("name", "")),
        resource=resource,
        verdict=verdict,
        nominal=nominal,
        p_unencoded=unenc,
        physical={**dict(base.summary), "mean_p_erase": pe0, "mean_p_flip": pf0},
        scans=tuple(scans),
        correlated_vs_iid=corr,
        notes=tuple(notes),
    )


def replace_latency(model: DeviceQECModel, base: DeviceQECModel) -> DeviceQECModel:
    """掃描點沿用名義的解碼器模型 / scan points keep the nominal decoder model."""
    return model.with_latency(base.latency)


def _conclusion(verdict: str, pe: float, limit: float, scans: Sequence[GroupScan]) -> str:
    single = [s for s in scans if s.group != "all_groups"]
    together = [s.outcome for s in scans if s.group == "all_groups"]
    if verdict == "below":
        return "名義參數低於閾值：d = 5 的邏輯錯誤率低於 d = 3 / nominal parameters are below threshold."
    if verdict == "above":
        head = (
            f"名義參數高於閾值（平均邊 erasure {pe:.3g}，閾值 ≈ {limit}），QEC 無法改善 / nominal parameters are above "
            f"threshold (mean edge erasure {pe:.3g} vs ≈ {limit}); QEC cannot help."
        )
    else:
        head = (
            f"這個 shot 數無法判定名義參數高於或低於閾值，請增加 shots（平均邊 erasure {pe:.3g}，閾值 ≈ {limit}）/ this many "
            f"shots cannot decide whether the nominal parameters are above or below threshold; use more shots "
            f"(mean edge erasure {pe:.3g} vs ≈ {limit})."
        )
    reach = [s.group for s in single if s.outcome == "below"]
    open_ = [s.group for s in single if s.outcome == "undecided"]
    tail = ""
    if reach:
        tail += f" 單獨改善即可達到閾值的群組 / groups that reach threshold alone: {', '.join(reach)}."
    if open_:
        tail += f" shots 不足、無法判定的群組 / groups left undecided by the shots: {', '.join(open_)}."
    if single and not reach and not open_:
        tail += " 沒有任何單一群組的改善足以達到閾值 / no single group reaches threshold on its own."
    if "below" in together:
        tail += " 所有群組一起改善時可達到閾值 / improving all groups together reaches threshold."
    return head + tail

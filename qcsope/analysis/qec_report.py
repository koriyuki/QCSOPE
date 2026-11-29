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
from typing import Any

import numpy as np

from qcsope.analysis.noise_budget import DEFAULT_GROUPS, applicable_groups, group_overrides
from qcsope.compiler.modules import ModuleInstruments
from qcsope.hardware import RealizedDevice
from qcsope.physics import component_params
from qcsope.qec import DeviceQECModel, device_qec_model, memory_experiment
from qcsope.qec.experiment import crossing_threshold
from qcsope.results import Estimate

__all__ = ["GroupScan", "QECThresholdReport", "qec_threshold_report"]

RING6_ERASURE_THRESHOLD = 0.1198  # C14（Bartolucci 2023）/ verified literature value


@dataclass(frozen=True)
class GroupScan:
    """一個群組的一維掃描 / one group's 1D scan.

    Attributes:
        group: 群組名稱 / group name.
        fractions: 改善比例 x / improvement fractions.
        p_logical: 每個 x 的 {d: p_L} / p_L per distance at each x.
        p_erase / p_flip: 每個 x 的平均邊錯誤率 / mean edge rates at each x.
        crossing: 閾值交點 x*（None = 掃描範圍內未達到）/ the crossing fraction (None = not reached).
        reachable: x = 1 時是否低於閾值 / whether x = 1 is below threshold.
    """

    group: str
    fractions: tuple[float, ...]
    p_logical: tuple[Mapping[int, Estimate], ...]
    p_erase: tuple[float, ...]
    p_flip: tuple[float, ...]
    crossing: Estimate | None
    reachable: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "group": self.group,
            "fractions": list(self.fractions),
            "p_logical": [{str(k): v.to_json() for k, v in pl.items()} for pl in self.p_logical],
            "p_erase": list(self.p_erase),
            "p_flip": list(self.p_flip),
            "crossing": None if self.crossing is None else self.crossing.to_json(),
            "reachable": self.reachable,
        }


@dataclass(frozen=True)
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
            f"(6-ring 閾值 · threshold C14 ≈ {RING6_ERASURE_THRESHOLD})",
            f"- 平均邊翻轉 · mean edge flip: {self.physical.get('mean_p_flip', math.nan):.4g}",
            "",
            "| 群組 group | x* (達到閾值所需改善比例 · fraction to threshold) | x = 1 時低於閾值 · below at x = 1 |",
            "|---|---|---|",
        ]
        for s in self.scans:
            x = (
                "—"
                if s.crossing is None
                else f"{s.crossing.value:.3g} [{s.crossing.low:.3g}, {s.crossing.high:.3g}]"
            )
            lines.append(f"| {s.group} | {x} | {'yes' if s.reachable else 'no'} |")
        if self.correlated_vs_iid is not None:
            c, i = self.correlated_vs_iid["correlated"], self.correlated_vs_iid["iid"]
            lines += ["", f"- 相關 vs i.i.d. · correlated vs i.i.d.: {c.value:.4g} vs {i.value:.4g}"]
        lines += ["", *[f"- {n}" for n in self.notes]]
        return "\n".join(lines) + "\n"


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


def _verdict(pl: Mapping[int, Estimate], mean_p_erase: float, distances: tuple[int, int]) -> str:
    """2.5σ（兩個二項估計的合併標準誤，零計數以 1/n 下限）/ a 2.5σ two-sample decision."""
    a, b = distances
    se_a = max(pl[a].std_error, 1.0 / max(1, pl[a].n))
    se_b = max(pl[b].std_error, 1.0 / max(1, pl[b].n))
    se = math.hypot(se_a, se_b)
    if pl[b].value + 2.5 * se < pl[a].value:
        return "below"
    if pl[b].value > pl[a].value + 2.5 * se or mean_p_erase >= RING6_ERASURE_THRESHOLD or pl[a].value > 0.5:
        return "above"
    return "inconclusive"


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
) -> QECThresholdReport:
    """產生閾值報告（時空體積 d × d × d）/ build the threshold report (spacetime volume d × d × d)."""
    gs = [
        g
        for g in (groups if groups is not None else applicable_groups(rd, DEFAULT_GROUPS))
        if g != "environment_drift"
    ]
    base = device_qec_model(rd, mods=ModuleInstruments(rd, known=rd.known()))
    nominal, pe0, pf0, unenc = _point(rd, base, resource, distances, shots, seed)
    verdict = _verdict(nominal, pe0, distances)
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
            ov = _fraction_overrides(rd, members, float(x))
            mdl = replace_latency(device_qec_model(rd, overrides=ov), base)
            pl, pe, pf, _ = _point(rd, mdl, resource, distances, shots, seed)
            pls.append(pl)
            pes.append(pe)
            pfs.append(pf)
        xs = np.asarray(fractions, dtype=float)
        cross = crossing_threshold(
            xs, np.array([p[a].value for p in pls]), np.array([p[b].value for p in pls]), shots, shots
        )
        reachable = _verdict(pls[-1], pes[-1], distances) == "below"
        if not reachable:
            cross = None
        scans.append(
            GroupScan(
                label,
                tuple(float(x) for x in fractions),
                tuple(pls),
                tuple(pes),
                tuple(pfs),
                cross,
                reachable,
            )
        )
    corr = None
    if base.drift_nodes is not None:
        d0 = distances[0]
        c = memory_experiment(rd, d0, d0, shots, resource=resource, model=base, seed=seed, correlated=True)  # type: ignore[arg-type]
        i = memory_experiment(rd, d0, d0, shots, resource=resource, model=base, seed=seed, correlated=False)  # type: ignore[arg-type]
        corr = {"correlated": c.p_logical, "iid": i.p_logical}
    notes = [_conclusion(verdict, pe0, scans)]
    notes.append(
        "閾值以本模擬的 6-ring（FCC）syndrome 圖與 union-find 解碼器判定；週期邊界，時空體積 d³ / "
        "threshold judged with our 6-ring (FCC) syndrome graph and union-find; periodic boundaries, d³ volume."
    )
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


def _conclusion(verdict: str, pe: float, scans: Sequence[GroupScan]) -> str:
    reach = [s.group for s in scans if s.reachable and s.group != "all_groups"]
    together = any(s.reachable for s in scans if s.group == "all_groups")
    if verdict == "below":
        return "名義參數低於閾值：d = 5 的邏輯錯誤率低於 d = 3 / nominal parameters are below threshold."
    head = (
        f"名義參數高於閾值（平均邊 erasure {pe:.3g}，閾值 ≈ {RING6_ERASURE_THRESHOLD}），QEC 無法改善 / "
        f"nominal parameters are above threshold (mean edge erasure {pe:.3g} vs ≈ {RING6_ERASURE_THRESHOLD}); "
        "QEC cannot help."
        if verdict == "above"
        else "名義參數接近閾值，統計上無法判定 / nominal parameters are near threshold, statistically inconclusive."
    )
    if reach:
        tail = f" 單獨改善即可達到閾值的群組 / groups that reach threshold alone: {', '.join(reach)}."
    else:
        tail = " 沒有任何單一群組的改善足以達到閾值 / no single group reaches threshold on its own."
    if together:
        tail += " 所有群組一起改善時可達到閾值 / improving all groups together reaches threshold."
    return head + tail

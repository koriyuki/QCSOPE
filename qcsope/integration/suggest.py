"""零件替換建議（spec §12.6.2 ``suggest_parts``）：以 §17 的敏感度預測換零件後的效果。

Part-substitution suggestions (spec §12.6.2 ``suggest_parts``): predict the effect of a swap from the §17
sensitivities.

預測是一階近似 Δmetric ≈ Σ_p (∂metric/∂ln p)·ln(p_新/p_舊)，只用來排序；採用前應實際以新零件重跑模擬。
The prediction is first order, Δmetric ≈ Σ_p (∂metric/∂ln p)·ln(p_new/p_old), and only ranks candidates;
re-run the simulation with the new part before adopting it.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from qcsope.errors import HardwareError
from qcsope.hardware import Device
from qcsope.hardware.binding import bound_parts
from qcsope.integration.catalog import PartBinding, PartCatalog, PartDefinition

__all__ = ["OBJECTIVES", "PartSubstitution", "register_sensitivity", "suggest_parts"]

#: ``success_probability``：正確且被接受的機率；``fidelity``：接受的 shot 中正確的比例 /
#: ``success_probability``: correct and accepted; ``fidelity``: correct among accepted shots
OBJECTIVES = ("success_probability", "fidelity")

#: (裝置, 目標) → {``型別.參數``: ∂metric/∂ln(參數)}；由上層的 ``qcsope.analysis`` 登錄 /
#: (device, objective) → sensitivities; registered by ``qcsope.analysis``, which sits above this layer
Sensitivity = Callable[[Device, str], Mapping[str, float]]
_PROVIDER: dict[str, Sensitivity] = {}


def register_sensitivity(fn: Sensitivity) -> None:
    """登錄 §17 敏感度的計算函式 / register the §17 sensitivity function."""
    _PROVIDER["fn"] = fn


@dataclass(frozen=True)
class PartSubstitution:
    """一項替換建議 / one suggested substitution.

    Attributes:
        current: 目前零件；未綁定時為空字串 / the current part, empty when unbound.
        predicted_change: 目標指標的預測變化（一階近似）/ predicted change of the objective (first order).
        contributions: 每個參數的貢獻 / contribution of each parameter.
        origin: 候選零件的資料來源（``stand_in`` 不可採購）/ data origin of the candidate.
    """

    component_type: str
    components: tuple[str, ...]
    current: str
    candidate: str
    predicted_change: float
    contributions: Mapping[str, float]
    lifecycle: str
    origin: str


def suggest_parts(device: Device, catalog: PartCatalog, objective: str) -> list[PartSubstitution]:
    """對每個元件型別比較目錄中的其他零件，依預測效果排序（只列出會改善者；停產零件不列入）。
    Compare the catalog's other parts for every component type and rank them by predicted effect (only
    improvements; obsolete parts are left out).

    Raises:
        ValueError: 未知的 objective / unknown objective.
        HardwareError: HW-E004 敏感度分析未載入（請 ``import qcsope``）/ analysis layer not loaded.
    """
    if objective not in OBJECTIVES:
        raise ValueError(f"unknown objective {objective!r} / 未知的目標（{' | '.join(OBJECTIVES)}）")
    fn = _PROVIDER.get("fn")
    if fn is None:
        raise HardwareError(
            "HW-E004",
            "敏感度分析未載入",
            "the sensitivity analysis is not loaded",
            "先 import qcsope（只匯入 qcsope.integration 時不會載入分析層）",
            "import qcsope first; importing qcsope.integration alone does not load the analysis layer",
        )
    sens = fn(device, objective)
    parts = bound_parts(device.raw)
    rd = device.realize(0).known()
    groups: dict[tuple[str, str], list[str]] = {}
    for cid, comp in sorted(device.components.items()):
        groups.setdefault((comp.type, str(parts.get(cid, {}).get("part", ""))), []).append(cid)
    total = {t: sum(len(v) for (u, _), v in groups.items() if u == t) for t, _ in groups}
    out = []
    known = catalog.profiles.types()  # 其他平台的型別沒有零件 / types of other platforms have no parts
    for (ctype, current), ids in groups.items():
        if ctype not in known:
            continue
        for part in catalog.find(ctype):
            if part.ref == current or part.lifecycle == "obsolete":
                continue
            now = {n: p.value_si for n, p in rd.params(ids[0]).items()}
            # 敏感度是該型別全部元件一起變化的導數，按本組所佔比例計 / the sensitivity moves every
            # component of the type together; scale it by this group's share
            share = len(ids) / total[ctype]
            contrib = _contributions(part, catalog, now, sens, share)
            delta = math.fsum(contrib.values())
            if delta > 0.0:
                out.append(
                    PartSubstitution(
                        ctype, tuple(ids), current, part.ref, delta, contrib, part.lifecycle, part.origin
                    )
                )
    return sorted(out, key=lambda s: (-s.predicted_change, s.candidate))


def _contributions(
    part: PartDefinition,
    catalog: PartCatalog,
    now: Mapping[str, float],
    sens: Mapping[str, float],
    share: float,
) -> dict[str, float]:
    out = {}
    for name, rp in catalog.resolve_binding(PartBinding(part.ref)).items():
        s = sens.get(f"{part.component_type}.{name}")
        old = now.get(name, 0.0)
        if s is None or old <= 0.0 or rp.value_si <= 0.0:
            continue
        d = s * share * math.log(rp.value_si / old)
        if d != 0.0:
            out[name] = d
    return out

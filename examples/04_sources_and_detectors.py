"""04 — 光源與探測器的物理模型：量子點、SNSPD 的效率、暗計數與 POVM。

04 — Source and detector physics: a quantum dot and an SNSPD (efficiency, dark counts, POVM).

**[中]** 每個元件依精度層級（L0／L1／L2）推導動作；`derive_dynamics` 回傳 ``SourceEmission`` 或
``DetectorResponse``，並記錄包含的物理效應與有效範圍。
**[EN]** Each component derives its action for its fidelity level; ``derive_dynamics`` returns a
``SourceEmission`` or a ``DetectorResponse`` and records the effects included and its validity domain.
"""

from __future__ import annotations

from _common import DEVICES

from qcsope.hardware import load_device
from qcsope.physics import NOMINAL_ENVIRONMENT, build_component, component_params

rd = load_device(DEVICES / "photonic/p1_single_qubit.qhdl.yaml", preset="literature_2026").realize(seed=0)
for cid, comp in rd.device.components.items():
    if comp.type not in ("qd_single_photon_source", "snspd"):
        continue
    model = build_component(rd, cid)
    act = model.derive_dynamics(component_params(rd, cid), NOMINAL_ENVIRONMENT, 925e-9)
    print(f"{cid} ({comp.type}, {comp.fidelity}): {type(act).__name__}")
    print("  effects:", ", ".join(model.effects_included()) or "—")
    for field in ("efficiency", "dark_count_rate", "jitter_sigma_s", "g2", "indistinguishability"):
        if hasattr(act, field):
            print(f"  {field} = {getattr(act, field):.4g}")

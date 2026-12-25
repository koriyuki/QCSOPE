"""校正頁只把同一個物理量拿來和真值比較（bug.md UI-09）。

The calibration page compares like with like only (bug.md UI-09).
"""

from __future__ import annotations

from qcsope.backends.mocklab import MockLab, reveal
from qcsope.calibration import run_calibration
from qcsope.dashboard import calibration_report
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device


def test_bug_ui_09_only_the_same_quantities_are_compared_with_the_truth() -> None:
    dev = load_device(device_path("p1_calibration_bench"), preset="literature_2026")
    lab = MockLab(dev, seed=4)
    model = dev.realize(0).known()
    cal = run_calibration(lab.drivers, model, ["mzi_fringe", "thermal_crosstalk", "eo_vpi"], shots=5000)
    rows = {r["path"]: r for r in calibration_report(cal, model, reveal(lab).realized)["entries"]}
    assert set(rows) >= set(cal.entries())
    # 有效參數：以前 eo_e.offset 的 |z| 超過 1000 / effective parameters: |z| of eo_e.offset used to exceed 1000
    effective = {p for p, r in rows.items() if r["effective"]}
    dets = {f"det_{m}{i}.system_efficiency" for m in "ab" for i in (0, 1)}
    assert effective == {"eo_e.offset", *dets}
    assert all(rows[p]["truth"] is None and "z_after" not in rows[p] for p in effective)
    # 其餘可比較的都在 5σ 內 / everything that is compared agrees within 5 sigma
    compared = {p: r["z_after"] for p, r in rows.items() if r["truth"] is not None}
    assert {"mzi_a.internal_phase.offset", "eo_e.v_pi"} <= set(compared)
    assert max(abs(z) for z in compared.values()) < 5.0
    # 熱串擾也列出，並有單位 / the thermal cross-talk is listed as well, with its unit
    links = {p: r for p, r in rows.items() if r["routine"] == "thermal_crosstalk"}
    assert set(links) == {
        "thermal.mzi_a.internal_phase->mzi_b.internal_phase.r_th",
        "thermal.mzi_b.internal_phase->mzi_a.internal_phase.r_th",
    }
    assert all(r["unit"] == "K/W" and r["before"] > 0 and r["truth"] > 0 for r in links.values())

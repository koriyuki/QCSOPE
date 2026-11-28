"""AC-01.4（realize(seed) 可重現、抽樣統計正確）與 AC-01.8（同一 design、兩份 instance overlay）。

AC-01.4 (realize(seed) reproducible, sampled statistics correct) and AC-01.8 (one design, two
instance overlays).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from qhdl_helpers import NOW, minimal_doc

from qcsope.hardware import device_from_mapping, load_device, load_overlay

REPO = Path(__file__).resolve().parents[2]
P1_SMALL = REPO / "devices" / "photonic" / "p1_small.qhdl.yaml"
GAP_NM = 300.0
SIGMA_NM = 5.0


def _dc_doc(n: int = 1, correlation: dict[str, Any] | None = None) -> dict[str, Any]:
    doc = minimal_doc()
    for i in range(n):
        dev: dict[str, Any] = {"distribution": "normal", "sigma": SIGMA_NM, "unit": "nm"}
        if correlation is not None:
            dev["correlation"] = correlation
        doc["components"].append(
            {
                "id": f"dc{i}",
                "type": "directional_coupler",
                "fidelity": "L2",
                "design": {"gap": {"nominal": GAP_NM, "unit": "nm"}, "length": {"value": 40, "unit": "um"}},
                "fabrication": {"gap_deviation": dev},
                "ports": {
                    "in0": {"kind": "optical_in"},
                    "in1": {"kind": "optical_in"},
                    "out0": {"kind": "optical_out"},
                    "out1": {"kind": "optical_out"},
                },
            }
        )
        doc["connections"] = []  # W001 is fine here / 這裡允許 W001
    return doc


def test_ac_01_4_same_seed_same_instance() -> None:
    dev = device_from_mapping(_dc_doc(), now=NOW)
    a, b = dev.realize(42), dev.realize(42)
    assert a.resolve("dc0.gap") == b.resolve("dc0.gap")
    assert a.hash() == b.hash()
    assert dev.realize(43).hash() != a.hash()


def test_ac_01_4_reproducible_across_loads() -> None:
    v1 = device_from_mapping(_dc_doc(), now=NOW).realize(7).resolve("dc0.gap").value_si
    v2 = device_from_mapping(_dc_doc(), now=NOW).realize(7).resolve("dc0.gap").value_si
    assert v1 == v2


def test_ac_01_4_sampled_gap_sigma_within_5_percent() -> None:
    dev = device_from_mapping(_dc_doc(), now=NOW)
    gaps = np.array([dev.realize(s).resolve("dc0.gap").value_si for s in range(1000)])
    sigma = SIGMA_NM * 1e-9
    assert abs(gaps.std(ddof=1) - sigma) / sigma < 0.05
    # 平均值的 5σ 檢定 / 5-sigma check on the mean
    assert abs(gaps.mean() - GAP_NM * 1e-9) < 5 * sigma / math.sqrt(1000)
    r = dev.realize(0).resolve("dc0.gap")
    assert r.source_layer == "fabrication_sampled"
    assert "seed 0" in r.source_ref


def test_ac_01_4_component_order_does_not_change_samples() -> None:
    doc = _dc_doc(3)
    ref = device_from_mapping(doc, now=NOW).realize(5)
    doc["components"].reverse()
    rev = device_from_mapping(doc, now=NOW).realize(5)
    for i in range(3):
        assert ref.resolve(f"dc{i}.gap").value_si == rev.resolve(f"dc{i}.gap").value_si


def test_ac_01_4_correlation_group() -> None:
    """同晶圓的共同 gap 偏移：相關係數 ≈ ρ，邊際 σ 不變（spec §6.3 規則 1）。
    Common wafer gap offset: correlation ≈ ρ, marginal σ unchanged (spec §6.3 rule 1)."""
    rho = 0.6
    dev = device_from_mapping(_dc_doc(2, {"group": "wafer", "rho": rho}), now=NOW)
    samples = np.array(
        [[dev.realize(s).resolve(f"dc{i}.gap").value_si for i in range(2)] for s in range(1500)]
    )
    r = np.corrcoef(samples[:, 0], samples[:, 1])[0, 1]
    assert abs(r - rho) < 0.06
    sigma = SIGMA_NM * 1e-9
    assert abs(samples[:, 0].std(ddof=1) - sigma) / sigma < 0.06


@pytest.mark.parametrize(
    ("dist", "check"),
    [
        ({"distribution": "uniform", "min": -2, "max": 2, "unit": "um"}, "uniform"),
        ({"distribution": "truncated_normal", "sigma": 5, "min": -3, "max": 3, "unit": "um"}, "trunc"),
        ({"distribution": "table", "values": [-1, 1], "probs": [0.25, 0.75], "unit": "um"}, "table"),
    ],
)
def test_ac_01_4_other_distributions(dist: dict[str, Any], check: str) -> None:
    doc = minimal_doc()
    doc["components"][0]["fabrication"] = {"length_deviation": dist}
    dev = device_from_mapping(doc, now=NOW)
    dev_um = np.array([(dev.realize(s).resolve("wg0.length").value_si - 0.01) * 1e6 for s in range(600)])
    if check == "uniform":
        assert dev_um.min() >= -2 - 1e-9
        assert dev_um.max() <= 2 + 1e-9
        assert abs(dev_um.std() - 4 / math.sqrt(12)) < 0.12
    elif check == "trunc":
        assert dev_um.min() >= -3 - 1e-9
        assert dev_um.max() <= 3 + 1e-9
    else:
        assert set(np.round(dev_um, 6)) <= {-1.0, 1.0}
        assert abs((dev_um > 0).mean() - 0.75) < 0.06


def test_ac_01_4_lognormal_absolute_loss() -> None:
    doc = minimal_doc()
    doc["components"][0]["fabrication"] = {
        "loss": {"distribution": "lognormal", "median": 0.5, "sigma_log": 0.2, "unit": "dB/cm"}
    }
    dev = device_from_mapping(doc, now=NOW)
    vals = np.array([dev.realize(s).resolve("wg0.loss").value_si for s in range(800)])
    median_si = 0.5 * math.log(10) / 10 * 100
    assert abs(np.median(vals) / median_si - 1) < 0.03
    assert abs(np.log(vals).std() - 0.2) < 0.02
    assert (vals > 0).all()


def test_ac_01_4_negative_seed_rejected() -> None:
    with pytest.raises(ValueError, match="seed"):
        device_from_mapping(minimal_doc(), now=NOW).realize(-1)


def test_ac_01_8_two_instances_same_design() -> None:
    dev = load_device(P1_SMALL, now=NOW)
    i42 = load_overlay(REPO / "devices/photonic/inst/chip_0042.instance.yaml")
    i43 = load_overlay(REPO / "devices/photonic/inst/chip_0043.instance.yaml")
    a, b = dev.realize(0, instance=i42), dev.realize(0, instance=i43)
    assert (a.instance_id, b.instance_id) == ("chip_0042", "chip_0043")
    assert a.hash() != b.hash()
    assert a.manifest_fields()["design_hash"] == b.manifest_fields()["design_hash"] == dev.design_hash()
    ra, rb = a.resolve("wg_003.length"), b.resolve("wg_003.length")
    assert ra.source_layer == rb.source_layer == "instance_measured"
    assert ra.value_si == pytest.approx(10.006e-3)
    assert rb.value_si == pytest.approx(9.991e-3)
    assert ra.uncertainty_si == pytest.approx(1e-6)


def test_ac_01_8_measured_values_are_not_resampled() -> None:
    dev = load_device(P1_SMALL, now=NOW)
    i42 = load_overlay(REPO / "devices/photonic/inst/chip_0042.instance.yaml")
    assert dev.realize(1, i42).resolve("wg_003.length") == dev.realize(2, i42).resolve("wg_003.length")
    # 未量測的參數仍依 seed 抽樣 / unmeasured parameters are still sampled per seed
    assert dev.realize(1, i42).resolve("wg_004.length") != dev.realize(2, i42).resolve("wg_004.length")

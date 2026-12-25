"""R2 B-04：波長超出晶體 Sellmeier 擬合範圍要有 QHDL-W004（spec §7.17 規則 1–2）/ wavelengths outside the crystal's
Sellmeier fit give QHDL-W004 in the diagnostics and the manifest."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from phys_helpers import params

from qcsope.hardware import load_device
from qcsope.hardware.yamlio import safe_load
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import validity_manifest_fields
from qcsope.physics.sources.spdc import SPDCSource

DEVICE = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_postselected_cz_spdc.qhdl.yaml"


def _waves(crystal: str, pm: str, pump_nm: float, level: str = "L2", **extra: Any) -> list[str]:
    src = SPDCSource("s", level, {"crystal": crystal, "phase_matching": pm})
    p = params(pump_wavelength=pump_nm * 1e-9, crystal_length=1e-3, pump_power=1e-3, **extra)
    ds = src.validity_warnings(p, EnvironmentSample(), 2e-9 * pump_nm)
    assert all(d.code == "QHDL-W004" and d.message_zh and d.message_en for d in ds)
    return [d.message_en.split("the ")[1].split(" wavelength")[0] for d in ds]


@pytest.mark.parametrize(
    ("crystal", "pm", "pump_nm", "outside"),
    [
        ("bbo", "type_ii", 775.0, ["signal", "idler"]),  # 擬合到 1.06 µm / the fit ends at 1.06 µm
        ("bbo", "type_ii", 405.0, []),
        ("ppktp", "type_ii", 375.0, ["pump"]),  # 擬合自 0.43 µm / the fit starts at 0.43 µm
        ("ppktp", "type_ii", 775.0, []),
        ("ppln", "type_0", 390.0, ["pump"]),  # 0.40 µm
    ],
)
def test_r2_b_04_each_wave_is_checked(crystal: str, pm: str, pump_nm: float, outside: list[str]) -> None:
    assert _waves(crystal, pm, pump_nm) == outside


def test_r2_b_04_only_where_the_dispersion_is_used() -> None:
    """L1 沒有溫度時不用色散，不警告 / L1 without a temperature does not use the dispersion."""
    assert _waves("bbo", "type_ii", 775.0, "L0") == []
    assert _waves("bbo", "type_ii", 775.0, "L1") == []
    assert _waves("bbo", "type_ii", 775.0, "L1", temperature=300.0) == ["signal", "idler"]


def test_r2_b_04_manifest_records_it(tmp_path: Path) -> None:
    doc = safe_load(DEVICE.read_text(encoding="utf-8"))
    sources = [c for c in doc["components"] if c["type"] == "spdc_source"]
    for c in sources:
        c["fidelity"] = "L2"
        c["design"].update(crystal="bbo", pump_wavelength={"value": 775, "unit": "nm"})
    path = tmp_path / "dev.qhdl.yaml"
    path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    shipped = validity_manifest_fields(load_device(DEVICE).realize(seed=0), 925e-9)
    changed = validity_manifest_fields(load_device(path).realize(seed=0), 1550e-9)
    assert shipped["model_validity_warnings"] == []
    assert changed["model_validity_warnings"] == ["QHDL-W004"] * 2 * len(sources)

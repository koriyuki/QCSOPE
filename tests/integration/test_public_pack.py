"""內建的公開真實資料包 ``public``（spec §12.6.7）/ the built-in pack of public real data (spec §12.6.7)."""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration import DataPack, active_pack
from qcsope.integration.datapack import open_pack
from qcsope.integration.drivers import open_lab
from qcsope.integration.readiness import check_pack, readiness
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.models import build_component
from qcsope.physics.sources.qd import QuantumDotSource

DEVICES = (
    "b1_polarization",
    "p1_lab_bench",
    "p1_postselected_cz",
    "p1_postselected_cz_spdc",
    "p1_single_qubit",
    "p1_small",
    "p2_fbqc_small",
)
#: 沒有公開廠商資料的型別 / types without public vendor data
NO_PUBLIC_DATA = {
    "directional_coupler", "mzi", "thermo_optic_phase_shifter", "free_space_path", "photonic_subcircuit",
}  # fmt: skip


@pytest.fixture
def public(monkeypatch: pytest.MonkeyPatch) -> DataPack:
    assert active_pack().name == "standin"  # 預設不變 / the default is unchanged
    monkeypatch.setenv("QCSOPE_DATAPACK", "public")
    return active_pack()


def test_every_real_part_names_its_source_and_its_derived_values() -> None:
    pack, warnings = check_pack(open_pack("public").root)
    parts = [p for p in pack.catalog.parts.values() if p.origin == "real"]
    assert parts
    for p in parts:
        assert p.provenance.url.startswith("https://"), p.ref
        assert p.provenance.date, p.ref
        assert not p.unknown_specs, p.ref
        for name in p.derived:
            assert any(w.startswith(f"{p.ref}: {name}: ") and "derived" in w for w in warnings)
    stated = {p.ref: set(p.specs) - set(p.derived) for p in parts}
    assert all(stated.values())  # 沒有一個零件全靠推算 / no part rests on derived values alone


def test_readiness_counts_only_types_with_public_data() -> None:
    items = {i.key: i.status for i in readiness(open_pack("public"))}
    standin = {k.removeprefix("part:") for k, s in items.items() if k.startswith("part:") and s != "real"}
    assert standin == NO_PUBLIC_DATA
    assert items["pdk"] == "stand_in"
    assert {items[k] for k in ("twin", "safety", "drivers")} == {"missing"}


@pytest.mark.parametrize("name", DEVICES)
def test_every_device_works_with_the_public_parts(public: DataPack, name: str) -> None:
    rd = load_device(device_path(name)).realize(0)
    parts: Mapping[str, Mapping[str, object]] = rd.device.raw["data_pack"]["parts"]
    assert any(p["origin"] == "real" for p in parts.values())
    for cid in rd.device.components:
        c = build_component(rd, cid)
        c.derive_dynamics(c.parameters(), EnvironmentSample(), 925e-9)


@pytest.mark.parametrize("name", ["p1_lab_bench", "p1_small"])
def test_the_source_model_reproduces_the_catalogue_figures(public: DataPack, name: str) -> None:
    """推算的內部參數須還原型錄的亮度、HOM 與 g2 / the derived internals give back the published brightness,
    HOM and g2, whatever the QHDL file says about phonons, spectral diffusion or blinking."""
    dev = load_device(device_path(name))
    cid = next(c for c, d in dev.components.items() if d.type == "qd_single_photon_source")
    src = build_component(dev.realize(0).known(), cid)
    assert isinstance(src, QuantumDotSource)
    got = src.properties(src.parameters())
    part = public.catalog.get("Quandela:Prometheus")
    assert got.efficiency == pytest.approx(part.value_si("fibered_brightness"), rel=1e-3)
    assert got.indistinguishability == pytest.approx(part.value_si("hom_visibility"), rel=1e-3)
    assert got.g2 == pytest.approx(part.value_si("g2"), rel=1e-6)


def test_it_never_falls_back_to_simulated_instruments(public: DataPack) -> None:
    with pytest.raises(HardwareError) as ei:
        open_lab(load_device(device_path("p1_single_qubit")))
    assert ei.value.code == "HW-E010"

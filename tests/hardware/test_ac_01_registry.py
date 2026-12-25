"""AC-01.6：註冊表每個 type 都有非空的中英原理、文獻與限制。

AC-01.6: every registry type has non-empty bilingual principles, references and limitations.
"""

from __future__ import annotations

import dataclasses

import pytest

from qcsope.hardware import REGISTRY, get_spec
from qcsope.hardware.registry import LAYERS, register_spec
from qcsope.hardware.registry.references import BIBLIOGRAPHY

SPEC_5_2_TYPES = {
    "pulsed_laser", "qd_single_photon_source", "spdc_source", "active_demux", "waveguide",
    "directional_coupler", "thermo_optic_phase_shifter", "mzi", "eo_phase_modulator", "eo_switch",
    "fiber_delay_line", "half_wave_plate", "quarter_wave_plate", "polarizing_beam_splitter", "snspd",
    "spad", "time_tagger", "fpga_controller", "realtime_decoder", "cryostat_stage", "rotation_stage",
    "free_space_path", "fiber_coupler",
}  # fmt: skip


def test_ac_01_6_registry_covers_photonic_types() -> None:
    assert set(REGISTRY) >= SPEC_5_2_TYPES


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_ac_01_6_docs_non_empty(name: str) -> None:
    spec = REGISTRY[name]
    assert spec.principle_zh.strip()
    assert spec.principle_en.strip()
    assert spec.references
    assert all(r.strip() for r in spec.references)
    assert spec.limitations
    assert all(lim.strip() for lim in spec.limitations)
    assert spec.fidelity_levels
    assert set(spec.fidelity_levels) <= {"L0", "L1", "L2", "L3"}
    assert all(r in BIBLIOGRAPHY for r in spec.references), (
        "每個文獻 key 都要在書目中 / keys must be in bibliography"
    )


#: 只有理論、公式或演算法的書目 / bibliography entries that hold only theory, a formula or an algorithm
_NOT_EXPERIMENTAL = {
    "Bartolucci2023", "BornWolf1999", "Browne2005", "Ciddor1996", "Delfosse2021", "Fowler2012",
    "Kiraz2004", "SnyderLove1983", "Yariv1973",
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(SPEC_5_2_TYPES))
def test_r2_a_19_every_type_cites_an_experiment(name: str) -> None:
    """A-19：spec §3 P2 (b)：每個型別至少一篇已發表的實驗或製程文獻，只有教科書或理論不夠。
    A-19: spec §3 P2 (b): every type cites at least one published experiment or fabrication paper; a
    textbook or a theory paper alone is not enough."""
    assert set(BIBLIOGRAPHY) >= _NOT_EXPERIMENTAL
    assert set(REGISTRY[name].references) - _NOT_EXPERIMENTAL


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_ac_01_6_layer_fields_well_formed(name: str) -> None:
    spec = REGISTRY[name]
    for layer in LAYERS:
        for fname, f in spec.layer_fields(layer).items():
            assert fname
            assert f.kind
            if f.kind == "enum":
                assert f.choices
            if f.typical is not None and f.physical is not None:
                assert f.physical[0] <= f.typical[0] <= f.typical[1] <= f.physical[1], fname


def test_ac_01_6_bibliography_entries() -> None:
    for key, ref in BIBLIOGRAPHY.items():
        assert ref.citation.strip(), key


def test_ac_01_6_register_spec_rejects_empty_docs() -> None:
    bad = dataclasses.replace(REGISTRY["waveguide"], type_name="bad_wg", principle_zh="")
    with pytest.raises(ValueError, match="principle"):
        register_spec(bad)
    assert get_spec("bad_wg") is None
    assert get_spec("waveguide") is REGISTRY["waveguide"]

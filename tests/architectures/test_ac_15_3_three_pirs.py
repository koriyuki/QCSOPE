"""AC-15.3：同一 Bell 電路在三種架構產生三種不同 PIR，各自通過自己的 schema；L0 結果皆為理想 Bell 態。

AC-15.3: one Bell circuit gives three different PIRs, each valid against its own schema; every L0
result is the ideal Bell state.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from fbqc_helpers import bell

from qcsope.analysis.comparison import postselected_exact
from qcsope.backends import VirtualBackend
from qcsope.compiler import PostselectedProgram
from qcsope.compiler.dialects import ArchitectureProgram, pir_dialect
from qcsope.compiler.pir import pir_schema

pytest.importorskip("qcsope_superconducting")
pytest.importorskip("qcsope_trapped_ion")

ROOT = Path(__file__).resolve().parents[2]
DEVICES = {
    "photonic": ROOT / "devices/photonic/p1_postselected_cz.qhdl.yaml",
    "superconducting": ROOT / "devices/superconducting/sc_minimal.qhdl.yaml",
    "trapped_ion": ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml",
}


@cache
def _backend(arch: str) -> VirtualBackend:
    tier: Any = "T0"
    return VirtualBackend(DEVICES[arch], preset="ideal", tier=tier, fabrication="known")


@cache
def _program(arch: str) -> Any:
    return _backend(arch).compile(bell())


def _doc(arch: str) -> dict[str, Any]:
    prog = _program(arch)
    if isinstance(prog, ArchitectureProgram):
        return dict(prog.physical_ir.doc)
    return dict(prog.physical_ir.to_json())


def _bell(arch: str, seed: int | None = None) -> dict[str, float]:
    vb = _backend(arch) if seed is None else VirtualBackend(DEVICES[arch], preset="ideal", seed=seed)
    prog = _program(arch) if seed is None else vb.compile(bell())
    if isinstance(prog, PostselectedProgram):
        return dict(postselected_exact(vb, prog).distribution)
    return dict(vb.exact(prog))


@pytest.mark.parametrize("arch", sorted(DEVICES))
def test_ac_15_3_pir_validates_against_its_own_schema(arch: str) -> None:
    assert _backend(arch).architecture == arch
    doc = _doc(arch)
    if arch == "photonic":
        jsonschema.validate(doc, pir_schema())
    else:
        dialect = pir_dialect(arch)
        assert dialect.architecture == arch
        dialect.validate(doc)
        assert doc["dialect"] == arch


def test_ac_15_3_three_different_pirs() -> None:
    docs = {a: _doc(a) for a in DEVICES}
    schemas = {d["schema"] for d in docs.values()}
    assert len(schemas) == 3
    ops = {a: {i["op"] for i in d["instructions"]} for a, d in docs.items()}
    assert ops["superconducting"] >= {"drag_pulse", "flux_pulse", "coupler_pulse", "measure"}
    assert ops["trapped_ion"] >= {"raman_pulse", "ms_gate", "detect"}
    assert not ops["photonic"] & (ops["superconducting"] | ops["trapped_ion"])
    # 每份 PIR 都不能通過其他架構的 schema / no PIR validates against another architecture's schema
    for a, d in docs.items():
        for b in DEVICES:
            if a == b:
                continue
            schema = pir_schema() if b == "photonic" else dict(pir_dialect(b).schema)
            with pytest.raises(jsonschema.ValidationError):
                jsonschema.validate(d, schema)


@pytest.mark.parametrize("arch", sorted(DEVICES))
@pytest.mark.parametrize("seed", [None, 0, 5])
def test_ac_15_3_l0_bell_is_ideal(arch: str, seed: int | None) -> None:
    """seed 為 None：數位分身；否則為預設引數（抽樣製程）：L0 不受製程偏差影響（R2-I-01；修正前 transmon 裝置的
    P(11) 為 0.249 與 0.035）/ seed None: the digital twin; else the default arguments (sampled fabrication),
    which must not act at L0 (R2-I-01: the transmon device gave P(11) = 0.249 and 0.035)."""
    p = _bell(arch, seed)
    assert math.isclose(p.get("00", 0.0), 0.5, abs_tol=1e-4)
    assert math.isclose(p.get("11", 0.0), 0.5, abs_tol=1e-4)
    assert p.get("01", 0.0) + p.get("10", 0.0) < 1e-4

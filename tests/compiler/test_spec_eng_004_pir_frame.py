"""SPEC-ENG-004（spec §11、§13.2）：PIR 的 ``decoding.logical_bits[*].frame`` 保留並位元一致往返；
MBQC 編譯器寫出輸出位元的 Pauli frame；點擊解碼不會靜默丟棄 frame。

SPEC-ENG-004 (spec §11, §13.2): ``decoding.logical_bits[*].frame`` survives a bit-identical PIR round
trip; the MBQC compiler writes the Pauli frame of each output bit; click decoding never silently
drops a frame.
"""

from __future__ import annotations

import json
from functools import cache

import jsonschema
import pytest
from cp3_helpers import backend, h_circuit
from fbqc_helpers import p2_backend

from qcsope.compiler import CompileOptions, PhysicalIR
from qcsope.compiler.mbqc import MBQCProgram
from qcsope.compiler.pir import LogicalBit, pir_schema
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


@cache
def _mbqc() -> MBQCProgram:
    prog = p2_backend("ideal", seed=3).compile(_circuit(), CompileOptions(multiplexing=64))
    assert isinstance(prog, MBQCProgram)
    return prog


def test_spec_eng_004_mbqc_pir_carries_the_output_frames() -> None:
    prog = _mbqc()
    pir = prog.physical_ir
    by_clbit = {ms.clbit: ms for ms in prog.network.measurements if ms.role == "output"}
    assert {b.clbit for b in pir.logical_bits} == {0, 1}
    for b in pir.logical_bits:
        assert b.frame is not None
        assert b.frame_x == tuple(by_clbit[b.clbit].x_signals)
        assert b.frame_z == tuple(by_clbit[b.clbit].z_signals)
    # 至少一個輸出位元的讀出確實被 frame 翻轉：Z 讀出看 X frame，X 讀出（MX）看 Z frame /
    # at least one readout is really flipped by its frame: Z readouts by X, X readouts (MX) by Z
    flips = [b.frame_x if by_clbit[b.clbit].basis == "Z" else b.frame_z for b in pir.logical_bits]
    assert any(flips)
    assert {ms.basis for ms in by_clbit.values()} == {"Z", "X"}  # Bell：q1 的 H 併入 MX / H folds into MX
    jsonschema.validate(pir.to_json(), pir_schema())


def test_spec_eng_004_frame_round_trips_bit_identically() -> None:
    pir = _mbqc().physical_ir
    text = pir.dumps()
    again = PhysicalIR.loads(text)
    assert again.dumps() == text
    assert again.logical_bits == pir.logical_bits
    doc = json.loads(text)
    assert all("frame" in b for b in doc["decoding"]["logical_bits"])


def test_spec_eng_004_frame_keys_are_kept_as_written() -> None:
    """只有 ``x`` 的 frame 與沒有 frame 的位元都原樣往返 / x-only frames and frame-less bits round-trip."""
    for raw in (
        {"clbit": 0, "kind": "dual_rail", "rails": ["a", "b"], "frame": {"x": ["m3"]}},
        {"clbit": 0, "kind": "dual_rail", "rails": ["a", "b"], "frame": {"z": ["m1"], "x": []}},
        {"clbit": 0, "kind": "dual_rail", "rails": ["a", "b"]},
    ):
        lb = LogicalBit.from_json(raw)
        assert json.dumps(lb.to_json()) == json.dumps(raw)


def test_spec_eng_004_t0_pir_has_no_frame_and_decodes_from_rails() -> None:
    prog = backend("p1", seed=1).compile(h_circuit())
    pir = prog.physical_ir
    assert all(b.frame is None for b in pir.logical_bits)
    assert pir.rail_bits() == [(b.clbit, b.rails) for b in pir.logical_bits]


def test_spec_eng_004_click_decoding_refuses_an_x_frame() -> None:
    with pytest.raises(BackendError) as e:
        _mbqc().physical_ir.rail_bits()
    assert e.value.code == "BACK-E003"

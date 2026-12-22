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


def test_spec_eng_004_plain_rail_bits_still_refuse_an_x_frame() -> None:
    """``rail_bits()`` 不會丟掉 frame：有 frame 的位元必須走 ``frame_records()`` / never drops a frame."""
    with pytest.raises(BackendError) as e:
        _mbqc().physical_ir.rail_bits()
    assert e.value.code == "BACK-E003"


def test_spec_eng_004_click_decoding_applies_the_x_frame() -> None:
    """點擊解碼對 X frame 做 XOR：輸出 Z 讀出 = 原始 ⊕ (⊕ X signal)，signal 由其量測的點擊得到。
    Click decoding XORs the X frame: a Z readout = raw ⊕ (⊕ X signals), each signal from its clicks."""
    import numpy as np

    from qcsope.compiler.pir import ASSEMBLY_HERALD
    from qcsope.results.decode import decode_events
    from qcsope.results.events import EventBatch

    pir = _mbqc().physical_ir
    recs = pir.frame_records()
    assert recs is not None
    by_signal = {str(m["signal"]): m for m in recs}

    def frame_of(m: dict) -> list[str]:
        return [str(x) for x in (m["x_signals"] if m["basis"] == "Z" else m["z_signals"])]

    target = next(m for m in recs if m.get("clbit") is not None and set(frame_of(m)) & set(by_signal))
    flip = next(x for x in frame_of(target) if x in by_signal)
    table = tuple(sorted({str(d) for m in recs for d in m["detectors"]} | {ASSEMBLY_HERALD}))

    def run(raw_ones: set[str]) -> int:
        dets, times = [], []
        for m in recs:
            rail = 1 if str(m["signal"]) in raw_ones else 0
            dets.append(table.index(str(m["detectors"][rail])))
            times.append(float(m["t_s"]))
        dets.append(table.index(ASSEMBLY_HERALD))
        times.append(0.0)
        ev = EventBatch(
            np.zeros(len(dets), dtype=np.int64),
            np.array(dets, dtype=np.int32),
            np.array(times),
            np.zeros(len(dets), dtype=np.int8),
            table,
            1,
            1.0,
        )
        dec = decode_events(ev, (), pir.heralds, {}, 2, measurements=recs)
        assert dec.shot_class[0] == 0
        return int(dec.bits[0, int(target["clbit"])])

    base = run(set())
    assert run({str(target["signal"])}) == base ^ 1  # 自己的原始位元 / its own raw bit
    assert run({flip}) == base ^ 1  # frame 中的 signal 翻轉輸出 / a frame signal flips the output
    assert run({flip, str(target["signal"])}) == base


def test_spec_eng_004_schema_accepts_the_spec_example_and_classical_terms() -> None:
    """spec §11 的 PIR 範例（無 ``schema``／``heralds``）與帶 ``classical_terms`` 的 feed-forward 都通過
    schema / the spec §11 example and a feed-forward rule with ``classical_terms`` validate."""
    example = {
        "pir_version": "0.1",
        "device_hash": "sha256:" + "0" * 64,
        "clock": {"source": "pump_laser", "slot_s": 1.25e-8},
        "static_settings": [
            {"component": "mzi_q0", "field": "internal_phase.power", "value": 0.01231, "unit": "W"},
            {"component": "hwp_001", "field": "fast_axis_angle", "value": 0.39270, "unit": "rad"},
        ],
        "instructions": [
            {"slot": 0, "offset_s": 0.0, "op": "trigger_source", "target": "qd0"},
            {"slot": 0, "offset_s": 0.0, "op": "set_switch", "target": "demux0.sw3", "value": 1},
            {"slot": 3, "offset_s": 2.1e-9, "op": "detect_window", "target": "det_q0_r0", "width_s": 1.0e-9},
            {"slot": 4, "offset_s": 0.0, "op": "set_eo_phase", "target": "eopm_m7", "value_expr": "ff.m7_phase", "unit": "rad"},
        ],
        "feedforward": [
            {
                "id": "m7_phase",
                "inputs": ["click:det_m3_r0", "click:det_m3_r1", "click:det_m5_r0", "click:det_m5_r1"],
                "logic": {"kind": "parity_angle", "base_angle": 0.785398, "x_signals": ["m3"], "z_signals": ["m5"]},
                "latency_budget_s": 6.0e-8,
            }
        ],
        "decoding": {
            "logical_bits": [
                {"clbit": 0, "kind": "dual_rail", "rails": ["det_q0_r0", "det_q0_r1"], "frame": {"x": ["m3"], "z": []}}
            ]
        },
        "metadata": {"compiler_version": "0.1.0", "pattern_nodes": 14, "predicted_shot_success": 0.62},
    }  # fmt: skip
    jsonschema.validate(example, pir_schema())
    pir = PhysicalIR.from_json(example)
    assert pir.heralds == ()
    with_terms = json.loads(json.dumps(example))
    with_terms["feedforward"][0]["logic"]["classical_terms"] = [[0, 1.5707963], [2, 3.14159]]
    jsonschema.validate(with_terms, pir_schema())
    assert PhysicalIR.from_json(with_terms).feedforward[0]["logic"]["classical_terms"] == [
        [0, 1.5707963],
        [2, 3.14159],
    ]
    bad = json.loads(json.dumps(example))
    bad["schema"] = "qcsope.pir/9"
    from qcsope.errors import PIRError

    with pytest.raises(PIRError):
        PhysicalIR.from_json(bad)

"""SPEC-QEC-005（spec §15）：邏輯 idle、量測與 T 由開放邊界區塊與 ``dr_rotate`` 推導。

* idle = 開放邊界 d × d patch（``identity_block``）的 T2 模擬，不再用週期環面的記憶實驗。
* 量測 = 以時間方向開放邊界結束的 patch（``measure_block``）；解碼後被量測的 membrane 翻轉 = 讀出錯誤。
* T = 靜態旋轉 ``dr_rotate(π/4)`` 注入 + 機率 1/2 的 S 區塊通道。

Logical idle, measurement and T come from open-boundary blocks and ``dr_rotate``.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from logical_helpers import device, model

from qcsope.compiler.modules import ModuleInstruments
from qcsope.engines.t3.pauli import PauliChannel
from qcsope.qec import UnionFindDecoder, decode_batch
from qcsope.qec.blocks import BlockErrorModel, measure_block, sample_block_readout


@pytest.mark.parametrize(("d", "basis"), [(2, "Z"), (3, "Z"), (3, "X"), (5, "Z")])
def test_spec_qec_005_measure_block_reads_one_logical(d: int, basis: str) -> None:
    b = measure_block(d, basis)
    assert b.outputs == ()
    assert [c["in"] for c in b.correlators] == [basis]
    assert b.distance() == d
    assert b.layers == (1 if d >= 3 else 3)
    # 無雜訊不翻轉；任一條邊單獨翻轉都被修正 / clean → no flip; any single flip is corrected
    clean = BlockErrorModel(np.diag([1.0, 0.0, 0.0]), (0.0, 0.0))
    p, n = sample_block_readout(b, clean, UnionFindDecoder(), 50, np.random.default_rng(0))
    assert (p, n) == (0.0, 50)
    if d >= 3:  # d = 2 只能偵測、不能修正 / d = 2 detects but cannot correct
        flips = np.eye(b.graph.n_edges, dtype=bool)
        flipped, _ = decode_batch(UnionFindDecoder(), b.graph, flips, np.zeros_like(flips))
        assert not flipped.any()


def test_spec_qec_005_measure_readout_error_falls_with_distance() -> None:
    m = BlockErrorModel(np.diag([0.98, 0.012, 0.008]), (0.01, 0.01))
    rng = np.random.default_rng(3)
    p = {d: sample_block_readout(measure_block(d), m, UnionFindDecoder(), 4000, rng)[0] for d in (3, 5)}
    assert 0.0 < p[5] < p[3], p
    with pytest.raises(ValueError, match="basis"):
        measure_block(3, "Y")


def test_spec_qec_005_rotation_instrument_is_dr_rotate() -> None:
    rd = device().realize(1)
    mi = ModuleInstruments(rd, known=rd.known())
    kind = next(k for k in ("mx_eo", "mx_static") if k in mi.inv.measurement)
    rot = mi.rotation(kind, math.pi / 4)
    assert rot.name == "dr_rotate"
    assert (rot.n_qubits_in, rot.n_qubits_out) == (1, 1)
    (k,) = rot.outcomes["ok"]
    for s in (0, 1):  # T 本徵態 → 計算基底 / T eigenstates → computational basis
        v = np.array([1.0, (-1) ** s * np.exp(1j * math.pi / 4)]) / math.sqrt(2)
        out = np.abs(k @ v) ** 2
        assert out[1 - s] / out.sum() < 1e-9
    with pytest.raises(ValueError, match="rotation"):
        mi.rotation("mz", 0.0)


def test_spec_qec_005_model_ops_come_from_blocks() -> None:
    m = model()
    for key in ("idle", "measure", "h", "s", "cnot"):
        tr = m.traces[key]
        assert any(a.method == "logical_block_sampling" for a in tr.approximations), key
    # 每個區塊各有自己的 run bundle / each block has its own bundle
    assert len(set(m.derived_from)) == len(m.derived_from)
    assert "readout" in m.traces["measure"].approximations[-1].justification
    assert "open-boundary" in m.traces["idle"].approximations[-1].justification
    # T = Z(p_t) → idle → ½ I + ½ S
    s = m.per_op["s"]
    half = PauliChannel.of(1, 0.5 * s.probs + 0.5 * np.eye(1, 4, 0).ravel())
    expect = PauliChannel.from_xyz(0.0, 0.0, m.summary["p_t"]).then(m.per_op["idle"]).then(half)
    assert np.allclose(m.per_op["t"].probs, expect.probs)
    assert "dr_rotate" in m.traces["t"].approximations[-1].justification
    assert m.per_op["measure"].probs[2] == 0.0
    assert m.per_op["measure"].probs[3] == 0.0


def test_spec_qec_005_total_resources_is_a_hardware_report() -> None:
    from qcsope.algorithms import grover_circuit
    from qcsope.compiler.fusion import DETECTORS, FUSION_PRIMITIVE, HardwareResourceReport

    m = model()
    ir = grover_circuit(2, 3).to_ir()
    hw = m.total_resources(ir)
    lr = m.logical_resources(ir)
    assert isinstance(hw, HardwareResourceReport)  # spec §15
    assert hw.generators == {"ghz3": lr.peak_patches * m.patch.generators}
    assert lr.sources == hw.generators["ghz3"]
    fus = hw.fusion_modules[m.fusion_kind]
    assert fus == lr.peak_patches * math.ceil(m.patch.fusions / m.d)
    assert hw.detectors == 6 * lr.peak_patches * m.patch.generators + fus * DETECTORS[
        FUSION_PRIMITIVE[m.fusion_kind]
    ] + 2 * sum(hw.measurement_modules.values())
    assert hw.measurement_modules == ({"injection": 1} if lr.t_count else {})

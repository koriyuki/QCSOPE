"""AC-03.1 與 §11、§10.9：PIR 只含控制量（schema + AST）、往返、裝置檢查、編譯錯誤碼。

AC-03.1 and §11, §10.9: the PIR holds controls only (schema + AST), round-trips, is checked against
the device, and every CP3 compile error code is triggerable.
"""

from __future__ import annotations

import ast
import copy
import json
import math
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from cp3_helpers import B1, P1, ROOT, backend, circuit, h_circuit

from qcsope.compiler import PhysicalIR, compile_circuit, validate_pir_against_device
from qcsope.compiler.pir import pir_schema
from qcsope.errors import CompileError, PIRError
from qcsope.frontend import LogicalIR, QuantumCircuit
from qcsope.frontend.ir import LogicalOp
from qcsope.hardware import device_from_mapping
from qcsope.hardware.yamlio import safe_load

CONTROL_FIELDS = {"internal_phase.power", "external_phase.power", "fast_axis_angle"}


def _walk(node: Any, path: str = "") -> list[tuple[str, Any]]:
    out = [(path, node)]
    if isinstance(node, dict):
        for k, v in node.items():
            out += _walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += _walk(v, f"{path}[{i}]")
    return out


@pytest.mark.parametrize(
    "platform",
    [pytest.param("p1", marks=pytest.mark.platform_p1), pytest.param("b1", marks=pytest.mark.platform_b1)],
)
@pytest.mark.parametrize("gates", [(("h", ()),), (("u", (0.7, 0.3, -1.1)),), (("x", ()), ("s", ()))])
def test_ac_03_1_pir_contains_only_controls(
    platform: str, gates: tuple[tuple[str, tuple[float, ...]], ...]
) -> None:
    """PIR 通過 schema，靜態設定只有加熱功率或波片角度，沒有矩陣或複數 / controls only, no matrices."""
    b = backend(platform)
    pir = b.compile(circuit(*gates)).physical_ir
    doc = json.loads(pir.dumps())
    jsonschema.validate(doc, pir_schema())
    assert {s["field"] for s in doc["static_settings"]} <= CONTROL_FIELDS
    assert doc["static_settings"], "合成必須產生控制量 / synthesis must produce controls"
    for path, node in _walk(doc):
        if isinstance(node, list):
            assert not any(isinstance(x, list) for x in node), f"巢狀陣列（矩陣？）/ nested array at {path}"
        assert not isinstance(node, complex)
        if isinstance(node, str):
            assert "j)" not in node, path  # 沒有序列化的複數 / no serialized complex numbers
    ops = {i["op"] for i in doc["instructions"]}
    assert ops <= {"trigger_source", "set_switch", "detect_window", "set_eo_phase"}


@pytest.mark.platform_p1
def test_ac_03_1_pir_schema_forbids_matrices() -> None:
    """schema 不允許額外欄位（例如 matrix）/ the schema rejects extra keys such as a matrix."""
    pir = backend("p1").compile(h_circuit()).physical_ir
    doc = json.loads(pir.dumps())
    bad = copy.deepcopy(doc)
    bad["static_settings"][0]["matrix"] = [[1, 0], [0, 1]]
    with pytest.raises(PIRError) as exc:
        PhysicalIR.from_json(bad)
    assert exc.value.code == "PIR-E001"
    bad2 = copy.deepcopy(doc)
    bad2["metadata"]["unitary"] = [[1.0, 0.0], [0.0, 1.0]]
    with pytest.raises(PIRError):
        PhysicalIR.from_json(bad2)


@pytest.mark.platform_p1
def test_ac_03_1_pir_module_is_matrix_free_by_ast() -> None:
    """AST：PIR 模組不匯入 numpy、不出現 ndarray / the PIR module never imports numpy."""
    src = (ROOT / "qcsope/compiler/pir.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("numpy") for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("numpy")
        if isinstance(node, ast.Name):
            assert node.id not in ("ndarray", "np")
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("ndarray", "complex128")


@pytest.mark.platform_p1
def test_ac_03_1_pir_round_trip_is_bit_identical(tmp_path: Path) -> None:
    pir = backend("p1").compile(circuit(("u", (1.1, -0.4, 0.2)))).physical_ir
    text = pir.dumps()
    again = PhysicalIR.loads(text)
    assert again == pir
    assert again.dumps() == text
    path = tmp_path / "prog.pir.json"
    assert pir.to_json(path) == pir.to_json()  # spec §19.1 ``to_json("bell.pir.json")``
    assert path.read_text(encoding="utf-8") == text
    assert PhysicalIR.from_file(path).dumps() == text


@pytest.mark.platform_p1
def test_ac_03_1_validate_pir_against_device() -> None:
    b = backend("p1")
    pir = b.compile(h_circuit()).physical_ir
    validate_pir_against_device(pir, b.device)
    doc = json.loads(pir.dumps())

    wrong_hash = copy.deepcopy(doc)
    wrong_hash["device_hash"] = "sha256:" + "0" * 64
    with pytest.raises(PIRError) as e5:
        validate_pir_against_device(PhysicalIR.from_json(wrong_hash), b.device)
    assert e5.value.code == "PIR-E005"

    missing = copy.deepcopy(doc)
    missing["instructions"][0]["target"] = "no_such_source"
    with pytest.raises(PIRError) as e2:
        validate_pir_against_device(PhysicalIR.from_json(missing), b.device)
    assert e2.value.code == "PIR-E002"

    with pytest.raises(PIRError) as e3:
        validate_pir_against_device(pir.with_setting("mzi_q0", "internal_phase.power", 0.5), b.device)
    assert e3.value.code == "PIR-E003"
    with pytest.raises(PIRError):  # 執行時同樣檢查 / run checks too
        b.run(b.compile(h_circuit()).with_setting("mzi_q0", "internal_phase.power", 0.5), shots=10)

    version = copy.deepcopy(doc)
    version["pir_version"] = "9.9"
    with pytest.raises(PIRError) as e4:
        PhysicalIR.from_json(version)
    assert e4.value.code == "PIR-E004"


# ----------------------------------------------------------------------------- compile error codes
def _code(exc: pytest.ExceptionInfo[CompileError]) -> str:
    return exc.value.code


@pytest.mark.platform_p1
def test_comp_e001_unknown_gate() -> None:
    ir = LogicalIR(1, 1, (LogicalOp("magic", (0,)), LogicalOp("measure", (0,), (), (0,))))
    with pytest.raises(CompileError) as exc:
        backend("p1").compile(ir)
    assert _code(exc) == "COMP-E001"


@pytest.mark.platform_p1
def test_comp_e020_multi_qubit_gate_needs_mbqc() -> None:
    qc = QuantumCircuit(2).h(0).cx(0, 1).measure_all()
    with pytest.raises(CompileError) as exc:
        backend("p1").compile(qc)
    assert _code(exc) == "COMP-E020"


@pytest.mark.platform_p1
def test_comp_e030_too_many_qubits() -> None:
    qc = QuantumCircuit(2).h(0).h(1).measure_all()
    with pytest.raises(CompileError) as exc:
        backend("p1").compile(qc)
    assert _code(exc) == "COMP-E030"


@pytest.mark.platform_p1
def test_comp_e041_gate_after_measurement_needs_feedforward() -> None:
    qc = QuantumCircuit(1).h(0).measure(0, 0).x(0)
    with pytest.raises(CompileError) as exc:
        backend("p1").compile(qc)
    assert _code(exc) == "COMP-E041"


def _doc(path: Path) -> dict[str, Any]:
    out: dict[str, Any] = safe_load(path.read_text(encoding="utf-8"))
    return out


@pytest.mark.platform_p1
def test_comp_e010_unsupported_encoding() -> None:
    doc = _doc(P1)
    doc["device"]["encoding"] = {"primary": "time_bin"}
    rd = device_from_mapping(doc, base_dir=P1.parent).realize(0)
    with pytest.raises(CompileError) as exc:
        compile_circuit(h_circuit(), rd)
    assert _code(exc) == "COMP-E010"


@pytest.mark.parametrize(
    "platform",
    [pytest.param("p1", marks=pytest.mark.platform_p1), pytest.param("b1", marks=pytest.mark.platform_b1)],
)
def test_comp_e020_no_measurement_module(platform: str) -> None:
    """拿掉 MZI（或 PBS）後沒有可行路徑 / without the MZI (or PBS) there is no feasible path."""
    path = P1 if platform == "p1" else B1
    doc = _doc(path)
    drop = "mzi_q0" if platform == "p1" else "pbs0"
    doc["components"] = [c for c in doc["components"] if c["id"] != drop]
    doc["connections"] = [
        c for c in doc["connections"] if not (c["from"].startswith(drop) or c["to"].startswith(drop))
    ]
    rd = device_from_mapping(doc, base_dir=path.parent).realize(0)
    with pytest.raises(CompileError) as exc:
        compile_circuit(h_circuit(), rd)
    assert _code(exc) == "COMP-E020"


@pytest.mark.platform_p1
def test_compile_keeps_every_ir_and_metadata() -> None:
    prog = backend("p1").compile(circuit(("ry", (math.pi / 3,))))
    md = prog.physical_ir.metadata
    assert md["encoding"] == "dual_rail"
    assert md["target_theta"] == pytest.approx(math.pi / 3, abs=1e-12)
    assert float(md["synthesis_residual"]) < 1e-6
    assert prog.logical_ir.ops[-1].name == "measure"


@pytest.mark.platform_p1
def test_spec_eng_004_validation_checks_targets_settings_and_heralds() -> None:
    """裝置驗證也檢查：指令目標型別、value_expr 的 feed-forward 規則、波片角只給波片、Stark 調諧只給
    量子點且需調諧係數、預告探測器存在。
    Device validation also checks instruction target types, value_expr rules, waveplate angles only on
    plates, Stark tuning only on dots with a tuning coefficient, and that herald detectors exist."""
    from dataclasses import replace

    from qcsope.compiler.pir import Instruction

    b = backend("p1")
    pir = b.compile(h_circuit()).physical_ir
    dev = b.device
    validate_pir_against_device(pir, dev)

    def code(p: PhysicalIR) -> str:
        with pytest.raises(PIRError) as e:
            validate_pir_against_device(p, dev)
        return e.value.code

    trig = next(i for i in pir.instructions if i.op == "trigger_source")
    det = next(i for i in pir.instructions if i.op == "detect_window")
    wrong_op = replace(pir, instructions=(*pir.instructions, replace(det, target=trig.target)))
    assert code(wrong_op) == "PIR-E002"  # 在光源上開偵測視窗 / a detection window on a source
    eo = Instruction(1, 0.0, "set_eo_phase", "mzi_q0", None, "rad", None, "ff.nothing")
    assert code(replace(pir, instructions=(*pir.instructions, eo))) == "PIR-E002"
    assert code(pir.with_setting("mzi_q0", "fast_axis_angle", 0.3, "rad")) == "PIR-E002"
    assert code(pir.with_setting(trig.target, "stark_voltage", 0.5, "V")) == "PIR-E003"
    assert code(pir.with_setting("mzi_q0", "stark_voltage", 0.5, "V")) == "PIR-E002"
    assert code(replace(pir, heralds=("no_such_detector",))) == "PIR-E002"
    assert code(replace(pir, heralds=(trig.target,))) == "PIR-E002"
    assert code(pir.with_setting("mzi_q0", "internal_phase.power", float("nan"))) == "PIR-E003"

"""SPEC-API-001（spec §19.3）：CLI 提供 9 個子命令，且 compile/run/qec/budget/calibrate 真的執行。

SPEC-API-001 (spec §19.3): the CLI offers all nine subcommands, and compile / run / qec / budget /
calibrate really run (physics engines, no shortcuts).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qcsope.cli import load_circuit, main
from qcsope.hardware import load_device

DEV = Path(__file__).resolve().parents[2] / "devices" / "photonic"
P1 = str(DEV / "p1_single_qubit.qhdl.yaml")
H_QASM = 'OPENQASM 3;\ninclude "stdgates.inc";\nqubit q;\nbit c;\nh q;\nc = measure q;\n'


@pytest.fixture
def h_qasm(tmp_path: Path) -> Path:
    p = tmp_path / "h.qasm"
    p.write_text(H_QASM, encoding="utf-8")
    return p


def test_spec_api_001_all_nine_subcommands_are_registered(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    for cmd in ("validate", "compile", "run", "resume", "qec", "budget", "dashboard", "calibrate", "bench"):
        assert cmd in out, cmd


def test_spec_api_001_compile_writes_the_physical_ir(tmp_path: Path, h_qasm: Path) -> None:
    out = tmp_path / "prog" / "h.pir.json"
    assert main(["compile", str(h_qasm), "--device", P1, "--out", str(out)]) == 0
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["instructions"]
    # 與 Python API 編譯的 PIR 相同 / identical to the Python API's PIR
    import qcsope as qs

    vb = qs.VirtualBackend(P1, seed=0)
    assert out.read_text(encoding="utf-8") == vb.compile(qs.from_qasm3(H_QASM, name="h")).physical_ir.dumps()


def test_spec_api_001_run_then_budget(tmp_path: Path, h_qasm: Path) -> None:
    run_dir = tmp_path / "runs" / "h1"
    argv = ["run", str(h_qasm), "--device", P1, "--shots", "800", "--seed", "3", "--out", str(run_dir)]
    assert main(argv) == 0
    for name in ("manifest.json", "results.json", "circuit.json", "device.qhdl.yaml"):
        assert (run_dir / name).is_file(), name
    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert (man["tier"], man["shots"], man["preset"], man["realize_seed"]) == (
        "T0",
        800,
        "literature_2026",
        3,
    )
    # 寫出的裝置讀回得到同一個雜湊 / the written device reloads to the same hash
    assert load_device(run_dir / "device.qhdl.yaml", preset=None).hash() == man["device_hash"]
    counts = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))["counts"]
    assert set(counts) <= {"0", "1"}
    assert sum(counts.values()) > 0

    assert main(["budget", str(run_dir), "--method", "ablation", "--exact", "--metric", "0"]) == 0
    nb = json.loads((run_dir / "noise_budget.json").read_text(encoding="utf-8"))
    assert nb["schema"] == "qcsope.noise_budget/0.1"
    assert (nb["method"], nb["metric"]) == ("ablation", "P(0)")
    # 理想化全部效應時 P(0) = 1/2；完整模型因損耗而較低 / ideal P(0) = 1/2; loss lowers the full model
    assert nb["ideal"]["value"] == pytest.approx(0.5, abs=1e-6)
    assert nb["total"]["value"] < nb["ideal"]["value"]
    assert nb["contributions"]["source_efficiency"]["value"] > 0


def test_spec_api_001_run_reads_python_circuit_files(tmp_path: Path) -> None:
    src = tmp_path / "x.py"
    src.write_text("import qcsope as qs\ncircuit = qs.QuantumCircuit(1, name='x')\ncircuit.x(0).measure(0)\n")
    assert load_circuit(src).name == "x"
    assert main(["run", str(src), "--device", P1, "--shots", "300", "--out", str(tmp_path / "r" / "x")]) == 0
    counts = json.loads((tmp_path / "r" / "x" / "results.json").read_text(encoding="utf-8"))["counts"]
    assert counts.get("1", 0) > counts.get("0", 0)


def test_spec_api_001_python_file_needs_a_unique_circuit(tmp_path: Path) -> None:
    src = tmp_path / "two.py"
    src.write_text("import qcsope as qs\na = qs.QuantumCircuit(1)\nb = qs.QuantumCircuit(1)\n")
    with pytest.raises(ValueError, match="exactly one"):
        load_circuit(src)
    assert main(["run", str(src), "--device", P1, "--shots", "10", "--out", str(tmp_path / "r" / "y")]) == 1


def test_spec_api_001_qec_writes_a_memory_bundle(tmp_path: Path) -> None:
    out = tmp_path / "runs" / "qec_d3"
    argv = ["qec", "--device", str(DEV / "p2_fbqc_small.qhdl.yaml"), "--preset", "ideal", "--d", "3"]
    argv += ["--rounds", "3", "--shots", "2e2", "--decoder", "uf", "--detail-shots", "50", "--out", str(out)]
    assert main(argv) == 0
    doc = json.loads((out / "qec.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "qcsope.qec_page/0.1"
    assert (doc["d"], doc["rounds"], doc["detail_shots"], doc["result"]["shots"]) == (3, 3, 50, 200)
    assert doc["result"]["decoder"] == "union_find"
    assert len(doc["latency_s"]) == 50
    man = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert (man["kind"], man["tier"]) == ("qec", "T2")


def test_spec_api_001_qec_rejects_fractional_shots(tmp_path: Path) -> None:
    argv = ["qec", "--device", P1, "--shots", "1.5", "--out", str(tmp_path / "q")]
    assert main(argv) == 2


@pytest.mark.platform_b1  # 使用 B1 驗證平台（spec §5.3.1）/ uses the B1 bench
def test_spec_api_001_calibrate_on_mocklab(tmp_path: Path) -> None:
    out = tmp_path / "runs" / "cal"
    argv = ["calibrate", "--device", str(DEV / "b1_polarization.qhdl.yaml"), "--mocklab"]
    argv += ["--routines", "waveplate_offset", "--out", str(out)]
    assert main(argv) == 0
    rep = json.loads((out / "calibration.json").read_text(encoding="utf-8"))
    assert rep["schema"] == "qcsope.calibration_report/0.1"
    assert rep["routines"] == ["waveplate_offset"]
    assert rep["entries"]
    assert all(r["routine"] == "waveplate_offset" for r in rep["entries"])
    # 校正值落在 MockLab 隱藏真值的 3σ 內 / calibrated values within 3σ of the hidden truth
    cmp = [r for r in rep["entries"] if r.get("z_after") is not None]
    assert cmp
    assert all(abs(r["z_after"]) < 3.0 for r in cmp)


def test_spec_api_001_budget_needs_a_cli_bundle(tmp_path: Path) -> None:
    (tmp_path / "b").mkdir()
    assert main(["budget", str(tmp_path / "b")]) == 2


BELL_QASM = (
    'OPENQASM 3;\ninclude "stdgates.inc";\nqubit[2] q;\nbit[2] c;\nh q[0];\ncx q[0], q[1];\n'
    "c[0] = measure q[0];\nc[1] = measure q[1];\n"
)


@pytest.fixture
def bell_qasm(tmp_path: Path) -> Path:
    p = tmp_path / "bell.qasm"
    p.write_text(BELL_QASM, encoding="utf-8")
    return p


@pytest.mark.slow  # 約 50 s / about 50 s
def test_spec_api_001_run_fbqc_with_multiplexing(
    tmp_path: Path, bell_qasm: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FBQC 裝置上 ``auto`` 達不到目標（COMP-E030），``--multiplexing`` 可執行，選項寫入 manifest。
    On the FBQC device ``auto`` cannot reach the target; ``--multiplexing`` runs and is recorded."""
    run_dir = tmp_path / "runs" / "bell"
    argv = ["run", str(bell_qasm), "--device", str(DEV / "p2_fbqc_small.qhdl.yaml"), "--seed", "1"]
    argv += ["--shots", "400", "--out", str(run_dir)]
    assert main(argv) == 1
    assert "COMP-E030" in capsys.readouterr().err
    assert main([*argv, "--multiplexing", "64"]) == 0
    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert man["tier"] == "T1"
    assert man["compile_options"]["multiplexing"] == 64
    probs = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))["probabilities"]
    assert probs["00"] + probs["11"] > 0.8  # Bell 相關 / Bell correlation

    # FBQC 沒有精確機率：訊息而不是 traceback / no exact probabilities: a message, not a traceback
    assert main(["budget", str(run_dir), "--exact"]) != 0
    assert "--exact" in capsys.readouterr().err


def test_spec_api_001_multiplexing_is_refused_off_the_fbqc_route(
    tmp_path: Path, h_qasm: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["run", str(h_qasm), "--device", P1, "--shots", "10", "--out", str(tmp_path / "runs" / "h")]
    assert main([*argv, "--multiplexing", "4"]) != 0
    assert "FBQC" in capsys.readouterr().err
    for bad in ("0", "-1", "2.5", "many"):
        with pytest.raises(SystemExit):
            main([*argv, "--multiplexing", bad])

"""HW-05、11、14、15、16、17：電路 API、OpenQASM 3 讀取與 ``git_commit``。
Regressions for the circuit API, the OpenQASM 3 reader and ``git_commit``."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from qcsope import VirtualBackend, load_device
from qcsope.errors import CircuitError, QASMUnsupported
from qcsope.frontend import QuantumCircuit
from qcsope.frontend.ir import ClassicalCondition
from qcsope.frontend.qasm3 import from_qasm3
from qcsope.provenance import manifest

ROOT = Path(__file__).resolve().parents[2]
P1 = ROOT / "devices" / "photonic" / "p1_single_qubit.qhdl.yaml"
Q = "qubit[2] q;\n"


def test_bug_hw_05_numpy_integers_everywhere() -> None:
    qc = QuantumCircuit(np.int64(1)).h(np.int32(0))
    for i in np.arange(1):
        qc.measure(i)
    qc.append("x", (np.int64(0),), condition=ClassicalCondition(np.int64(0), np.int64(1)))  # type: ignore[arg-type]
    json.loads(qc.to_ir().dumps())
    plain = QuantumCircuit(1).h(0).measure(np.arange(1)[0])
    assert VirtualBackend(load_device(P1), seed=1).run(plain, 50).result().counts


def test_bug_hw_11_compose_keeps_clbits_and_metadata() -> None:
    a, b = QuantumCircuit(1, 1), QuantumCircuit(1, 3).measure(0, 2)
    a.metadata, b.metadata = {"x": 1, "both": "a"}, {"y": 2, "both": "b"}
    m = a.compose(b)
    assert m.n_clbits == 3
    assert m.metadata == {"x": 1, "y": 2, "both": "a"}
    assert (a.n_clbits, b.n_clbits, a.metadata["both"]) == (1, 3, "a")
    assert QuantumCircuit.from_ir(m.to_ir()).ops == m.ops


@pytest.mark.parametrize(
    "build",
    [
        lambda: QuantumCircuit(2).barrier(7),
        lambda: QuantumCircuit(2).barrier(-1, -1),
        lambda: QuantumCircuit(2).h(0.9),  # type: ignore[arg-type]
        lambda: QuantumCircuit(1.9),  # type: ignore[arg-type]
        lambda: QuantumCircuit(1, -2),
        lambda: QuantumCircuit(1).append("measure", (0,)),
        lambda: QuantumCircuit(1).append("rz_if", (0,), (1.0,)),
        lambda: QuantumCircuit(1).append("h", (0,), clbits=(0,)),
    ],
)
def test_bug_hw_14_invalid_indices_refused(build: object) -> None:
    with pytest.raises(CircuitError) as exc:
        build()  # type: ignore[operator]
    assert exc.value.code == "CIRC-E001"


def test_bug_hw_14_barrier_stays_unconditional() -> None:
    qc = QuantumCircuit(2).measure(0)
    with qc.if_bit(0):
        qc.barrier().x(1)
    assert qc.ops[1].name == "barrier"
    assert qc.ops[1].qubits == (0, 1)
    assert qc.ops[1].condition is None
    assert qc.ops[2].condition == ClassicalCondition(0, 1)


def test_bug_hw_15_comment_kinds_do_not_nest() -> None:
    names = [o.name for o in from_qasm3(Q + "// see /* note\nx q[0];\n// end */\nh q[1];").ops]
    assert names == ["x", "h"]
    names = [o.name for o in from_qasm3(Q + "/* a // b */ x q[0]; /* c\n// d */ h q[1]; // e").ops]
    assert names == ["x", "h"]
    with pytest.raises(QASMUnsupported, match="line 5"):  # 行號不變 / line numbers survive
        from_qasm3(Q + "/* a\n b */\nx q[0];\nfoo q[0];")
    with pytest.raises(QASMUnsupported):
        from_qasm3(Q + "/* never closed\nx q[0];")


@pytest.mark.parametrize("angle", ["pi/0", "(-1)**0.5", "9.0**9999", "1e999", "0.0**(-1)", "(" * 5000])
def test_bug_hw_16_bad_angles(angle: str) -> None:
    with pytest.raises(QASMUnsupported):
        from_qasm3(Q + f"rx({angle}) q[0];")


def test_bug_hw_16_valid_spellings() -> None:
    ops = from_qasm3(Q + "rz(ℇ) q[0]; rx(pi/2)q[0]; u(1,(2+1),3)q[1]; h  q[0]; cx q[0],q[1];").ops
    assert [o.name for o in ops] == ["rz", "rx", "u", "h", "cx"]
    assert ops[0].params == (math.e,)
    assert ops[1].params == (math.pi / 2,)
    assert ops[2].params == (1.0, 3.0, 3.0)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git / 需要 git")
def test_bug_hw_17_foreign_repository_is_not_ours(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(tmp_path), *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    pkg = tmp_path / "venv" / "qcsope" / "provenance"
    pkg.mkdir(parents=True)
    src = Path(manifest.__file__)
    shutil.copy(src, pkg / "manifest.py")
    shutil.copy(src.with_name("version.py"), pkg / "version.py")
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "theirs")
    # 只載入複製出來的檔案，不經過套件 / load just the copied file, outside the package
    code = (
        "import importlib.util as u, sys; s = u.spec_from_file_location('m', sys.argv[1]); "
        "m = u.module_from_spec(s); s.loader.exec_module(m); print(m.git_commit())"
    )

    env = {k: v for k, v in os.environ.items() if k != "QCSOPE_GIT_COMMIT"}

    def commit() -> str:
        cmd = [sys.executable, "-c", code, str(pkg / "manifest.py")]
        return subprocess.run(
            cmd, check=True, capture_output=True, text=True, cwd=ROOT, env=env
        ).stdout.strip()

    assert commit() == "unknown"
    git("add", "-A")
    git("commit", "-q", "-m", "tracked")
    assert commit() == git("rev-parse", "HEAD")

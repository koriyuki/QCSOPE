"""spec §19.2、§23.6（PR-3）：官方 ``openqasm3`` 解析器帶來的語法，以及展開的上限與錯誤訊息。

spec §19.2, §23.6 (PR-3): the syntax that came with the official ``openqasm3`` parser, the expansion limits and
the error messages.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import time

import pytest

import qcsope as qs
from qcsope.frontend import QuantumCircuit, qasm3

HEAD = 'OPENQASM 3.0;\ninclude "stdgates.inc";\n'


def _ops(src: str) -> list[tuple[str, tuple[int, ...], tuple[float, ...]]]:
    return [(o.name, o.qubits, o.params) for o in qs.from_qasm3(src).ops]


def test_user_gate_expands_with_its_parameters() -> None:
    src = HEAD + (
        "const float a = pi / 4;\n"
        "gate inner(t) p { rz(t / 2) p; }\n"
        "gate outer(t) p, r { inner(t + a) p; cx p, r; barrier p, r; inner(-t) r; }\n"
        "qubit[3] q;\nouter(1.0) q[2], q[0];\n"
    )
    assert _ops(src) == [
        ("rz", (2,), ((1.0 + math.pi / 4) / 2,)),
        ("cx", (2, 0), ()),
        ("barrier", (0, 2), ()),
        ("rz", (0,), (-0.5,)),
    ]


def test_user_gate_broadcasts_and_may_replace_an_undeclared_standard_gate() -> None:
    assert _ops("gate g a, b { cz a, b; } qubit[2] q; qubit r; g q, r;") == [
        ("cz", (0, 2), ()),
        ("cz", (1, 2), ()),
    ]
    # 沒有 include 時名稱可由使用者定義 / without the include the name is free
    assert _ops("gate h a { x a; } qubit q; h q;") == [("x", (0,), ())]


def test_for_loop_over_ranges_and_sets() -> None:
    src = (
        "const int n = 4; qubit[n] q; "
        "for int i in [0:n - 2] { cx q[i], q[i + 1]; } "
        "for uint i in [n - 1:-2:0] rz(pi / 2 ** i) q[i]; "
        "for int i in {2, 0} { for int j in [1:1] { ry(i * 0.5) q[j]; } } "
        "for int i in [1:0] { x q[9]; }"  # 空範圍 / an empty range
    )
    assert _ops(src) == [
        ("cx", (0, 1), ()),
        ("cx", (1, 2), ()),
        ("cx", (2, 3), ()),
        ("rz", (3,), (math.pi / 8,)),
        ("rz", (1,), (math.pi / 2,)),
        ("ry", (1,), (1.0,)),
        ("ry", (1,), (0.0,)),
    ]


@pytest.mark.parametrize(
    ("cond", "value"), [("c[0]", 1), ("!c[0]", 0), ("c[0] == 0", 0), ("c[0] == true", 1)]
)
def test_else_equals_two_python_blocks(cond: str, value: int) -> None:
    qc = qs.from_qasm3(
        "gate g(t) a { h a; rz(t) a; } qubit[2] q; bit[1] c; c[0] = measure q[0]; "
        f"if ({cond}) {{ x q[1]; }} else {{ g(0.3) q[1]; }}",
        name="t",
    )
    py = QuantumCircuit(2, 1, name="t").measure(0, 0)
    with py.if_bit(0, value):
        py.x(1)
    with py.if_bit(0, 1 - value):
        py.h(1)
        if value:
            py.rz(0.3, 1)
    if not value:  # 條件為 1 的 z 軸旋轉是 rz_if / a z rotation conditioned on 1 is an rz_if
        py.rz_if(0.3, 1, 0)
    assert qc.to_ir().dumps() == py.to_ir().dumps()


def test_operations_carry_their_source_line() -> None:
    qc = qs.from_qasm3(
        HEAD
        + "qubit[2] q;\nbit[2] c;\ngate g a {\n  h a;\n  t a;\n}\nh q;\n\ng q[1];\nfor int i in [0:1] {\n  x q[i];\n}\n"
        "c = measure q;\n"
    )
    assert [(o.name, o.line) for o in qc.ops] == [
        ("h", 9), ("h", 9), ("h", 11), ("t", 11), ("x", 13), ("x", 13), ("measure", 15), ("measure", 15),
    ]  # fmt: skip
    # 行號不進 IR 的 JSON，也不影響相等 / lines are neither in the IR's JSON nor part of equality
    assert "line" not in json.loads(qc.to_ir().dumps())["ops"][0]
    py = QuantumCircuit(1).h(0)
    assert qs.from_qasm3("qubit q; h q;").ops == py.ops
    assert py.ops[0].line is None


@pytest.mark.parametrize(
    ("src", "match"),
    [
        ("qubit q;\nx q", "line 2"),  # 缺分號 / missing semicolon
        ("qubit q;\n\nrz(1/0) q;", "line 3.*1 / 0"),
        ("qubit q;\nrz(0.0/0.0) q;", "line 2"),
        ("qubit q;\nrz(1e309) q;", "line 2"),
        ("qubit q;\nrz(9**9**9) q;", "line 2"),
        ("qubit q;\nconst int n = 2**62 * 4;", "line 2"),
        ("qubit q;\nconst int n = 1.5;", "line 2"),
        ("qubit q;\nconst uint[2] n = 4;", "line 2"),
        ("qubit q;\nconst float[32] a = 0.1;", "line 2"),
        ("qubit q;\nconst int pi = 3;", "line 2"),
        ("qubit q;\nrz(1/2) q;", r"line 2.*\n?.*1\.0/2"),  # 整數除法 / integer division
        ("qubit q;\nfor int i in [0:0:3] { x q; }", "line 2"),
        ("qubit q;\nfor float f in {0.5} { x q; }", "line 2"),
        ("qubit[2] q;\nh q[-1];", "line 2"),
        ("qubit[2] q;\nh q[0:1];", "line 2"),
        ("h q;\nqubit q;", "line 1"),  # 先用後宣告 / used before its declaration
        ("qubit q;\ngate g a { g a; }", "line 2"),  # 遞迴 / recursion
        ("gate g a { later a; }\ngate later a { x a; }\nqubit q;", "line 1"),
        ("gate g a { reset a; }\nqubit q;", "line 1"),
        ("gate g a, a { x a; }\nqubit q;", "line 1"),
        ("gate g a { x a; }\ngate g a { y a; }\nqubit q;", "line 2"),
        (HEAD + "gate h a { x a; }\nqubit q;", "line 3"),
        (
            "qubit[2] r;\ngate g a { x r[0]; }\nqubit q;\ng q;",
            "line 2",
        ),  # 本體不得用全域 qubit / global qubit
        ("gate g(t) a { rz(t) a; }\nqubit q;\ng q;", "line 3"),
        ("gate g a, b { cx a, b; }\nqubit[2] q; bit c;\nif (c) g q[0], q[1];", "line 3"),
        ("qubit[2] q;\nctrl @ x q[0], q[1];", "line 2"),
        ("qubit q;\npragma foo", "line 2"),
        ("qubit q;\ngphase(1);", "line 2"),
        ("qubit q; bit c;\nmeasure q;", "line 2"),
        ("OPENQASM 4.0;\nqubit q;", "line 1"),
        ("", "line 1"),
    ],
)
def test_refusals_name_the_line(src: str, match: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(qs.QASMUnsupported, match=match) as err:
        qs.from_qasm3(src)
    assert err.value.code == "CIRC-E002"
    assert capsys.readouterr().err == ""  # ANTLR 的訊息不外漏 / ANTLR prints nothing


def test_openqasm2_header_and_real_division() -> None:
    src = '/* x */ OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[1]; creg c[1];\nrz(3/2*pi) q[0];\nfoo q[0];'
    assert _ops(src.replace("foo", "x"))[0] == ("rz", (0,), (1.5 * math.pi,))
    with pytest.raises(qs.QASMUnsupported, match="line 5"):
        qs.from_qasm3(src)


@pytest.mark.parametrize(
    "src",
    [
        "qubit q; for int i in [0:1000000000000] { x q; }",
        "qubit q; for int i in [0:1000000000000] { }",
        "qubit[1000000000000] q; h q;",
        # 2^60 個空的閘呼叫 / 2^60 gate calls without an operation
        "gate g0 a { } " + "".join(f"gate g{k} a {{ g{k - 1} a; g{k - 1} a; }} " for k in range(1, 61))
        + "qubit q; g60 q;",
        # 巢狀過深 / nested too deeply
        "gate g0 a { x a; } " + "".join(f"gate g{k} a {{ g{k - 1} a; }} " for k in range(1, 80)) + "qubit q; g79 q;",
        "qubit q; rz(" + "+".join(["1"] * 5000) + ") q;",
    ],
)  # fmt: skip
def test_expansion_is_bounded(src: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qasm3, "MAX_STEPS", 20_000)
    start = time.perf_counter()
    with pytest.raises(qs.QASMUnsupported):
        qs.from_qasm3(src)
    assert time.perf_counter() - start < 30.0


def test_parser_is_loaded_only_when_used() -> None:
    code = "import sys, qcsope; assert not {'openqasm3', 'antlr4'} & set(sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True)

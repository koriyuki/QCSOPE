"""OpenQASM 3 子集讀取器 ``from_qasm3``（spec §19.2，選配）。

OpenQASM 3 subset reader ``from_qasm3`` (spec §19.2, optional).

**[中]** 支援：``OPENQASM 3;``、``include "stdgates.inc";``、``qubit``／``bit`` 宣告（單一或陣列，含
OpenQASM 2 的 ``qreg``／``creg``）、標準閘庫中 :class:`~qcsope.frontend.QuantumCircuit` 有對應的閘、
``measure``（``c = measure q;``、``measure q -> c;``，可整個暫存器廣播）、``reset``、``barrier``，以及
``if (c[k]) <閘>`` / ``if (c[k] == 1) <閘>``（閘為 z 軸旋轉：``z``、``s``、``sdg``、``t``、``tdg``、
``rz``、``p``，對應 ``rz_if`` feed-forward；全域相位不影響結果）。其餘語法一律拋出
:class:`QASMUnsupported`，不猜測、不略過。

**[EN]** Supported: ``OPENQASM 3;``, ``include "stdgates.inc";``, ``qubit`` / ``bit`` declarations
(scalar or array, plus OpenQASM 2 ``qreg`` / ``creg``), the stdgates.inc gates that
:class:`~qcsope.frontend.QuantumCircuit` has, ``measure`` (``c = measure q;``, ``measure q -> c;``,
broadcast over whole registers), ``reset``, ``barrier`` and ``if (c[k]) <gate>`` /
``if (c[k] == 1) <gate>`` for z-axis rotations (``z``, ``s``, ``sdg``, ``t``, ``tdg``, ``rz``, ``p``),
which map to the ``rz_if`` feed-forward (global phase does not matter). Anything else raises
:class:`QASMUnsupported`; nothing is guessed or skipped.
"""

from __future__ import annotations

import ast
import math
import re
import unicodedata
from collections.abc import Callable

from qcsope.errors import QASMUnsupported
from qcsope.frontend.circuit import QuantumCircuit

__all__ = ["QASMUnsupported", "from_qasm3"]

# stdgates.inc 名稱 → QuantumCircuit 操作 / stdgates.inc name → QuantumCircuit op
_GATES: dict[str, str] = {
    "h": "h", "x": "x", "y": "y", "z": "z", "s": "s", "sdg": "sdg", "t": "t", "tdg": "tdg",
    "rx": "rx", "ry": "ry", "rz": "rz", "p": "rz", "phase": "rz", "u1": "rz", "U": "u", "u": "u",
    "u3": "u", "cx": "cx", "CX": "cx", "cnot": "cx", "cz": "cz", "swap": "swap", "ccx": "ccx",
    "cswap": "cswap",
}  # fmt: skip
# 古典控制時可用的 z 軸旋轉角 / z-axis rotation angles allowed under ``if``
_Z_ANGLE: dict[str, float | None] = {
    "z": math.pi, "s": math.pi / 2, "sdg": -math.pi / 2, "t": math.pi / 4, "tdg": -math.pi / 4,
    "rz": None, "p": None, "phase": None, "u1": None,
}  # fmt: skip
_CONST = {"pi": math.pi, "π": math.pi, "tau": math.tau, "τ": math.tau, "euler": math.e, "ℇ": math.e}
# ``ast`` 會把識別字正規化成 NFKC（ℇ 變成另一個字元）/ ``ast`` NFKC-normalizes identifiers (ℇ becomes
# another character)
_CONST |= {unicodedata.normalize("NFKC", k): v for k, v in _CONST.items()}
_BINOPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a**b,
}

_DECL = re.compile(r"^(qubit|bit)\s*(?:\[\s*(\d+)\s*\])?\s+([A-Za-z_]\w*)$")
_DECL2 = re.compile(r"^(qreg|creg)\s+([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]$")
_MEAS3 = re.compile(r"^(.+?)\s*=\s*measure\s+(.+)$")
_MEAS2 = re.compile(r"^measure\s+(.+?)\s*->\s*(.+)$")
_IF = re.compile(r"^if\s*\(\s*([^)=!<>]+?)\s*(?:==\s*(\d+|true|false))?\s*\)\s*(.+)$")
_CALL = re.compile(r"^([A-Za-z_]\w*)\s*(?:\((.*)\)\s*|\s)(.+)$")
# 字串與兩種註解由同一個樣式掃描，先出現者優先 / one pattern scans strings and both comment kinds, so
# whichever starts first wins
_COMMENT = re.compile(r'"[^"\n]*"|//[^\n]*|/\*.*?\*/', re.S)
_REF = re.compile(r"^([A-Za-z_]\w*)\s*(?:\[\s*(\d+)\s*\])?$")


def _unsupported(what: str, line: int) -> QASMUnsupported:
    return QASMUnsupported(
        "CIRC-E002",
        f"第 {line} 行：不支援的 OpenQASM 3 語法 {what!r}",
        f"line {line}: unsupported OpenQASM 3 syntax {what!r}",
        "只支援 qubit、bit、stdgates.inc、measure、reset、if（spec §19.2）",
        "only qubit, bit, stdgates.inc, measure, reset and if are supported (spec §19.2)",
    )


def _angle(text: str, line: int) -> float:
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise _unsupported(text, line) from exc

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in _CONST:
            return _CONST[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            out = _BINOPS[type(node.op)](ev(node.left), ev(node.right))
            if isinstance(out, float):  # 負數的分數次方是複數 / a fractional power of a negative is complex
                return out
        raise _unsupported(text, line)

    try:
        value = ev(tree)
    except (ArithmeticError, RecursionError) as exc:  # 除以零、溢位 / division by zero, overflow
        raise _unsupported(text, line) from exc
    if not math.isfinite(value):
        raise _unsupported(text, line)
    return value


def _split_top(text: str) -> list[str]:
    """以頂層逗號分割（括號內的逗號不切）/ split on top-level commas."""
    parts: list[str] = []
    depth = 0
    cur = ""
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


class _Registers:
    def __init__(self) -> None:
        self.qubits: dict[str, tuple[int, int | None]] = {}  # name → (offset, size or None=scalar)
        self.bits: dict[str, tuple[int, int | None]] = {}
        self.n_q = 0
        self.n_c = 0

    def declare(self, kind: str, name: str, size: int | None, line: int) -> None:
        if name in self.qubits or name in self.bits:
            raise _unsupported(f"redeclared {name}", line)
        if size is not None and size < 1:
            raise _unsupported(f"{kind}[{size}] {name}", line)
        if kind == "qubit":
            self.qubits[name] = (self.n_q, size)
            self.n_q += size or 1
        else:
            self.bits[name] = (self.n_c, size)
            self.n_c += size or 1

    def resolve(self, ref: str, line: int, *, classical: bool) -> list[int]:
        m = _REF.match(ref.strip())
        table = self.bits if classical else self.qubits
        if m is None or m.group(1) not in table:
            raise _unsupported(ref, line)
        offset, size = table[m.group(1)]
        if m.group(2) is None:
            return [offset + i for i in range(size or 1)]
        idx = int(m.group(2))
        if size is None or idx >= size:
            raise _unsupported(ref, line)
        return [offset + idx]


def _statements(text: str) -> list[tuple[int, str]]:
    """去除註解後以分號切出敘述（保留起始行號）/ statements split on ``;`` with their line numbers."""

    def blank(m: re.Match[str]) -> str:
        tok = m.group(0)
        return tok if tok.startswith('"') else "\n" * tok.count("\n") or " "

    text = _COMMENT.sub(blank, text)
    out: list[tuple[int, str]] = []
    buf = ""
    start = 1
    for ln, line in enumerate(text.splitlines(), start=1):
        for ch in line:
            if not buf.strip():
                start = ln
            if ch in "{}":  # 區塊（gate 定義、迴圈、多行 if）/ blocks: gate defs, loops, block ifs
                raise _unsupported((buf + ch).strip(), start)
            if ch == ";":
                out.append((start, buf.strip()))
                buf = ""
            else:
                buf += ch
        buf += " "
    if buf.strip():
        raise _unsupported(buf.strip(), start)
    return [(ln, s) for ln, s in out if s]


def from_qasm3(text: str, name: str = "qasm") -> QuantumCircuit:
    """把 OpenQASM 3 子集轉成 :class:`QuantumCircuit`（spec §19.2）。
    Convert an OpenQASM 3 subset to a :class:`QuantumCircuit` (spec §19.2).

    Args:
        text: OpenQASM 3 原始碼 / the OpenQASM 3 source.
        name: 電路名稱 / circuit name.
    Returns:
        電路；qubit 與 bit 依宣告順序攤平編號 / the circuit, registers flattened in declaration order.
    Raises:
        QASMUnsupported: 子集以外的語法（錯誤碼 CIRC-E002）/ syntax outside the subset.
    """
    regs = _Registers()
    body: list[tuple[int, str]] = []
    for ln, st in _statements(text):
        if re.match(r"^OPENQASM\s+[23](\.\d+)?$", st):
            continue
        if re.match(r'^include\s+"(stdgates\.inc|qelib1\.inc)"$', st):
            continue
        if m := _DECL.match(st):
            regs.declare(m.group(1), m.group(3), int(m.group(2)) if m.group(2) else None, ln)
            continue
        if m := _DECL2.match(st):
            regs.declare("qubit" if m.group(1) == "qreg" else "bit", m.group(2), int(m.group(3)), ln)
            continue
        body.append((ln, st))
    if regs.n_q == 0:
        raise _unsupported("no qubit declared", 1)
    qc = QuantumCircuit(regs.n_q, regs.n_c, name=name)
    for ln, st in body:
        _apply(qc, regs, st, ln)
    return qc


def _apply(qc: QuantumCircuit, regs: _Registers, st: str, ln: int) -> None:
    refs: tuple[str, str] | None = None  # (qubits, bits)
    if m := _MEAS3.match(st):
        refs = (m.group(2), m.group(1))
    elif m := _MEAS2.match(st):
        refs = (m.group(1), m.group(2))
    if refs is not None:
        q_ref, c_ref = refs
        qs_ = regs.resolve(q_ref, ln, classical=False)
        cs = regs.resolve(c_ref, ln, classical=True)
        if len(qs_) != len(cs):
            raise _unsupported(st, ln)
        for q, c in zip(qs_, cs, strict=True):
            qc.measure(q, c)
        return
    if m := _IF.match(st):
        cond, value, inner = m.group(1), m.group(2), m.group(3).strip()
        if value not in (None, "1", "true"):
            raise _unsupported(st, ln)
        clbits = regs.resolve(cond, ln, classical=True)
        g = _CALL.match(inner)
        if len(clbits) != 1 or g is None or g.group(1) not in _Z_ANGLE:
            raise _unsupported(st, ln)
        fixed = _Z_ANGLE[g.group(1)]
        args_ = _split_top(g.group(2)) if g.group(2) else []
        if (fixed is None) != (len(args_) == 1) or (fixed is not None and args_):
            raise _unsupported(st, ln)
        theta = fixed if fixed is not None else _angle(args_[0], ln)
        for q in regs.resolve(g.group(3), ln, classical=False):
            qc.rz_if(theta, q, clbits[0])
        return
    g = _CALL.match(st)
    if g is None:
        raise _unsupported(st, ln)
    gate, ptxt, args = g.group(1), g.group(2), g.group(3)
    targets = [regs.resolve(a, ln, classical=False) for a in _split_top(args)]
    if gate == "barrier":
        qc.barrier(*sorted({q for t in targets for q in t}))
        return
    if gate == "reset" and ptxt is None:
        for t in targets:
            for q in t:
                qc.reset(q)
        return
    if gate not in _GATES:
        raise _unsupported(gate, ln)
    params = tuple(_angle(p, ln) for p in _split_top(ptxt)) if ptxt else ()
    width = max(len(t) for t in targets)
    if any(len(t) not in (1, width) for t in targets):
        raise _unsupported(st, ln)
    for i in range(width):  # 暫存器廣播 / register broadcast
        qc.append(_GATES[gate], tuple(t[i] if len(t) > 1 else t[0] for t in targets), params)

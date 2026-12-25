"""OpenQASM 3 子集讀取器 ``from_qasm3``（spec §19.2，選配）。

OpenQASM 3 subset reader ``from_qasm3`` (spec §19.2, optional).

**[中]** 支援：``OPENQASM 3;``、``include "stdgates.inc";``、``qubit``／``bit`` 宣告（單一或陣列，含
OpenQASM 2 的 ``qreg``／``creg``）、stdgates.inc 的全部閘（:class:`~qcsope.frontend.QuantumCircuit` 沒有的
分解成它有的閘，只差全域相位）、``measure``（``c = measure q;``、``measure q -> c;``、
``bit c = measure q;``，可整個暫存器廣播）、``reset``、``barrier``，以及單一位元的條件
``if (c[k])``、``if (!c[k])``、``if (c[k] == 0 或 1)``，後接一個單 qubit 閘或 ``{ … }`` 中的數個。
雙 qubit 閘、``measure`` 與 ``reset`` 沒有條件化的物理實作，不能放在 ``if`` 裡。其餘語法一律拋出
:class:`QASMUnsupported`，不猜測、不略過。

**[EN]** Supported: ``OPENQASM 3;``, ``include "stdgates.inc";``, ``qubit`` / ``bit`` declarations
(scalar or array, plus OpenQASM 2 ``qreg`` / ``creg``), every stdgates.inc gate (those that
:class:`~qcsope.frontend.QuantumCircuit` lacks are decomposed into those it has, up to a global phase),
``measure`` (``c = measure q;``, ``measure q -> c;``, ``bit c = measure q;``, broadcast over whole
registers), ``reset``, ``barrier`` and conditions on one bit: ``if (c[k])``, ``if (!c[k])`` or
``if (c[k] == 0 or 1)`` before one single-qubit gate or several in ``{ … }``. Two-qubit gates,
``measure`` and ``reset`` have no conditioned physical implementation and are refused under ``if``.
Anything else raises :class:`QASMUnsupported`; nothing is guessed or skipped.
"""

from __future__ import annotations

import ast
import math
import re
import unicodedata
from collections.abc import Callable

from qcsope.errors import QASMUnsupported
from qcsope.frontend.circuit import QuantumCircuit
from qcsope.frontend.ir import GATE_ARITY

__all__ = ["QASMUnsupported", "from_qasm3"]

# stdgates.inc 名稱 → QuantumCircuit 操作 / stdgates.inc name → QuantumCircuit op
_GATES: dict[str, str] = {
    "h": "h", "x": "x", "y": "y", "z": "z", "s": "s", "sdg": "sdg", "t": "t", "tdg": "tdg",
    "rx": "rx", "ry": "ry", "rz": "rz", "p": "rz", "phase": "rz", "u1": "rz", "U": "u", "u": "u",
    "u3": "u", "cx": "cx", "CX": "cx", "cnot": "cx", "cz": "cz", "swap": "swap", "ccx": "ccx",
    "cswap": "cswap",
}  # fmt: skip
# stdgates.inc 的其他閘：(qubit 數, 參數數, 參數 → [(操作, 第幾個 qubit, 參數)])，只差全域相位 / the other
# stdgates.inc gates: (qubits, parameters, parameters → [(op, positions, parameters)]), up to a global phase
_Step = tuple[str, tuple[int, ...], tuple[float, ...]]


def _controlled(theta: float, gate: str) -> list[_Step]:
    """受控 Rz(θ)／Ry(θ)：X 使旋轉反向 / controlled Rz(θ) or Ry(θ): X reverses the rotation."""
    half = theta / 2
    return [(gate, (1,), (half,)), ("cx", (0, 1), ()), (gate, (1,), (-half,)), ("cx", (0, 1), ())]


_DECOMPOSED: dict[str, tuple[int, int, Callable[..., list[_Step]]]] = {
    "id": (1, 0, lambda: []),
    "sx": (1, 0, lambda: [("rx", (0,), (math.pi / 2,))]),
    "u2": (1, 2, lambda phi, lam: [("u", (0,), (math.pi / 2, phi, lam))]),
    "cy": (2, 0, lambda: [("sdg", (1,), ()), ("cx", (0, 1), ()), ("s", (1,), ())]),
    # H = Ry(π/4) Z Ry(−π/4)
    "ch": (2, 0, lambda: [("ry", (1,), (-math.pi / 4,)), ("cz", (0, 1), ()), ("ry", (1,), (math.pi / 4,))]),
    "cp": (2, 1, lambda lam: [("rz", (0,), (lam / 2,)), *_controlled(lam, "rz")]),
    "crx": (2, 1, lambda theta: [("h", (1,), ()), *_controlled(theta, "rz"), ("h", (1,), ())]),
    "cry": (2, 1, lambda theta: _controlled(theta, "ry")),
    "crz": (2, 1, lambda theta: _controlled(theta, "rz")),
    # 受控 e^{iγ} U(θ, φ, λ)，U = Rz(φ) Ry(θ) Rz(λ) e^{i(φ+λ)/2} / controlled e^{iγ} U(θ, φ, λ)
    "cu": (2, 4, lambda theta, phi, lam, gamma: [
        ("rz", (0,), (gamma + (phi + lam) / 2,)), ("rz", (1,), ((lam - phi) / 2,)), ("cx", (0, 1), ()),
        ("u", (1,), (-theta / 2, 0.0, -(phi + lam) / 2)), ("cx", (0, 1), ()),
        ("u", (1,), (theta / 2, phi, 0.0)),
    ]),
}  # fmt: skip
_DECOMPOSED["cphase"] = _DECOMPOSED["cp"]
# 條件為 1 時直接對應 ``rz_if`` 的 z 軸旋轉角 / z-axis rotations that map to ``rz_if`` when the condition is 1
_Z_ANGLE: dict[str, float | None] = {
    "z": math.pi, "s": math.pi / 2, "sdg": -math.pi / 2, "t": math.pi / 4, "tdg": -math.pi / 4,
    "rz": None, "p": None, "phase": None, "u1": None,
}  # fmt: skip
_BIT_VALUES = {None: 1, "1": 1, "true": 1, "0": 0, "false": 0}  # if (c)、if (c == …) 的值 / their values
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
_BIT_MEAS = re.compile(r"^(bit\s*(?:\[\s*\d+\s*\])?\s+([A-Za-z_]\w*))\s*(=\s*measure\b.+)$")
_IF = re.compile(r"^if\s*\(\s*(!?)\s*([^)=!<>]+?)\s*(?:==\s*(\d+|true|false))?\s*\)\s*(.+)$")
_IF_BLOCK = re.compile(r"^if\s*\([^()]*\)$")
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
    """去除註解後以分號切出敘述（保留起始行號）；``if (…) { a; b; }`` 展開成各帶條件的敘述。
    Statements split on ``;`` with their line numbers; ``if (…) { a; b; }`` becomes one conditioned
    statement each (gates never write a classical bit, so the condition holds throughout the body)."""

    def blank(m: re.Match[str]) -> str:
        tok = m.group(0)
        return tok if tok.startswith('"') else "\n" * tok.count("\n") or " "

    text = _COMMENT.sub(blank, text)
    out: list[tuple[int, str]] = []
    buf = ""
    start = 1
    block = ""  # 目前 ``{`` 前的 if (…) / the if (…) before the open brace
    for ln, line in enumerate(text.splitlines(), start=1):
        for ch in line:
            if not buf.strip():
                start = ln
            if ch == "{" and not block and _IF_BLOCK.match(buf.strip()):
                block, buf = buf.strip(), ""
            elif ch == "}" and block and not buf.strip():
                block, buf = "", ""
            elif ch in "{}":  # 其他區塊（gate 定義、迴圈）/ other blocks: gate definitions, loops
                raise _unsupported((buf + ch).strip(), start)
            elif ch == ";":
                out.append((start, f"{block} {buf.strip()}" if block and buf.strip() else buf.strip()))
                buf = ""
            else:
                buf += ch
        buf += " "
    if block or buf.strip():
        raise _unsupported(f"{block} {{ {buf.strip()}" if block else buf.strip(), start)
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
        if m := _BIT_MEAS.match(st):  # 宣告並量測 / declaration with a measurement
            d = _DECL.match(m.group(1))
            assert d is not None
            regs.declare("bit", d.group(3), int(d.group(2)) if d.group(2) else None, ln)
            st = f"{m.group(2)} {m.group(3)}"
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
        negated, cond, value, inner = m.group(1), m.group(2), m.group(3), m.group(4).strip()
        clbits = regs.resolve(cond, ln, classical=True)
        g = _CALL.match(inner)
        if value not in _BIT_VALUES or (negated and value) or len(clbits) != 1:
            raise _unsupported(st, ln)
        if g is None or _n_qubits(g.group(1)) != 1:
            raise _unsupported(st, ln)
        when = 1 - _BIT_VALUES[value] if negated else _BIT_VALUES[value]
        if when == 1 and g.group(1) in _Z_ANGLE:
            fixed = _Z_ANGLE[g.group(1)]
            args_ = _split_top(g.group(2)) if g.group(2) else []
            if (fixed is None) != (len(args_) == 1) or (fixed is not None and args_):
                raise _unsupported(st, ln)
            theta = fixed if fixed is not None else _angle(args_[0], ln)
            for q in regs.resolve(g.group(3), ln, classical=False):
                qc.rz_if(theta, q, clbits[0])
            return
        with qc.if_bit(clbits[0], when):
            _gate(qc, regs, g, inner, ln)
        return
    g = _CALL.match(st)
    if g is None:
        raise _unsupported(st, ln)
    if g.group(1) in ("barrier", "reset") and g.group(2) is None:
        targets = [regs.resolve(a, ln, classical=False) for a in _split_top(g.group(3))]
        if g.group(1) == "barrier":
            qc.barrier(*sorted({q for t in targets for q in t}))
            return
        for t in targets:
            for q in t:
                qc.reset(q)
        return
    _gate(qc, regs, g, st, ln)


def _n_qubits(gate: str) -> int:
    """閘的 qubit 數；不認得的為 0 / the gate's number of qubits; 0 if unknown."""
    if gate in _DECOMPOSED:
        return _DECOMPOSED[gate][0]
    return GATE_ARITY[_GATES[gate]][0] if gate in _GATES else 0


def _gate(qc: QuantumCircuit, regs: _Registers, g: re.Match[str], st: str, ln: int) -> None:
    """加入一個閘呼叫（含暫存器廣播）/ append one gate call, broadcast over registers."""
    gate, ptxt, args = g.group(1), g.group(2), g.group(3)
    targets = [regs.resolve(a, ln, classical=False) for a in _split_top(args)]
    if gate not in _GATES and gate not in _DECOMPOSED:
        raise _unsupported(gate, ln)
    params = tuple(_angle(p, ln) for p in _split_top(ptxt)) if ptxt else ()
    width = max(len(t) for t in targets)
    if any(len(t) not in (1, width) for t in targets):
        raise _unsupported(st, ln)
    for i in range(width):  # 暫存器廣播 / register broadcast
        qubits = tuple(t[i] if len(t) > 1 else t[0] for t in targets)
        if len(set(qubits)) != len(qubits):
            raise _unsupported(st, ln)
        if gate in _GATES:
            qc.append(_GATES[gate], qubits, params)
            continue
        n_q, n_p, steps = _DECOMPOSED[gate]
        if (len(qubits), len(params)) != (n_q, n_p):
            raise _unsupported(st, ln)
        for name, where, values in steps(*params):
            qc.append(name, tuple(qubits[k] for k in where), values)
